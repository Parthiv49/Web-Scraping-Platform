"""
Pagination Engine
==================
Locked, deterministic pagination state machine.

Design:
- PaginationState is computed ONCE (from preview or first-page analysis)
- All subsequent pages use the same locked pattern
- NEVER re-detects pattern per page (eliminates /page-2/page-3 bugs)
- Supports: url_pattern, next_button, query_param, infinite_scroll
"""

import asyncio
import logging
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set
from urllib.parse import urlparse, urlunparse, urljoin, parse_qs, urlencode

from playwright.async_api import Page

logger = logging.getLogger(__name__)


# ── Data Models ───────────────────────────────────────────────────────────────

@dataclass
class PaginationConfig:
    """
    Locked pagination configuration output by preview.
    Scraper reuses this EXACTLY — no re-detection.
    """
    base_url: str                        # Clean base URL (no /page-X, no query)
    pattern_type: str                    # "url_pattern" | "query_param" | "next_button" | "infinite_scroll" | "none"
    url_template: Optional[str] = None  # e.g. "{base}/page-{n}" or "{base}?page={n}"
    param_name: Optional[str] = None    # for query_param: "page", "p", "pg" etc.
    next_button_selector: Optional[str] = None  # CSS selector for "Next" button
    first_page_offset: int = 1           # page numbering starts at 1 (some sites: 0)
    detected_from_url: Optional[str] = None

    def to_dict(self) -> Dict:
        return {
            "base_url": self.base_url,
            "pattern_type": self.pattern_type,
            "url_template": self.url_template,
            "param_name": self.param_name,
            "next_button_selector": self.next_button_selector,
            "first_page_offset": self.first_page_offset,
            "detected_from_url": self.detected_from_url,
        }

    @staticmethod
    def from_dict(d: Dict) -> "PaginationConfig":
        return PaginationConfig(
            base_url=d.get("base_url", ""),
            pattern_type=d.get("pattern_type", "none"),
            url_template=d.get("url_template"),
            param_name=d.get("param_name"),
            next_button_selector=d.get("next_button_selector"),
            first_page_offset=d.get("first_page_offset", 1),
            detected_from_url=d.get("detected_from_url"),
        )


@dataclass
class PaginationState:
    """
    Runtime state for a running scrape job.
    Tracks visited URLs and current page to prevent loops.
    """
    config: PaginationConfig
    current_page: int = 1
    max_pages: int = 100
    visited_urls: Set[str] = field(default_factory=set)
    consecutive_empty: int = 0
    total_items: int = 0

    def mark_visited(self, url: str) -> None:
        self.visited_urls.add(url)

    def is_visited(self, url: str) -> bool:
        return url in self.visited_urls

    def increment(self) -> None:
        self.current_page += 1

    def is_done(self) -> bool:
        return self.current_page > self.max_pages

    def build_url(self, page_num: Optional[int] = None) -> str:
        """Build the URL for a given page number (uses self.current_page if not given)."""
        n = page_num if page_num is not None else self.current_page
        return build_page_url(self.config, n)

    def next_url(self) -> Optional[str]:
        """Return the next page URL, or None if done."""
        if self.is_done():
            return None
        url = self.build_url()
        if self.is_visited(url):
            logger.warning(f"   ⚠️ Already visited {url[:60]} — stopping pagination")
            return None
        return url


# ── URL Building ──────────────────────────────────────────────────────────────

def build_page_url(config: PaginationConfig, page_num: int) -> str:
    """
    Deterministically build a page URL from locked PaginationConfig.

    This is the SINGLE SOURCE OF TRUTH for pagination URLs.
    Never reads from current_url — always from config.base_url.
    """
    base = config.base_url

    if config.pattern_type == "url_pattern":
        # e.g. {base}/page-{n}
        if page_num <= config.first_page_offset:
            return base
        n = page_num - config.first_page_offset + 1  # normalize to 2,3,4...
        if config.url_template:
            return config.url_template.replace("{base}", base).replace("{n}", str(page_num))
        # Default JustDial-style suffix
        clean = re.sub(r"/page-\d+/?$", "", base.rstrip("/"))
        return f"{clean}/page-{page_num}"

    elif config.pattern_type == "query_param":
        param = config.param_name or "page"
        parsed = urlparse(base)
        qs = parse_qs(parsed.query, keep_blank_values=True)
        qs[param] = [str(page_num)]
        new_query = urlencode(qs, doseq=True)
        return urlunparse(parsed._replace(query=new_query))

    else:
        # For next_button / infinite_scroll / none → always return base
        return base


# ── Pattern Detection ─────────────────────────────────────────────────────────

