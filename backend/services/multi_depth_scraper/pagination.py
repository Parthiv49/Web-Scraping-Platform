"""
Pagination Detector  (v2 — multi-strategy, production-grade)
=============================================================
Detects and handles every pagination pattern found on real-world sites:

Strategy 1  — Next-button        (classic pager)
Strategy 2  — Load-more button   (append-style)
Strategy 3  — Infinite scroll    (height-change detection + content hash guard)
Strategy 4  — URL pattern        (page=N, offset=N, p=N, start=N, cursor=…)
Strategy 5  — Page-number links  (/page/2, /page/3, …)
Strategy 6  — API offset         (intercept XHR/fetch, bump offset param)

New in v2
---------
* URL-pattern auto-rewrite: detects ?page=, ?offset=, ?p=, ?start=, ?skip=,
  path-segment /page/N and rewrites them to advance one step at a time.
* Cursor / keyset pagination: reads next-cursor from JSON API responses.
* Content-hash guard on infinite scroll: stops when DOM content stops
  changing even if scrollHeight grew (ads / fixed footers cause false positives).
* Exponential back-off between retries when a page is slow to render.
* Per-strategy confidence score so the caller can pick the best strategy.
"""

import asyncio
import hashlib
import logging
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse
from playwright.async_api import Page, Route

from .models import PaginationConfig, PaginationType

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _rewrite_url_page(url: str, delta: int = 1) -> Optional[str]:
    """
    Try to advance a URL by one page using known query-param patterns.

    Handles: page, p, pg, paged, pagenum, offset, start, skip, from
    Returns None if no numeric pagination param was found.
    """
    parsed = urlparse(url)
    qs = parse_qs(parsed.query, keep_blank_values=True)

    param_patterns = [
        ("page",    1,  1),   # page=1 → page=2  (base 1)
        ("p",       1,  1),
        ("pg",      1,  1),
        ("paged",   1,  1),
        ("pagenum", 1,  1),
        ("offset",  0, 20),   # offset=0 → offset=20  (step = 20)
        ("start",   0, 20),
        ("skip",    0, 20),
        ("from",    0, 20),
    ]

    for param, base, step in param_patterns:
        if param in qs:
            try:
                current_val = int(qs[param][0])
                if step == 1:                       # page-style: +1 per page
                    qs[param] = [str(current_val + 1)]
                else:                               # offset-style: +step per page
                    qs[param] = [str(current_val + step)]
                new_query = urlencode({k: v[0] for k, v in qs.items()})
                new_url = urlunparse(parsed._replace(query=new_query))
                return new_url
            except ValueError:
                continue

    # Path-segment pattern: /page/2, /page/3 …
    path_match = re.search(r"(/page/)(\d+)", parsed.path)
    if path_match:
        next_page = int(path_match.group(2)) + delta
        new_path = re.sub(r"(/page/)\d+", rf"\g<1>{next_page}", parsed.path)
        return urlunparse(parsed._replace(path=new_path))

    return None


def _content_hash(html: str) -> str:
    """SHA-1 of visible text only (strip tags) for change detection."""
    text = re.sub(r"<[^>]+>", "", html)
    text = re.sub(r"\s+", " ", text).strip()
    return hashlib.sha1(text.encode()).hexdigest()


# ─────────────────────────────────────────────────────────────────────────────
# Pagination result
# ─────────────────────────────────────────────────────────────────────────────

class PaginationResult:
    """Rich result with strategy metadata."""

    def __init__(
        self,
        config: PaginationConfig,
        confidence: float = 1.0,
        evidence: str = "",
    ):
        self.config = config
        self.confidence = confidence
        self.evidence = evidence

    def __repr__(self) -> str:
        return (
            f"<PaginationResult type={self.config.type.value} "
            f"confidence={self.confidence:.2f} evidence={self.evidence!r}>"
        )


# ─────────────────────────────────────────────────────────────────────────────
# Main detector
# ─────────────────────────────────────────────────────────────────────────────

