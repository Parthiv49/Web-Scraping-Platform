"""
Recursive Replay Engine  (v2 — retry, deduplication, depth-aware progress)
===========================================================================
Replays a PathTemplate recursively, visiting ALL items at each LIST level.

Core algorithm
--------------
    function replayPath(node, page, parent_record=None):
        if node.type == LIST:
            items = getElements(page, node.item_selector)
            for item in items:
                url = getHref(item, node.link_selector)
                open(url)
                child_record = ScrapedRecord(url=url)
                child_record.data.update(extractFields(page, node.fields))
                replayPath(node.child, page, child_record)
                page.go_back()
            handle_pagination(page, node.pagination_selector)

        elif node.type == DETAIL:
            parent_record.data.update(extractFields(page, node.fields))

        elif node.type == ENTRY:
            record = ScrapedRecord(url=page.url)
            for child_node in node.children:
                replayPath(child_node, page, record)

New in v2
---------
* Per-item exponential-backoff retry (up to MAX_ITEM_RETRIES attempts).
* URL-fingerprint + content-hash deduplication: skip items already seen.
* Adaptive request throttle: backs off automatically on repeated errors.
* Per-depth progress tracking in CrawlProgress.
* Jitter on request_delay prevents thundering-herd on retries.
* Graceful degradation: if detail page can't be reached after retries,
  the list-level record is still saved (partial data > no data).
* List-level fields are extracted per-item element before navigating away,
  so they are never lost on navigation failure.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import re
from typing import Any, Callable, Dict, List, Optional, Set
from urllib.parse import urljoin, urlparse
from playwright.async_api import Browser, Page

from .path_generalizer import PathTemplate, PathLevel
from .navigation_state_tree import PageType
from .models import ScrapedRecord, CrawlProgress

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Constants
# ─────────────────────────────────────────────────────────────────────────────

MAX_ITEM_RETRIES   = 3          # retry count per item before giving up
BACKOFF_BASE       = 1.5        # exponential base for retry delay
BACKOFF_MAX        = 12.0       # cap on retry delay (seconds)
JITTER_FACTOR      = 0.25       # ± 25 % jitter on every sleep
ERROR_THROTTLE_CAP = 5.0        # max extra delay added after many errors


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _jitter(seconds: float) -> float:
    """Add ±JITTER_FACTOR random noise to a sleep duration."""
    return seconds * (1 + random.uniform(-JITTER_FACTOR, JITTER_FACTOR))


def _url_fingerprint(url: str) -> str:
    """Canonical URL fingerprint: lowercase, strip trailing slash + fragment."""
    parsed = urlparse(url.strip().lower())
    canonical = parsed._replace(fragment="").geturl().rstrip("/")
    return canonical


def _content_fingerprint(html: str) -> str:
    """SHA-1 of visible text content (tags stripped)."""
    text = re.sub(r"<[^>]+>", "", html)
    text = re.sub(r"\s+", " ", text).strip()
    return hashlib.sha1(text.encode()).hexdigest()


# ─────────────────────────────────────────────────────────────────────────────
# Engine
# ─────────────────────────────────────────────────────────────────────────────

class RecursiveReplayEngine:
    """
    Recursive, depth-first replay engine with retry and deduplication.

    Usage
    -----
    engine = RecursiveReplayEngine(browser)
    results = await engine.replay(template, max_items=200)

    Parameters
    ----------
    browser         : Playwright Browser (already launched)
    on_progress     : optional async callback(progress: CrawlProgress)
    on_record       : optional async callback(record: ScrapedRecord)
    request_delay   : base seconds to sleep between requests (default 0.6)
    deduplicate     : skip items whose URL or content was already scraped
    log_fn          : custom log function (defaults to print)
    """

    def __init__(
        self,
        browser: Browser,
        on_progress: Optional[Callable] = None,
        on_record:   Optional[Callable] = None,
        request_delay: float = 0.6,
        deduplicate:   bool  = True,
        log_fn: Optional[Callable] = None,
    ):
        self.browser        = browser
        self.on_progress    = on_progress
        self.on_record      = on_record
        self.request_delay  = request_delay
        self.deduplicate    = deduplicate
        self._log           = log_fn or print

        # Runtime state (reset on each replay() call)
        self.results:        List[ScrapedRecord] = []
        self.progress:       CrawlProgress       = CrawlProgress()
        self._stop:          bool                = False
        self._max_items:     Optional[int]       = None
        self._seen_urls:     Set[str]            = set()
        self._seen_hashes:   Set[str]            = set()
        self._error_streak:  int                 = 0   # consecutive errors

    # ─────────────────────────────────────────────────────────────────────────
    # Public API
    # ─────────────────────────────────────────────────────────────────────────

    async def replay(
        self,
        template: PathTemplate,
        max_items: Optional[int] = None,
    ) -> List[ScrapedRecord]:
        """
        Replay the full PathTemplate and return all scraped records.
        Always starts from root_url (never from a detail-page context).
        """
        self.results       = []
        self.progress      = CrawlProgress()
        self._stop         = False
        self._max_items    = max_items
        self._seen_urls    = set()
        self._seen_hashes  = set()
        self._error_streak = 0

        self._log(f"🚀 RecursiveReplayEngine v2 → {template.root_url}")
        self._log(f"   dedup={self.deduplicate}  max_items={max_items}  delay={self.request_delay}s")

        page = await self.browser.new_page()
        try:
            await self._goto_and_wait(page, template.root_url)
            await asyncio.sleep(_jitter(self.request_delay))

            self._log(f"   ✓ Root page loaded: {page.url[:70]}")

            levels      = template.levels
            if not levels:
                self._log("⚠️  Empty template — nothing to replay")
                return []

            root_level  = levels[0]
            child_levels = levels[1:]

            self._log("   📋 Extraction plan:")
            self._log(f"      Root fields: {list(root_level.fields.keys())}")
            for cl in child_levels:
                self._log(f"      Depth-{cl.level} fields: {list(cl.fields.keys())}")

            await self._replay_level(page, root_level, child_levels, parent_record=None)

        except Exception as exc:
            logger.error(f"RecursiveReplayEngine fatal: {exc}", exc_info=True)
            self.progress.errors.append(f"fatal: {exc}")
        finally:
            await page.close()

        self._log(
            f"✅ Replay complete — {len(self.results)} records, "
            f"{len(self.progress.errors)} errors"
        )
        return self.results

    def stop(self) -> None:
        """Request graceful early stop after current item finishes."""
        self._stop = True

    # ─────────────────────────────────────────────────────────────────────────
    # Core recursive dispatcher
    # ─────────────────────────────────────────────────────────────────────────

    async def _replay_level(
        self,
        page: Page,
        level: PathLevel,
        child_levels: List[PathLevel],
        parent_record: Optional[ScrapedRecord],
    ) -> None:
        if self._stop:
            return

        if level.page_type in (PageType.LIST, PageType.ENTRY):
            await self._replay_list_level(page, level, child_levels)
        elif level.page_type == PageType.DETAIL:
            if parent_record is not None:
                detail_data = await self._extract_fields(page, level)
                parent_record.merge(detail_data)
                parent_record.depth = level.level

    # ─────────────────────────────────────────────────────────────────────────
    # LIST level  (pagination loop)
    # ─────────────────────────────────────────────────────────────────────────

    async def _replay_list_level(
        self,
        page: Page,
        level: PathLevel,
        child_levels: List[PathLevel],
    ) -> None:
        page_num = 1

        while not self._stop:
            self._log(f"\n  📄 Page {page_num} — {page.url[:70]}")
            self.progress.current_page  = page_num
            self.progress.current_depth = level.level

            # Wait for item container
            if level.item_selector:
                loaded = await self._wait_for_selector(page, level.item_selector)
                if not loaded:
                    self._log(f"  ⚠️  Container '{level.item_selector}' not found on page {page_num}")
                    break

            # Lazy-load scroll
            if level.scroll_required:
                await self._scroll_to_load(page)

            # Collect items
            items = await self._get_items(page, level)
            if not items:
                self._log("  ℹ️  No items found — stopping pagination")
                break

            self._log(f"  📦 Found {len(items)} items on page {page_num}")
            self.progress.total_items += len(items)

            for idx, item_info in enumerate(items):
                if self._stop:
                    break
                if self._max_items and len(self.results) >= self._max_items:
                    self._log(f"  🔢 Max items ({self._max_items}) reached")
                    self._stop = True
                    break

                await self._process_item_with_retry(
                    page, level, child_levels, item_info, idx
                )

                # Adaptive delay: add extra time if we are hitting errors
                delay = _jitter(self.request_delay) + min(
                    self._error_streak * 0.5, ERROR_THROTTLE_CAP
                )
                await asyncio.sleep(delay)

            if self._stop:
                break

            # Pagination
            if level.pagination_selector and page_num < level.max_pages:
                advanced = await self._paginate(page, level)
                if not advanced:
                    self._log("  ⏹  No more pages")
                    break
                page_num += 1
                await asyncio.sleep(_jitter(self.request_delay * 2))
            else:
                break

        self.progress.total_pages = page_num

    # ─────────────────────────────────────────────────────────────────────────
    # Per-item processing with retry
    # ─────────────────────────────────────────────────────────────────────────

    async def _process_item_with_retry(
        self,
        page: Page,
        list_level: PathLevel,
        child_levels: List[PathLevel],
        item_info: Dict[str, Any],
        idx: int,
    ) -> None:
        """
        Wrapper that retries _process_single_item up to MAX_ITEM_RETRIES times
        with exponential back-off + jitter.  After all retries are exhausted the
        list-level record (with whatever data was collected) is still saved.
        """
        item_url  = item_info.get("href") or page.url
        list_url  = page.url

        for attempt in range(1, MAX_ITEM_RETRIES + 1):
            try:
                await self._process_single_item(
                    page, list_level, child_levels, item_info, idx
                )
                # Success — reset error streak
                self._error_streak = max(0, self._error_streak - 1)
                return

            except Exception as exc:
                self._error_streak += 1
                self.progress.errors.append(f"item[{idx}] attempt {attempt}: {exc}")
                logger.warning(f"Item {idx} attempt {attempt}/{MAX_ITEM_RETRIES} failed: {exc}")

                if attempt < MAX_ITEM_RETRIES:
                    backoff = min(BACKOFF_BASE ** attempt, BACKOFF_MAX)
                    await asyncio.sleep(_jitter(backoff))

                    # Make sure we are still on the list page before retrying
                    if page.url != list_url:
                        try:
                            await page.goto(list_url, wait_until="domcontentloaded", timeout=20_000)
                            await self._wait_for_dom_stable(page)
                        except Exception:
                            pass

        # All retries exhausted — save a partial record so we lose no list data
        partial = ScrapedRecord(url=item_url, depth=0)
        partial.data["_retry_failed"] = True
        if list_level.fields:
            try:
                list_data = await self._extract_fields_from_element(
                    item_info.get("element"), list_level
                )
                partial.merge(list_data)
            except Exception:
                pass
        self._commit_record(partial)
        self._log(f"    ⚠️  [{idx + 1}] saved partial record after {MAX_ITEM_RETRIES} retries")

    async def _process_single_item(
        self,
        page: Page,
        list_level: PathLevel,
        child_levels: List[PathLevel],
        item_info: Dict[str, Any],
        idx: int,
    ) -> None:
        """
        Process one item:
          1.  Deduplication check (URL fingerprint + content hash)
          2.  Extract list-level fields from the element handle
          3.  Navigate into detail page (if child levels exist)
          4.  Recurse into child levels
          5.  Navigate back
          6.  Commit record
        """
        item_url  = item_info.get("href") or page.url
        list_url  = page.url

        self._log(f"    [{idx + 1}] {str(item_url)[:70]}")

        # ── Deduplication (URL level) ────────────────────────────────────────
        if self.deduplicate and item_url:
            fp = _url_fingerprint(item_url)
            if fp in self._seen_urls:
                self._log(f"    ↩  skipped (dup URL)")
                return
            self._seen_urls.add(fp)

        record = ScrapedRecord(url=item_url or page.url, depth=0)

        # ── Extract list-level fields from element handle ────────────────────
        if list_level.fields:
            list_data = await self._extract_fields_from_element(
                item_info.get("element"), list_level
            )
            if list_data:
                record.merge(list_data)

        # ── Navigate into detail ─────────────────────────────────────────────
        if child_levels and item_info.get("href"):
            href = self._resolve_url(item_info["href"], page.url)

            await self._goto_and_wait(page, href)
            await asyncio.sleep(_jitter(self.request_delay))

            # ── Deduplication (content hash level) ──────────────────────────
            if self.deduplicate:
                try:
                    content = await page.content()
                    chash   = _content_fingerprint(content)
                    if chash in self._seen_hashes:
                        self._log(f"    ↩  skipped (dup content)")
                        await self._go_back_robust(page, list_url)
                        return
                    self._seen_hashes.add(chash)
                except Exception:
                    pass

            # ── Recurse into child levels ────────────────────────────────────
            for child_level in child_levels:
                grandchildren = []   # deeper levels if any
                await self._replay_level(page, child_level, grandchildren, record)

            # ── Navigate back ────────────────────────────────────────────────
            await self._go_back_robust(page, list_url)

        self._commit_record(record)

    def _commit_record(self, record: ScrapedRecord) -> None:
        """Append record and fire callbacks."""
        self.results.append(record)
        self.progress.processed_items += 1

        if self.on_record:
            asyncio.ensure_future(self._safe_call(self.on_record, record))
        if self.on_progress:
            asyncio.ensure_future(self._safe_call(self.on_progress, self.progress))

    async def _safe_call(self, fn: Callable, *args) -> None:
        try:
            await fn(*args)
        except Exception:
            pass

    # ─────────────────────────────────────────────────────────────────────────
    # Item discovery
    # ─────────────────────────────────────────────────────────────────────────

    async def _get_items(
        self,
        page: Page,
        level: PathLevel,
    ) -> List[Dict[str, Any]]:
        """
        Return a list of:
            { "href": str | None, "element": ElementHandle }
        """
        item_sel = level.item_selector
        link_sel = level.link_selector or "a"

        if not item_sel:
            return await self._get_links_by_pattern(page, link_sel)

        try:
            handles = await page.query_selector_all(item_sel)
            result  = []

            for handle in handles:
                try:
                    link = await handle.query_selector(link_sel) or await handle.query_selector("a")
                    href = await link.get_attribute("href") if link else None
                    result.append({"href": href, "element": handle})
                except Exception:
                    result.append({"href": None, "element": handle})

            return result
        except Exception as exc:
            logger.error(f"_get_items error: {exc}")
            return []

    async def _get_links_by_pattern(
        self,
        page: Page,
        link_pattern: str,
    ) -> List[Dict[str, Any]]:
        try:
            handles = await page.query_selector_all(link_pattern)
            result  = []
            for h in handles:
                href = await h.get_attribute("href")
                if href:
                    result.append({"href": href, "element": h})
            return result
        except Exception:
            return []

    # ─────────────────────────────────────────────────────────────────────────
    # Field extraction
    # ─────────────────────────────────────────────────────────────────────────

    async def _extract_fields(
        self,
        page: Page,
        level: PathLevel,
    ) -> Dict[str, Any]:
        data: Dict[str, Any] = {}
        for fname, selector in level.fields.items():
            try:
                attribute = level.field_attributes.get(fname, "text")
                is_list   = fname in level.list_fields
                if is_list:
                    els  = await page.query_selector_all(selector)
                    vals = [v for v in [await self._get_value(e, attribute) for e in els] if v]
                    data[fname] = vals
                else:
                    el = await page.query_selector(selector)
                    data[fname] = await self._get_value(el, attribute) if el else None
            except Exception as exc:
                logger.debug(f"Field '{fname}' error: {exc}")
                data[fname] = None
        return data

    async def _extract_fields_from_element(
        self,
        element: Any,
        level: PathLevel,
    ) -> Dict[str, Any]:
        if not element or not level.fields:
            return {}
        data: Dict[str, Any] = {}
        for fname, selector in level.fields.items():
            try:
                attribute = level.field_attributes.get(fname, "text")
                is_list   = fname in level.list_fields
                if is_list:
                    sub  = await element.query_selector_all(selector)
                    vals = [v for v in [await self._get_value(e, attribute) for e in sub] if v]
                    data[fname] = vals
                else:
                    el = await element.query_selector(selector)
                    data[fname] = await self._get_value(el, attribute) if el else None
            except Exception:
                data[fname] = None
        return data

    async def _get_value(self, element: Any, attribute: str) -> Optional[str]:
        if element is None:
            return None
        try:
            if attribute == "text":
                t = await element.inner_text()
                return t.strip() if t else None
            elif attribute == "html":
                return await element.inner_html()
            else:
                v = await element.get_attribute(attribute)
                return v.strip() if v else None
        except Exception:
            return None

    # ─────────────────────────────────────────────────────────────────────────
    # Pagination
    # ─────────────────────────────────────────────────────────────────────────

    async def _paginate(self, page: Page, level: PathLevel) -> bool:
        sel = level.pagination_selector
        if not sel:
            return False

        try:
            # Infinite scroll path
            if level.scroll_required:
                old_h = await page.evaluate("document.body.scrollHeight")
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await asyncio.sleep(2)
                new_h = await page.evaluate("document.body.scrollHeight")
                return new_h > old_h

            btn = await page.query_selector(sel)
            if not btn:
                return False

            disabled = await btn.evaluate(
                "el => el.disabled"
                " || el.classList.contains('disabled')"
                " || el.getAttribute('aria-disabled') === 'true'"
            )
            if disabled:
                return False

            old_url = page.url
            await btn.click()
            await asyncio.sleep(1.5)
            await self._wait_for_dom_stable(page)

            if page.url != old_url:
                await page.wait_for_load_state("domcontentloaded")

            return True
        except Exception as exc:
            logger.debug(f"_paginate error: {exc}")
            return False

    # ─────────────────────────────────────────────────────────────────────────
    # Navigation helpers
    # ─────────────────────────────────────────────────────────────────────────

    def _resolve_url(self, href: str, base_url: str) -> str:
        """Resolve a possibly-relative URL against the base page URL."""
        if href.startswith(("http://", "https://")):
            return href
        return urljoin(base_url, href)

    async def _go_back_robust(self, page: Page, expected_url: str) -> None:
        """
        Navigate back with three-tier fallback:
        1. history.back()
        2. page.go_back()
        3. direct goto(expected_url)
        After each attempt verify the URL matches; if not, escalate.
        """
        # Tier 1: history.back() — works for SPAs that push to history
        try:
            await page.evaluate("history.back()")
            await asyncio.sleep(0.4)
            await self._wait_for_dom_stable(page)
            if page.url == expected_url or page.url.startswith(expected_url.rstrip("/")):
                return
        except Exception:
            pass

        # Tier 2: Playwright go_back
        try:
            await page.go_back(wait_until="domcontentloaded", timeout=8_000)
            await self._wait_for_dom_stable(page)
            if page.url == expected_url or page.url.startswith(expected_url.rstrip("/")):
                return
        except Exception:
            pass

        # Tier 3: Direct navigation (always works)
        try:
            await page.goto(expected_url, wait_until="domcontentloaded", timeout=20_000)
            await self._wait_for_dom_stable(page)
        except Exception as exc:
            logger.warning(f"_go_back_robust final fallback failed: {exc}")

    async def _goto_and_wait(self, page: Page, url: str) -> None:
        """
        Navigate and wait for JS-rendered content to stabilise.
        Uses domcontentloaded → networkidle → DOM-stable cascade.
        """
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
        except Exception:
            pass  # Slow site — content may still be loading; continue

        try:
            await page.wait_for_load_state("networkidle", timeout=5_000)
        except Exception:
            pass  # Polling sites never reach networkidle — fine

        await self._wait_for_dom_stable(page)

    async def _wait_for_dom_stable(self, page: Page, timeout_ms: int = 3_000) -> None:
        """
        Block until no DOM mutations occur for 300 ms (or timeout).
        Event-driven via MutationObserver — no fixed sleeps.
        """
        try:
            await page.evaluate("""
                (timeout) => new Promise(resolve => {
                    let timer = null;
                    const reset = () => {
                        clearTimeout(timer);
                        timer = setTimeout(() => { obs.disconnect(); resolve(); }, 300);
                    };
                    const obs = new MutationObserver(reset);
                    obs.observe(
                        document.body || document.documentElement,
                        { childList: true, subtree: true, attributes: false }
                    );
                    setTimeout(() => { obs.disconnect(); resolve(); }, timeout);
                    reset();
                })
            """, timeout_ms)
        except Exception:
            await asyncio.sleep(0.5)

    async def _wait_for_selector(
        self,
        page: Page,
        selector: str,
        timeout: int = 10_000,
    ) -> bool:
        try:
            await page.wait_for_selector(selector, timeout=timeout, state="visible")
            return True
        except Exception:
            return False

    async def _scroll_to_load(self, page: Page, max_scrolls: int = 20) -> None:
        """Scroll until content stops growing (lazy-load trigger)."""
        last_h = 0
        stable = 0
        for _ in range(max_scrolls):
            h = await page.evaluate("document.body.scrollHeight")
            if h == last_h:
                stable += 1
                if stable >= 2:
                    break
            else:
                stable = 0
            last_h = h
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(1.0)

    # ─────────────────────────────────────────────────────────────────────────
    # Export
    # ─────────────────────────────────────────────────────────────────────────

    def export(self, format: str = "dict") -> Any:
        """Export scraped results."""
        if format == "dict":
            return [r.to_dict() for r in self.results]
        elif format == "json":
            import json
            return json.dumps([r.to_dict() for r in self.results], indent=2, ensure_ascii=False)
        elif format == "csv":
            import csv, io
            if not self.results:
                return ""
            keys = sorted({k for r in self.results for k in r.data})
            buf  = io.StringIO()
            writer = csv.DictWriter(buf, fieldnames=["url", "depth"] + keys)
            writer.writeheader()
            for r in self.results:
                row = {"url": r.url, "depth": r.depth}
                row.update({k: r.data.get(k, "") for k in keys})
                writer.writerow(row)
            return buf.getvalue()
        raise ValueError(f"Unknown format: {format}")
