"""
Navigation Path Engine (v7)
============================
High-level orchestrator that implements the full workflow described in the spec:

  Step 1  – Build a NavigationStateTree (not a linear click trail)
  Step 2  – Convert clicks into repeatable actions (PathGeneralizer)
  Step 3  – Detect page type automatically (PageTypeDetector)
  Step 4  – Path generalisation (one click → loop over all)
  Step 5  – Multi-depth navigation handling (recursive levels)
  Step 6  – Navigation replay (RecursiveReplayEngine)
  Step 7  – Pagination awareness (auto-detected + stored per level)
  Step 8  – Similarity matching (2 items → common selector)
  Step 9  – Canonical path object structure (PathTemplate)
  Step 10 – Golden Rule: one click = intent to scrape all

Architecture
------------

  NavigationPathEngine
      │
      ├── NavigationStateTree     (records navigation as reusable nodes)
      ├── PageTypeDetector        (classifies pages: LIST / DETAIL)
      ├── PathGeneralizer         (converts tree to replayable PathTemplate)
      └── RecursiveReplayEngine   (replays template depth-first over all items)

Quick Start
-----------
    from services.multi_depth_scraper.navigation_path_engine import NavigationPathEngine

    engine = NavigationPathEngine(browser)

    # Step 1: Record user navigation
    engine.record_entry("https://example.com/products")
    engine.record_navigation(
        from_url="https://example.com/products",
        to_url="https://example.com/products/123",
        selector=".product-card a",
        within_repeating_container=True,
        item_container=".product-card",
    )
    engine.add_extract_field("https://example.com/products/123", "title", "h1")
    engine.add_extract_field("https://example.com/products/123", "price", ".price")

    # Step 2: Build template (auto-detects page types, generalizes, etc.)
    template = engine.build_path_template()

    # Step 3: Run scraper
    results = await engine.run(max_items=500)
"""

import asyncio
import logging
from typing import List, Dict, Any, Optional, Callable

from playwright.async_api import Browser, Page

from .navigation_state_tree import NavigationStateTree, NavigationNode, PageType
from .page_type_detector import PageTypeDetector
from .path_generalizer import PathGeneralizer, PathTemplate
from .recursive_replay_engine import RecursiveReplayEngine
from .models import ScrapedRecord, CrawlProgress

logger = logging.getLogger(__name__)


