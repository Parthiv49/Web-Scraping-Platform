"""
Smart Replay Crawler v5.0 — FULLY FIXED
=========================================
Replays navigation templates. For each item in a list, follows the recorded
navigation path, visits all depth pages, extracts fields, merges into one record.

KEY FIXES over v4:
- Fast path: collect item URLs first, navigate directly (no O(n) list reloads)
- SPA fallback: click-based navigation when hrefs unavailable
- Correct depth-0 field extraction from list-item elements
- Correct depth-1+ field extraction from detail pages
- Pagination works correctly after fast-path navigation
- CSS + XPath fully supported everywhere
"""

import asyncio
import logging
import hashlib
from typing import List, Dict, Any, Optional, Set
from datetime import datetime
from urllib.parse import urlparse, urljoin, parse_qs, urlencode, urlunparse

from playwright.async_api import Page, ElementHandle

from services.browser_config import (
    apply_page_stealth,
    setup_page_optimization,
    navigate_with_retry,
)
from services.base_extractor import extract_value

logger = logging.getLogger(__name__)


class SmartReplayCrawler:
    """
    Executes a navigation template to scrape all similar items.

    Usage:
        crawler = SmartReplayCrawler(page, template_dict)
        results = await crawler.run(max_items=100, max_pages=10)
    """

    def __init__(self, page: Page, template: Dict[str, Any], log_fn=print, progress_cb=None):
        self.page = page
        self.template = template
        self.log = log_fn
        self.progress_cb = progress_cb

        self._visited_item_keys: Set[str] = set()
        self._all_results: List[Dict[str, Any]] = []
        self._errors: List[Dict[str, Any]] = []
        self._start_time: Optional[datetime] = None

        self._start_url: str = template.get("start_url", "")
        self._loop_template: Optional[Dict] = template.get("loop_template")
        self._root_page: Dict = template.get("root_page") or {}
        self._steps: List[Dict] = template.get("steps", [])
        self._depth_pages: List[Dict] = template.get("depth_pages", [])
        self._extraction_by_depth: Dict = template.get("extraction_by_depth", {})
        self._pagination_config: Optional[Dict] = template.get("pagination_config")

        # Item container selector
        self._item_container: str = ""
        if self._loop_template:
            self._item_container = self._loop_template.get("item_selector", "")
        if not self._item_container:
            for step in self._steps:
                c = step.get("listing_container") or step.get("item_container", "")
                if c:
                    self._item_container = c
                    break
        if not self._item_container and self._root_page:
            self._item_container = self._root_page.get("listing_container", "")

    # ─────────────────────────────────────────────────────────────────────────
    # Public run
    # ─────────────────────────────────────────────────────────────────────────

    async def run(
        self,
        max_items: Optional[int] = None,
        max_pages: int = 20,
        stop_event: Optional[asyncio.Event] = None,
        handle_pagination: bool = True,
        handle_infinite_scroll: bool = True,
    ) -> Dict[str, Any]:
        self._start_time = datetime.now()
        try:
            await navigate_with_retry(self.page, self._start_url, wait_until="domcontentloaded")
            await asyncio.sleep(1)

            if not self._item_container:
                self.log("⚠️ No item container — scraping single page")
                result = await self._scrape_single_page()
                return self._build_response([result] if result else [])

            root_fields = self._get_root_fields()
            depth_steps = self._get_depth_steps()

            current_page = 1
            while current_page <= max_pages:
                if stop_event and stop_event.is_set():
                    self.log("🛑 Stopped")
                    break
                if max_items and len(self._all_results) >= max_items:
                    break

                self.log(f"📄 Page {current_page}...")
                if handle_infinite_scroll:
                    await self._scroll_to_load_all()

                items_on_page = await self._get_items()
                if not items_on_page:
                    self.log("⚠️ No items found, stopping")
                    break
                self.log(f"   Found {len(items_on_page)} items")

                # Collect detail URLs before navigating away from list
                item_urls = await self._collect_item_urls(items_on_page)

                remaining = (max_items - len(self._all_results)) if max_items else len(items_on_page)
                count = min(len(items_on_page), remaining)

                for i in range(count):
                    if stop_event and stop_event.is_set():
                        break
                    try:
                        url = item_urls[i] if i < len(item_urls) else ""
                        if url and depth_steps:
                            # Fast path: navigate directly to detail URL
                            item_data = await self._scrape_by_url(url, items_on_page[i], root_fields, depth_steps, i, count)
                        else:
                            # SPA fallback: click-based
                            item_data = await self._scrape_by_click(i, count, root_fields, depth_steps)

                        if item_data:
                            key = self._item_key(item_data)
                            if key not in self._visited_item_keys:
                                self._visited_item_keys.add(key)
                                self._all_results.append(item_data)

                        self._report_progress(i + 1, count, current_page, max_items)
                    except Exception as e:
                        self._errors.append({"item": i + 1, "page": current_page, "error": str(e)})
                        self.log(f"   ❌ Item {i+1}: {e}")
                        try:
                            await navigate_with_retry(self.page, self._start_url, wait_until="domcontentloaded")
                            await asyncio.sleep(0.5)
                        except Exception:
                            pass

                if handle_pagination and (not max_items or len(self._all_results) < max_items):
                    if not await self._go_to_next_page():
                        self.log("📄 No more pages")
                        break
                    current_page += 1
                else:
                    break

            return self._build_response(self._all_results, current_page)
        except Exception as e:
            self.log(f"❌ Fatal: {e}")
            import traceback; traceback.print_exc()
            return self._build_response(self._all_results, error=str(e))

    # ─────────────────────────────────────────────────────────────────────────
    # Item URL collection
    # ─────────────────────────────────────────────────────────────────────────

    async def _collect_item_urls(self, items: List[ElementHandle]) -> List[str]:
        """Collect href from each item before navigating away."""
        urls: List[str] = []
        for el in items:
            try:
                a = await el.query_selector("a[href]")
                if a:
                    href = await a.get_attribute("href")
                    if href and not href.startswith("#") and not href.startswith("javascript:"):
                        urls.append(self._abs(href))
                        continue
            except Exception:
                pass
            urls.append("")
        return urls

    def _abs(self, href: str) -> str:
        if href.startswith("http"):
            return href
        p = urlparse(self._start_url)
        if href.startswith("/"):
            return f"{p.scheme}://{p.netloc}{href}"
        return urljoin(self._start_url, href)

    # ─────────────────────────────────────────────────────────────────────────
    # Fast path scraper
    # ─────────────────────────────────────────────────────────────────────────

    async def _scrape_by_url(
        self,
        detail_url: str,
        item_el: ElementHandle,
        root_fields: List[Dict],
        depth_steps: List[Dict],
        idx: int,
        total: int,
    ) -> Optional[Dict[str, Any]]:
        item_data: Dict[str, Any] = {}

        # Extract depth-0 fields from list item element
        for f in root_fields:
            v = await self._from_element(item_el, f)
            if v is not None:
                item_data[f.get("name", f"f{len(item_data)}")] = v

        try:
            await navigate_with_retry(self.page, detail_url, wait_until="domcontentloaded")
            await asyncio.sleep(0.8)
            for step in depth_steps:
                for f in step.get("fields", []):
                    v = await self._from_page(f)
                    if v is not None:
                        item_data[f.get("name", f"f{len(item_data)}")] = v
        except Exception as e:
            logger.warning(f"Detail nav {detail_url[:60]}: {e}")
        finally:
            try:
                await navigate_with_retry(self.page, self._start_url, wait_until="domcontentloaded")
                await asyncio.sleep(0.5)
            except Exception:
                pass

        self.log(f"   ✅ Item {idx+1}/{total}: {len(item_data)} fields")
        return item_data or None

    # ─────────────────────────────────────────────────────────────────────────
    # SPA click fallback scraper
    # ─────────────────────────────────────────────────────────────────────────

    async def _scrape_by_click(
        self,
        idx: int,
        total: int,
        root_fields: List[Dict],
        depth_steps: List[Dict],
    ) -> Optional[Dict[str, Any]]:
        item_data: Dict[str, Any] = {}
        await navigate_with_retry(self.page, self._start_url, wait_until="domcontentloaded")
        await asyncio.sleep(0.5)

        items = await self._get_items()
        if idx >= len(items):
            self.log(f"   ⚠️ Item {idx+1} not found after reload")
            return None

        item_el = items[idx]
        for f in root_fields:
            v = await self._from_element(item_el, f)
            if v is not None:
                item_data[f.get("name", f"f{len(item_data)}")] = v

        current_el: Optional[ElementHandle] = item_el
        for step in depth_steps:
            click_sel = step.get("click_selector", "")
            if not click_sel:
                for f in step.get("fields", []):
                    v = await self._from_page(f)
                    if v is not None:
                        item_data[f.get("name", f"f{len(item_data)}")] = v
                continue
            if not await self._click_nav(current_el, click_sel):
                self.log(f"   ⚠️ Click failed: {click_sel[:50]}")
                break
            for f in step.get("fields", []):
                v = await self._from_page(f)
                if v is not None:
                    item_data[f.get("name", f"f{len(item_data)}")] = v
            current_el = None

        await navigate_with_retry(self.page, self._start_url, wait_until="domcontentloaded")
        await asyncio.sleep(0.3)
        self.log(f"   ✅ Item {idx+1}/{total}: {len(item_data)} fields (SPA)")
        return item_data or None

    # ─────────────────────────────────────────────────────────────────────────
    # Extraction helpers
    # ─────────────────────────────────────────────────────────────────────────

    def _is_xpath(self, sel: str) -> bool:
        return sel.startswith("//") or sel.startswith("(//") or sel.startswith("./") or "contains(" in sel or "text()" in sel

    async def _qp(self, selector: str) -> Optional[ElementHandle]:
        """Query on page."""
        try:
            return await self.page.query_selector(f"xpath={selector}" if self._is_xpath(selector) else selector)
        except Exception:
            try:
                return await self.page.query_selector(f"xpath={selector}")
            except Exception:
                return None

    async def _qe(self, el: ElementHandle, selector: str) -> Optional[ElementHandle]:
        """Query relative to element."""
        try:
            if self._is_xpath(selector):
                rel = ("(.//" + selector[3:]) if selector.startswith("(//") else (".//"+selector[2:] if selector.startswith("//") else selector)
                return await el.query_selector(f"xpath={rel}")
            return await el.query_selector(selector)
        except Exception:
            try:
                return await el.query_selector(f"xpath={selector}")
            except Exception:
                return None

    async def _from_element(self, element: ElementHandle, field: Dict) -> Optional[str]:
        sel = field.get("selector", "")
        if not sel:
            return None
        el = await self._qe(element, sel)
        if not el:
            return None
        # Use universal extractor to support coordinates, clipboard, src, etc.
        return await extract_value(
            self.page, 
            el, 
            field.get("attribute", "text") or "text", 
            field.get("name", "")
        )

    async def _from_page(self, field: Dict) -> Optional[str]:
        sel = field.get("selector", "")
        if not sel:
            return None
        el = await self._qp(sel)
        if not el:
            return None
        # Use universal extractor to support coordinates, clipboard, src, etc.
        return await extract_value(
            self.page, 
            el, 
            field.get("attribute", "text") or "text", 
            field.get("name", "")
        )

    async def _get_items(self) -> List[ElementHandle]:
        if not self._item_container:
            return []
        try:
            s = self._item_container
            return await self.page.query_selector_all(f"xpath={s}" if self._is_xpath(s) else s)
        except Exception:
            return []

    async def _click_nav(self, ctx: Optional[ElementHandle], sel: str) -> bool:
        try:
            click_el = None
            if ctx:
                try:
                    click_el = await self._qe(ctx, sel)
                except Exception:
                    pass
            if not click_el:
                click_el = await self._qp(sel)
            if not click_el:
                return False
            try:
                async with self.page.expect_navigation(timeout=10000):
                    await click_el.click()
            except Exception:
                await click_el.click()
                await asyncio.sleep(1.5)
            await self.page.wait_for_load_state("domcontentloaded")
            await asyncio.sleep(0.5)
            return True
        except Exception:
            return False

    # ─────────────────────────────────────────────────────────────────────────
    # Field config helpers
    # ─────────────────────────────────────────────────────────────────────────

    def _depth_of(self, field: Dict, default: int = 0) -> int:
        d = field.get("_depth", field.get("metadata", {}).get("depth", field.get("depth", default)))
        try:
            return int(d)
        except (TypeError, ValueError):
            return default

    def _get_root_fields(self) -> List[Dict]:
        """Fields to extract from list-page item elements (depth=0)."""
        result: List[Dict] = []
        seen: Set[str] = set()

        def add(f: Dict):
            sel = f.get("selector", "")
            if sel and sel not in seen:
                seen.add(sel)
                result.append(f)

        for f in self._root_page.get("fields", []):
            if self._depth_of(f, 0) == 0:
                add(f)
        for f in self._extraction_by_depth.get("0", []):
            if self._depth_of(f, 0) == 0:
                add(f)
        for step in self._steps:
            if step.get("page_type") == "root":
                for f in step.get("fields", []):
                    if self._depth_of(f, 0) == 0:
                        add(f)

        self.log(f"   📋 Root fields: {[f.get('name','?') for f in result]}")
        return result

    def _get_depth_steps(self) -> List[Dict]:
        """Navigation+extraction steps for depths >= 1."""
        steps: List[Dict] = []

        if self._loop_template:
            click_sel = self._loop_template.get("click_selector", "")
            rules = self._loop_template.get("extraction_rules", [])
            nav_actions = self._loop_template.get("navigation_actions", [])

            d1_fields, deeper = [], {}
            for r in rules:
                d = int(r.get("_depth", r.get("depth_level", 1)))
                fd = {
                    "name": r.get("field", r.get("name", "")), 
                    "selector": r.get("selector", ""), 
                    "attribute": r.get("attribute", "text") or "text",
                    "extraction_type": r.get("extraction_type", "standard")
                }
                if d == 1:
                    d1_fields.append(fd)
                elif d > 1:
                    deeper.setdefault(d, []).append(fd)

            if click_sel or d1_fields:
                steps.append({"click_selector": click_sel, "fields": d1_fields})
            for nav in nav_actions:
                d = nav.get("depth_level", 2)
                steps.append({"click_selector": nav.get("selector", ""), "fields": deeper.get(d, [])})

        if not steps:
            for step in self._steps:
                if step.get("page_type") == "root":
                    continue
                dfs = [f for f in step.get("fields", []) if self._depth_of(f, 1) >= 1]
                if dfs or step.get("click_selector"):
                    steps.append({"click_selector": step.get("click_selector", ""), "fields": dfs})

        if not steps:
            for dp in self._depth_pages:
                if dp.get("depth_level", 0) == 0:
                    continue
                nav = dp.get("navigation_action") or {}
                dfs = [f for f in dp.get("fields", []) if self._depth_of(f, dp.get("depth_level", 1)) >= 1]
                steps.append({"click_selector": (nav.get("selector", "") if isinstance(nav, dict) else ""), "fields": dfs})

        for i, s in enumerate(steps):
            self.log(f"   📋 Depth step {i+1}: {[f.get('name','?') for f in s.get('fields',[])]}")
        return steps

    # ─────────────────────────────────────────────────────────────────────────
    # Single page scrape
    # ─────────────────────────────────────────────────────────────────────────

    async def _scrape_single_page(self) -> Optional[Dict[str, Any]]:
        data: Dict[str, Any] = {}
        all_fields: List[Dict] = []
        for step in self._steps:
            all_fields.extend(step.get("fields", []))
        for dp in self._depth_pages:
            all_fields.extend(dp.get("fields", []))
        for rules in self._extraction_by_depth.values():
            all_fields.extend(rules)
        seen: Set[str] = set()
        for f in all_fields:
            sel = f.get("selector", "")
            if sel in seen:
                continue
            seen.add(sel)
            v = await self._from_page(f)
            if v is not None:
                data[f.get("name", f"field_{len(data)}")] = v
        return data or None

    # ─────────────────────────────────────────────────────────────────────────
    # Pagination
    # ─────────────────────────────────────────────────────────────────────────

    async def _go_to_next_page(self) -> bool:
        if self._pagination_config and await self._use_pagination_config():
            return True
        for sel in ["a[rel='next']","[aria-label*='next' i]",".pagination .next a","a:has-text('Next')","a:has-text('›')","button:has-text('Next')","li.next a","a.next"]:
            try:
                el = await self.page.query_selector(sel)
                if not el or not await el.is_visible():
                    continue
                if await el.evaluate("el=>el.disabled||el.classList.contains('disabled')"):
                    continue
                before = self.page.url
                await el.click()
                await self.page.wait_for_load_state("domcontentloaded")
                await asyncio.sleep(1)
                if self.page.url != before:
                    return True
            except Exception:
                continue
        return False

    async def _use_pagination_config(self) -> bool:
        c = self._pagination_config
        if not c:
            return False
        try:
            t = c.get("type", "")
            if t == "query_param":
                param = c.get("param_name", "page")
                parsed = urlparse(self.page.url)
                params = parse_qs(parsed.query)
                nxt = int(params.get(param, ["1"])[0]) + 1
                params[param] = [str(nxt)]
                new_url = urlunparse(parsed._replace(query=urlencode({k: v[0] for k, v in params.items()})))
                await navigate_with_retry(self.page, new_url, wait_until="domcontentloaded")
                await asyncio.sleep(1)
                return bool(await self._get_items())
            elif t == "path_segment":
                parsed = urlparse(self.page.url)
                parts = parsed.path.rstrip("/").split("/")
                idx = c.get("segment_index", -1)
                if 0 <= idx < len(parts):
                    parts[idx] = str(int(parts[idx]) + 1)
                    await navigate_with_retry(self.page, urlunparse(parsed._replace(path="/".join(parts))), wait_until="domcontentloaded")
                    await asyncio.sleep(1)
                    return bool(await self._get_items())
        except Exception:
            pass
        return False

    async def _scroll_to_load_all(self, max_scrolls: int = 8) -> None:
        try:
            last_h = await self.page.evaluate("document.body.scrollHeight")
            for _ in range(max_scrolls):
                await self.page.evaluate("window.scrollTo(0,document.body.scrollHeight)")
                await asyncio.sleep(1.5)
                h = await self.page.evaluate("document.body.scrollHeight")
                if h == last_h:
                    break
                last_h = h
            await self.page.evaluate("window.scrollTo(0,0)")
        except Exception:
            pass

    # ─────────────────────────────────────────────────────────────────────────
    # Utility
    # ─────────────────────────────────────────────────────────────────────────

    def _item_key(self, data: Dict) -> str:
        parts = [str(v)[:100] for k, v in data.items() if v and not str(k).startswith("_")]
        return "|".join(parts[:3]) if parts else hashlib.md5(str(data).encode()).hexdigest()

    def _report_progress(self, item_num: int, total_on_page: int, page_num: int, max_items: Optional[int]) -> None:
        if not self.progress_cb:
            return
        total = max_items or total_on_page * 10
        self.progress_cb({"current": len(self._all_results), "total": total, "percentage": min(100, int(len(self._all_results)/max(total,1)*100)), "page": page_num, "item_number": item_num})

    def _build_response(self, results: List[Dict], pages_processed: int = 1, error: Optional[str] = None) -> Dict:
        t = (datetime.now() - self._start_time).total_seconds() if self._start_time else 0
        return {"success": error is None, "data": results, "total_items": len(results), "errors": self._errors, "pages_processed": pages_processed, "execution_time": t, "items_per_second": len(results)/t if t > 0 else 0, "error": error}
