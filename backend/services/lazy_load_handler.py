"""
Lazy Load Handler - Detects and handles lazy loading mechanisms
================================================================
"""

import asyncio
import logging
from typing import Dict, Any, List, Optional
from playwright.async_api import async_playwright, Page

from services.browser_config import create_stealth_browser, create_stealth_context, apply_page_stealth, setup_page_optimization, navigate_with_retry

logger = logging.getLogger(__name__)


class LazyLoadHandler:
    """
    Detects and handles various lazy loading mechanisms.
    """
    
    def __init__(self):
        self._browser = None
    
    async def _get_browser(self):
        """Get or create browser instance."""
        if self._browser is None:
            playwright = await async_playwright().start()
            self._browser = await create_stealth_browser(playwright)
        return self._browser
    
    async def detect_all(self, url: str, storage_state: Optional[str] = None) -> Dict[str, Any]:
        """
        Detect all lazy loading mechanisms on a page.
        
        Args:
            url: URL to analyze
            storage_state: Playwright storage state
            
        Returns:
            Dictionary with detection results
        """
        browser = None
        context = None
        page = None
        
        try:
            browser = await self._get_browser()
            context = await create_stealth_context(browser, storage_state=storage_state)
            page = await context.new_page()
            
            await setup_page_optimization(page, block_images=True)
            await apply_page_stealth(page)
            
            await navigate_with_retry(page, url, wait_until="domcontentloaded")
            await asyncio.sleep(2)  # Wait for initial load
            
            # Detect mechanisms
            detection = await page.evaluate("""
                () => {
                    const detection = {
                        has_lazy_loading: false,
                        has_infinite_scroll: false,
                        has_load_more: false,
                        has_virtual_scroll: false,
                        has_pagination: false,
                        detected_mechanisms: [],
                        primary_type: "none"
                    };
                    
                    // Check for lazy loading images
                    const lazyImages = document.querySelectorAll('img[loading="lazy"], img[data-src], img[data-lazy]');
                    if (lazyImages.length > 0) {
                        detection.has_lazy_loading = true;
                        detection.detected_mechanisms.push("lazy_images");
                    }
                    
                    // Check for infinite scroll
                    const scrollContainers = document.querySelectorAll('[data-infinite-scroll], .infinite-scroll, [class*="infinite"]');
                    if (scrollContainers.length > 0) {
                        detection.has_infinite_scroll = true;
                        detection.detected_mechanisms.push("infinite_scroll");
                    }
                    
                    // Check for "Load More" buttons
                    const loadMoreButtons = Array.from(document.querySelectorAll('button, a')).filter(el => {
                        const text = el.textContent?.toLowerCase() || '';
                        return text.includes('load more') || text.includes('show more') || text.includes('see more');
                    });
                    if (loadMoreButtons.length > 0) {
                        detection.has_load_more = true;
                        detection.detected_mechanisms.push("load_more");
                    }
                    
                    // Check for pagination
                    const pagination = document.querySelectorAll('.pagination, [class*="pagination"], [class*="pager"], nav[aria-label*="pagination"]');
                    if (pagination.length > 0) {
                        detection.has_pagination = true;
                        detection.detected_mechanisms.push("pagination");
                    }
                    
                    // Determine primary type
                    if (detection.has_infinite_scroll) {
                        detection.primary_type = "infinite_scroll";
                    } else if (detection.has_load_more) {
                        detection.primary_type = "load_more";
                    } else if (detection.has_lazy_loading) {
                        detection.primary_type = "lazy_loading";
                    } else if (detection.has_pagination) {
                        detection.primary_type = "pagination";
                    }
                    
                    return detection;
                }
            """)
            
            # Add recommendations
            recommendations = []
            if detection.get("has_infinite_scroll"):
                recommendations.append("Enable infinite scroll handling")
            if detection.get("has_load_more"):
                recommendations.append("Click 'Load More' buttons to get all content")
            if detection.get("has_lazy_loading"):
                recommendations.append("Scroll to load lazy-loaded images")
            if detection.get("has_pagination"):
                recommendations.append("Navigate through pagination")
            
            detection["recommendations"] = recommendations
            
            return detection
            
        except Exception as e:
            logger.error(f"Error detecting lazy loading: {e}")
            return {
                "has_lazy_loading": False,
                "has_infinite_scroll": False,
                "has_load_more": False,
                "has_virtual_scroll": False,
                "has_pagination": False,
                "detected_mechanisms": [],
                "primary_type": "none",
                "recommendations": []
            }
        finally:
            if page:
                await page.close()
            if context:
                await context.close()
