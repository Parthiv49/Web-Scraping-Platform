"""
Parallel Scraper Engine - Super-fast concurrent page scraping
Handles multiple pages simultaneously with optimized resource management.
"""
import asyncio
import time
import logging
import re
from typing import Dict, Any, List, Optional, Callable, Set
from dataclasses import dataclass, field
from urllib.parse import urlparse
from playwright.async_api import async_playwright, Page, BrowserContext
import random

from services.auto_pagination_detector import AutoPaginationDetector, FastPageQueue
from services.browser_config import (
    create_stealth_browser,
    create_stealth_context,
    apply_page_stealth,
    setup_page_optimization,
    navigate_with_retry,
    handle_popups,
)
from services.base_extractor import (
    is_xpath_selector,
    get_elements,
    extract_value,
    extract_coords_from_url,
)
from services.browser_manager import get_browser_manager
from services.selector_repair import repair_and_find
from services.scraping_utils import is_name_field_name, is_suspicious_name_value, is_suspicious_phone_value, reveal_phone, find_links_by_structure, validate_links_by_structure
from services.phone_extractor import extract_phone_from_container, is_valid_phone

logger = logging.getLogger(__name__)


@dataclass
class ScrapingResult:
    """Result container for scraped data"""
    url: str
    data: List[Dict[str, Any]] = field(default_factory=list)
    success: bool = False
    error: Optional[str] = None
    execution_time: float = 0.0
    items_extracted: int = 0


