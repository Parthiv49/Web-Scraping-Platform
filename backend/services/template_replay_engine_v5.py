"""
Template Replay Engine V5 - Production Grade
=============================================
Executes navigation templates to scrape all similar items across all depths.

Features:
- Multi-depth navigation replay
- Automatic pagination handling
- Infinite scroll support
- Data merging across depths
- Duplicate detection
- Error recovery
"""

import asyncio
import logging
import hashlib
from typing import List, Dict, Any, Optional, Callable, Set
from datetime import datetime
from urllib.parse import urlparse, urljoin

from playwright.async_api import Page, ElementHandle, TimeoutError as PlaywrightTimeout

logger = logging.getLogger(__name__)


class TemplateReplayEngineV5:
    """
    Replays navigation templates to scrape all matching items.
    
    Usage:
        engine = TemplateReplayEngineV5(page, template_dict)
        results = await engine.execute(max_items=100)
    """
    
    def __init__(
        self,
        page: Page,
        template: Dict[str, Any],
        progress_callback: Optional[Callable] = None
    ):
        self.page = page
        self.template = template
        self.progress_callback = progress_callback
        
        # Extract template parts
        self.start_url = template.get("start_url", "")
        self.depth_levels = template.get("depth_levels", [])
        self.loop_container = template.get("loop_container", "")
        self.loop_item_selector = template.get("loop_item_selector", "")
        self.loop_click_selector = template.get("loop_click_selector", "")
        
        # Results tracking
        self.all_results: List[Dict[str, Any]] = []
        self.visited_urls: Set[str] = set()
        self.visited_item_keys: Set[str] = set()
        self.errors: List[Dict[str, str]] = []
        
    async def execute(
        self,
        max_items: Optional[int] = None,
        max_pages: int = 20,
        handle_pagination: bool = True,
        handle_infinite_scroll: bool = True
    ) -> Dict[str, Any]:
        """Execute the template and return results."""
        logger.info(f"🚀 Starting template execution: {self.template.get('name', 'Unnamed')}")
        
        try:
            # Navigate to start URL
            await self.page.goto(self.start_url, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(1)
            
            # If no loop container, scrape single page
            if not self.loop_container:
                result = await self._scrape_single_page()
                return {
                    "success": True,
                    "data": [result] if result else [],
                    "total_items": 1 if result else 0,
                    "errors": self.errors
                }
            
            # Multi-item scraping
            current_page = 1
            items_scraped = 0
            
            while current_page <= max_pages:
                logger.info(f"📄 Processing page {current_page}")
                
                # Handle infinite scroll to load all items
                if handle_infinite_scroll:
                    await self._handle_infinite_scroll()
                
                # Get all items on current page
                items = await self._get_items_on_page()
                if not items:
                    logger.info("No more items found")
                    break
                
                logger.info(f"   Found {len(items)} items on page {current_page}")
                
                # Process each item
                for i, item in enumerate(items):
                    if max_items and items_scraped >= max_items:
                        break
                    
                    try:
                        item_data = await self._scrape_item(i)
                        if item_data:
                            # Check for duplicates
                            item_key = self._get_item_key(item_data)
                            if item_key not in self.visited_item_keys:
                                self.visited_item_keys.add(item_key)
                                self.all_results.append(item_data)
                                items_scraped += 1
                                
                                # Progress callback
                                if self.progress_callback:
                                    self.progress_callback({
                                        "current": items_scraped,
                                        "total": max_items or "unknown",
                                        "percentage": (items_scraped / max_items * 100) if max_items else 0
                                    })
                    except Exception as e:
                        logger.error(f"Error scraping item {i}: {e}")
                        self.errors.append({
                            "item_index": i,
                            "error": str(e)
                        })
                        # Return to listing page
                        await self.page.goto(self.start_url, wait_until="domcontentloaded")
                        await asyncio.sleep(0.5)
                
                if max_items and items_scraped >= max_items:
                    break
                
                # Try to go to next page
                if handle_pagination:
                    has_next = await self._go_to_next_page()
                    if not has_next:
                        logger.info("No more pages")
                        break
                else:
                    break
                
                current_page += 1
            
            return {
                "success": True,
                "data": self.all_results,
                "total_items": len(self.all_results),
                "pages_processed": current_page,
                "errors": self.errors
            }
            
        except Exception as e:
            logger.error(f"Template execution failed: {e}")
            return {
                "success": False,
                "error": str(e),
                "data": self.all_results,
                "total_items": len(self.all_results)
            }
    
    async def _get_items_on_page(self) -> List[ElementHandle]:
        """Get all item elements on current page."""
        try:
            selector = self.loop_item_selector or self.loop_container
            await self.page.wait_for_selector(selector, state="attached", timeout=10000)
            items = await self.page.query_selector_all(selector)
            return items
        except Exception as e:
            logger.warning(f"Could not find items with selector '{selector}': {e}")
            return []
    
    async def _scrape_item(self, item_index: int) -> Optional[Dict[str, Any]]:
        """Scrape a single item across all depths."""
        item_data = {}
        
        # Get item element
        items = await self._get_items_on_page()
        if item_index >= len(items):
            return None
        
        item_element = items[item_index]
        
        # Extract fields at depth 0 (listing page)
        depth_0_data = await self._extract_at_depth(0, item_element)
        item_data.update(depth_0_data)
        
        # Navigate to deeper pages if needed
        max_depth = max([dl["level"] for dl in self.depth_levels]) if self.depth_levels else 0
        
        if max_depth > 0:
            # Click the item to go to detail page
            click_successful = await self._click_item(item_index)
            if not click_successful:
                logger.warning(f"Could not click item {item_index}")
                return item_data
            
            # Wait for navigation
            await asyncio.sleep(1)
            
            # Extract at each depth level
            for depth in range(1, max_depth + 1):
                depth_data = await self._extract_at_depth(depth)
                item_data.update(depth_data)
                
                # Navigate to next depth if needed
                if depth < max_depth:
                    nav_successful = await self._navigate_to_depth(depth + 1)
                    if not nav_successful:
                        break
            
            # Return to listing page
            await self.page.goto(self.start_url, wait_until="domcontentloaded")
            await asyncio.sleep(0.5)
        
        return item_data
    
    async def _click_item(self, item_index: int) -> bool:
        """Click an item to navigate to detail page."""
        try:
            items = await self._get_items_on_page()
            if item_index >= len(items):
                return False
            
            item = items[item_index]
            
            # Find clickable element
            if self.loop_click_selector:
                clickable = await item.query_selector(self.loop_click_selector)
            else:
                clickable = await item.query_selector('a')
            
            if not clickable:
                clickable = item
            
            # Click and wait for navigation
            await clickable.click()
            await self.page.wait_for_load_state("domcontentloaded", timeout=10000)
            
            return True
        except Exception as e:
            logger.error(f"Error clicking item {item_index}: {e}")
            return False
    
    async def _extract_at_depth(
        self,
        depth_level: int,
        context_element: Optional[ElementHandle] = None
    ) -> Dict[str, Any]:
        """Extract fields at a specific depth level."""
        data = {}
        
        # Find depth level config
        depth_config = None
        for dl in self.depth_levels:
            if dl["level"] == depth_level:
                depth_config = dl
                break
        
        if not depth_config:
            return data
        
        # Extract each field
        fields = depth_config.get("fields", [])
        for field in fields:
            field_name = field.get("name", "")
            selector = field.get("selector", "")
            attribute = field.get("attribute", "text")
            
            try:
                # If context element provided (for listing items), search within it
                if context_element:
                    element = await context_element.query_selector(selector)
                else:
                    element = await self.page.query_selector(selector)
                
                if element:
                    value = await self._extract_value(element, attribute)
                    data[field_name] = value
                else:
                    data[field_name] = None
            except Exception as e:
                logger.warning(f"Error extracting field '{field_name}': {e}")
                data[field_name] = None
        
        return data
    
    async def _extract_value(self, element: ElementHandle, attribute: str) -> Any:
        """Extract value from element."""
        if attribute == "text":
            return await element.text_content()
        elif attribute == "innerText":
            return await element.inner_text()
        elif attribute == "innerHTML":
            return await element.inner_html()
        else:
            return await element.get_attribute(attribute)
    
    async def _navigate_to_depth(self, target_depth: int) -> bool:
        """Navigate to a specific depth level."""
        # Find navigation actions for this depth
        for dl in self.depth_levels:
            if dl["level"] == target_depth - 1:  # Actions are in previous level
                actions = dl.get("actions", [])
                for action in actions:
                    if action.get("action_type") == "click":
                        try:
                            selector = action.get("selector", "")
                            await self.page.click(selector, timeout=5000)
                            await self.page.wait_for_load_state("domcontentloaded")
                            await asyncio.sleep(0.5)
                            return True
                        except Exception as e:
                            logger.warning(f"Navigation action failed: {e}")
                            return False
        return False
    
    async def _scrape_single_page(self) -> Optional[Dict[str, Any]]:
        """Scrape single page without list iteration."""
        return await self._extract_at_depth(0)
    
    async def _handle_infinite_scroll(self):
        """Scroll to load all items."""
        try:
            prev_height = await self.page.evaluate("document.body.scrollHeight")
            
            for _ in range(10):  # Max 10 scrolls
                await self.page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await asyncio.sleep(1)
                
                new_height = await self.page.evaluate("document.body.scrollHeight")
                if new_height == prev_height:
                    break
                prev_height = new_height
        except Exception as e:
            logger.warning(f"Infinite scroll handling failed: {e}")
    
    async def _go_to_next_page(self) -> bool:
        """Navigate to next page."""
        try:
            # Try common pagination selectors
            next_selectors = [
                'a[rel="next"]',
                'a.next',
                'button.next',
                '.pagination a:last-child',
                '[aria-label="Next"]',
                'a:has-text("Next")',
                'button:has-text("Next")'
            ]
            
            for selector in next_selectors:
                try:
                    next_btn = await self.page.query_selector(selector)
                    if next_btn:
                        is_disabled = await next_btn.get_attribute("disabled")
                        aria_disabled = await next_btn.get_attribute("aria-disabled")
                        
                        if is_disabled or aria_disabled == "true":
                            return False
                        
                        await next_btn.click()
                        await self.page.wait_for_load_state("domcontentloaded", timeout=10000)
                        await asyncio.sleep(1)
                        return True
                except:
                    continue
            
            return False
        except Exception as e:
            logger.warning(f"Pagination failed: {e}")
            return False
    
    def _get_item_key(self, item_data: Dict[str, Any]) -> str:
        """Generate unique key for item."""
        # Use first few fields to create hash
        key_parts = []
        for k, v in list(item_data.items())[:3]:
            if v:
                key_parts.append(str(v))
        
        if not key_parts:
            return ""
        
        key_string = "|".join(key_parts)
        return hashlib.md5(key_string.encode()).hexdigest()
