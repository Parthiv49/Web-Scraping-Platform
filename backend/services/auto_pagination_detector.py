"""
Auto Pagination Detector - Automatically detect and handle pagination
"""
import asyncio
import logging
import re
from typing import Dict, Any, List, Optional
from urllib.parse import urljoin, urlparse
from playwright.async_api import Page, async_playwright

logger = logging.getLogger(__name__)


class FastPageQueue:
    """Fast queue for managing page URLs during pagination scraping"""
    
    def __init__(self, initial_items: List[str] = None):
        self._queue: List[str] = list(initial_items) if initial_items else []
        self._visited: set = set()
        self._completed: set = set()
        self._failed: set = set()
    
    async def add(self, item: Any):
        """Add URL or item dict to queue if not visited"""
        if not item: return
        url = item.get("url") if isinstance(item, dict) else item
        if url and url not in self._visited:
            self._queue.append(item)
            self._visited.add(url)
    
    async def get(self) -> Optional[str]:
        """Get next URL from queue"""
        if self._queue:
            return self._queue.pop(0)
        return None
    
    # Alias for get() for compatibility
    async def get_next(self) -> Optional[str]:
        """Get next URL from queue (alias for get)"""
        if self._queue:
            return self._queue.pop(0)
        return None
    
    async def add_item(self, item):
        """Add item dict to queue"""
        if isinstance(item, dict) and "url" in item:
            url = item["url"]
            if url not in self._visited:
                self._queue.append(item)
                self._visited.add(url)
    
    def mark_completed(self, url: str):
        """Mark URL as completed"""
        self._completed.add(url)
    
    def mark_failed(self, url: str):
        """Mark URL as failed"""
        self._failed.add(url)
    
    async def empty(self) -> bool:
        """Check if queue is empty"""
        return len(self._queue) == 0
    
    def size(self) -> int:
        """Get queue size"""
        return len(self._queue)
    
    def visited_count(self) -> int:
        """Get visited count"""
        return len(self._visited)
    
    def get_progress(self) -> Dict[str, int]:
        """Get queue progress"""
        return {
            "total": len(self._visited),
            "completed": len(self._completed),
            "failed": len(self._failed),
            "pending": len(self._queue)
        }


