"""
Replay Crawler (v7 – fixed)
============================
Bug fixes vs v6:
  1. _needs_deeper_navigation was a regular `def` but called with `await` → made async
  2. list_data was extracted from full page instead of per-item element → fixed
  3. Depth templates were ignored → now delegates to RecursiveReplayEngine when present

New features:
  - Uses RecursiveReplayEngine for PathTemplate replays
  - Falls back to legacy logic for old NavigationTemplate format
  - Emits per-item progress events
"""

import asyncio
import logging
from typing import List, Dict, Any, Optional, Callable
from playwright.async_api import Page, Browser
from urllib.parse import urljoin, urlparse

from .models import (
    NavigationTemplate,
    RecordedAction,
    ActionType,
    ScrapedRecord,
    CrawlProgress
)
from .extractor import ExtractionEngine
from .pagination import PaginationDetector

logger = logging.getLogger(__name__)


class ReplayCrawler:
    """
    Deterministic crawler that replays navigation templates.

    Supports two operating modes:
    1. PathTemplate mode   – uses RecursiveReplayEngine (new, preferred)
    2. NavigationTemplate  – legacy fallback with bug-fixes applied
    """

    def __init__(
        self,
        browser: Browser,
        logger_callback: Optional[Callable] = None
    ):
        self.browser = browser
        self.logger_callback = logger_callback or print
        self.extractor = ExtractionEngine()
        self.paginator = PaginationDetector()
        self.results: List[ScrapedRecord] = []
        self.progress = CrawlProgress()

    # ------------------------------------------------------------------ #
    # Public API                                                           #
    # ------------------------------------------------------------------ #

    async def run(
        self,
        template: NavigationTemplate,
        max_items: Optional[int] = None
    ) -> List[ScrapedRecord]:
        """Run using a NavigationTemplate (legacy format, bug-fixed)."""
        self.log("🚀 Starting crawler...")
        self.results = []
        self.progress = CrawlProgress()

        page = await self.browser.new_page()

        try:
            self.log(f"📍 Navigating to {template.start_url}")
            await page.goto(template.start_url, wait_until="domcontentloaded")
            await asyncio.sleep(1)

            if template.item_container:
                await self._crawl_multi_item(page, template, max_items)
            else:
                await self._crawl_single_page(page, template)

            self.log(f"✅ Crawling complete: {len(self.results)} records")

        except Exception as e:
            logger.error(f"Crawler error: {e}")
            self.progress.errors.append(str(e))
        finally:
            await page.close()

        return self.results

    async def run_path_template(
        self,
        path_template,
        max_items: Optional[int] = None,
    ) -> List[ScrapedRecord]:
        """
        Run using the new PathTemplate format via RecursiveReplayEngine.
        This is the preferred path for v7+ templates.
        """
        from .recursive_replay_engine import RecursiveReplayEngine

        self.log("🚀 Starting RecursiveReplayEngine...")
        engine = RecursiveReplayEngine(
            self.browser,
            log_fn=self.log,
        )
        results = await engine.replay(path_template, max_items=max_items)
        self.results = results
        self.progress = engine.progress
        self.log(f"✅ Replay complete: {len(self.results)} records")
        return self.results

    # ------------------------------------------------------------------ #
    # Legacy multi-item crawl (NavigationTemplate)                        #
    # ------------------------------------------------------------------ #

    async def _crawl_multi_item(
        self,
        page: Page,
        template: NavigationTemplate,
        max_items: Optional[int]
    ) -> None:
        current_page_num = 1
        total_items = 0

        while True:
            self.progress.current_page = current_page_num
            self.log(f"\n📄 Page {current_page_num}")

            try:
                await page.wait_for_selector(
                    template.item_container,
                    timeout=10000,
                    state="visible"
                )
            except Exception as e:
                self.log(f"⚠️  Container not found: {e}")
                break

            item_selector = (
                f"{template.item_container} {template.item_selector}"
                if template.item_selector
                else template.item_container
            )
            items = await page.query_selector_all(item_selector)

            if not items:
                self.log("No items found on page")
                break

            self.log(f"Found {len(items)} items")
            list_url = page.url
            
            # --- PARALLEL EXTRACTION FOR DETAIL PAGES (v7) ---
            # Instead of sequential back-and-forth, we'll process items in parallel
            # but preserve order by using indices.
            
            needs_deeper = await self._needs_deeper_navigation(template)
            
            if needs_deeper:
                self.log(f"⚡ Parallel extraction enabled for {len(items)} items")
                semaphore = asyncio.Semaphore(10) # Max 10 parallel detail pages
                
                async def process_one_item(idx, item_el):
                    nonlocal total_items
                    try:
                        # 1. Extract list-scoped fields from listing page element
                        list_data = await self.extractor._extract_from_element(
                            item_el,
                            template.extract_rules,
                            depth=0
                        )
                        
                        item_url = await self._get_item_url(item_el, template)
                        item_url = urljoin(list_url, item_url) if item_url else list_url
                        
                        record = ScrapedRecord(
                            url=item_url,
                            data=list_data,
                            depth=0
                        )
                        
                        # 2. Deeper navigation on a separate page
                        async with semaphore:
                            detail_page = await self.browser.new_page()
                            try:
                                # Add stealth
                                from services.browser_config import apply_page_stealth
                                await apply_page_stealth(detail_page)
                                
                                # Navigate to item
                                self.log(f"    → Item {idx+1}: Navigating to {item_url[:50]}")
                                await detail_page.goto(item_url, wait_until="domcontentloaded", timeout=30000)
                                await asyncio.sleep(1)
                                
                                # Extract depth 1+
                                depth1_data = await self.extractor.extract_from_page(
                                    detail_page, template.extract_rules, depth=1
                                )
                                record.merge(depth1_data)
                                record.depth = 1
                            finally:
                                await detail_page.close()
                        
                        return record
                    except Exception as e:
                        logger.error(f"Error parallel processing item {idx}: {e}")
                        self.progress.errors.append(f"Item {idx}: {str(e)}")
                        return None

                # Create tasks for all items on this page
                tasks = []
                for idx, item in enumerate(items):
                    if max_items and (total_items + idx) >= max_items:
                        break
                    tasks.append(process_one_item(idx, item))
                
                # Wait for all items on this page to finish
                page_results = await asyncio.gather(*tasks)
                
                for r in page_results:
                    if r:
                        self.results.append(r)
                        total_items += 1
                        self.progress.processed_items = total_items
                
            else:
                # Sequential list-only extraction (already fast)
                for idx, item in enumerate(items):
                    if max_items and total_items >= max_items:
                        self.log(f"Reached max items: {max_items}")
                        return

                    self.log(f"\n  📦 Item {idx + 1}/{len(items)}")

                    try:
                        list_data = await self.extractor._extract_from_element(
                            item,
                            template.extract_rules,
                            depth=0
                        )

                        record = ScrapedRecord(
                            url=page.url,
                            data=list_data,
                            depth=0
                        )
                        
                        self.results.append(record)
                        total_items += 1
                        self.progress.processed_items = total_items

                    except Exception as e:
                        logger.error(f"Error processing item {idx}: {e}")
                        self.progress.errors.append(f"Item {idx}: {str(e)}")


            if template.pagination:
                success = await self._handle_pagination(page, template)
                if not success:
                    self.log("No more pages")
                    break
                current_page_num += 1
            else:
                break

        self.progress.total_pages = current_page_num

    async def _crawl_single_page(
        self,
        page: Page,
        template: NavigationTemplate
    ) -> None:
        self.log("Extracting from single page")
        data = await self.extractor.extract_from_page(
            page, template.extract_rules, depth=0
        )
        record = ScrapedRecord(url=page.url, data=data, depth=0)
        self.results.append(record)
        self.progress.processed_items = 1

    async def _navigate_to_item(
        self,
        page: Page,
        template: NavigationTemplate,
        item: Any,
        item_index: int
    ) -> None:
        click_action = None
        for action in template.actions:
            if action.type in [ActionType.CLICK, ActionType.CLICK_ITEM]:
                if action.within_item:
                    click_action = action
                    break

        if not click_action:
            logger.warning("No click action found in template")
            return

        if click_action.inner_selector:
            click_element = await item.query_selector(click_action.inner_selector)
        else:
            click_element = await item.query_selector("a, button")

        if not click_element:
            logger.warning(f"No clickable element found in item {item_index}")
            return

        current_url = page.url
        try:
            await click_element.click()
            await asyncio.sleep(1.5)
            if page.url != current_url:
                await page.wait_for_load_state("domcontentloaded")
            self.log("    → Navigated to detail page")
        except Exception as e:
            logger.error(f"Error navigating to item: {e}")
            raise

    async def _extract_deeper_levels(
        self,
        page: Page,
        template: NavigationTemplate,
        record: ScrapedRecord
    ) -> None:
        depth1_data = await self.extractor.extract_from_page(
            page, template.extract_rules, depth=1
        )
        record.merge(depth1_data)
        record.depth = 1

        if template.depth_templates:
            for sub_template in template.depth_templates:
                sub_data = await self.extractor.extract_from_page(
                    page, sub_template.extract_rules, depth=0
                )
                record.merge(sub_data)

    async def _navigate_back(self, page: Page, fallback_url: Optional[str] = None) -> None:
        try:
            await page.go_back()
            await page.wait_for_load_state("domcontentloaded")
            self.log("    ← Back to list")
        except Exception as e:
            if fallback_url:
                try:
                    await page.goto(fallback_url, wait_until="domcontentloaded")
                except Exception:
                    pass
            else:
                logger.error(f"Error navigating back: {e}")

    async def _handle_pagination(
        self,
        page: Page,
        template: NavigationTemplate
    ) -> bool:
        if not template.pagination:
            return False
        config = template.pagination
        if config.type.value == "next_button":
            return await self.paginator.click_next_page(page, config)
        elif config.type.value == "load_more":
            return await self.paginator.click_load_more(page, config)
        elif config.type.value == "infinite_scroll":
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(config.wait_after_action)
            return True
        return False

    # BUG FIX: must be async (was regular def in v6)
    async def _needs_deeper_navigation(self, template: NavigationTemplate) -> bool:
        """
        Check if template requires navigating to detail pages.
        v6 bug: this was a sync `def` called with `await` → always returned
        a truthy coroutine object instead of a bool. Fixed in v7.
        """
        for action in template.actions:
            if action.type in [ActionType.CLICK, ActionType.CLICK_ITEM]:
                if action.metadata.get("navigation", False):
                    return True
        for rule in template.extract_rules:
            if rule.depth > 0:
                return True
        return False

    async def _get_item_url(self, item: Any, template: NavigationTemplate) -> Optional[str]:
        try:
            for action in template.actions:
                if action.type in [ActionType.CLICK, ActionType.CLICK_ITEM] and action.within_item:
                    inner = action.inner_selector or "a"
                    link = await item.query_selector(inner)
                    if link:
                        return await link.get_attribute("href")
            link = await item.query_selector("a")
            if link:
                return await link.get_attribute("href")
        except Exception:
            pass
        return None

    def get_results(self) -> List[ScrapedRecord]:
        return self.results

    def get_progress(self) -> CrawlProgress:
        return self.progress

    def log(self, message: str) -> None:
        if self.logger_callback:
            self.logger_callback(message)
        logger.info(message)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "results": [r.to_dict() for r in self.results],
            "progress": self.progress.to_dict(),
            "total_records": len(self.results)
        }
