"""
Advanced Scraper Engine
=======================
Provides ultra-fast preview and scraping capabilities.
"""

import asyncio
import logging
from typing import List, Dict, Any, Optional
from playwright.async_api import async_playwright, Page, ElementHandle

from services.browser_config import (
    create_stealth_browser,
    create_stealth_context,
    apply_page_stealth,
    setup_page_optimization,
    navigate_with_retry,
)
from services.base_extractor import get_elements, extract_value

logger = logging.getLogger(__name__)


class AdvancedScraperEngine:
    """
    Advanced scraper engine with ultra-fast preview capabilities.
    """
    
    def __init__(self):
        self.browser = None
        self._browser_lock = asyncio.Lock()
    
    async def _get_browser(self):
        """Get or create browser instance."""
        if self.browser is None:
            async with self._browser_lock:
                if self.browser is None:
                    playwright = await async_playwright().start()
                    self.browser = await create_stealth_browser(playwright)
        return self.browser

    async def _extract_field_value(
        self,
        page: Page,
        field_name: str,
        field_attr: str,
        elements: List[ElementHandle],
        row_index: int,
        repeat_singleton: bool = True,
    ) -> Optional[str]:
        """
        Extract value for a field at a specific row index.
        Uses index alignment for list previews and can optionally repeat
        singleton fields across rows (useful for global metadata fields).
        """
        if not elements:
            return None

        target_element = None
        if row_index < len(elements):
            target_element = elements[row_index]
        elif repeat_singleton and len(elements) == 1:
            target_element = elements[0]

        if target_element is None:
            return None

        try:
            return await extract_value(page, target_element, field_attr, field_name)
        except Exception as e:
            logger.debug(f"Error extracting {field_name} at row {row_index}: {e}")
            return None
    
    async def ultra_fast_preview(
        self,
        url: str,
        fields: List[Dict[str, Any]],
        max_items: int = 5,
        storage_state: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Ultra-fast preview of data extraction.
        Only extracts a few items for quick feedback.
        
        Args:
            url: URL to scrape
            fields: List of field configurations
            max_items: Maximum items to extract (default: 5)
            
        Returns:
            Dictionary with 'data' key containing list of extracted items
        """
        browser = None
        context = None
        page = None
        
        try:
            browser = await self._get_browser()
            context = await create_stealth_context(browser, storage_state=storage_state)
            page = await context.new_page()
            
            await setup_page_optimization(page, block_images=True, block_fonts=True)
            await apply_page_stealth(page)
            
            # Navigate with stealth context - use longer timeout for difficult sites
            await navigate_with_retry(page, url, wait_until="domcontentloaded", timeout=45000)
            
            # Scroll a bit to trigger lazy loading on dynamic sites
            try:
                await page.evaluate("window.scrollTo(0, 500)")
                await asyncio.sleep(1.0)
                await page.evaluate("window.scrollTo(0, 0)")
                await asyncio.sleep(0.3)
            except Exception:
                pass
            
            results: List[Dict[str, Any]] = []

            if fields:
                try:
                    # Prefetch matched elements for each field once.
                    # This avoids mixing columns by accidentally reusing the
                    # first field's element handle for every field.
                    field_states: List[Dict[str, Any]] = []
                    for idx, field in enumerate(fields):
                        field_name = field.get("name") or f"field_{idx + 1}"
                        field_selector = field.get("selector", "")
                        field_attr = field.get("attribute", "text")
                        elements = await get_elements(page, field_selector) if field_selector else []

                        field_states.append(
                            {
                                "name": field_name,
                                "selector": field_selector,
                                "attribute": field_attr,
                                "elements": elements,
                            }
                        )

                    element_counts = [len(state["elements"]) for state in field_states]
                    first_count = element_counts[0] if element_counts else 0
                    max_count = max(element_counts) if element_counts else 0

                    # List-mode when at least one field has multiple matches.
                    if first_count > 1 or max_count > 1:
                        base_count = first_count if first_count > 1 else max_count
                        row_count = min(max_items, base_count)

                        for row_index in range(row_count):
                            item: Dict[str, Any] = {}
                            has_value = False

                            for state in field_states:
                                value = await self._extract_field_value(
                                    page=page,
                                    field_name=state["name"],
                                    field_attr=state["attribute"],
                                    elements=state["elements"],
                                    row_index=row_index,
                                    repeat_singleton=True,
                                )
                                item[state["name"]] = value
                                if value not in (None, ""):
                                    has_value = True

                            if has_value:
                                results.append(item)

                    # Fallback to single-row extraction.
                    if not results:
                        item: Dict[str, Any] = {}
                        has_value = False

                        for state in field_states:
                            value = await self._extract_field_value(
                                page=page,
                                field_name=state["name"],
                                field_attr=state["attribute"],
                                elements=state["elements"],
                                row_index=0,
                                repeat_singleton=True,
                            )
                            item[state["name"]] = value
                            if value not in (None, ""):
                                has_value = True

                        if has_value:
                            results.append(item)

                except Exception as e:
                    logger.error(f"Error in ultra_fast_preview: {e}")
            
            return {
                "data": results,
                "total_items": len(results),
                "url": url
            }
            
        except Exception as e:
            logger.error(f"Error in ultra_fast_preview: {e}")
            return {
                "data": [],
                "total_items": 0,
                "url": url,
                "error": str(e)
            }
        finally:
            if page:
                await page.close()
            if context:
                await context.close()
            # Don't close browser - reuse it
    
    async def cleanup(self):
        """Cleanup browser resources."""
        try:
            if self.browser:
                await self.browser.close()
                self.browser = None
        except Exception as e:
            logger.error(f"Error cleaning up scraper engine: {e}")