_NEXT_BTN_SELECTORS = [
    "a[rel='next']",
    "link[rel='next']",
    ".pagination-next a",
    "li.next a",
    "a.next",
    "[class*='next-page'] a",
    "[class*='nextpage'] a",
    "[aria-label*='next page' i] a",
    "[aria-label*='next' i] a",
    "button:has-text('Next')",
    "a:has-text('Next')",
    "a:has-text('›')",
    "a:has-text('»')",
    ".next-btn",
]


async def detect_pagination_config(
    page: Page,
    current_url: str,
    *,
    force_pattern: Optional[str] = None,
) -> PaginationConfig:
    """
    Analyze a loaded list page and produce a locked PaginationConfig.

    Call this ONCE on the first page, then lock it.
    Don't call again on subsequent pages.

    Args:
        page         : Playwright page (already loaded)
        current_url  : URL of the current (first) page
        force_pattern: Override auto-detection with a specific pattern type
    """
    # Compute clean base URL
    base_url = _clean_base_url(current_url)

    # Strategy 1: URL-based pattern already in current URL
    if "/page-" in current_url:
        cfg = PaginationConfig(
            base_url=base_url,
            pattern_type="url_pattern",
            url_template=None,
            detected_from_url=current_url,
        )
        logger.info(f"   📌 Pagination: url_pattern (detected from current URL)")
        return cfg

    # Strategy 2: Query param pagination
    m = re.search(r"[?&](page|pg|p|start|offset)=(\d+)", current_url, re.IGNORECASE)
    if m:
        cfg = PaginationConfig(
            base_url=base_url,
            pattern_type="query_param",
            param_name=m.group(1),
            detected_from_url=current_url,
        )
        logger.info(f"   📌 Pagination: query_param ({m.group(1)}=)")
        return cfg

    # Strategy 3: Next button in DOM
    for sel in _NEXT_BTN_SELECTORS:
        try:
            el = await page.query_selector(sel)
            if el:
                href = await el.get_attribute("href")
                if href and href not in ("#", "javascript:void(0)", ""):
                    # Check if href looks like a page URL
                    abs_href = urljoin(current_url, href)
                    if "/page-" in abs_href:
                        cfg = PaginationConfig(
                            base_url=base_url,
                            pattern_type="url_pattern",
                            next_button_selector=sel,
                            detected_from_url=current_url,
                        )
                        logger.info(f"   📌 Pagination: url_pattern via next-button ({sel})")
                        return cfg
                    elif re.search(r"[?&](page|pg|p)=", abs_href):
                        m2 = re.search(r"[?&](page|pg|p)=", abs_href)
                        cfg = PaginationConfig(
                            base_url=base_url,
                            pattern_type="query_param",
                            param_name=m2.group(1) if m2 else "page",
                            next_button_selector=sel,
                            detected_from_url=current_url,
                        )
                        logger.info(f"   📌 Pagination: query_param via next-button ({sel})")
                        return cfg
                # Next button with JS only (no href) — use next_button strategy
                cfg = PaginationConfig(
                    base_url=base_url,
                    pattern_type="next_button",
                    next_button_selector=sel,
                    detected_from_url=current_url,
                )
                logger.info(f"   📌 Pagination: next_button ({sel})")
                return cfg
        except Exception:
            continue

    # Strategy 4: Try scrolling and measuring height growth → infinite scroll
    try:
        h1 = await page.evaluate("() => document.body.scrollHeight")
        await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await asyncio.sleep(2.0)
        h2 = await page.evaluate("() => document.body.scrollHeight")
        if h2 > h1 * 1.1:
            cfg = PaginationConfig(
                base_url=base_url,
                pattern_type="infinite_scroll",
                detected_from_url=current_url,
            )
            logger.info(f"   📌 Pagination: infinite_scroll")
            return cfg
    except Exception:
        pass

    # Fallback: assume url_pattern (most common for directory sites like JustDial)
    cfg = PaginationConfig(
        base_url=base_url,
        pattern_type="url_pattern",
        detected_from_url=current_url,
    )
    logger.info(f"   📌 Pagination: url_pattern (fallback)")
    return cfg


async def click_next_button(page: Page, selector: str) -> bool:
    """Click a next-page button. Returns True if found and clicked."""
    try:
        el = await page.query_selector(selector)
        if el and await el.is_visible():
            await el.click()
            await asyncio.sleep(2.0)
            return True
    except Exception:
        pass
    return False


# ── Helpers ───────────────────────────────────────────────────────────────────

def _clean_base_url(url: str) -> str:
    """Strip /page-X suffix and query string from URL."""
    # Remove query string and fragment first
    parsed = urlparse(url)
    path = parsed.path
    # Remove /page-N from path
    path = re.sub(r"/page-\d+/?$", "", path.rstrip("/"))
    return urlunparse(parsed._replace(path=path, query="", fragment=""))
