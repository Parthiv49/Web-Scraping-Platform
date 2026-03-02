"""
Page Type Detector
==================
Classifies web pages as LIST or DETAIL using pure DOM heuristics.
No AI required.

LIST page signals:
  - 5+ repeating DOM blocks with the same tag/class structure
  - Pagination controls present
  - Many <a> tags pointing to same domain with numeric/slug path variations
  - Breadcrumb with more than 1 level

DETAIL page signals:
  - Single dominant heading (h1)
  - Structured data blocks (price, description, specs)
  - Few top-level repeating containers
  - URL pattern contains id / slug

Algorithm
---------
    score = 0
    for each LIST signal found: score += weight
    for each DETAIL signal found: score -= weight

    if score > 0: PAGE = LIST
    else: PAGE = DETAIL
"""

import asyncio
import logging
import re
from typing import Dict, Any, Optional
from playwright.async_api import Page

from .navigation_state_tree import PageType

logger = logging.getLogger(__name__)


# Heuristic weights
LIST_SIGNALS = {
    "repeating_blocks_5plus": 3,
    "repeating_blocks_10plus": 2,
    "pagination_present": 3,
    "grid_or_list_container": 2,
    "many_similar_anchors": 2,
    "no_single_h1": 1,
}

DETAIL_SIGNALS = {
    "single_h1": 3,
    "price_element_present": 2,
    "product_schema": 3,
    "long_description_block": 2,
    "few_repeating_blocks": 1,
    "breadcrumb_depth_2plus": 1,
}


# Pagination selectors to probe
PAGINATION_SELECTORS = [
    ".pagination", ".pager", "[class*='pagination']",
    "nav[aria-label*='pagination' i]",
    "a[rel='next']", "button:has-text('Next')",
    "[class*='page-numbers']", "[class*='pagenum']",
]

# Price element patterns
PRICE_SELECTORS = [
    "[class*='price']", "[class*='Price']",
    "[itemprop='price']", "[data-price]",
    "meta[property='product:price:amount']",
]

# Grid / list container class patterns
GRID_PATTERNS = re.compile(
    r"(grid|list|cards|items|products|results|catalog|feed|gallery|collection)",
    re.IGNORECASE,
)


