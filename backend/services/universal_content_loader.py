"""
Universal Content Loader - Advanced content loading strategy detection
"""
import asyncio
import logging
from typing import Dict, Any, List, Optional
from enum import Enum
from playwright.async_api import Page, async_playwright

logger = logging.getLogger(__name__)


class ContentLoadingType(Enum):
    """Types of content loading mechanisms"""
    NONE = "none"
    LAZY_LOAD = "lazy_load"
    INFINITE_SCROLL = "infinite_scroll"
    LOAD_MORE = "load_more"
    PAGINATION = "pagination"
    AJAX = "ajax"
    DYNAMIC_FETCH = "dynamic_fetch"


class UniversalContentLoader:
    """
    Advanced content loader that detects and handles various content loading patterns.
    Supports lazy loading, infinite scroll, pagination, AJAX, and dynamic fetching.
    """
    
    # Detection selectors
    LAZY_LOAD_SELECTORS = {
        'native_lazy': '[loading="lazy"]',
        'data_src': '[data-src]',
        'data_original': '[data-original]',
        'data_lazy': '[data-lazy]',
        'lazy_image': '.lazy img',
        'lazy_background': '[data-background-image]',
    }
    
    LOAD_MORE_SELECTORS = [
        'button:has-text("Load More")',
        'a:has-text("Load More")',
        '.load-more',
        '#loadMore',
        '[aria-label*="Load more"]',
        '.btn-load-more',
        'button:has-text("Show More")',
        'a:has-text("Show More")',
        '[class*="load-more"]',
    ]
    
    INFINITE_SCROLL_INDICATORS = [
        '.infinite-scroll',
        '[data-infinite-scroll]',
        '.infinite-scroll-container',
        '.InfiniteScroll',
        'ion-infinite-scroll',
    ]
    
    PAGINATION_SELECTORS = [
        '.pagination a',
        '.page-numbers a',
        '.pager a',
        '[class*="pagination"] a',
        '.pages a',
    ]
    
    async def detect_content_type(self, url: str, storage_state: Optional[str] = None) -> Dict[str, Any]:
        """Detect content loading type for a URL with stealth measures"""
        try:
            from services.browser_config import create_stealth_browser, create_stealth_context, apply_page_stealth, navigate_with_retry
            from playwright.async_api import async_playwright
            
            async with async_playwright() as p:
                browser = await create_stealth_browser(p, headless=True)
                context = await create_stealth_context(browser, storage_state=storage_state)
                page = await context.new_page()
                await apply_page_stealth(page)
                
                try:
                    # Use robust navigation
                    await navigate_with_retry(page, url, wait_until='domcontentloaded', timeout=30000)
                    
                    # Wait for stability
                    await asyncio.sleep(2)
                    
                    # Detect all mechanisms
                    has_lazy = await self._detect_lazy_loading(page)
                    has_load_more = await self._detect_load_more(page)
                    has_infinite = await self._detect_infinite_scroll(page)
                    has_pagination = await self._detect_pagination(page)
                    
                    # Determine primary loading type
                    primary_type = self._determine_primary_type(
                        has_lazy, has_load_more, has_infinite, has_pagination
                    )
                    
                    return {
                        'url': url,
                        'loading_type': primary_type.value,
                        'detected': {
                            'lazy_loading': has_lazy,
                            'load_more': has_load_more,
                            'infinite_scroll': has_infinite,
                            'pagination': has_pagination
                        },
                        'recommendations': self._get_recommendations(primary_type)
                    }
                    
                finally:
                    await context.close()
                    await browser.close()
                    
        except Exception as e:
            logger.error(f"Content detection failed: {e}")
            return {'error': str(e)}
    
    async def _detect_lazy_loading(self, page: Page) -> bool:
        """Check for lazy loading patterns"""
        for selector in self.LAZY_LOAD_SELECTORS.values():
            try:
                elements = await page.query_selector_all(selector)
                if len(elements) > 0:
                    return True
            except:
                continue
        return False
    
    async def _detect_load_more(self, page: Page) -> bool:
        """Check for Load More buttons"""
        for selector in self.LOAD_MORE_SELECTORS:
            try:
                if await page.is_visible(selector, timeout=1000):
                    return True
            except:
                continue
        return False
    
    async def _detect_infinite_scroll(self, page: Page) -> bool:
        """Check for infinite scroll indicators"""
        for selector in self.INFINITE_SCROLL_INDICATORS:
            try:
                if await page.is_visible(selector, timeout=1000):
                    return True
            except:
                continue
        return False
    
    async def _detect_pagination(self, page: Page) -> bool:
        """Check for pagination controls"""
        for selector in self.PAGINATION_SELECTORS:
            try:
                elements = await page.query_selector_all(selector)
                if len(elements) > 1:  # Need more than one to be pagination
                    return True
            except:
                continue
        return False
    
    def _determine_primary_type(
        self,
        has_lazy: bool,
        has_load_more: bool,
        has_infinite: bool,
        has_pagination: bool
    ) -> ContentLoadingType:
        """Determine the primary loading mechanism"""
        if has_infinite:
            return ContentLoadingType.INFINITE_SCROLL
        elif has_load_more:
            return ContentLoadingType.LOAD_MORE
        elif has_lazy:
            return ContentLoadingType.LAZY_LOAD
        elif has_pagination:
            return ContentLoadingType.PAGINATION
        return ContentLoadingType.NONE
    
    def _get_recommendations(self, loading_type: ContentLoadingType) -> List[str]:
        """Get scraping recommendations based on loading type"""
        recommendations = {
            ContentLoadingType.NONE: [
                "Standard scraping should work",
                "Content is loaded in initial HTML"
            ],
            ContentLoadingType.LAZY_LOAD: [
                "Scroll the page to trigger lazy loading",
                "Consider multiple scrolls with delays",
                "Use scroll_strategy: 'scroll'"
            ],
            ContentLoadingType.INFINITE_SCROLL: [
                "Implement automatic scrolling with end detection",
                "Set a reasonable max_items limit",
                "Watch for end-of-content markers"
            ],
            ContentLoadingType.LOAD_MORE: [
                "Click 'Load More' buttons programmatically",
                "Wait for content to load after each click",
                "Use click_strategy: 'load_more'"
            ],
            ContentLoadingType.PAGINATION: [
                "Navigate through pagination links",
                "Use pagination_strategy: 'next_button'",
                "Consider using page parameter patterns"
            ],
            ContentLoadingType.AJAX: [
                "Intercept AJAX requests for data",
                "Look for XHR/fetch API calls",
                "Use network interceptor"
            ],
            ContentLoadingType.DYNAMIC_FETCH: [
                "Look for dynamic API endpoints",
                "Check browser network tab for data sources",
                "Consider reverse-engineering API calls"
            ]
        }
        return recommendations.get(loading_type, [])
    
    async def load_all_content(
        self,
        page: Page,
        strategy: str = "auto",
        max_scrolls: int = 50,
        scroll_delay: float = 1.0
    ) -> bool:
        """
        Load all content using the appropriate strategy.
        
        Args:
            page: Playwright page
            strategy: 'auto', 'scroll', 'click', 'pagination'
            max_scrolls: Maximum scroll operations
            scroll_delay: Delay between scrolls in seconds
            
        Returns:
            True if content was loaded successfully
        """
        try:
            if strategy == "auto":
                # Auto-detect and apply appropriate strategy
                detection = await self.detect_content_type(page.url)
                strategy = detection.get('loading_type', 'none')
            
            if strategy in ["scroll", "lazy_load", "infinite_scroll"]:
                return await self._scroll_to_load(page, max_scrolls, scroll_delay)
            
            elif strategy in ["click", "load_more"]:
                return await self._click_load_more(page, max_clicks=max_scrolls)
            
            elif strategy == "pagination":
                return await self._handle_pagination(page, max_pages=max_scrolls)
            
            return True
            
        except Exception as e:
            logger.error(f"Content loading failed: {e}")
            return False
    
    async def _scroll_to_load(
        self,
        page: Page,
        max_scrolls: int = 50,
        scroll_delay: float = 1.0
    ) -> bool:
        """Scroll to load lazy content"""
        last_height = 0
        current_height = await page.evaluate("document.body.scrollHeight")
        
        for i in range(max_scrolls):
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(scroll_delay)
            
            current_height = await page.evaluate("document.body.scrollHeight")
            
            if current_height == last_height:
                # Try a few more times then give up
                for _ in range(3):
                    await page.evaluate("window.scrollBy(0, -200)")
                    await asyncio.sleep(0.5)
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    await asyncio.sleep(scroll_delay)
                    new_height = await page.evaluate("document.body.scrollHeight")
                    if new_height > current_height:
                        current_height = new_height
                        break
                else:
                    break
            
            last_height = current_height
        
        return True
    
    async def _click_load_more(self, page: Page, max_clicks: int = 20) -> bool:
        """Click load more buttons"""
        for i in range(max_clicks):
            clicked = False
            
            for selector in self.LOAD_MORE_SELECTORS:
                try:
                    if await page.is_visible(selector, timeout=1000):
                        await page.click(selector)
                        await asyncio.sleep(1.5)  # Wait for content
                        clicked = True
                        break
                except:
                    continue
            
            if not clicked:
                break
        
        return True
    
    async def _handle_pagination(self, page: Page, max_pages: int = 50) -> bool:
        """Handle pagination navigation"""
        next_selectors = [
            "a[rel='next']",
            "a:has-text('Next')",
            ".pagination-next a",
            ".next a",
            "li.next a",
        ]
        
        pages_processed = 0
        
        for i in range(max_pages):
            next_url = None
            
            for selector in next_selectors:
                try:
                    element = await page.query_selector(selector)
                    if element:
                        href = await element.get_attribute("href")
                        if href and href != "#":
                            next_url = href
                            break
                except:
                    continue
            
            if not next_url:
                break
            
            try:
                await page.goto(next_url, wait_until='domcontentloaded', timeout=30000)
                await asyncio.sleep(1)
                pages_processed += 1
            except Exception as e:
                logger.warning(f"Pagination navigation failed: {e}")
                break
        
        return pages_processed > 0