class NavigationPathEngine:
    """
    Complete navigation-as-template scraping engine.

    Combines all v7 modules into a single cohesive interface.

    Parameters
    ----------
    browser         : Playwright Browser
    log_fn          : optional logging function (default: print)
    request_delay   : seconds to pause between requests
    """

    def __init__(
        self,
        browser: Browser,
        log_fn: Optional[Callable] = None,
        request_delay: float = 0.8,
    ):
        self.browser = browser
        self._log = log_fn or print
        self.request_delay = request_delay

        # Internal state
        self.tree = NavigationStateTree()
        self.page_detector = PageTypeDetector()
        self.generalizer = PathGeneralizer()
        self._path_template: Optional[PathTemplate] = None
        self._current_page: Optional[Page] = None

    # ------------------------------------------------------------------ #
    # Recording API (Step 1 & 2)                                          #
    # ------------------------------------------------------------------ #

    def record_entry(self, url: str) -> None:
        """Record the starting URL."""
        self.tree.record_entry(url)
        self._log(f"🌱 Entry URL: {url}")

    def record_navigation(
        self,
        from_url: str,
        to_url: str,
        selector: str,
        *,
        within_repeating_container: bool = False,
        item_container: Optional[str] = None,
        item_selector: Optional[str] = None,
    ) -> None:
        """
        Record a navigation from one page to another.

        Golden Rule enforcement:
          If within_repeating_container=True:
            The engine AUTOMATICALLY converts this to a loop template
            (one click → scrape all items in the container).

        Parameters
        ----------
        from_url                    : URL the user was on
        to_url                      : URL they navigated to
        selector                    : CSS selector that was clicked
                                      (store the PATTERN, e.g. '.product-card a')
        within_repeating_container  : True if click was inside a repeating item
        item_container              : container selector, e.g. '.product-card'
        item_selector               : link selector inside item, e.g. 'a'
        """
        self.tree.record_navigation(
            from_url=from_url,
            to_url=to_url,
            selector=selector,
            within_repeating_container=within_repeating_container,
            item_container=item_container,
            item_selector=item_selector,
        )
        if within_repeating_container:
            self._log(
                f"  ↳ GOLDEN RULE: click inside '{item_container}' "
                f"→ will loop over ALL items"
            )

    def record_back(self, from_url: str, to_url: str) -> None:
        """Record browser back navigation."""
        self.tree.record_back_navigation(from_url, to_url)

    def add_extract_field(
        self,
        url: str,
        field_name: str,
        selector: str,
        attribute: str = "text",
        is_list: bool = False,
    ) -> None:
        """
        Add a field to extract on the page with the given URL.

        The engine will apply this extraction rule whenever it visits
        a page that matches this URL pattern.
        """
        self.tree.add_extract_field(url, field_name, selector, attribute, is_list)
        self._log(f"  ➕ Field '{field_name}' → '{selector}' @ {url[:40]}")

    def set_pagination(
        self,
        url: str,
        pagination_selector: str,
        scroll_required: bool = False,
        max_pages: int = 100,
    ) -> None:
        """Explicitly set pagination for a list page."""
        self.tree.set_pagination(url, pagination_selector, scroll_required, max_pages)

    def apply_similarity_matching(self, sample_selectors: List[str]) -> None:
        """
        Use 2+ sample selectors (from user clicking multiple items) to derive
        the common container and item selectors automatically.
        """
        if self._path_template is None:
            self.build_path_template()
        self._path_template = self.generalizer.apply_similarity_matching(
            self._path_template, sample_selectors
        )
        self._log(f"  🔍 Similarity match applied from {len(sample_selectors)} samples")

    # ------------------------------------------------------------------ #
    # Auto-classify with live page (Step 3)                               #
    # ------------------------------------------------------------------ #

    async def auto_classify_page(self, page: Page) -> PageType:
        """
        Classify the current Playwright page as LIST or DETAIL.
        Updates the tree node's page_type.
        """
        page_type, confidence, signals = await self.page_detector.detect(page)
        self.tree.set_page_type(page.url, page_type)
        self._log(
            f"  🔍 Page classified: {page_type.value} "
            f"(confidence={confidence:.2f})"
        )
        return page_type

    async def auto_classify_from_url(self, url: str) -> Optional[PageType]:
        """Fast URL-pattern classification (no DOM needed)."""
        return await self.page_detector.classify_url_hint(url)

    # ------------------------------------------------------------------ #
    # Build path template (Steps 4 & 9)                                   #
    # ------------------------------------------------------------------ #

    def build_path_template(self) -> PathTemplate:
        """
        Build a fully generalised, replayable PathTemplate from the
        recorded navigation tree.

        This is the core generalisation step:
         - Converts item clicks into loops
         - Organises extraction rules by depth
         - Attaches pagination config
        """
        self._log("🔨 Building path template...")

        template = self.generalizer.generalize(self.tree)
        self._path_template = template

        # Summary
        list_levels = [lv for lv in template.levels if lv.page_type == PageType.LIST]
        detail_levels = [lv for lv in template.levels if lv.page_type == PageType.DETAIL]

        self._log(
            f"✅ PathTemplate built: "
            f"{len(list_levels)} list level(s), "
            f"{len(detail_levels)} detail level(s)"
        )
        if list_levels:
            lv = list_levels[0]
            self._log(f"   Container:  {lv.item_selector}")
            self._log(f"   Link:       {lv.link_selector}")
            self._log(f"   Pagination: {lv.pagination_selector}")
        for d_lv in detail_levels:
            self._log(f"   Detail fields: {list(d_lv.fields.keys())}")

        return template

    def get_path_template(self) -> Optional[PathTemplate]:
        """Return the current path template (build it first if needed)."""
        if self._path_template is None:
            self.build_path_template()
        return self._path_template

    def set_path_template(self, template: PathTemplate) -> None:
        """Load an externally created / saved template."""
        self._path_template = template

    # ------------------------------------------------------------------ #
    # Run (Steps 6 & 7)                                                   #
    # ------------------------------------------------------------------ #

    async def run(
        self,
        max_items: Optional[int] = None,
        on_record: Optional[Callable] = None,
        on_progress: Optional[Callable] = None,
    ) -> List[ScrapedRecord]:
        """
        Execute the full scraping run using the current PathTemplate.

        Parameters
        ----------
        max_items   : hard cap on total records
        on_record   : async callback(record: ScrapedRecord) called for each result
        on_progress : async callback(progress: CrawlProgress) for live updates

        Returns
        -------
        List of ScrapedRecord (each has .url and .data merged from all depths)
        """
        template = self.get_path_template()
        if template is None:
            raise RuntimeError("No path template available. Call build_path_template() first.")

        self._log(f"\n🚀 Starting replay for: {template.root_url}")

        engine = RecursiveReplayEngine(
            browser=self.browser,
            on_record=on_record,
            on_progress=on_progress,
            request_delay=self.request_delay,
            log_fn=self._log,
        )

        results = await engine.replay(template, max_items=max_items)

        self._log(f"\n✅ Done: {len(results)} records scraped")
        return results

    # ------------------------------------------------------------------ #
    # Auto-detect pagination on a live page (Step 7)                     #
    # ------------------------------------------------------------------ #

    async def auto_detect_pagination(self, page: Page, url: str) -> Optional[str]:
        """
        Auto-detect the pagination selector on the current page and
        attach it to the LIST node for this URL.

        Returns the detected selector or None.
        """
        from .pagination import PaginationDetector
        from .models import PaginationType

        detector = PaginationDetector()
        config = await detector.detect_pagination_type(page)

        if config.type != PaginationType.NONE:
            sel = config.next_selector or config.load_more_selector
            scroll = config.type == PaginationType.INFINITE_SCROLL

            if sel or scroll:
                self.tree.set_pagination(
                    url,
                    pagination_selector=sel or "scroll",
                    scroll_required=scroll,
                    max_pages=config.max_pages,
                )
                self._log(
                    f"  📄 Auto-pagination: {config.type.value} "
                    f"selector={sel}"
                )
                # Also update the path template if already built
                if self._path_template:
                    for lv in self._path_template.levels:
                        if lv.page_type == PageType.LIST and not lv.pagination_selector:
                            lv.pagination_selector = sel
                            lv.scroll_required = scroll
                return sel

        return None

    # ------------------------------------------------------------------ #
    # Serialisation                                                        #
    # ------------------------------------------------------------------ #

    def save_template(self, filepath: str) -> None:
        """Save the current PathTemplate to a JSON file."""
        import json
        template = self.get_path_template()
        with open(filepath, "w") as f:
            json.dump(template.to_dict(), f, indent=2)
        self._log(f"💾 Template saved: {filepath}")

    def load_template(self, filepath: str) -> PathTemplate:
        """Load a PathTemplate from a JSON file."""
        import json
        with open(filepath) as f:
            data = json.load(f)
        template = PathTemplate.from_dict(data)
        self._path_template = template
        self._log(f"📂 Template loaded: {filepath}")
        return template

    def export_results(
        self,
        results: List[ScrapedRecord],
        format: str = "json",
    ) -> Any:
        """Export results as JSON, CSV, or dicts."""
        if format == "dict":
            return [r.to_dict() for r in results]
        elif format == "json":
            import json
            return json.dumps([r.to_dict() for r in results], indent=2)
        elif format == "csv":
            import csv, io
            if not results:
                return ""
            keys = sorted(set(k for r in results for k in r.data))
            buf = io.StringIO()
            writer = csv.DictWriter(buf, fieldnames=["url"] + keys)
            writer.writeheader()
            for r in results:
                row = {"url": r.url}
                row.update(r.data)
                writer.writerow(row)
            return buf.getvalue()
        raise ValueError(f"Unknown format: {format}")

    # ------------------------------------------------------------------ #
    # Debug                                                                #
    # ------------------------------------------------------------------ #

    def debug_tree(self) -> Dict[str, Any]:
        """Return the current navigation tree as a dict (for debugging)."""
        return self.tree.to_dict()

    def debug_template(self) -> Optional[Dict[str, Any]]:
        """Return the current path template as a dict (for debugging)."""
        t = self.get_path_template()
        return t.to_dict() if t else None

    def __repr__(self) -> str:
        return (
            f"NavigationPathEngine("
            f"tree={self.tree}, "
            f"template_built={self._path_template is not None})"
        )