class PageTypeDetector:
    """
    Classifies a page as LIST or DETAIL.

    Usage
    -----
    detector = PageTypeDetector()
    page_type, confidence, signals = await detector.detect(page)
    """

    def __init__(self, repeating_threshold: int = 5):
        self.repeating_threshold = repeating_threshold

    async def detect(
        self,
        page: Page,
    ) -> tuple[PageType, float, Dict[str, Any]]:
        """
        Analyse the given Playwright page and return:
            (PageType, confidence 0.0–1.0, signal_dict)

        Parameters
        ----------
        page : Playwright Page object (must be at target URL)
        """
        signals: Dict[str, Any] = {}
        score = 0

        try:
            # ---------------------------------------------------------------- #
            # LIST signals                                                       #
            # ---------------------------------------------------------------- #

            # 1. Count repeating blocks
            repeating_count = await self._count_repeating_blocks(page)
            signals["repeating_block_count"] = repeating_count

            if repeating_count >= 10:
                score += LIST_SIGNALS["repeating_blocks_10plus"]
                score += LIST_SIGNALS["repeating_blocks_5plus"]
                signals["has_many_repeating"] = True
            elif repeating_count >= self.repeating_threshold:
                score += LIST_SIGNALS["repeating_blocks_5plus"]
                signals["has_repeating"] = True

            # 2. Pagination present
            pagination_found = await self._detect_pagination(page)
            signals["pagination_found"] = pagination_found
            if pagination_found:
                score += LIST_SIGNALS["pagination_present"]

            # 3. Grid / list container class
            grid_found = await self._detect_grid_container(page)
            signals["grid_container"] = grid_found
            if grid_found:
                score += LIST_SIGNALS["grid_or_list_container"]

            # 4. Many similar anchor patterns
            similar_anchors = await self._count_similar_anchors(page)
            signals["similar_anchor_count"] = similar_anchors
            if similar_anchors >= 5:
                score += LIST_SIGNALS["many_similar_anchors"]

            # ---------------------------------------------------------------- #
            # DETAIL signals                                                     #
            # ---------------------------------------------------------------- #

            # 5. Single h1
            h1_count = await self._count_h1(page)
            signals["h1_count"] = h1_count
            if h1_count == 1:
                score -= DETAIL_SIGNALS["single_h1"]
            elif h1_count == 0:
                score += LIST_SIGNALS["no_single_h1"]

            # 6. Price element
            price_found = await self._detect_price(page)
            signals["price_found"] = price_found
            if price_found:
                score -= DETAIL_SIGNALS["price_element_present"]

            # 7. Product/article schema.org markup
            schema_found = await self._detect_schema(page)
            signals["schema_found"] = schema_found
            if schema_found:
                score -= DETAIL_SIGNALS["product_schema"]

            # 8. Long description block
            long_text = await self._detect_long_text_block(page)
            signals["long_text_block"] = long_text
            if long_text:
                score -= DETAIL_SIGNALS["long_description_block"]

            # 9. Few repeating blocks (detail page often has 0–2)
            if repeating_count < 3 and h1_count == 1:
                score -= DETAIL_SIGNALS["few_repeating_blocks"]

            # ---------------------------------------------------------------- #
            # Classify                                                           #
            # ---------------------------------------------------------------- #
            signals["total_score"] = score

            if score > 0:
                page_type = PageType.LIST
                # confidence: how strongly list
                confidence = min(1.0, 0.5 + score * 0.1)
            elif score < 0:
                page_type = PageType.DETAIL
                confidence = min(1.0, 0.5 + abs(score) * 0.1)
            else:
                # Tie-break: if there's at least one repeating block assume LIST
                page_type = PageType.LIST if repeating_count >= self.repeating_threshold else PageType.DETAIL
                confidence = 0.5

            logger.info(
                f"🔍 Page type: {page_type.value} "
                f"(score={score}, confidence={confidence:.2f})"
            )
            return page_type, confidence, signals

        except Exception as e:
            logger.error(f"PageTypeDetector error: {e}")
            return PageType.UNKNOWN, 0.0, {"error": str(e)}

    # ------------------------------------------------------------------ #
    # Private helpers                                                      #
    # ------------------------------------------------------------------ #

    async def _count_repeating_blocks(self, page: Page) -> int:
        """
        Find the maximum count of same-structured sibling elements.
        Returns the largest group found anywhere on the page.
        """
        try:
            count = await page.evaluate("""
                () => {
                    let maxGroup = 0;
                    const minSiblings = 3;

                    function signature(el) {
                        const tag = el.tagName;
                        const cls = Array.from(el.classList).sort().join('.');
                        const childTags = Array.from(el.children)
                            .map(c => c.tagName)
                            .sort().join(',');
                        return `${tag}.${cls}|${childTags}`;
                    }

                    for (const parent of document.querySelectorAll('*')) {
                        const children = Array.from(parent.children);
                        if (children.length < minSiblings) continue;

                        const groups = {};
                        children.forEach(child => {
                            const sig = signature(child);
                            groups[sig] = (groups[sig] || 0) + 1;
                        });

                        const largest = Math.max(...Object.values(groups));
                        if (largest > maxGroup) maxGroup = largest;
                    }
                    return maxGroup;
                }
            """)
            return count or 0
        except Exception:
            return 0

    async def _detect_pagination(self, page: Page) -> bool:
        """Check for pagination controls."""
        for sel in PAGINATION_SELECTORS:
            try:
                el = await page.query_selector(sel)
                if el and await el.is_visible():
                    return True
            except Exception:
                continue
        return False

    async def _detect_grid_container(self, page: Page) -> bool:
        """Check for grid/list container classes."""
        try:
            found = await page.evaluate("""
                (pattern) => {
                    const re = new RegExp(pattern, 'i');
                    for (const el of document.querySelectorAll('[class]')) {
                        if (re.test(el.className)) {
                            const children = el.querySelectorAll(':scope > *');
                            if (children.length >= 3) return true;
                        }
                    }
                    return false;
                }
            """, GRID_PATTERNS.pattern)
            return bool(found)
        except Exception:
            return False

    async def _count_similar_anchors(self, page: Page) -> int:
        """Count anchors with similar href patterns (list item links)."""
        try:
            count = await page.evaluate("""
                () => {
                    const anchors = Array.from(document.querySelectorAll('a[href]'));
                    const paths = anchors
                        .map(a => a.pathname)
                        .filter(p => p && p.length > 1);

                    if (paths.length === 0) return 0;

                    // Find common path prefix length
                    const parts = paths.map(p => p.split('/').filter(Boolean));
                    if (parts.length === 0) return 0;

                    const minLen = Math.min(...parts.map(p => p.length));
                    let commonDepth = 0;

                    for (let i = 0; i < minLen; i++) {
                        const segment = parts[0][i];
                        if (parts.every(p => p[i] === segment)) {
                            commonDepth++;
                        } else break;
                    }

                    // Count paths that are one level deeper than common prefix
                    const target = commonDepth + 1;
                    const similar = parts.filter(p => p.length === target);
                    return similar.length;
                }
            """)
            return count or 0
        except Exception:
            return 0

    async def _count_h1(self, page: Page) -> int:
        """Count visible h1 elements."""
        try:
            count = await page.evaluate(
                "() => document.querySelectorAll('h1').length"
            )
            return count or 0
        except Exception:
            return 0

    async def _detect_price(self, page: Page) -> bool:
        """Check for price elements."""
        for sel in PRICE_SELECTORS:
            try:
                el = await page.query_selector(sel)
                if el:
                    return True
            except Exception:
                continue
        return False

    async def _detect_schema(self, page: Page) -> bool:
        """Check for Product / Article schema.org markup."""
        try:
            found = await page.evaluate("""
                () => {
                    // Check JSON-LD
                    for (const script of document.querySelectorAll('script[type="application/ld+json"]')) {
                        try {
                            const data = JSON.parse(script.textContent);
                            const type = data['@type'] || '';
                            if (['Product', 'Article', 'NewsArticle', 'BlogPosting'].includes(type))
                                return true;
                        } catch (e) {}
                    }
                    // Check itemtype attributes
                    return !!document.querySelector(
                        '[itemtype*="Product"], [itemtype*="Article"]'
                    );
                }
            """)
            return bool(found)
        except Exception:
            return False

    async def _detect_long_text_block(
        self,
        page: Page,
        min_words: int = 80,
    ) -> bool:
        """Check for a long description / body text block."""
        try:
            found = await page.evaluate(
                f"""
                () => {{
                    const candidates = document.querySelectorAll(
                        'article, [class*="description"], [class*="content"], '
                        + '[class*="body"], [class*="detail"], p'
                    );
                    for (const el of candidates) {{
                        const words = (el.innerText || '').trim().split(/\\s+/).length;
                        if (words >= {min_words}) return true;
                    }}
                    return false;
                }}
                """
            )
            return bool(found)
        except Exception:
            return False

    async def classify_url_hint(self, url: str) -> Optional[PageType]:
        """
        Quick URL-pattern heuristic (no DOM needed).
        e.g. /product/123 → DETAIL, /category/shoes → LIST

        Returns None if unclear.
        """
        url = url.lower()
        detail_patterns = [
            r"/product/", r"/item/", r"/p/", r"/detail/",
            r"/post/", r"/article/", r"/news/",
            r"-\d+\.html$", r"/\d+/$",
        ]
        list_patterns = [
            r"/category/", r"/cat/", r"/catalog/",
            r"/search\?", r"/results", r"/listing",
            r"/shop$", r"/shop/", r"/products$", r"/products/",
            r"\?page=", r"\?p=",
        ]
        for pat in detail_patterns:
            if re.search(pat, url):
                return PageType.DETAIL
        for pat in list_patterns:
            if re.search(pat, url):
                return PageType.LIST
        return None