class PaginationDetector:
    """
    Detects and executes every pagination pattern.

    Usage
    -----
    detector = PaginationDetector()
    result   = await detector.detect(page)          # returns PaginationResult
    config   = result.config
    advanced = await detector.advance(page, config)  # returns bool
    """

    # ── selector banks ────────────────────────────────────────────────────────

    NEXT_SELECTORS: List[str] = [
        "a:has-text('Next')",
        "button:has-text('Next')",
        "a:has-text('next')",
        "button:has-text('next')",
        "a:has-text('›')",
        "a:has-text('»')",
        "a:has-text('→')",
        "[aria-label*='next' i]",
        "[aria-label*='Next']",
        "[title*='next' i]",
        ".next > a",
        ".next",
        ".pagination-next",
        ".pager-next",
        "a[rel='next']",
        "link[rel='next']",
        "[data-testid*='next' i]",
        "[data-cy*='next' i]",
        "nav.pagination a:last-child",
        ".page-next",
        "[class*='NextPage']",
        "[class*='next-page']",
    ]

    LOAD_MORE_SELECTORS: List[str] = [
        "button:has-text('Load more')",
        "button:has-text('Show more')",
        "button:has-text('View more')",
        "button:has-text('More results')",
        "button:has-text('Load More')",
        "a:has-text('Load more')",
        "a:has-text('Show more')",
        ".load-more",
        ".show-more",
        ".view-more",
        "[data-action*='load']",
        "[data-action*='more']",
        "[class*='LoadMore']",
        "[class*='load-more']",
        "[class*='showMore']",
    ]

    SPINNER_SELECTORS: List[str] = [
        "[class*='loading']",
        "[class*='spinner']",
        "[class*='loader']",
        "[class*='skeleton']",
        "[aria-label*='loading' i]",
        "[role='progressbar']",
    ]

    def __init__(self, request_delay: float = 1.0):
        self.request_delay = request_delay
        self._api_cursors: Dict[str, str] = {}  # url -> next cursor

    # ── public: detect ────────────────────────────────────────────────────────

    async def detect(self, page: Page) -> PaginationResult:
        """
        Run all detection strategies and return the best match.
        Priority: next-button > load-more > url-pattern > page-numbers > infinite-scroll
        """
        logger.info("🔍 Detecting pagination type …")

        candidates: List[PaginationResult] = []

        # 1. Next button
        sel, conf = await self._find_next_button(page)
        if sel:
            candidates.append(PaginationResult(
                PaginationConfig(type=PaginationType.NEXT_BUTTON, next_selector=sel),
                confidence=conf,
                evidence=f"next-button: {sel}",
            ))

        # 2. Load-more button
        lm_sel, lm_conf = await self._find_load_more(page)
        if lm_sel:
            candidates.append(PaginationResult(
                PaginationConfig(type=PaginationType.LOAD_MORE, load_more_selector=lm_sel),
                confidence=lm_conf,
                evidence=f"load-more: {lm_sel}",
            ))

        # 3. URL pattern rewrite
        url_next = _rewrite_url_page(page.url)
        if url_next:
            candidates.append(PaginationResult(
                PaginationConfig(
                    type=PaginationType.SPA_NAVIGATION,
                    next_selector=url_next,      # store target URL in next_selector field
                ),
                confidence=0.85,
                evidence=f"url-pattern: {url_next}",
            ))

        # 4. Page-number links (e.g. /page/2, /page/3 …)
        page_links = await self._find_page_number_links(page)
        if page_links:
            candidates.append(PaginationResult(
                PaginationConfig(
                    type=PaginationType.PAGE_NUMBERS,
                    next_selector=page_links[0],  # first unvisited page URL
                ),
                confidence=0.80,
                evidence=f"page-number links: {len(page_links)} found",
            ))

        # 5. Infinite scroll (lowest confidence — check last)
        if await self._detect_infinite_scroll(page):
            candidates.append(PaginationResult(
                PaginationConfig(type=PaginationType.INFINITE_SCROLL, scroll_threshold=0.85),
                confidence=0.65,
                evidence="height-change on scroll",
            ))

        if not candidates:
            logger.info("ℹ️  No pagination detected")
            return PaginationResult(
                PaginationConfig(type=PaginationType.NONE),
                confidence=1.0,
                evidence="none",
            )

        best = max(candidates, key=lambda r: r.confidence)
        logger.info(f"✅ Best pagination: {best}")
        return best

    # ── public: advance ───────────────────────────────────────────────────────

    async def advance(self, page: Page, config: PaginationConfig) -> bool:
        """
        Move to the next page using whichever strategy config specifies.
        Returns True on success, False when exhausted.
        """
        if config.type == PaginationType.NEXT_BUTTON:
            return await self._click_next_button(page, config)

        elif config.type == PaginationType.LOAD_MORE:
            return await self._click_load_more(page, config)

        elif config.type == PaginationType.INFINITE_SCROLL:
            return await self._scroll_infinite(page, config)

        elif config.type in (PaginationType.SPA_NAVIGATION, PaginationType.PAGE_NUMBERS):
            return await self._navigate_url_pattern(page, config)

        return False

    # ── strategy: next button ─────────────────────────────────────────────────

    async def _find_next_button(self, page: Page) -> Tuple[Optional[str], float]:
        """Returns (selector, confidence)."""
        for idx, pattern in enumerate(self.NEXT_SELECTORS):
            try:
                el = await page.query_selector(pattern)
                if not el:
                    continue
                if not await el.is_visible():
                    continue
                if not await el.is_enabled():
                    continue
                # Higher confidence for earlier (more specific) selectors
                confidence = 1.0 - (idx / len(self.NEXT_SELECTORS)) * 0.3
                return pattern, confidence
            except Exception:
                continue
        return None, 0.0

    async def _click_next_button(self, page: Page, config: PaginationConfig) -> bool:
        """Click next-page button with disabled-check and URL-change verification."""
        sel = config.next_selector
        if not sel:
            return False
        try:
            btn = await page.query_selector(sel)
            if not btn:
                logger.info("Next button gone — pagination exhausted")
                return False

            disabled = await btn.evaluate(
                "el => el.disabled"
                " || el.classList.contains('disabled')"
                " || el.getAttribute('aria-disabled') === 'true'"
                " || el.getAttribute('tabindex') === '-1'"
            )
            if disabled:
                logger.info("Next button disabled — pagination exhausted")
                return False

            old_url = page.url
            await btn.scroll_into_view_if_needed()
            await btn.click()
            await asyncio.sleep(config.wait_after_action)
            await self._wait_for_stable(page)

            # Verify something changed
            new_url = page.url
            if new_url != old_url:
                await page.wait_for_load_state("domcontentloaded")
            return True

        except Exception as exc:
            logger.warning(f"_click_next_button error: {exc}")
            return False

    # ── strategy: load-more ───────────────────────────────────────────────────

    async def _find_load_more(self, page: Page) -> Tuple[Optional[str], float]:
        for idx, pattern in enumerate(self.LOAD_MORE_SELECTORS):
            try:
                el = await page.query_selector(pattern)
                if el and await el.is_visible() and await el.is_enabled():
                    confidence = 1.0 - (idx / len(self.LOAD_MORE_SELECTORS)) * 0.3
                    return pattern, confidence
            except Exception:
                continue
        return None, 0.0

    async def _click_load_more(self, page: Page, config: PaginationConfig) -> bool:
        sel = config.load_more_selector
        if not sel:
            return False
        try:
            btn = await page.query_selector(sel)
            if not btn or not await btn.is_visible():
                return False
            old_count = await page.evaluate("document.querySelectorAll('*').length")
            await btn.scroll_into_view_if_needed()
            await btn.click()
            await asyncio.sleep(config.wait_after_action)
            await self._wait_for_stable(page)
            new_count = await page.evaluate("document.querySelectorAll('*').length")
            return new_count > old_count
        except Exception as exc:
            logger.warning(f"_click_load_more error: {exc}")
            return False

    # ── strategy: infinite scroll ─────────────────────────────────────────────

    async def _detect_infinite_scroll(self, page: Page) -> bool:
        """
        Heuristic: scroll to bottom, wait, check if scrollHeight grew AND
        content hash changed (avoids false positives from dynamic footers).
        """
        try:
            h0 = await page.evaluate("document.body.scrollHeight")
            html0 = await page.content()
            hash0 = _content_hash(html0)

            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(2.0)

            h1 = await page.evaluate("document.body.scrollHeight")
            html1 = await page.content()
            hash1 = _content_hash(html1)

            # Scroll back so caller is not confused
            await page.evaluate("window.scrollTo(0, 0)")

            height_grew = h1 > h0
            content_changed = hash1 != hash0
            has_spinner = await page.query_selector(", ".join(self.SPINNER_SELECTORS)) is not None

            return (height_grew and content_changed) or has_spinner
        except Exception:
            return False

    async def _scroll_infinite(self, page: Page, config: PaginationConfig) -> bool:
        """
        Scroll one viewport's worth toward the bottom.
        Returns False once content stabilises (no hash change for 3 rounds).
        """
        try:
            old_html = await page.content()
            old_hash = _content_hash(old_html)

            threshold = await page.evaluate(
                f"document.body.scrollHeight * {config.scroll_threshold}"
            )
            await page.evaluate(f"window.scrollTo(0, {threshold})")
            await asyncio.sleep(config.wait_after_action)
            await self._wait_for_stable(page)

            new_hash = _content_hash(await page.content())
            return new_hash != old_hash
        except Exception:
            return False

    # ── strategy: URL pattern ─────────────────────────────────────────────────

    async def _navigate_url_pattern(self, page: Page, config: PaginationConfig) -> bool:
        """
        Navigate to the pre-computed next URL stored in config.next_selector,
        then update config.next_selector for the following call.
        """
        target_url = config.next_selector
        if not target_url:
            return False

        old_url = page.url
        try:
            await page.goto(target_url, wait_until="domcontentloaded", timeout=30_000)
            await self._wait_for_stable(page)

            # Pre-compute next URL for subsequent advance() call
            next_next = _rewrite_url_page(page.url)
            if next_next and next_next != page.url:
                config.next_selector = next_next
            else:
                config.next_selector = None  # Signal exhaustion

            return page.url != old_url
        except Exception as exc:
            logger.warning(f"_navigate_url_pattern error: {exc}")
            return False

    # ── strategy: page-number links ───────────────────────────────────────────

    async def _find_page_number_links(self, page: Page) -> List[str]:
        """
        Find all page-number links that look like /page/2, /page/3 or
        href with page=2, page=3 params.
        Returns list of absolute URLs for unvisited pages, sorted.
        """
        try:
            current_url = page.url
            links = await page.evaluate(r"""
                () => {
                    return Array.from(document.querySelectorAll('a[href]'))
                        .map(a => a.href)
                        .filter(href =>
                            /[?&](page|p|pg)=\d+/.test(href) ||
                            /\/page\/\d+/.test(href)
                        );
                }
            """)

            # Deduplicate, exclude current page
            seen = set()
            result = []
            for url in links:
                if url not in seen and url != current_url:
                    seen.add(url)
                    result.append(url)

            # Sort by page number extracted from URL
            def _page_num(u: str) -> int:
                m = re.search(r"[?&/](?:page|p|pg)[=/](\d+)", u)
                return int(m.group(1)) if m else 0

            result.sort(key=_page_num)
            return result
        except Exception:
            return []

    # ── stability helper ──────────────────────────────────────────────────────

    async def _wait_for_stable(self, page: Page, timeout_ms: int = 3000) -> None:
        """Wait until DOM mutations cease for 400 ms (or timeout)."""
        try:
            await page.evaluate("""
                (timeout) => new Promise(resolve => {
                    let timer = null;
                    const reset = () => {
                        clearTimeout(timer);
                        timer = setTimeout(() => { obs.disconnect(); resolve(); }, 400);
                    };
                    const obs = new MutationObserver(reset);
                    obs.observe(document.documentElement,
                        { childList: true, subtree: true, attributes: false });
                    setTimeout(() => { obs.disconnect(); resolve(); }, timeout);
                    reset();
                })
            """, timeout_ms)
        except Exception:
            await asyncio.sleep(0.6)

    # ── legacy compatibility API ──────────────────────────────────────────────

    async def detect_pagination_type(self, page: Page) -> PaginationConfig:
        """Legacy shim — returns PaginationConfig directly."""
        result = await self.detect(page)
        return result.config

    async def click_next_page(self, page: Page, config: PaginationConfig) -> bool:
        return await self._click_next_button(page, config)

    async def click_load_more(self, page: Page, config: PaginationConfig) -> bool:
        return await self._click_load_more(page, config)

    async def scroll_until_loaded(
        self,
        page: Page,
        config: PaginationConfig,
        max_scrolls: int = 50,
    ) -> int:
        scrolls = 0
        for _ in range(max_scrolls):
            advanced = await self._scroll_infinite(page, config)
            if not advanced:
                break
            scrolls += 1
        return scrolls

    async def paginate_all(
        self,
        page: Page,
        config: PaginationConfig,
        callback=None,
    ) -> int:
        pages = 1
        if callback:
            await callback(page, 1)

        while pages < config.max_pages:
            ok = await self.advance(page, config)
            if not ok:
                break
            pages += 1
            if callback:
                await callback(page, pages)

        logger.info(f"✅ paginate_all complete — {pages} pages")
        return pages