class ParallelScraperEngine:
    """
    High-performance parallel scraping engine.

    scraping_mode:
      "standard" — 1 item at a time (depth-first)
      "parallel" — 10 items at a time concurrently
    """

    def __init__(self, max_concurrent_pages: int = 10, max_retries: int = 3, scraping_mode: Optional[str] = None):
        # Default to parallel if concurrency > 1
        if scraping_mode is None:
            self.scraping_mode = "parallel" if max_concurrent_pages > 1 else "standard"
        else:
            self.scraping_mode = scraping_mode
            
        # Enforce mode limits
        if self.scraping_mode == "standard":
            self.max_concurrent_pages = 1
        elif self.scraping_mode == "parallel":
            # In parallel mode, we use the requested concurrency (default 10)
            self.max_concurrent_pages = max_concurrent_pages if max_concurrent_pages > 1 else 10
        else:
            self.max_concurrent_pages = max_concurrent_pages
        self.max_retries = max_retries
        self.pagination_detector = AutoPaginationDetector()
        self.stats = {
            "pages_processed": 0,
            "items_extracted": 0,
            "errors": 0,
            "start_time": None
        }
        self.active_processing_count = 0
        self.count_lock = asyncio.Lock()
    
    async def scrape_website(
        self,
        start_url: str,
        fields: List[Dict[str, Any]],
        max_items: int = 1000,
        max_pages: int = 50,
        auto_pagination: bool = True,
        progress_callback: Optional[Callable[[int, int, List[Dict]], None]] = None,
        config: Optional[Dict] = None,
        stop_event: Optional[asyncio.Event] = None,
        storage_state: Optional[str] = None,
        cookies: Optional[List[Dict]] = None,
    ) -> Dict[str, Any]:
        """
        SUPER-FAST Parallel Engine:
        - Discovery: Finds pagination URLs in parallel
        - Workers: Multiple browser contexts processing pages concurrently
        - Multi-Depth: Automatically handles listing -> detail transitions
        """
        config = config or {}
        if storage_state:
            config["storage_state"] = storage_state
        if cookies:
            config["cookies"] = cookies
        self.stats = {"pages_processed": 0, "items_extracted": 0, "errors": 0, "start_time": time.time()}
        stop_event = stop_event or asyncio.Event()
        
        # 1. ORGANIZE FIELDS BY DEPTH (Accuracy Fix)
        # depth=0 -> listing page, depth=1 -> detail page
        depth_0_fields = [f for f in fields if f.get("depth", 0) == 0]
        depth_1_fields = [f for f in fields if f.get("depth", 0) >= 1]
        
        # If user provided selectors but no depth, try to infer (backward compat)
        if not depth_1_fields and config.get("is_detail_mode"):
            depth_1_fields = fields
            depth_0_fields = []
        
        logger.info(f"🚀 Starting Super-Fast Scrape: {start_url}")
        logger.info(f"   Fields: {len(depth_0_fields)} list, {len(depth_1_fields)} detail")
        
        all_results = []
        visited_urls = {start_url}
        
        # ── DISPATCH LOGIC: Listing vs Detail ───────────────────────────────
        # Determine if we should start as listing or detail.
        # FIX: Justdial listing URLs must start as 'listing' to find items even if is_detail_mode is True.
        initial_type = "detail"
        
        is_listing_url = False
        lower_url = start_url.lower()
        if "justdial.com" in lower_url:
            # Justdial listing URLs usually have /nct- or a city slug with category.
            # We check for common patterns and exclude definitely-detail pages.
            is_listing_url = "nct-" in lower_url or "/surat/" in lower_url or "/ahmedabad/" in lower_url or "/mumbai/" in lower_url or "/delhi/" in lower_url or "?term=" in lower_url
            
            # BUT if it has BZDET or 022PXX or looks like a detail ID, it's definitely a detail page
            if any(x in lower_url for x in ["_bzdet", "022pxx", "033pxx", "080pxx", "044pxx", "011pxx", "020pxx", "040pxx", "079pxx"]):
                is_listing_url = False
        else:
            listing_patterns = ["/search", "/category", "/list", "?page=", "&page=", "/shop/", "/p/page-"]
            is_listing_url = any(p in lower_url for p in listing_patterns)
            
        if depth_0_fields or is_listing_url:
            initial_type = "listing"
            
        logger.info(f"   Initial page type: {initial_type} (Listing detected: {is_listing_url})")
        page_queue = FastPageQueue([{"url": start_url, "type": initial_type}])
        
        # 2. DISCOVERY PHASE (Opt-in)
        # If we have a clear URL pattern, predict next pages to fill queue immediately
        if auto_pagination and not config.get("is_detail_mode"):
            discovered = await self._generate_simple_pagination_urls(start_url, max_pages)
            for url in discovered[1:]:
                if url not in visited_urls:
                    # IMPORTANT: paginated URLs must be the same type as the start page
                    # (listing pages produce listing pages, not detail pages)
                    await page_queue.add({"url": url, "type": initial_type})
                    visited_urls.add(url)
            logger.info(f"   Pre-filled queue with {page_queue.size()} page URLs")

        # 3. WORKER PHASE
        self.active_processing_count = 0
        from services.browser_manager import get_browser_manager
        from config.domain_profiles import get_domain_profile
        
        browser_manager = await get_browser_manager()
        profile = get_domain_profile(start_url)
        
        # Start workers based on domain profile or default, but respect scraping_mode
        mode = config.get("scraping_mode", self.scraping_mode)
        base_concurrency = self.max_concurrent_pages
        
        # For parallel mode, we prioritize the requested concurrency (like preview does)
        # while still honoring the profile's other settings (delay, etc.)
        num_workers = base_concurrency
        profile_limit = profile.get("workers", 10)
        
        if profile_limit < base_concurrency and mode == "parallel":
            logger.info(f"   🚀 Parallel Mode: Using requested concurrency {base_concurrency} (ignoring domain limit of {profile_limit})")
        elif profile_limit < base_concurrency:
            num_workers = profile_limit
            
        logger.info(f"   Workers: {num_workers} (mode: {mode}, hostname: '{urlparse(start_url).hostname}')")
        
        workers = []
        for i in range(num_workers):
            workers.append(self._worker_loop(
                worker_id=i,
                page_queue=page_queue,
                browser_manager=browser_manager,
                fields=fields,
                all_results=all_results,
                max_items=max_items,
                progress_callback=progress_callback,
                stop_event=stop_event,
                config=config
            ))
            
        # Wait for workers
        await asyncio.gather(*workers)
        
        execution_time = time.time() - self.stats["start_time"]
        
        logger.info(f"✅ Scraping complete!")
        logger.info(f"   Pages: {self.stats['pages_processed']}, Items: {len(all_results)}")
        
        success = True
        if self.stats["pages_processed"] == 0 and self.stats["errors"] > 0:
            success = False
            
        return {
            "success": success,
            "data": all_results,
            "total_items": len(all_results),
            "pages_processed": self.stats["pages_processed"],
            "execution_time": execution_time,
            "pages_per_second": self.stats["pages_processed"] / execution_time if execution_time > 0 else 0,
            "strategy": "parallel_workers_v2",
            "errors": self.stats["errors"]
        }


    async def _detect_pagination_type(self, page, current_url: str) -> Dict[str, Any]:
        """
        Auto-detect how this page paginates:
        - next_button: <a> or <button> with next page link/click
        - load_more: button that loads more items into same page
        - url_pattern: ?page=N or /page-N in URL
        - infinite_scroll: content loads as you scroll down
        - none: single page
        """
        import re as _re

        # Check for next button
        next_selectors = [
            "a[rel='next']", "a.next", ".pagination-next a", ".next-page a",
            "a[aria-label*='next' i]", "a[aria-label*='Next']",
            "li.next a", ".pagination a[class*='next']",
        ]
        for sel in next_selectors:
            try:
                el = await page.query_selector(sel)
                if el:
                    href = await el.get_attribute("href")
                    if href and href not in ("#", "javascript:void(0)", ""):
                        return {"type": "next_button", "selector": sel}
            except Exception:
                pass

        # Check for load-more button
        load_more_texts = ["load more", "show more", "view more", "see more", "more results"]
        try:
            buttons = await page.query_selector_all("button, a[role='button'], .load-more, [class*='loadmore'], [class*='load_more']")
            for btn in buttons[:20]:
                txt = (await btn.inner_text() or "").lower().strip()
                if any(lm in txt for lm in load_more_texts):
                    return {"type": "load_more", "element": btn}
        except Exception:
            pass

        # Check URL for page pattern
        url_page_pattern = re.search(r'[?&](page|pg|p)=(\d+)|/page-(\d+)|/p/(\d+)', current_url, re.I)
        if url_page_pattern:
            return {"type": "url_pattern", "match": url_page_pattern.group(0)}

        # Check if page HTML contains pagination links
        try:
            html_snippet = await page.evaluate("() => document.body.innerHTML.substring(0, 50000)")
            if re.search(r'href="[^"]*[?/](?:page|pg|p)[=/\-](\d+)[^"]*"', html_snippet, re.I):
                return {"type": "url_pattern"}
        except Exception:
            pass

    async def _hydrate_page(self, page, item_selector: Optional[str] = None) -> None:
        """
        Robust hydration: Scroll until no new content appears.
        Ensures lazy-loaded content (like phone numbers/images) is fully loaded.
        """
        try:
            prev_items = 0
            no_new_streak = 0
            
            async def count_items():
                if item_selector:
                    try: return await page.evaluate(f"sel => document.querySelectorAll(sel).length", item_selector)
                    except: pass
                return await page.evaluate("() => document.querySelectorAll('li, article, [class*=item], [class*=card]').length")

            for step in range(12): # Up to 12 scroll steps
                # Large scroll to trigger loading
                await page.evaluate(f"window.scrollBy(0, {800 + step * 200})")
                await asyncio.sleep(0.4)
                
                curr_items = await count_items()
                if curr_items > prev_items:
                    prev_items = curr_items
                    no_new_streak = 0
                else:
                    no_new_streak += 1
                    if no_new_streak >= 2: break
            
            # Final small scroll to ensure bottom components load
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(0.3)
            await page.evaluate("window.scrollTo(0, 0)")
        except Exception:
            pass


    async def _extract_with_infinite_scroll(
        self, page, fields: List[Dict], config: Dict, max_items: int, source_url: str,
        progress_callback: Optional[Callable] = None,
        current_offset: int = 0,
        total_max: int = 0,
    ) -> List[Dict]:
        """
        For infinite-scroll / lazy-load pages: keep scrolling and extracting until
        no new items appear OR max_items reached.

        Strategy:
        1. Count items BEFORE scroll.
        2. Scroll down incrementally (not just to bottom — step by step).
        3. After each scroll step, wait for new DOM items to appear.
        4. When item count stabilizes (no new items for 3 passes), stop.
        5. Extract ALL items at the end.
        """
        all_items: List[Dict] = []
        seen_hashes: set = set()
        no_new_count = 0
        prev_item_count = 0
        scroll_position = 0

        # Try to detect item container selector from first field selector
        # to use for counting DOM elements (faster than full extraction)
        item_count_selector = None
        for fld in fields:
            sel = fld.get("selector", "")
            if sel:
                item_count_selector = sel
                break

        async def count_dom_items():
            """Count how many elements the first field selector matches."""
            if not item_count_selector:
                return 0
            try:
                is_xpath = (
                    item_count_selector.startswith("//")
                    or item_count_selector.startswith("(//")
                )
                if is_xpath:
                    els = await page.query_selector_all(f"xpath={item_count_selector}")
                else:
                    els = await page.query_selector_all(item_count_selector)
                return len(els)
            except Exception:
                return 0

        logger.info(f"   🔄 Starting infinite scroll extraction (max {max_items} items)")

        # Max scroll passes — enough to get hundreds of items
        max_passes = min(60, max(20, max_items // 5))

        for scroll_pass in range(max_passes):
            if len(all_items) >= max_items:
                break

            # Get current page height
            page_height = await page.evaluate(
                "() => Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)"
            )

            # Scroll incrementally: move down by viewport height each time
            viewport_height = await page.evaluate("() => window.innerHeight")
            scroll_step = max(viewport_height, 800)
            scroll_position = min(scroll_position + scroll_step, page_height)

            await page.evaluate(f"window.scrollTo(0, {scroll_position})")

            # Wait for new content to load — JustDial needs ~1.5s per batch
            await asyncio.sleep(1.5)

            # Also wait for new DOM elements to appear (up to 3s extra)
            for _ in range(3):
                new_count = await count_dom_items()
                if new_count > prev_item_count:
                    break
                await asyncio.sleep(1.0)

            current_count = await count_dom_items()

            # If we've scrolled to the bottom and no new items, try one more time
            if scroll_position >= page_height - 100:
                # Check if page grew (more content loaded)
                new_height = await page.evaluate(
                    "() => Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)"
                )
                if new_height > page_height:
                    # Page grew! Continue scrolling
                    no_new_count = 0
                    logger.info(f"   ↕ Page height grew {page_height}→{new_height}, continuing...")
                else:
                    no_new_count += 1
                    if no_new_count >= 3:
                        logger.info(f"   ✓ No more content after {scroll_pass+1} passes")
                        break
            else:
                no_new_count = 0

            # Log progress
            if current_count > prev_item_count:
                logger.info(f"   ↕ Scroll pass {scroll_pass+1}: {prev_item_count}→{current_count} DOM items")
                prev_item_count = current_count
                # Report intermediate progress
                if progress_callback and total_max > 0:
                    try:
                        progress_callback(current_offset + min(current_count, max_items), total_max, [])
                    except Exception:
                        pass
            elif scroll_pass % 5 == 0:
                logger.info(f"   ↕ Scroll pass {scroll_pass+1}: {current_count} items, pos={scroll_position}/{page_height}")

        # Now extract ALL items from the fully-loaded page
        logger.info(f"   📋 Extracting all items from fully-scrolled page...")
        await page.evaluate("window.scrollTo(0, 0)")
        await asyncio.sleep(0.5)

        batch = await self._extract_data_from_page_fast(
            page, fields, {**config, "max_items_per_page": max_items * 2}, source_url
        )

        for item in batch:
            key = str(sorted((k, str(v)) for k, v in item.items()))
            if key not in seen_hashes:
                seen_hashes.add(key)
                all_items.append(item)
                if len(all_items) >= max_items:
                    break

        logger.info(f"   ✅ Infinite scroll extraction complete: {len(all_items)} items")
        return all_items
    
    async def _find_next_page_url(self, page, current_url: str, pagination_info: Optional[Dict] = None) -> Optional[str]:
        """
        Find the next page URL using the detected pagination strategy.
        Handles: next-button, load-more click, /page-N path, ?page=N param.
        """
        from urllib.parse import urlparse, urlunparse, urljoin, parse_qs, urlencode

        ptype = (pagination_info or {}).get("type", "none")

        try:
            # Strategy 1: next-button href
            next_selectors = [
                "a[rel='next']", "a.next", ".pagination-next a", "li.next a",
                ".pagination a[class*='next']", "a[aria-label*='Next']",
                "a[title*='next' i]", "a[title*='Next']",
            ]
            for sel in next_selectors:
                try:
                    el = await page.query_selector(sel)
                    if el:
                        href = await el.get_attribute("href")
                        if href and href not in ("#", "javascript:void(0)", ""):
                            return urljoin(current_url, href)
                except Exception:
                    pass

            # Strategy 2: URL-pattern increment
            parsed = urlparse(current_url)

            # /page-N in path
            page_path_match = re.search(r"(/page[-/])(\d+)", parsed.path, re.I)
            if page_path_match:
                nxt = int(page_path_match.group(2)) + 1
                new_path = parsed.path[:page_path_match.start(2)] + str(nxt) + parsed.path[page_path_match.end(2):]
                return urlunparse(parsed._replace(path=new_path))

            # ?page=N query param
            qs = parse_qs(parsed.query, keep_blank_values=True)
            for key in ("page", "pg", "p", "pageNum", "pagenum", "start"):
                if key in qs:
                    try:
                        nxt = int(qs[key][0]) + 1
                        qs[key] = [str(nxt)]
                        return urlunparse(parsed._replace(query=urlencode(qs, doseq=True)))
                    except (ValueError, IndexError):
                        pass

            # Strategy 3: Scan HTML for numbered pagination links
            try:
                page_links = await page.evaluate("""() => {
                    const links = [];
                    for (const a of document.querySelectorAll('a[href]')) {
                        const href = a.href;
                        if (/[?&](page|pg|p)=[0-9]+/.test(href) || /[/]page[-][/][0-9]+/.test(href)) {
                            links.push(href);
                        }
                    }
                    return links;
                }""")
                if page_links:
                    # Find the highest page number and return +1
                    max_n = 0
                    max_url = None
                    for link in page_links:
                        m = re.search(r"[?&](?:page|pg|p)=(\d+)|/page[-/](\d+)", link, re.I)
                        if m:
                            n = int(m.group(1) or m.group(2))
                            if n > max_n:
                                max_n = n
                                max_url = link
                    if max_url:
                        # Increment by 1 from current page number, not max found
                        curr_n = 0
                        m = re.search(r"[?&](?:page|pg|p)=(\d+)|/page[-/](\d+)", current_url, re.I)
                        if m:
                            curr_n = int(m.group(1) or m.group(2))
                        next_n = curr_n + 1
                        if next_n <= max_n:
                            return re.sub(
                                r"([?&](?:page|pg|p)=)\d+|(/page[-/])\d+",
                                lambda mo: mo.group(0)[:len(mo.group(1) or mo.group(2))] + str(next_n),
                                max_url, flags=re.I
                            )
            except Exception:
                pass

            # Strategy 4: JustDial /page-2 append
            if "/page-" not in parsed.path:
                new_path = parsed.path.rstrip("/") + "/page-2"
                return urlunparse(parsed._replace(path=new_path))

        except Exception as e:
            logger.debug(f"_find_next_page_url error: {e}")
        return None

    async def _generate_simple_pagination_urls(self, start_url: str, max_pages: int) -> List[str]:
        """Generate pagination URLs using simple URL patterns."""
        from urllib.parse import urlparse, parse_qs, urlencode, urlunparse
        
        urls = [start_url]
        parsed = urlparse(start_url)
        query_params = parse_qs(parsed.query, keep_blank_values=True)
        
        # Pattern 1: ?page=N or &page=N
        if 'page' in query_params:
            base_page = int(query_params['page'][0]) if query_params['page'][0] else 1
            for page_num in range(base_page + 1, min(base_page + max_pages, 51)):
                new_params = query_params.copy()
                new_params['page'] = [str(page_num)]
                new_query = urlencode(new_params, doseq=True)
                new_url = urlunparse((parsed.scheme, parsed.netloc, parsed.path, 
                                      parsed.params, new_query, parsed.fragment))
                urls.append(new_url)
        
        # Pattern 3: JustDial specific (/nct-XXXXX)
        if "/nct-" in parsed.path:
            # e.g., /Mumbai/Real-Estate-Agents/nct-10192623 -> /Mumbai/Real-Estate-Agents/nct-10192623/page-2
            base_path = parsed.path.rstrip('/')
            if not re.search(r'/page-\d+$', base_path):
                for page_num in range(2, min(max_pages + 1, 11)):
                    new_url = urlunparse((parsed.scheme, parsed.netloc, f"{base_path}/page-{page_num}", 
                                          parsed.params, parsed.query, parsed.fragment))
                    urls.append(new_url)
        
        return urls[:max_pages]
    
    async def _worker_loop(
        self,
        worker_id: int,
        browser_manager: Any,
        page_queue: FastPageQueue,
        fields: List[Dict[str, Any]],
        all_results: List[Dict],
        max_items: int,
        progress_callback: Optional[Callable],
        stop_event: asyncio.Event,
        config: Dict
    ):
        """Worker loop that processes pages from the queue - OPTIMIZED FOR SPEED & ACCURACY"""
        
        while not stop_event.is_set():
            if max_items > 0 and len(all_results) >= max_items:
                break
            
            # Get next item from queue
            try:
                item = await page_queue.get() if hasattr(page_queue, "get") else (page_queue._queue.pop(0) if page_queue._queue else None)
                if item is None:
                    async with self.count_lock:
                        if self.active_processing_count > 0:
                            await asyncio.sleep(0.2)
                            continue
                        else:
                            await asyncio.sleep(0.5)
                            if not (page_queue._queue if hasattr(page_queue, "_queue") else True):
                                break
                            continue
            except Exception:
                break
            
            async with self.count_lock:
                self.active_processing_count += 1
            
            # Extract info from item
            context_data = {}
            if isinstance(item, dict):
                url = item.get("url", "")
                page_type = item.get("type", "detail")
                context_data = item.get("item_data", {}) # Pre-extracted fields
            else:
                url = item
                page_type = "detail"
            
            if not url or stop_event.is_set():
                async with self.count_lock: self.active_processing_count -= 1
                continue
            
            # Process the page
            context = None
            try:
                context = await browser_manager.get_context(
                    proxy_enabled=config.get("use_proxies", False),
                    storage_state=config.get("storage_state")
                )
                result = await self._scrape_single_page_fast(
                    context=context,
                    url=url,
                    fields=fields,
                    worker_id=worker_id,
                    config=config,
                    page_type=page_type
                )
                
                # SCAFFOLD: Worker logic handled inside _scrape_single_page_fast results
                if result and result.success and not stop_event.is_set():
                    if page_type == "listing":
                        for candidate in result.data:
                            if stop_event.is_set(): break
                            c_url = candidate.get("_item_url")
                            c_fields = candidate.get("fields", {})
                            
                            depth_1_fields = [f for f in fields if f.get("depth", 0) >= 1]
                            
                            if c_url and c_url.startswith("http") and depth_1_fields:
                                # Multi-depth: follow the link to get detail fields
                                await page_queue.add({
                                    "url": c_url, "type": "detail", "item_data": c_fields
                                })
                            else:
                                # Flat scrape: just collect the data from the listing
                                if c_fields and any(v for v in c_fields.values()):
                                    # Create a clean row with pre-filled item_data if any
                                    row = {**context_data, **c_fields}
                                    row["Source URL"] = c_url or url
                                    
                                    # SELF-HEALING: Coordinates from URL
                                    if "Coordinates" in row and not row["Coordinates"]:
                                        row["Coordinates"] = extract_coords_from_url(c_url or url)

                                    if row not in all_results:
                                        all_results.append(row)
                                        self.stats["items_extracted"] += 1
                                        if progress_callback:
                                            try: progress_callback(len(all_results), max_items, [row])
                                            except: pass
                    elif page_type == "detail":
                        row = {**context_data}
                        if isinstance(result.data, list) and len(result.data) > 0:
                            row.update(result.data[0])
                        elif isinstance(result.data, dict):
                            row.update(result.data)
                        
                        row["Source URL"] = url

                        # Final Coordinates check
                        if "Coordinates" in row and not row["Coordinates"]:
                            row["Coordinates"] = extract_coords_from_url(url)

                        if any(v and str(v).strip() for v in row.values()) and row not in all_results:
                            all_results.append(row)
                            self.stats["items_extracted"] += 1
                        
                        if progress_callback:
                            try: progress_callback(len(all_results), max_items, [row])
                            except: pass
                    
                    self.stats["pages_processed"] += 1
                
            except Exception as e:
                logger.error(f"Worker {worker_id} error on {url[:50]}: {e}")
                self.stats["errors"] += 1
            finally:
                if context:
                    try: await browser_manager.release_context(context)
                    except: pass
                async with self.count_lock: self.active_processing_count -= 1
    
    async def _scrape_single_page_fast(
        self,
        context: BrowserContext,
        url: str,
        fields: List[Dict[str, Any]],
        worker_id: int,
        config: Dict,
        page_type: str = "detail"
    ) -> ScrapingResult:
        """Optimized extraction for JustDial and general websites (Speed + Accuracy)"""
        start_time = time.time()
        
        for attempt in range(2):
            page = None
            try:
                page = await context.new_page()
                page.set_default_timeout(15000)
                
                # Apply cookies if available (important for authenticated scraping)
                if config.get("cookies"):
                    try:
                        await context.add_cookies(config["cookies"])
                        logger.debug(f"🍪 Applied {len(config['cookies'])} cookies to context")
                    except Exception as ce:
                        logger.debug(f"Cookie application failed: {ce}")
                
                # Navigate — use navigate_with_retry so JustDial's 60s domain timeout
                # and commit strategy are respected (same as multi_element_picker)
                try:
                    from services.browser_config import navigate_with_retry, handle_popups, close_overlays
                    from config.domain_profiles import get_nav_timeout
                    nav_timeout = get_nav_timeout(url)
                    await navigate_with_retry(page, url, timeout=nav_timeout)
                except Exception as nav_err:
                    logger.warning(f"navigate_with_retry failed ({nav_err}), trying bare goto...")
                    try:
                        await page.goto(url, wait_until="commit", timeout=30000)
                    except:
                        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                
                # CRITICAL ACCURACY FIX: Minimum hydration wait + Popup/Overlay Handling
                from services.browser_config import handle_popups, close_overlays
                await asyncio.sleep(1.5)  # Give JS phone obfuscation time to decode
                await handle_popups(page)
                await close_overlays(page)
                
                # Scroll to trigger lazy content
                main_pattern = config.get("main_pattern") or {}
                item_sel = main_pattern.get("container") if isinstance(main_pattern, dict) else None
                await self._hydrate_page(page, item_sel)
                
                # Final wait for dynamic content to settle after hydration
                await asyncio.sleep(0.6)
                
                # Extract
                if page_type == "listing":
                    main_pattern = config.get("main_pattern")
                    data = await self._extract_listing_items_with_data(page, fields, main_pattern, url)
                else:
                    data = await self._extract_data_from_page_fast(page, fields, config, url, "detail")
                
                await page.close()
                return ScrapingResult(
                    url=url, data=data, success=True, 
                    execution_time=time.time() - start_time,
                    items_extracted=len(data) if page_type == "detail" else 0
                )
                
            except Exception as e:
                import traceback
                print(f"[ERROR] _scrape_single_page_fast failed on attempt {attempt}: {e}")
                traceback.print_exc()
                if page:
                    try: await page.close()
                    except: pass
                if attempt == 1:
                    return ScrapingResult(url=url, success=False, error=str(e), execution_time=time.time() - start_time)
                await asyncio.sleep(0.5)
        
        return ScrapingResult(url=url, success=False, error="Max retries exceeded")
    
    async def _find_detail_links_fast(
        self,
        page: Page,
        current_url: str,
        main_pattern: Optional[Dict[str, str]] = None
    ) -> List[str]:
        """
        FAST version - Find detail links using user-defined pattern or heuristics.
        Handles both CSS and XPath container selectors.
        """
        try:
            if main_pattern and main_pattern.get("container") and main_pattern.get("link"):
                container_sel = main_pattern["container"]
                link_sel = main_pattern["link"]
                is_xpath_container = (
                    container_sel.startswith("//")
                    or container_sel.startswith("(//")
                    or container_sel.startswith("./")
                )

                logger.debug(f"Using pattern: Container={container_sel}, Link={link_sel}")

                if is_xpath_container:
                    # XPath container — use evaluate safely
                    safe_container = container_sel.replace("'", "\\'")
                    links = await page.evaluate(f"""() => {{
                        const containers = document.evaluate(
                            '{safe_container}', document, null,
                            XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null
                        );
                        const links = [];
                        for (let i = 0; i < containers.snapshotLength; i++) {{
                            const c = containers.snapshotItem(i);
                            const a = c.querySelector('a[href]');
                            if (a && a.href) links.push(a.href);
                        }}
                        return links;
                    }}""")
                else:
                    # CSS container
                    els = await page.query_selector_all(container_sel)
                    links = []
                    for el in els[:100]:
                        a = await el.query_selector("a[href]")
                        if a:
                            href = await a.get_attribute("href")
                            if href:
                                links.append(href)

                if links:
                    # Make absolute
                    parsed = urlparse(current_url)
                    base = f"{parsed.scheme}://{parsed.netloc}"
                    absolute = []
                    for lnk in links:
                        if lnk.startswith("http"):
                            absolute.append(lnk)
                        elif lnk.startswith("/"):
                            absolute.append(base + lnk)
                        else:
                            absolute.append(urljoin(current_url, lnk))
                    logger.info(f"✅ Extracted {len(absolute)} links using main_pattern")
                    return list(dict.fromkeys(absolute))[:50]  # deduplicate, keep order

            # Fallback heuristic: Focus on Justdial-style detail patterns
            links = await page.evaluate("""() => {
                return Array.from(document.querySelectorAll('a[href]'))
                    .map(a => a.href)
                    .filter(href => href.startsWith('http') && !href.includes('/nct-'));
            }""")

            is_justdial = "justdial.com" in current_url
            valid_links = dict()
            
            for link in links:
                if "justdial.com" not in link and is_justdial: continue
                clean = link.split("?")[0]
                
                # Justdial detail links have _BZDET or 022PXX
                if is_justdial and (("_BZDET" in link) or ("022PXX" in link)):
                    valid_links[clean] = link
                elif any(x in link for x in ["/dp/", "/gp/product/", "/product/", "/item/", "/p/"]):
                    valid_links[clean] = link
                elif len(clean.split("/")) >= 5 and "google" not in clean:
                    # Likely a detail page URL
                    valid_links[clean] = link

            logger.info(f"   🔍 Heuristic found {len(valid_links)} candidate links")
            return list(valid_links.values())[:50]

        except Exception as e:
            logger.debug(f"Error finding links: {e}")
            return []
    
    async def _extract_data_from_page_fast(
        self,
        page: Page,
        fields: List[Dict[str, Any]],
        config: Dict,
        source_url: str = "",
        page_type: str = "detail"
    ) -> List[Dict[str, Any]]:
        """
        Premium extraction logic with smart heuristics for Phone/Address.
        Handles depth-specific field filtering.
        """
        if not fields: return []
        
        # 1. DEPTH FILTERING (Accuracy Fix)
        target_depth = 1 if page_type == "detail" else 0
        active_fields = [f for f in fields if f.get("depth", 0) == target_depth]
        
        # Backward compat: if no fields for target depth, try using the other depth's fields 
        # (User might have picked list fields only but navigated to detail)
        if not active_fields:
            active_fields = fields
        if not active_fields: return []

        if page_type == "detail":
            row: Dict[str, Any] = {}
            for fld in active_fields:
                name = fld.get("name", "field")
                selector = fld.get("selector", "")
                selector_type = fld.get("selector_type", "css")
                attribute = fld.get("attribute", "text")
                is_list = fld.get("is_list", False)
                
                if not selector:
                    row[name] = None
                    continue

                try:
                    is_xpath = (selector_type == "xpath" or selector.startswith("//") or selector.startswith("(//"))
                    if is_xpath: els = await page.query_selector_all(f"xpath={selector}")
                    else: els = await page.query_selector_all(selector)
                except Exception: els = []

                val = None
                if is_list:
                    vals = []
                    for el in els:
                        v = await self._get_element_value(el, attribute, page=page, field_name=name)
                        if v: vals.append(v)
                    val = vals
                else:
                    if els:
                        # Use the element the user actually clicked. Class-based
                        # selectors often match several unrelated elements on a
                        # detail page, and match zero is frequently not theirs.
                        pick = fld.get("match_index")
                        idx = (
                            pick
                            if isinstance(pick, int) and 0 < pick < len(els)
                            and fld.get("container_scope") != "item"
                            else 0
                        )
                        val = await self._get_element_value(els[idx], attribute, page=page, field_name=name)
                    
                    # Coordinates/WhatsApp fallback: page-wide scan doesn't need element
                    if not val and attribute in ("coordinates_url", "whatsapp_url", "phone_reveal"):
                        val = await self._get_element_value(None, attribute, page=page, field_name=name)
                    
                is_suspicious = False
                if val:
                    if "phone" in name.lower():
                        is_suspicious = is_suspicious_phone_value(str(val))
                    elif "name" in name.lower() or "title" in name.lower():
                        is_suspicious = is_suspicious_name_value(str(val))

                if not val or (isinstance(val, str) and not val.strip()) or is_suspicious:
                    # Heuristic for detail extraction (especially Justdial)
                    if "phone" in name.lower() or attribute == "phone_reveal":
                        from services.phone_extractor import reveal_phone_on_page
                        revealed = await reveal_phone_on_page(page)
                        if revealed and not is_suspicious_phone_value(str(revealed)):
                            val = revealed
                        else:
                            val = None # Keep it None if reveal failed or returned junk
                    elif "whatsapp" in name.lower():
                        from services.base_extractor import extract_whatsapp_from_url
                        val = await page.evaluate("""() => {
                            const links = document.querySelectorAll('a[href*="wa.me"], a[href*="whatsapp.com"], a[href*="whatsapp/"]');
                            return Array.from(links).map(a => a.href).find(h => h) || '';
                        }""")
                        if val:
                            val = extract_whatsapp_from_url(val)
                    elif "coordinate" in name.lower():
                        # Try to find any coordinate link on the detail page if selector fails
                        val = await page.evaluate("""() => {
                            const links = document.querySelectorAll('a[href*="google.com/maps"], a[href*="maps/search"], a[href*="maps/place"], a[href*="maps?q="]');
                            for (const a of links) {
                                const href = a.href;
                                if (href && (href.includes('@') || href.includes('query=') || href.includes('ll=') || href.includes('!3d'))) {
                                    return href;
                                }
                            }
                            return '';
                        }""")
                        if val:
                            val = extract_coords_from_url(val)
                        if not val:
                            val = extract_coords_from_url(page.url)
                    elif "address" in name.lower():
                        # Fallback for address - search common address containers
                        val = await page.evaluate("""() => {
                            const sels = ['.jd_address', '#fulladdress', 'span.mre', '.adr_address', '.cont_fl_addr', '.lng_add', 'address', '[itemprop="address"]', '.location-info'];
                            for (const s of sels) {
                                const el = document.querySelector(s);
                                if (el && el.innerText.trim()) return el.innerText.trim();
                            }
                            return '';
                        }""")
                    elif name.lower() == "name" or name.lower() == "title" or name.lower() == "company":
                        # Try H1 as ultimate fallback for name
                        try:
                            val = await page.evaluate("() => document.querySelector('h1')?.innerText?.trim()")
                        except: pass
                
                # Clean obfuscated names
                if is_name_field_name(name) and is_suspicious_name_value(str(val)):
                    try:
                        slug_name = page.url.split('/')[-1].replace('-', ' ').title()
                        if slug_name and not is_suspicious_name_value(slug_name):
                            val = slug_name
                    except: pass
                
                row[name] = val
            return [row]

        return []

    async def _extract_listing_items_with_data(self, page: Page, fields: List[Dict], main_pattern: str, base_url: str) -> List[Dict]:
        """Smart container-based extraction for listing pages"""
        from urllib.parse import urljoin
        
        # Support both string and dict main_pattern
        container_selector = None
        link_selector = "a"
        
        if isinstance(main_pattern, dict):
            container_selector = main_pattern.get("container")
            link_selector = main_pattern.get("link", "a")
        elif isinstance(main_pattern, str):
            container_selector = main_pattern
        
        # ── AUTO-DETECT CONTAINER when main_pattern is missing ──
        # Walk UP from the first field's elements to find the repeating parent card/row.
        # This matches the preview service's approach and ensures all fields' selectors
        # are found within the same parent container (not using a field selector as container).
        if not container_selector:
            depth0_fields_temp = [f for f in fields if f.get("depth", 0) == 0]
            if depth0_fields_temp:
                first_sel = depth0_fields_temp[0].get("selector", "")
                first_type = depth0_fields_temp[0].get("selector_type", "xpath")
                try:
                    is_xp = first_sel.startswith("//") or first_sel.startswith("(//") or first_type == "xpath"
                    if is_xp:
                        first_els = await page.query_selector_all(f"xpath={first_sel}")
                    else:
                        first_els = await page.query_selector_all(first_sel)
                    
                    if first_els and len(first_els) >= 2:
                        # Walk up from the first element to find repeating parent container
                        # Use evaluate_handle to pass ElementHandle list correctly
                        container_info = await page.evaluate(r"""(elements) => {
                            if (!elements || elements.length < 2) return null;
                            const sample = elements[0];
                            let el = sample.parentElement;
                            for (let depth = 0; depth < 8 && el; depth++) {
                                const parent = el.parentElement;
                                if (!parent) break;
                                // RELAXED matching: same tag + share at least one CSS class
                                // (avoids false negatives from state classes like 'active')
                                const elClasses = new Set((el.className || '').toString().trim().split(/\s+/).filter(Boolean));
                                const siblings = Array.from(parent.children).filter(c => {
                                    if (c.tagName !== el.tagName) return false;
                                    if (elClasses.size === 0) return !c.className;
                                    const cClasses = new Set((c.className || '').toString().trim().split(/\s+/).filter(Boolean));
                                    // Must share at least one structural class
                                    for (const cls of elClasses) {
                                        if (cClasses.has(cls)) return true;
                                    }
                                    return false;
                                });
                                if (siblings.length >= 3) {
                                    // Found repeating level — generate a CSS selector
                                    // Prefer semantic/stable classes over framework hashes (jsx-, css-, sc-)
                                    const tag = el.tagName.toLowerCase();
                                    const stableClasses = Array.from(elClasses).filter(c =>
                                        !c.startsWith('jsx-') && !c.startsWith('css-') &&
                                        !c.startsWith('sc-') && !c.startsWith('_') &&
                                        !/^[a-f0-9]{6,}$/i.test(c)
                                    );
                                    const bestClass = stableClasses[0] || Array.from(elClasses)[0] || '';
                                    const cls = bestClass ? '.' + bestClass : '';

                                    const parentTag = parent.tagName.toLowerCase();
                                    const parentClasses = (parent.className || '').toString().trim().split(/\s+/).filter(Boolean);
                                    const stableParentClasses = parentClasses.filter(c =>
                                        !c.startsWith('jsx-') && !c.startsWith('css-') &&
                                        !c.startsWith('sc-') && !c.startsWith('_') &&
                                        !/^[a-f0-9]{6,}$/i.test(c)
                                    );
                                    const parentCls = stableParentClasses[0]
                                        ? '.' + stableParentClasses[0]
                                        : (parentClasses[0] ? '.' + parentClasses[0] : '');
                                    const sel = parentTag + parentCls + ' > ' + tag + cls;
                                    return { selector: sel, count: siblings.length, isCSS: true };
                                }
                                el = parent;
                            }
                            return null;
                        }""", first_els)
                        
                        if container_info and container_info.get("selector"):
                            candidate_sel = container_info["selector"]
                            # Validate: ensure the CSS selector actually matches elements
                            try:
                                test_els = await page.query_selector_all(candidate_sel)
                                if test_els and len(test_els) >= 2:
                                    # Verify first field's selector works WITHIN these containers
                                    first_inner = await test_els[0].query_selector(
                                        f"xpath=.{first_sel}" if is_xp else first_sel
                                    )
                                    if first_inner:
                                        container_selector = candidate_sel
                                        logger.info(f"📦 Auto-detected container: '{container_selector}' ({len(test_els)} items, validated)")
                                    else:
                                        # Selector works but field selector not found inside — still use it
                                        container_selector = candidate_sel
                                        logger.info(f"📦 Auto-detected container: '{container_selector}' ({len(test_els)} items, field not verified inside)")
                                else:
                                    logger.debug(f"Container candidate '{candidate_sel}' matched too few elements ({len(test_els) if test_els else 0})")
                            except Exception as ve:
                                logger.debug(f"Container validation failed for '{candidate_sel}': {ve}")
                except Exception as e:
                    logger.debug(f"Container auto-detect failed: {e}")
        
        # Final fallback: use first field selector as container (legacy behavior)
        if not container_selector:
            depth0_fields_temp = [f for f in fields if f.get("depth", 0) == 0]
            if depth0_fields_temp:
                container_selector = depth0_fields_temp[0].get("selector")
                logger.warning(f"⚠️ Using first field as container (legacy fallback): '{container_selector[:60]}'")
        
        if not container_selector:
            links = await self._find_detail_links_fast(page, base_url, None)
            return [{"_item_url": l, "fields": {}} for l in links]

        try:
            is_xpath = (container_selector.startswith("//") or container_selector.startswith("(//"))
            if is_xpath: containers = await page.query_selector_all(f"xpath={container_selector}")
            else: containers = await page.query_selector_all(container_selector)
        except: containers = []

        logger.info(f"📦 Extracting from {len(containers)} containers using '{container_selector[:60]}'")
        results = []
        depth0_fields = [f for f in fields if f.get("depth", 0) == 0]
        
        for cont in containers:
            item_data = {}
            sub_el = None  # track last sub_el so reveal logic can reference it
            for fld in depth0_fields:
                name = fld.get("name", "field"); sel = fld.get("selector", ""); attr = fld.get("attribute", "text")
                sub_el = None
                if sel == container_selector:
                    val = await self._get_element_value(cont, attr, page=page)
                else:
                    try:
                        # Proper relative XPath selector support
                        if sel.startswith("//"):
                            sub_el = await cont.query_selector(f"xpath=.{sel}")
                        elif sel.startswith("(//"):
                            sub_el = await cont.query_selector(f"xpath=(.{sel[1:]}")
                        else:
                            sub_el = await cont.query_selector(sel)

                        if sub_el:
                            val = await self._get_element_value(sub_el, attr, page=page)
                        elif attr == "whatsapp_url":
                            # WhatsApp selector missed — scan the container for WA links/buttons
                            # JustDial uses onclick-based WhatsApp redirect, scan for chat buttons
                            val = await cont.evaluate(r"""el => {
                                // 1. Look for direct wa.me / whatsapp links
                                const waLinks = el.querySelectorAll(
                                    'a[href*="wa.me"], a[href*="whatsapp.com"], a[href*="whatsapp/"]');
                                for (const a of waLinks) {
                                    if (a.href) return a.href;
                                }
                                // 2. Look for onclick-based WhatsApp buttons (JustDial pattern)
                                const chatBtns = el.querySelectorAll(
                                    '[id*="chat"], [class*="ChatNow"], [class*="chat_btn"], ' +
                                    '[class*="whatsapp"], [class*="wa_btn"], ' +
                                    '[onclick*="whatsapp"], [onclick*="wa.me"], [data-wa]');
                                for (const btn of chatBtns) {
                                    // Check onclick for phone parameter (multiple patterns)
                                    const onclick = btn.getAttribute('onclick') || '';
                                    // Match: phone=919..., whatsappFunc('919...'), ('91...')
                                    const phoneMatch = onclick.match(/phone[=:]\s*['"]?(\d{10,15})/i)
                                        || onclick.match(/whatsapp\w*\(['"]?(\d{10,15})/i)
                                        || onclick.match(/\(['"]?(91\d{10})['"]?\)/)
                                        || onclick.match(/(\d{10,13})/);
                                    if (phoneMatch) return phoneMatch[1];
                                    // Check data attributes
                                    const dataWa = btn.getAttribute('data-wa') || btn.getAttribute('data-phone') || '';
                                    if (dataWa && /\d{10,}/.test(dataWa)) return dataWa;
                                    // Check href (skip javascript: void and #)
                                    if (btn.href && btn.href !== '#' && !btn.href.startsWith('javascript:'))
                                        return btn.href;
                                }
                                return '';
                            }""")
                            if val:
                                from services.base_extractor import extract_whatsapp_from_url
                                # If val is already a phone number (from onclick parsing), return directly
                                if val.isdigit() and len(val) >= 10:
                                    pass  # val is already the phone number
                                else:
                                    val = extract_whatsapp_from_url(val) or val
                        else:
                            val = None
                    except:
                        val = None

                # ── REVEAL / CLICK-TO-CAPTURE for listing-page fields ──────────────
                name_lower = name.lower()
                is_phone_field = any(kw in name_lower for kw in ("phone", "mobile", "tel", "contact", "number"))
                is_whatsapp_field = "whatsapp" in name_lower

                if is_phone_field:
                    # Trigger reveal when val is missing OR looks masked/suspicious.
                    if not val or is_suspicious_phone_value(str(val)):
                        try:
                            # Use the unified container-scoped phone extractor
                            # This handles: tel: links, data attributes, Show Number click,
                            # Contact Information modal, multi-number extraction
                            revealed = await extract_phone_from_container(page, cont, click_reveal=True)
                            if revealed and not is_suspicious_phone_value(str(revealed)):
                                val = revealed
                        except Exception:
                            pass
                    # Also handle phone_reveal attribute explicitly
                    if attr == "phone_reveal" and (not val or is_suspicious_phone_value(str(val or ""))):
                        try:
                            revealed = await extract_phone_from_container(page, cont, click_reveal=True)
                            if revealed and not is_suspicious_phone_value(str(revealed)):
                                val = revealed
                        except Exception:
                            pass

                elif is_whatsapp_field and not val:
                    # WhatsApp number still missing — try clicking the WA button in the container
                    try:
                        wa_btn = await cont.query_selector(
                            'a[href*="wa.me"], a[href*="whatsapp"], '
                            '[class*="whatsapp"], [class*="wa_btn"], [class*="ChatNow"], '
                            '[id*="chat"], [class*="chat_btn"], [onclick*="whatsapp"], '
                            '[onclick*="wa.me"]'
                        )
                        if wa_btn:
                            # 1. Try onclick attribute for inline phone (fastest)
                            try:
                                onclick_val = await wa_btn.get_attribute("onclick") or ""
                                if onclick_val:
                                    import re as _re
                                    m = (_re.search(r'phone[=:]\s*["\']?(\d{10,15})', onclick_val, _re.I)
                                         or _re.search(r'whatsapp\w*\(["\']?(\d{10,15})', onclick_val, _re.I)
                                         or _re.search(r'\(["\']?(91\d{10})["\']?\)', onclick_val)
                                         or _re.search(r'(\d{10,13})', onclick_val))
                                    if m:
                                        val = m.group(1)
                                        logger.info(f"📱 WhatsApp phone from onclick: {val}")
                            except Exception:
                                pass

                            # 2. Static href check
                            if not val:
                                wa_href = await wa_btn.get_attribute("href") or ""
                                if "wa.me" in wa_href or "whatsapp" in wa_href:
                                    from services.base_extractor import extract_whatsapp_from_url
                                    val = extract_whatsapp_from_url(wa_href) or None

                            # 3. Click-to-capture popup as last resort
                            if not val:
                                popup_url_holder = []
                                handler_ref = [None]
                                async def _wa_popup(popup):
                                    try:
                                        pu = popup.url
                                        if pu == "about:blank":
                                            for _ in range(6):
                                                await asyncio.sleep(0.3)
                                                pu = popup.url
                                                if pu != "about:blank":
                                                    break
                                        popup_url_holder.append(pu)
                                        await popup.close()
                                    except: pass
                                handler_ref[0] = _wa_popup
                                page.once("popup", _wa_popup)
                                try:
                                    await wa_btn.click(timeout=2000)
                                    await asyncio.sleep(1.2)
                                    if popup_url_holder:
                                        from services.base_extractor import extract_whatsapp_from_url
                                        captured = popup_url_holder[0]
                                        if "whatsapp" in captured.lower() or "wa.me" in captured.lower():
                                            val = extract_whatsapp_from_url(captured) or None
                                            if val:
                                                logger.info(f"📱 WhatsApp from popup: {val}")
                                except Exception:
                                    pass
                                finally:
                                    # Remove orphan popup handler if it didn't fire
                                    if not popup_url_holder and handler_ref[0]:
                                        try: page.remove_listener("popup", handler_ref[0])
                                        except: pass
                    except Exception:
                        pass

                item_data[name] = val
            
            item_url = None
            try:
                href = await cont.get_attribute("href")
                if href: item_url = href
                else:
                    link_el = await cont.query_selector(link_selector) if link_selector else await cont.query_selector("a[href]")
                    if link_el: item_url = await link_el.get_attribute("href")
                    
                    if not item_url:
                        # Fallback 1: Ancestor <a> tag
                        item_url = await cont.evaluate("el => el.closest('a[href]')?.href")
                    if not item_url:
                        # Fallback 2: Ancestor container's first <a> tag
                        item_url = await cont.evaluate("el => el.closest('li, article, .resultbox, .card, [class*=\"item\"], [class*=\"card\"]')?.querySelector('a[href]')?.href")
            except: pass
            
            if item_url: item_url = urljoin(base_url, item_url)
            results.append({"_item_url": item_url, "fields": item_data})
            
        return results


    async def _get_element_value(self, element, attribute: str, page: Any = None, field_name: str = "") -> str:
        try:
            # Use the unified base extractor for ALL attributes and pages
            # This ensures perfect data like in the preview
            if page is not None:
                from services.base_extractor import extract_value
                return await extract_value(page, element, attribute, field_name)
            
            # Minimal fallback if page is missing
            if attribute in ("text", "innerText", "textContent"):
                val = await element.inner_text()
            elif attribute == "href":
                val = await element.get_attribute("href")
            else:
                val = await element.get_attribute(attribute)
            return val.strip() if val else None
        except Exception:
            return None


class FastCache:
    """Simple in-memory cache for scraped data."""
    
    def __init__(self, ttl_seconds: int = 3600):
        self.cache = {}
        self.timestamps = {}
        self.ttl = ttl_seconds
        self.lock = asyncio.Lock()
    
    async def get(self, key: str) -> Optional[Any]:
        async with self.lock:
            if key in self.cache:
                if time.time() - self.timestamps[key] < self.ttl:
                    return self.cache[key]
                else:
                    del self.cache[key]
                    del self.timestamps[key]
            return None
    
    async def set(self, key: str, value: Any):
        async with self.lock:
            self.cache[key] = value
            self.timestamps[key] = time.time()
    
    async def clear(self):
        async with self.lock:
            self.cache.clear()
            self.timestamps.clear()


# Global cache instance
_global_cache = FastCache()


async def get_global_cache() -> FastCache:
    """Get the global cache instance"""
    return _global_cache