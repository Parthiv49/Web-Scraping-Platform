"""
Enhanced Replay Engine v3.0
===========================
Replays navigation templates with unlimited depth support.
Handles pagination, infinite scroll, SPA navigation, and data merging.
"""

import asyncio
import logging
from typing import List, Dict, Any, Optional, Callable, Set
from datetime import datetime
from urllib.parse import urlparse, urljoin

from playwright.async_api import Page, ElementHandle, BrowserContext

from services.navigation_template_replay import NavigationTemplate, NavigationReplayEngine
from services.depth_aware_extractor import DepthAwareExtractor, NavigationChain, DepthLevel, DataMerger
from services.unified_navigation_builder import UnifiedTemplate
from services.browser_config import setup_page_optimization, apply_page_stealth, navigate_with_retry

logger = logging.getLogger(__name__)


class EnhancedReplayEngine:
    """
    Enhanced replay engine with unlimited depth support.
    
    Features:
    - Unlimited navigation depth
    - Automatic pagination handling
    - Infinite scroll support
    - SPA navigation handling
    - Data merging across depths
    - Duplicate detection
    - Progress tracking
    """
    
    def __init__(
        self,
        page: Page,
        template: NavigationTemplate,
        logger: Callable = print,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None
    ):
        self.page = page
        self.template = template
        self.logger = logger
        self.progress_callback = progress_callback
        self.depth_extractor = DepthAwareExtractor()
        self.data_merger = DataMerger()
        self._visited_urls: Set[str] = set()
        self._visited_item_keys: Set[str] = set()
        self._extracted_data: List[Dict[str, Any]] = []
    
    async def run_with_unlimited_depth(
        self,
        max_items: Optional[int] = None,
        max_pages: int = 10,
        stop_event: Optional[asyncio.Event] = None,
        merge_strategy: str = "prefix",
        handle_pagination: bool = True,
        handle_infinite_scroll: bool = True
    ) -> Dict[str, Any]:
        """
        Execute template with unlimited depth and pagination support.
        
        Args:
            max_items: Maximum total items to scrape
            max_pages: Maximum pages to process
            stop_event: Optional event to signal early stoppage
            merge_strategy: Data merge strategy ('overwrite', 'append', 'prefix')
            handle_pagination: Whether to handle pagination
            handle_infinite_scroll: Whether to handle infinite scroll
            
        Returns:
            Dictionary with scraped results and metadata
        """
        start_time = datetime.now()
        all_results = []
        current_page = 1
        
        try:
            # Navigate to start URL
            await navigate_with_retry(self.page, self.template.start_url, wait_until="domcontentloaded")
            await asyncio.sleep(1)
            
            # Find root step with listing container
            root_step = None
            for step in self.template.steps:
                if step.get("listing_container") or step.get("item_container"):
                    root_step = step
                    break
            
            if not root_step:
                # Fallback: use first step
                root_step = self.template.steps[0] if self.template.steps else {}
            
            listing_container = root_step.get("listing_container") or root_step.get("item_container")
            
            if not listing_container:
                # Single page scrape
                self.logger("⚠️ No listing container found, scraping single page")
                single_result = await self._scrape_single_page()
                return {
                    "success": True,
                    "data": [single_result] if single_result else [],
                    "total_items": 1,
                    "template_id": self.template.id,
                    "execution_time": (datetime.now() - start_time).total_seconds()
                }
            
            # Process pages
            while current_page <= max_pages:
                # Check stop event
                if stop_event and stop_event.is_set():
                    self.logger("🛑 Stopped by user")
                    break
                
                # Check if we've reached max items
                if max_items and len(all_results) >= max_items:
                    all_results = all_results[:max_items]
                    break
                
                # Get items on current page
                await self.page.goto(self.template.start_url, wait_until="domcontentloaded")
                await asyncio.sleep(1)
                
                # Handle infinite scroll if needed
                if handle_infinite_scroll:
                    await self._handle_infinite_scroll()
                
                items = await self.page.query_selector_all(listing_container)
                total_items_on_page = len(items)
                
                if total_items_on_page == 0:
                    self.logger("⚠️ No items found on page, stopping")
                    break
                
                self.logger(f"📄 Page {current_page}: Found {total_items_on_page} items")
                
                # Process each item
                items_processed = 0
                for i in range(total_items_on_page):
                    # Check limits
                    if max_items and len(all_results) >= max_items:
                        break
                    
                    if stop_event and stop_event.is_set():
                        break
                    
                    try:
                        # Re-fetch items (page may have changed)
                        await self.page.goto(self.template.start_url, wait_until="domcontentloaded")
                        await asyncio.sleep(0.5)
                        items = await self.page.query_selector_all(listing_container)
                        
                        if i >= len(items):
                            continue
                        
                        item_element = items[i]
                        
                        # Extract item with full depth navigation
                        item_data = await self._extract_item_with_depth(
                            item_element,
                            root_step,
                            i
                        )
                        
                        if item_data:
                            # Check for duplicates
                            item_key = self._generate_item_key(item_data)
                            if item_key not in self._visited_item_keys:
                                self._visited_item_keys.add(item_key)
                                all_results.append(item_data)
                                items_processed += 1
                        
                        # Report progress
                        if self.progress_callback:
                            self.progress_callback({
                                "current": len(all_results),
                                "total": max_items or total_items_on_page * max_pages,
                                "percentage": int((len(all_results) / (max_items or total_items_on_page * max_pages)) * 100) if max_items or total_items_on_page * max_pages > 0 else 0,
                                "item_data": item_data,
                                "page": current_page,
                                "items_on_page": total_items_on_page
                            })
                        
                        self.logger(f"✅ Scraped item {i + 1}/{total_items_on_page} on page {current_page}")
                        
                    except Exception as e:
                        self.logger(f"❌ Error scraping item {i + 1}: {str(e)}")
                        continue
                
                # Try to navigate to next page
                if handle_pagination and items_processed > 0:
                    has_next = await self._handle_pagination()
                    if not has_next:
                        self.logger("📄 No more pages, stopping")
                        break
                else:
                    break
                
                current_page += 1
            
            # Deduplicate final results
            final_results = self.data_merger.deduplicate_records(all_results)
            
            execution_time = (datetime.now() - start_time).total_seconds()
            
            return {
                "success": True,
                "data": final_results,
                "total_items": len(final_results),
                "pages_processed": current_page,
                "template_id": self.template.id,
                "execution_time": execution_time,
                "items_per_second": len(final_results) / execution_time if execution_time > 0 else 0,
                "depth_levels": len(self.template.steps),
                "merge_strategy": merge_strategy
            }
            
        except Exception as e:
            self.logger(f"❌ Error in enhanced replay: {e}")
            import traceback
            traceback.print_exc()
            return {
                "success": False,
                "error": str(e),
                "data": all_results,
                "total_items": len(all_results)
            }
    
    async def _extract_item_with_depth(
        self,
        item_element: ElementHandle,
        root_step: Dict[str, Any],
        item_index: int
    ) -> Dict[str, Any]:
        """
        Extract item following full navigation depth.
        
        Args:
            item_element: Root item element
            root_step: Root step configuration
            item_index: Index of the item
            
        Returns:
            Extracted item data merged from all depths
        """
        item_data = {}
        current_element = item_element
        
        try:
            # Extract root level data
            root_fields = root_step.get("fields", [])
            for field in root_fields:
                field_name = field.get("name", f"field_{len(item_data)}")
                field_selector = field.get("selector", "")
                field_attr = field.get("attribute", "text")
                
                if field_selector:
                    try:
                        el = await current_element.query_selector(field_selector)
                        if el:
                            from services.base_extractor import extract_value
                            value = await extract_value(self.page, el, field_attr, field_name)
                            item_data[field_name] = value
                    except Exception as e:
                        logger.debug(f"Error extracting root field {field_name}: {e}")
                        item_data[field_name] = None
            
            # Navigate through depth levels
            for step in self.template.steps:
                # Skip root step (already processed)
                if step.get("page_type") == "root" or step == root_step:
                    continue
                
                # Perform navigation if needed
                click_selector = step.get("click_selector")
                if click_selector:
                    try:
                        # Click from current element or page
                        if current_element:
                            click_el = await current_element.query_selector(click_selector)
                        else:
                            click_el = await self.page.query_selector(click_selector)
                        
                        if click_el:
                            async with self.page.expect_navigation(timeout=10000):
                                await click_el.click()
                            await self.page.wait_for_load_state("domcontentloaded")
                            await asyncio.sleep(1)
                            current_element = None  # After navigation, we're on a new page
                    except Exception as e:
                        logger.debug(f"Navigation failed: {e}")
                        break
                
                # Extract fields from current page
                step_fields = step.get("fields", [])
                for field in step_fields:
                    field_name = field.get("name", f"field_{len(item_data)}")
                    field_selector = field.get("selector", "")
                    field_attr = field.get("attribute", "text")
                    
                    if field_selector:
                        try:
                            el = await self.page.query_selector(field_selector)
                            if el:
                                from services.base_extractor import extract_value
                                value = await extract_value(self.page, el, field_attr, field_name)
                                # Add depth prefix to avoid conflicts
                                depth_prefix = f"depth{step.get('step_number', 0)}_"
                                item_data[f"{depth_prefix}{field_name}"] = value
                        except Exception as e:
                            logger.debug(f"Error extracting depth field {field_name}: {e}")
            
            # Navigate back to root for next item
            await self.page.goto(self.template.start_url, wait_until="domcontentloaded")
            await asyncio.sleep(0.5)
            
            return item_data
            
        except Exception as e:
            logger.error(f"Error extracting item with depth: {e}")
            return item_data
    
    async def _scrape_single_page(self) -> Dict[str, Any]:
        """Scrape fields from a single page (no navigation)."""
        data = {}
        
        for step in self.template.steps:
            for field in step.get("fields", []):
                field_name = field.get("name", f"field_{len(data)}")
                field_selector = field.get("selector", "")
                field_attr = field.get("attribute", "text")
                
                if field_selector:
                    try:
                        el = await self.page.query_selector(field_selector)
                        if el:
                            from services.base_extractor import extract_value
                            value = await extract_value(self.page, el, field_attr, field_name)
                            data[field_name] = value
                    except Exception as e:
                        logger.debug(f"Error extracting field {field_name}: {e}")
                        data[field_name] = None
        
        return data
    
    async def _handle_pagination(self) -> bool:
        """Handle pagination to next page."""
        try:
            # Common pagination selectors
            next_selectors = [
                "a[rel='next']",
                "a:has-text('Next')",
                "a:has-text('›')",
                ".pagination-next",
                ".next a",
                "button:has-text('Load More')",
                "[aria-label*='next' i]",
                "[aria-label*='Next' i]"
            ]
            
            for selector in next_selectors:
                try:
                    next_el = await self.page.query_selector(selector)
                    if next_el:
                        # Check if it's disabled
                        is_disabled = await next_el.evaluate("el => el.disabled || el.classList.contains('disabled')")
                        if is_disabled:
                            continue
                        
                        await next_el.click()
                        await self.page.wait_for_load_state("domcontentloaded")
                        await asyncio.sleep(1)
                        return True
                except Exception as e:
                    logger.debug(f"Pagination selector {selector} failed: {e}")
                    continue
            
            return False
            
        except Exception as e:
            logger.error(f"Error handling pagination: {e}")
            return False
    
    async def _handle_infinite_scroll(self) -> None:
        """Handle infinite scroll by scrolling to load more content."""
        try:
            last_height = await self.page.evaluate("document.body.scrollHeight")
            scroll_attempts = 0
            max_attempts = 5
            
            while scroll_attempts < max_attempts:
                # Scroll to bottom
                await self.page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await asyncio.sleep(2)  # Wait for content to load
                
                # Check if new content loaded
                new_height = await self.page.evaluate("document.body.scrollHeight")
                if new_height == last_height:
                    break
                
                last_height = new_height
                scroll_attempts += 1
            
        except Exception as e:
            logger.debug(f"Error handling infinite scroll: {e}")
    
    def _generate_item_key(self, item_data: Dict[str, Any]) -> str:
        """Generate a unique key for an item to detect duplicates."""
        # Use first few non-empty fields as key
        key_parts = []
        for key, value in item_data.items():
            if value and not key.startswith('_') and not key.startswith('depth'):
                key_parts.append(str(value))
                if len(key_parts) >= 3:
                    break
        
        return '|'.join(key_parts) if key_parts else str(hash(str(item_data)))
