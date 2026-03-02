"""
Replay Crawler
==============
Deterministic crawler that replays navigation templates.
Executes recorded actions across all items and pages.
"""

import asyncio
import logging
from typing import List, Dict, Any, Optional, Callable
from playwright.async_api import Page, Browser
from urllib.parse import urljoin, urlparse

from .models import (
    NavigationTemplate,
    RecordedAction,
    ActionType,
    ScrapedRecord,
    CrawlProgress
)
from .extractor import ExtractionEngine
from .pagination import PaginationDetector

logger = logging.getLogger(__name__)


class ReplayCrawler:
    """
    Deterministic crawler that replays navigation templates.
    
    Features:
    - Replays recorded actions across all items
    - Handles pagination automatically
    - Extracts data at all depth levels
    - Merges data from different depths
    - Navigates back after deep pages
    - Supports SPA and traditional navigation
    """
    
    def __init__(
        self,
        browser: Browser,
        logger_callback: Optional[Callable] = None
    ):
        self.browser = browser
        self.logger_callback = logger_callback or print
        self.extractor = ExtractionEngine()
        self.paginator = PaginationDetector()
        self.results: List[ScrapedRecord] = []
        self.progress = CrawlProgress()
    
    async def run(
        self,
        template: NavigationTemplate,
        max_items: Optional[int] = None
    ) -> List[ScrapedRecord]:
        """
        Run the crawler with given template.
        
        Args:
            template: NavigationTemplate to replay
            max_items: Maximum items to scrape (None = unlimited)
            
        Returns:
            List of ScrapedRecord
        """
        self.log("🚀 Starting crawler...")
        self.results = []
        self.progress = CrawlProgress()
        
        # Create new page
        page = await self.browser.new_page()
        
        try:
            # Navigate to start URL
            self.log(f"📍 Navigating to {template.start_url}")
            await page.goto(template.start_url, wait_until="domcontentloaded")
            await asyncio.sleep(1)
            
            # Start crawling
            if template.item_container:
                # Multi-item mode
                await self._crawl_multi_item(page, template, max_items)
            else:
                # Single-page mode
                await self._crawl_single_page(page, template)
            
            self.log(f"✅ Crawling complete: {len(self.results)} records")
            
        except Exception as e:
            logger.error(f"Crawler error: {e}")
            self.progress.errors.append(str(e))
        
        finally:
            await page.close()
        
        return self.results
    
    async def _crawl_multi_item(
        self,
        page: Page,
        template: NavigationTemplate,
        max_items: Optional[int]
    ) -> None:
        """
        Crawl multiple items across pages.
        
        Args:
            page: Playwright page
            template: NavigationTemplate
            max_items: Max items to scrape
        """
        current_page = 1
        total_items = 0
        
        while True:
            self.progress.current_page = current_page
            self.log(f"\n📄 Page {current_page}")
            
            # Wait for container to load
            try:
                await page.wait_for_selector(
                    template.item_container,
                    timeout=10000,
                    state="visible"
                )
            except Exception as e:
                self.log(f"⚠️  Container not found: {e}")
                break
            
            # Get all items on this page
            items = await page.query_selector_all(
                f"{template.item_container} {template.item_selector}"
            )
            
            if not items:
                self.log("No items found on page")
                break
            
            self.log(f"Found {len(items)} items")
            
            # Process each item
            for idx, item in enumerate(items):
                if max_items and total_items >= max_items:
                    self.log(f"Reached max items: {max_items}")
                    return
                
                self.log(f"\n  📦 Item {idx + 1}/{len(items)}")
                
                try:
                    # Extract data from list level
                    list_data = await self.extractor.extract_from_page(
                        page,
                        template.extract_rules,
                        depth=0
                    )
                    
                    # Create record
                    record = ScrapedRecord(
                        url=page.url,
                        data=list_data,
                        depth=0
                    )
                    
                    # Check if we need to navigate deeper
                    if await self._needs_deeper_navigation(template):
                        # Navigate to detail page
                        await self._navigate_to_item(page, template, item, idx)
                        
                        # Extract from deeper levels
                        await self._extract_deeper_levels(page, template, record)
                        
                        # Navigate back
                        await self._navigate_back(page)
                        await asyncio.sleep(0.5)
                    
                    self.results.append(record)
                    total_items += 1
                    self.progress.processed_items = total_items
                    
                except Exception as e:
                    logger.error(f"Error processing item {idx}: {e}")
                    self.progress.errors.append(f"Item {idx}: {str(e)}")
            
            # Handle pagination
            if template.pagination:
                success = await self._handle_pagination(page, template)
                if not success:
                    self.log("No more pages")
                    break
                current_page += 1
            else:
                break
        
        self.progress.total_pages = current_page
    
    async def _crawl_single_page(
        self,
        page: Page,
        template: NavigationTemplate
    ) -> None:
        """
        Crawl a single page (no items to loop through).
        
        Args:
            page: Playwright page
            template: NavigationTemplate
        """
        self.log("Extracting from single page")
        
        # Extract data
        data = await self.extractor.extract_from_page(
            page,
            template.extract_rules,
            depth=0
        )
        
        # Create record
        record = ScrapedRecord(
            url=page.url,
            data=data,
            depth=0
        )
        
        self.results.append(record)
        self.progress.processed_items = 1
    
    async def _navigate_to_item(
        self,
        page: Page,
        template: NavigationTemplate,
        item: Any,
        item_index: int
    ) -> None:
        """
        Navigate to item detail page.
        
        Args:
            page: Playwright page
            template: NavigationTemplate
            item: Item element
            item_index: Item index
        """
        # Find click action
        click_action = None
        for action in template.actions:
            if action.type in [ActionType.CLICK, ActionType.CLICK_ITEM]:
                if action.within_item:
                    click_action = action
                    break
        
        if not click_action:
            logger.warning("No click action found in template")
            return
        
        # Build selector for this specific item
        if click_action.inner_selector:
            # Use inner selector
            click_element = await item.query_selector(click_action.inner_selector)
        else:
            # Use full selector
            click_element = await item.query_selector("a, button")
        
        if not click_element:
            logger.warning(f"No clickable element found in item {item_index}")
            return
        
        # Click and wait for navigation
        current_url = page.url
        
        try:
            await click_element.click()
            
            # Wait for navigation or content change
            await asyncio.sleep(1.5)
            
            # Check if URL changed
            new_url = page.url
            if new_url != current_url:
                await page.wait_for_load_state("domcontentloaded")
            
            self.log(f"    → Navigated to detail page")
            
        except Exception as e:
            logger.error(f"Error navigating to item: {e}")
            raise
    
    async def _extract_deeper_levels(
        self,
        page: Page,
        template: NavigationTemplate,
        record: ScrapedRecord
    ) -> None:
        """
        Extract data from deeper depth levels.
        
        Args:
            page: Playwright page
            template: NavigationTemplate
            record: Record to merge data into
        """
        # Extract depth 1 (detail page)
        depth1_data = await self.extractor.extract_from_page(
            page,
            template.extract_rules,
            depth=1
        )
        
        record.merge(depth1_data)
        record.depth = 1
        
        # Check for deeper levels
        max_depth = template.max_depth
        current_depth = 1
        
        while current_depth < max_depth:
            # Check if there are rules for next depth
            next_rules = self.extractor.get_rules_for_depth(
                template.extract_rules,
                current_depth + 1
            )
            
            if not next_rules:
                break
            
            # Check if there are navigation actions for this depth
            # For now, we only support 2 levels (list + detail)
            # TODO: Implement deeper navigation
            break
    
    async def _navigate_back(self, page: Page) -> None:
        """Navigate back to previous page"""
        try:
            await page.go_back()
            await page.wait_for_load_state("domcontentloaded")
            self.log("    ← Back to list")
        except Exception as e:
            logger.error(f"Error navigating back: {e}")
    
    async def _handle_pagination(
        self,
        page: Page,
        template: NavigationTemplate
    ) -> bool:
        """
        Handle pagination to next page.
        
        Args:
            page: Playwright page
            template: NavigationTemplate
            
        Returns:
            True if next page loaded, False if no more pages
        """
        if not template.pagination:
            return False
        
        config = template.pagination
        
        if config.type.value == "next_button":
            return await self.paginator.click_next_page(page, config)
        elif config.type.value == "load_more":
            return await self.paginator.click_load_more(page, config)
        elif config.type.value == "infinite_scroll":
            # Scroll once
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(config.wait_after_action)
            return True
        
        return False
    
    def _needs_deeper_navigation(self, template: NavigationTemplate) -> bool:
        """Check if template requires navigating to detail pages"""
        # Check if there are actions that navigate
        for action in template.actions:
            if action.type in [ActionType.CLICK, ActionType.CLICK_ITEM]:
                if action.metadata.get("navigation", False):
                    return True
        
        # Check if there are extract rules for depth > 0
        for rule in template.extract_rules:
            if rule.depth > 0:
                return True
        
        return False
    
    def get_results(self) -> List[ScrapedRecord]:
        """Get all scraped results"""
        return self.results
    
    def get_progress(self) -> CrawlProgress:
        """Get current crawl progress"""
        return self.progress
    
    def log(self, message: str) -> None:
        """Log message"""
        if self.logger_callback:
            self.logger_callback(message)
        logger.info(message)
    
    def to_dict(self) -> Dict[str, Any]:
        """Export results to dictionary"""
        return {
            "results": [r.to_dict() for r in self.results],
            "progress": self.progress.to_dict(),
            "total_records": len(self.results)
        }