class AutoPaginationDetector:
    """Auto-detect pagination patterns and extract all page URLs"""
    
    NEXT_BUTTON_SELECTORS = [
        "a[rel='next']",
        "link[rel='next']",
        "a:has-text('Next')",
        "a:has-text('>')",
        "a:has-text('›')",
        "a:has-text('→')",
        "a:has-text('►')",
        ".pagination-next a",
        ".next a",
        "li.next a",
        "a.next",
        ".pager-next a",
        "[class*='next'] a[href]",
    ]
    
    PAGE_NUMBER_SELECTORS = [
        ".pagination a",
        ".page-numbers a",
        ".pager a",
        "[class*='page'] a[href]",
        "[class*='paginate'] a",
        ".pages a",
        ".pagination li a",
        ".page-link",
        "[role='navigation'] a",
    ]
    
    LOAD_MORE_SELECTORS = [
        "button:has-text('Load More')",
        "a:has-text('Load More')",
        ".load-more",
        "#loadMore",
        "[aria-label*='Load more']",
        ".btn-load-more",
        "[class*='load-more'] button",
    ]
    
    async def detect_and_get_pages(
        self, 
        start_url: str, 
        max_pages: int = 50
    ) -> Dict[str, Any]:
        """Detect pagination and return all page URLs"""
        page_urls = []
        current_url = start_url
        visited = set()
        page_num = 1
        
        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                
                for attempt in range(3):  # Retry up to 3 times
                    try:
                        context = await browser.new_context(
                            user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
                        )
                        page = await context.new_page()
                        
                        while page_num <= max_pages and current_url not in visited:
                            visited.add(current_url)
                            page_urls.append(current_url)
                            
                            logger.info(f"Page {page_num}: {current_url}")
                            
                            try:
                                await page.goto(current_url, wait_until='domcontentloaded', timeout=30000)
                                await asyncio.sleep(1)
                                
                                # Check for next page
                                next_url = await self._find_next_url(page, current_url)
                                
                                if next_url and next_url not in visited:
                                    current_url = next_url
                                    page_num += 1
                                else:
                                    break
                                    
                            except Exception as e:
                                logger.warning(f"Failed to load {current_url}: {e}")
                                break
                                
                        await context.close()
                        break  # Success, exit retry loop
                        
                    except Exception as e:
                        logger.warning(f"Attempt {attempt + 1} failed: {e}")
                        if attempt == 2:
                            raise
                
                await browser.close()
                
        except Exception as e:
            logger.error(f"Pagination detection failed: {e}")
            return {
                "error": str(e),
                "urls": page_urls,
                "strategy": "unknown"
            }
        
        # Determine strategy
        strategy = self._determine_strategy(page_urls, start_url)
        
        return {
            "strategy": strategy,
            "confidence": self._calculate_confidence(page_urls),
            "estimated_total": self._estimate_total_pages(page_urls, strategy),
            "urls": page_urls,
            "detection_info": {
                "pages_found": len(page_urls),
                "first_url": page_urls[0] if page_urls else None,
                "last_url": page_urls[-1] if page_urls else None,
            }
        }
    
    async def _find_next_url(self, page: Page, current_url: str) -> Optional[str]:
        """Find the next page URL"""
        # Try next button first
        for selector in self.NEXT_BUTTON_SELECTORS:
            try:
                element = await page.query_selector(selector)
                if element:
                    href = await element.get_attribute("href")
                    if href and href != "#" and not href.startswith("javascript:"):
                        return urljoin(current_url, href)
            except:
                continue
        
        # Try page numbers (look for pattern like ?page=2)
        html = await page.content()
        page_pattern = self._find_page_pattern(html, current_url)
        if page_pattern:
            # Try to find next page number
            current_num = self._extract_page_number(current_url)
            if current_num is not None:
                next_num = current_num + 1
                next_url = re.sub(r'(page|pg|p)[-_]?\s*(\d+)', f'{page_pattern}{next_num}', current_url, flags=re.IGNORECASE)
                if next_url != current_url:
                    return next_url
                
                # Alternative: append/replace page param
                parsed = urlparse(current_url)
                query = parsed.query
                next_url = re.sub(r'([?&])(page|pg|p)=(\d+)', r'\1' + page_pattern + r'=\3', query, flags=re.IGNORECASE)
                if 'page=' not in next_url and 'pg=' not in next_url:
                    next_url = f"{parsed.path}?{parsed.query}&{page_pattern}={next_num}" if parsed.query else f"{parsed.path}?{page_pattern}={next_num}"
                
                return urljoin(current_url, next_url)
        
        return None
    
    def _find_page_pattern(self, html: str, current_url: str) -> Optional[str]:
        """Extract page number pattern from HTML or URL"""
        # Look for pagination links in HTML
        page_link_patterns = [
            r'href=["\']?(?:[^"\'&]*?[?&](?:page|pg|p)=(\d+)["\']?',
            r'href=["\']?(?:[^"\'"]*)/page/(\d+)["\']?',
            r'href=["\']?(?:[^"\'"]*)/(\d+)["\']?(?=[^"\']*page)',
        ]
        
        for pattern in page_link_patterns:
            matches = re.findall(pattern, html, re.IGNORECASE)
            if matches:
                return matches[0] if len(matches[0]) > 1 else 'page'
        
        # Check URL for pattern
        url_patterns = [
            r'[?&](page|pg|p)=(\d+)',
            r'/(\d+)/?(?:\?|$)',
            r'/page/(\d+)',
        ]
        
        for pattern in url_patterns:
            match = re.search(pattern, current_url, re.IGNORECASE)
            if match:
                return match.group(1) if len(match.groups()) > 1 else 'page'
        
        return 'page'  # Default pattern
    
    def _extract_page_number(self, url: str) -> Optional[int]:
        """Extract page number from URL"""
        patterns = [
            r'[?&](?:page|pg|p)=(\d+)',
            r'/(\d+)/?(?:\?|$)',
            r'/page/(\d+)',
            r'/p/(\d+)',
        ]
        
        for pattern in patterns:
            match = re.search(pattern, url, re.IGNORECASE)
            if match:
                try:
                    return int(match.group(1))
                except (ValueError, IndexError):
                    continue
        return None
    
    def _determine_strategy(self, urls: List[str], start_url: str) -> str:
        """Determine pagination strategy"""
        if not urls:
            return "unknown"
        
        if len(urls) <= 1:
            return "single_page"
        
        # Check URL patterns
        for url in urls[1:4]:  # Check first few next pages
            start_parsed = urlparse(start_url)
            url_parsed = urlparse(url)
            
            # Check if page param changes
            if re.search(r'[?&](page|pg|p)=', url):
                return "page_parameter"
            
            # Check if path changes with numbers
            if url_parsed.path != start_parsed.path:
                if re.search(r'/\d+', url_parsed.path):
                    return "numeric_path"
        
        return "next_button"
    
    def _calculate_confidence(self, urls: List[str]) -> float:
        """Calculate detection confidence based on results"""
        if not urls:
            return 0.0
        
        confidence = 0.5  # Base confidence
        
        # More pages = higher confidence
        if len(urls) >= 5:
            confidence += 0.3
        elif len(urls) >= 3:
            confidence += 0.2
        else:
            confidence += 0.1
        
        # Consistent URLs = higher confidence
        if len(urls) > 1:
            first_parsed = urlparse(urls[0])
            last_parsed = urlparse(urls[-1])
            
            if first_parsed.netloc == last_parsed.netloc:
                confidence += 0.2
        
        return min(confidence, 1.0)
    
    def _estimate_total_pages(self, urls: List[str], strategy: str) -> int:
        """Estimate total pages available"""
        if len(urls) <= 1:
            return 1
        
        if len(urls) >= 50:
            return 50  # We hit the limit
        
        # Look for "last page" links
        for url in urls:
            if '/page/' in url or 'page=' in url:
                match = re.search(r'(?:page|pg|p)=(\d+)', url, re.IGNORECASE)
                if match:
                    try:
                        last_page = int(match.group(1))
                        if last_page > len(urls):
                            return last_page
                    except ValueError:
                        continue
        
        # Estimate based on discovered pages
        return len(urls) + 5  # Conservative estimate
