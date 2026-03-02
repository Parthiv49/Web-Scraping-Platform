"""
Multi-Depth Scraping Engine
============================
Implements all critical + high-impact improvements:

CRITICAL:
  1. Locked PaginationEngine — pattern detected ONCE, never re-detected
  2. Container selector locked from preview — no re-detection per page
  3. NavigationManager with block detection + exponential backoff
  4. Domain-profile throttling (justdial.com → 3 workers, 2-4s delay)

HIGH IMPACT:
  5. Preview → scrape config handoff via PaginationConfig
  6. Job state persistence via JobStateManager (resume on crash)
  7. Global URL normalization before every navigation

MEDIUM:
  8. Adaptive concurrency pool (reduce workers on failure spikes)
  9. Dynamic lazy-load hydration (scroll until no new items × 2)
 10. Smart duplicate prevention (URL hash set + content hash)
"""

import asyncio
import hashlib
import json
import logging
import random
import re
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse

from playwright.async_api import Browser, Page

from config.domain_profiles import get_domain_profile, get_page_delay, get_detail_delay
from services.browser_config import apply_page_stealth, create_stealth_context
from services.navigation_manager import NavigationManager, normalize_url, detect_page_anomaly
from services.pagination_engine import (
    PaginationConfig,
    PaginationState,
    build_page_url,
    detect_pagination_config,
    click_next_button,
)
from services.job_state_manager import JobState, job_state_manager
from services.scraping_utils import (
    is_xpath, query_one, query_all, get_text, make_relative, abs_href,
    close_popups, hydrate_lazy_content, find_links_by_structure,
    validate_links_by_structure,
    auto_detect_container, reveal_phone, item_hash,
    AdaptiveConcurrencyPool, PHONE_RE,
    get_address_selectors, order_fields_in_result, order_all_results,
    is_name_field_name, is_suspicious_name_value, is_suspicious_phone_value, normalize_record_fields,
)
from services.base_extractor import extract_value
from services.browser_manager import get_browser_manager

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Legacy aliases (redirecting to shared scraping_utils)
# ─────────────────────────────────────────────────────────────────────────────

_is_xpath = is_xpath
_query_one = query_one
_query_all = query_all
_get_text = get_text
_item_hash = item_hash


async def _abs_href(href: str, base: str) -> str:
    return await abs_href(href, base)


def _name_from_url(href: str) -> Optional[str]:
    if not href:
        return None
    try:
        path = urlparse(href).path
        parts = [p for p in path.split("/") if p]
        if not parts:
            return None
        # drop trailing segments that are themselves suspicious (often phone/ID)
        while parts and is_suspicious_name_value(parts[-1]):
            parts.pop()
        if not parts:
            return None
        slug = parts[-1]
        # trim off id-like suffixes within slug
        slug = re.sub(r"-[A-Z0-9_]{4,}$", "", slug)
        txt = slug.replace("-", " ").strip()
        txt = re.sub(r"\s+", " ", txt)
        # reject very short slugs or ones still suspicious
        if len(txt) < 3 or is_suspicious_name_value(txt):
            return None
        return txt.title()
    except Exception:
        return None


def _is_candidate_detail_link(href: str, list_url: str) -> bool:
    try:
        if not href:
            return False
        low = href.lower().strip()
        if low.startswith(("#", "javascript:", "mailto:", "tel:")):
            return False

        full = urljoin(list_url, href)
        p = urlparse(full)
        lp = urlparse(list_url)

        if not p.scheme.startswith("http"):
            return False
        if p.hostname and lp.hostname and p.hostname != lp.hostname:
            return False

        path = (p.path or "").lower().rstrip("/")
        if not path or path == "/":
            return False

        blocked = (
            "advertise", "privacy", "terms", "about", "contact", "login",
            "signup", "register", "youtube", "facebook", "instagram", "linkedin",
            "twitter", "share", "dashboard", "category", "categories",
            "deals-and-offers", "deals", "offers", "offer",
        )
        if any(b in path for b in blocked):
            return False

        parts = [seg for seg in path.split("/") if seg]
        if len(parts) < 2:
            return False

        tail = parts[-1]
        if len(tail) < 6:
            return False

        # Reject category/listing endpoints (e.g., JustDial /.../nct-12345678)
        # These are list pages, not detail pages.
        if tail.lower().startswith("nct-"):
            return False
        if any(seg.lower().startswith("nct-") for seg in parts):
            return False

        # Prefer links with id-like tails while still allowing slug pages.
        # Relaxed: depth is already 2+, so if tail is long enough, it's a good candidate.
        if len(tail) < 10 and not (re.search(r"\d{4,}", tail) or "_" in tail or "-" in tail):
            return False
            
        return True
    except Exception:
        return False


# ─────────────────────────────────────────────────────────────────────────────
# Dynamic hydrator
# ─────────────────────────────────────────────────────────────────────────────

async def _hydrate_dynamic(
    page: Page,
    *,
    use_wheel: bool = False,
    scroll_steps: int = 4,
    scroll_wait: float = 0.4,
    item_selector: Optional[str] = None,
) -> int:
    """Delegate to shared hydrate_lazy_content."""
    return await hydrate_lazy_content(
        page,
        fast=False,
        use_wheel=use_wheel,
        scroll_steps=scroll_steps,
        scroll_wait=scroll_wait,
        item_selector=item_selector,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Auto container detection (locked after first detection)
# ─────────────────────────────────────────────────────────────────────────────

async def _auto_detect_container(page: Page) -> Tuple[Optional[str], List]:
    """Delegate to shared auto_detect_container and return (selector, elements)."""
    detected = await auto_detect_container(page)
    if detected:
        sel = detected.get("container", "")
        if sel:
            els = await query_all(page, sel)
            return sel, els
    return None, []


async def _get_item_href(el, link_sel: str, base_url: str) -> str:
    try:
        if link_sel and link_sel != "a":
            lnk = await query_one(el, link_sel)
            if lnk:
                href = await lnk.get_attribute("href")
                if href:
                    return await abs_href(href, base_url)
        lnk = await el.query_selector("a[href]")
        if lnk:
            href = await lnk.get_attribute("href")
            if href and not href.startswith("#"):
                return await abs_href(href, base_url)
        href = await el.get_attribute("href")
        if href:
            return await abs_href(href, base_url)
            
        # Fallback 1: Ancestor <a> tag
        ancestor_href = await el.evaluate("el => el.closest('a[href]')?.href")
        if ancestor_href:
            return await abs_href(ancestor_href, base_url)
            
        # Fallback 2: Ancestor container's first <a> tag
        parent_link = await el.evaluate("el => el.closest('li, article, .resultbox, .card, [class*=\"item\"], [class*=\"card\"]')?.querySelector('a[href]')?.href")
        if parent_link:
            return await abs_href(parent_link, base_url)
    except Exception:
        pass
    return ""


def _make_relative(xpath: str) -> str:
    return make_relative(xpath)


# ─────────────────────────────────────────────────────────────────────────────
# Popup closer
# ─────────────────────────────────────────────────────────────────────────────




async def _close_popups(page: Page) -> None:
    await close_popups(page)


# ─────────────────────────────────────────────────────────────────────────────
# Phone reveal (JustDial & similar)
# ─────────────────────────────────────────────────────────────────────────────

async def _reveal_phone(page: Page, url: str = "") -> Optional[str]:
    """Delegate to shared reveal_phone."""
    return await reveal_phone(page, url or page.url)


# ─────────────────────────────────────────────────────────────────────────────
# Adaptive concurrency pool
# ─────────────────────────────────────────────────────────────────────────────

# AdaptiveConcurrencyPool is imported from scraping_utils (with working resize via asyncio.Condition)


# ─────────────────────────────────────────────────────────────────────────────
# Core Engine
# ─────────────────────────────────────────────────────────────────────────────

class MultiDepthScrapeEngine:
    """
    Full multi-depth scraping engine.

    Key features:
    - PaginationState locked after first page (eliminates /page-2/page-3 bug)
    - Container selector locked from main_pattern (no re-detection per page)
    - NavigationManager handles block detection + exponential backoff
    - Domain profiles control throttling per site
    - Job state persisted to disk (resume on crash)
    - Adaptive concurrency based on failure rate
    - Dynamic hydration (scroll until content stabilizes)
    - Smart dedup via URL + content hash sets
    """

    def __init__(self, concurrency: int = 5):
        self._initial_concurrency = concurrency
        self.concurrency = concurrency

    async def scrape(
        self,
        start_url: str,
        depth_0_fields: List[Dict],
        depth_1_fields: List[Dict],
        main_pattern: Optional[Dict[str, str]],
        max_items: int = 200,
        max_pages: int = 20,
        progress_callback: Optional[Callable[[int, int, List[Dict]], None]] = None,
        stop_event: Optional[asyncio.Event] = None,
        job_id: Optional[str] = None,
        resume: bool = False,
        detail_url_example: Optional[str] = None,
        storage_state: Optional[str] = None,
    ) -> Dict[str, Any]:

        stop_event = stop_event or asyncio.Event()
        start_time = time.time()

        # Domain profile
        profile = get_domain_profile(start_url)
        concurrency = min(self._initial_concurrency, profile["workers"])
        self.concurrency = concurrency
        page_delay_range = tuple(profile["delay"])
        detail_delay_range = tuple(profile["detail_delay"])
        use_wheel = profile["use_wheel_scroll"]
        scroll_steps = profile["scroll_steps"]
        scroll_wait = profile["scroll_wait"]
        list_extra_wait = float(profile.get("list_extra_wait", 0.25))

        # Max duration safety valve (default 30 min)
        max_duration = 30 * 60  # seconds

        logger.info(f"\n🕸️  MultiDepthScrapeEngine")
        logger.info(f"   list_url    : {start_url[:80]}")
        logger.info(f"   depth-0     : {[f['name'] for f in depth_0_fields]}")
        logger.info(f"   depth-1     : {[f['name'] for f in depth_1_fields]}")
        logger.info(f"   max_items   : {max_items}  max_pages: {max_pages}")
        logger.info(f"   concurrency : {concurrency} (profile: {urlparse(start_url).hostname})")
        if detail_url_example:
            logger.info(f"   link pattern: {detail_url_example[:60]}")

        # ── Job state: load or create ────────────────────────────────────────
        state: Optional[JobState] = None
        if job_id:
            if resume:
                state = job_state_manager.load(job_id)
                if state:
                    logger.info(f"   ♻️  Resuming job {job_id} from page {state.current_page} ({state.items_scraped} items)")
            if not state:
                state = JobState(
                    job_id=job_id,
                    url=start_url,
                    fields=depth_0_fields + depth_1_fields,
                    max_items=max_items,
                    max_pages=max_pages,
                )
                job_state_manager.save(state)

        # ── Dedup sets ───────────────────────────────────────────────────────
        seen_urls: Set[str] = set(state.visited_urls if state else [])
        seen_hashes: Set[str] = set()
        all_results: List[Dict] = list(state.data if state else [])

        # ── Adaptive pool ────────────────────────────────────────────────────
        pool = AdaptiveConcurrencyPool(concurrency)
        active_tasks = []

        # ── Locked container selector (from main_pattern) ────────────────────
        locked_container: Optional[str] = (main_pattern or {}).get("container")
        locked_link_sel: str = (main_pattern or {}).get("link", "a")

        if locked_container:
            logger.info(f"   🔒 Container locked: {locked_container[:60]}")
        else:
            logger.info(f"   ⚠️  No container provided — will auto-detect on first page and lock")

        # ── Pagination state (will be locked after first page) ───────────────
        pagination_state: Optional[PaginationState] = None
        if state and state.pagination_config:
            cfg = PaginationConfig.from_dict(state.pagination_config)
            pagination_state = PaginationState(
                config=cfg,
                current_page=state.current_page,
                max_pages=max_pages,
                visited_urls=set(state.visited_urls),
            )
            logger.info(f"   ♻️  Pagination config restored: {cfg.pattern_type}")

        start_page = state.current_page if state else 1

        bm = await get_browser_manager()
        browser = await bm.get_browser()
        nav_mgr = NavigationManager(start_url)

        try:
                pages_done = start_page - 1
                consecutive_empty = 0

                while pages_done < max_pages:
                    # Safety: check max_duration
                    if time.time() - start_time > max_duration:
                        logger.warning(f"⏱️ Max duration ({max_duration}s) exceeded. Returning partial data.")
                        break
                    if stop_event.is_set():
                        logger.info("🛑 Stop signal received. Returning partial data.")
                        break
                    if max_items > 0 and len(all_results) >= max_items:
                        logger.info(f"✅ Reached max_items={max_items}")
                        break

                    page_num = pages_done + 1

                    # ── Determine current URL ────────────────────────────────
                    if pagination_state:
                        current_url = pagination_state.build_url(page_num)
                    else:
                        # First page: use start_url exactly
                        current_url = start_url if page_num == 1 else None

                    if not current_url:
                        break

                    current_url = normalize_url(current_url)

                    if current_url in seen_urls and page_num > 1:
                        logger.warning(f"   ⚠️  Already visited {current_url[:60]} — stopping")
                        break
                    seen_urls.add(current_url)

                    logger.info(f"\n📄 List page {page_num}: {current_url[:80]}")

                    # ── Load list page ───────────────────────────────────────
                    list_ctx = await create_stealth_context(browser, storage_state=storage_state)
                    list_page = await list_ctx.new_page()
                    await apply_page_stealth(list_page)

                    items_on_page: List[Dict] = []
                    try:
                        try:
                            nav_ok = await nav_mgr.navigate(
                                list_page, current_url,
                                is_first_page=(page_num == 1),
                                extra_wait=list_extra_wait,
                            )
                        except Exception as nav_err:
                            logger.error(f"   ❌ Navigation failed: {nav_err}")
                            if page_num == 1:
                                raise
                            logger.warning(f"   ⚠️  Stopping after {pages_done} pages")
                            break

                        await _close_popups(list_page)

                        # ── Lock pagination after first page ─────────────────
                        if pagination_state is None:
                            cfg = await detect_pagination_config(list_page, current_url)
                            pagination_state = PaginationState(
                                config=cfg,
                                current_page=page_num,
                                max_pages=max_pages,
                                visited_urls=seen_urls.copy(),
                            )
                            logger.info(f"   🔒 Pagination locked: {cfg.pattern_type} | base: {cfg.base_url[:60]}")
                            if state:
                                job_state_manager.update_progress(
                                    state, pagination_config=cfg.to_dict()
                                )

                        # ── Dynamic hydration (fast) ─────────────────────────
                        await _hydrate_dynamic(
                            list_page,
                            use_wheel=use_wheel,
                            scroll_steps=min(scroll_steps, 4),
                            scroll_wait=min(scroll_wait, 0.5),
                            item_selector=locked_container,
                        )

                        # ── Extract list items ───────────────────────────────
                        items_on_page, locked_container, locked_link_sel = await self._extract_list_page(
                            list_page, current_url, depth_0_fields,
                            locked_container, locked_link_sel,
                            max_items=(max_items - len(all_results)) if max_items > 0 else 500,
                            detail_url_example=detail_url_example,
                            page=list_page,
                        )

                        logger.info(f"   ✓ Page {page_num} loaded → +{len(items_on_page)} containers found")

                        # Persist container lock
                        if locked_container and state and not state.container_selector:
                            job_state_manager.update_progress(
                                state,
                                container_selector=locked_container,
                                link_selector=locked_link_sel,
                            )

                    finally:
                        await list_ctx.close()

                    # ── Stop conditions ──────────────────────────────────────
                    if not items_on_page:
                        consecutive_empty += 1
                        logger.warning(f"   ⚠️  Empty page ({consecutive_empty}/2)")
                        if consecutive_empty >= 2:
                            logger.warning("   🛑 Stopping — 2 consecutive empty pages")
                            break
                        pages_done += 1
                        if pagination_state:
                            pagination_state.increment()
                        continue
                    consecutive_empty = 0

                    if stop_event.is_set():
                        break

                    # ── Duplicate detection (URL-based + content hash fallback) ─
                    new_item_urls = [it.get("_item_url", "") for it in items_on_page if it.get("_item_url")]
                    if page_num > 1:
                        if new_item_urls:
                            overlap = sum(1 for u in new_item_urls if u in seen_urls)
                            if overlap / max(len(new_item_urls), 1) > 0.8:
                                logger.warning("   ⚠️  >80% duplicate URLs — pagination loop, stopping")
                                break
                        else:
                            # No URLs available — use content hash dedup
                            new_hashes = [_item_hash({k: v for k, v in it.items() if not k.startswith("_")}) for it in items_on_page]
                            overlap = sum(1 for h in new_hashes if h and h in seen_hashes)
                            if overlap / max(len(new_hashes), 1) > 0.8:
                                logger.warning("   ⚠️  >80% duplicate content — pagination loop, stopping")
                                break
                    for u in new_item_urls:
                        seen_urls.add(u)

                    field_order = [f.get("name", "") for f in (depth_0_fields + depth_1_fields)]
                    new_clean = []

                    if depth_1_fields:
                        # ── Background Detail Extraction (Super Fast mode) ──
                        task = asyncio.create_task(self._extract_detail_pages(
                            browser, items_on_page, depth_1_fields, stop_event, pool,
                            delay_range=detail_delay_range,
                            base_url=start_url,
                            progress_callback=progress_callback,
                            all_results=all_results,
                            seen_hashes=seen_hashes,
                            total_target=max_items or len(all_results),
                            field_order=field_order,
                            depth_0_fields=depth_0_fields,
                            storage_state=storage_state,
                        ))
                        active_tasks.append(task)
                        # Reconcile later (skipped here as handled in task)

                            source_url = item.get("_detail_url") or item.get("_item_url") or ""
                            if source_url: clean["Source URL"] = source_url
                            
                            normalize_record_fields(clean, field_order)
                            clean = order_fields_in_result(clean, field_order)
                            h = _item_hash(clean)

                            # ── QUALITY FILTER ──
                            # If we have depth-1 fields, ensure at least one is populated beyond junk/placeholders.
                            if depth_1_fields:
                                detail_values = [clean.get(f["name"]) for f in depth_1_fields]
                                has_real_detail = any(v and str(v).strip() not in ("", "—", "None", "null") for v in detail_values)
                                if not has_real_detail:
                                    continue

                            if h and h not in seen_hashes:
                                seen_hashes.add(h)
                                all_results.append(clean)
                                new_clean.append(clean)
                    else:
                        # Depth-0 only mode: emit results immediately
                        new_results = []
                        for item in items_on_page:
                            if max_items > 0 and len(all_results) >= max_items:
                                break
                            clean = {k: v for k, v in item.items() if not k.startswith("_")}
                            source_url = item.get("_item_url") or ""
                            if source_url: clean["Source URL"] = source_url
                            
                            normalize_record_fields(clean, field_order)
                            clean = order_fields_in_result(clean, field_order)
                            h = _item_hash(clean)
                            if h and h in seen_hashes: continue
                            seen_hashes.add(h)
                            all_results.append(clean)
                            new_results.append(clean)
                            
                            if progress_callback:
                                try:
                                    progress_callback(len(all_results), max_items or len(all_results), [clean])
                                except Exception: pass
                        
                        logger.info(f"   ✅ Page {page_num} → +{len(new_results)} items (total: {len(all_results)})")

                    # Persist progress (just page/URL tracking, internal data updated by workers)
                    if state:
                        job_state_manager.update_progress(
                            state,
                            current_page=page_num + 1,
                            visited_url=current_url,
                        )

                    pages_done += 1
                    if pagination_state:
                        pagination_state.increment()

                # Wait for all background detail tasks to complete
                if active_tasks:
                    logger.info(f"   ⏳ Waiting for {len(active_tasks)} detail extraction batches to complete...")
                    await asyncio.gather(*active_tasks, return_exceptions=True)

        finally:
            # Browser instance is pooled by BrowserManager; context/page cleanup
            # happens per request above.
            pass

        elapsed = time.time() - start_time

        # Mark job complete (unless stopped)
        final_status = "completed" if not stop_event.is_set() else "stopped"
        if state:
            job_state_manager.update_progress(state, status=final_status)

        logger.info(f"\n✅ Scraping {final_status}: {len(all_results)} items in {elapsed:.1f}s ({pages_done} pages)")
        return {
            "success": True,
            "data": all_results,
            "total_items": len(all_results),
            "pages_processed": pages_done,
            "execution_time": elapsed,
            "strategy": "multi_depth_engine_v3",
            "status": final_status
        }

    # ── List page extraction ──────────────────────────────────────────────────

    async def _extract_list_page(
        self, page_obj: Page, base_url: str, depth_0_fields: List[Dict],
        locked_container: Optional[str], locked_link_sel: str,
        max_items: int = 500,
        detail_url_example: Optional[str] = None,
        page: Page = None,
    ) -> Tuple[List[Dict], Optional[str], str]:
        """
        Extract items from list page.
        Uses structural URL matching first, then container matching.
        Returns (items, locked_container, locked_link_sel).
        """
        # page_obj is the Playwright Page for extraction
        _page = page or page_obj
        structural_links: List[str] = []
        container_els = []

        # Strategy 0: URL structure match — primary strategy for multi-depth
        if detail_url_example:
            try:
                links = await self._find_links_by_structure(_page, detail_url_example, max_items)
                if links:
                    validated = await validate_links_by_structure(links, detail_url_example)
                    structural_links = validated or links
                    logger.info(
                        f"   ✅ URL-structure match found {len(links)} links (validated {len(structural_links)})"
                    )
            except Exception as e:
                logger.warning(f"   ⚠️ Structural link matching failed: {e}")

        # Try container detection for depth-0 field extraction
        if not locked_container:
            detected_sel, detected_els = await _auto_detect_container(_page)
            if detected_sel:
                locked_container = detected_sel
                container_els = detected_els
                logger.info(f"   🔍 Auto-detected container '{detected_sel[:50]}' → {len(container_els)} elements (now locked)")
        else:
            container_els = await _query_all(_page, locked_container)
            logger.info(f"   🔒 Using locked container '{locked_container[:50]}' → {len(container_els)} elements")

        # ── PRIMARY PATH: (disabled) structural-links ordering causes misalignment for strict user selectors
        # we always prefer container-order extraction to ensure fields stay aligned.
        # if structural_links:

        # ── FALLBACK: Container-based extraction (no structural links) ───────
        if not container_els and not structural_links:
            logger.warning("   ⚠️ No containers or structural links found on list page")
            return [], locked_container, locked_link_sel

        container_els = container_els[:max_items]
        results: List[Dict] = []

        # Try to discover valid detail URLs so we can pick the correct <a>
        # inside each container (same fix as parallel scraper + preview).
        # reuse structural links found earlier to pick the correct <a>
        # inside each container (improves speed by avoiding redundant structure matching).
        fallback_item_links: List[str] = structural_links or []
        if not fallback_item_links and detail_url_example:
            try:
                fb_links = await self._find_links_by_structure(_page, detail_url_example, max_items * 2)
                if fb_links:
                    fallback_item_links = fb_links
            except Exception:
                pass
        fallback_valid_norms: Set[str] = {
            u.split('?')[0].rstrip('/') for u in fallback_item_links
        }

        # Build container_by_url for fallback path too
        fb_container_by_url: Dict[str, Any] = {}
        fb_container_order: List[Tuple[Any, str, bool]] = []
        for el in container_els:
            el_best_url: Optional[str] = None
            has_valid = False
            try:
                # A) locked_link_sel
                href = await _get_item_href(el, locked_link_sel, base_url)
                if href:
                    norm = href.split('?')[0].rstrip('/')
                    if norm not in fb_container_by_url:
                        fb_container_by_url[norm] = el
                    if norm in fallback_valid_norms:
                        el_best_url = href
                        has_valid = True

                # B) Index all <a> tags
                all_links = await el.query_selector_all("a[href]")
                for a_el in all_links[:20]:
                    try:
                        h = await a_el.get_attribute("href")
                        if not h or h.startswith("#") or h.startswith("javascript:") or len(h) < 5:
                            continue
                        full = await abs_href(h, base_url)
                        norm = full.split('?')[0].rstrip('/')
                        if norm not in fb_container_by_url:
                            fb_container_by_url[norm] = el
                        if not el_best_url and norm in fallback_valid_norms:
                            el_best_url = full
                        if norm in fallback_valid_norms:
                            has_valid = True
                    except Exception:
                        continue

                # C) Fallback to first valid <a>
                if not el_best_url:
                    href = await _get_item_href(el, locked_link_sel, base_url)
                    if href and _is_candidate_detail_link(href, base_url):
                        el_best_url = href
            except Exception:
                pass
            fb_container_order.append((el, el_best_url or "", has_valid))

        # If we have valid detail norms AND URL-based matching works, use it
        if fallback_item_links and fallback_valid_norms:
            # Match discovered links to detected containers
            url_matched = sum(1 for u in fallback_item_links[:max_items]
                              if fb_container_by_url.get(u.split('?')[0].rstrip('/')))
            
            # ACCURACY FIX: If we have strong structural links, use them even if container mapping
            # is weak (since auto-detected containers might be too granular).
            # Threshold lowered from 0.5 to 0.1.
            use_structural = (
                url_matched >= len(fallback_item_links[:max_items]) * 0.1 or 
                (not container_els and fallback_item_links) or
                (len(container_els) > len(fallback_item_links) * 4) # Likely junk containers
            )
            
            if use_structural:
                # URL-based iteration (primary path for multi-depth)
                for href in fallback_item_links[:max_items]:
                    row: Dict[str, Any] = {}
                    norm_href = href.split('?')[0].rstrip('/')
                    matched_el = fb_container_by_url.get(norm_href)
                    for field in depth_0_fields:
                        name = field.get("name", "")
                        sel = field.get("selector", "")
                        attr = field.get("attribute", "text")
                        sel_type = field.get("selector_type", "xpath")
                        if not sel:
                            row[name] = None
                            continue
                        val = None
                        if matched_el:
                            rel_sel = _make_relative(sel)
                            try:
                                child = await _query_one(matched_el, rel_sel, sel_type)
                                if child is None and sel != rel_sel:
                                    child = await _query_one(matched_el, sel, sel_type)
                                val = await _get_text(child, attr, page=_page, field_name=name)
                            except Exception:
                                pass
                        if (not val or is_suspicious_name_value(str(val))) and is_name_field_name(name):
                             slug_val = _name_from_url(href)
                             if slug_val and not is_suspicious_name_value(slug_val):
                                 val = slug_val
                             else:
                                 val = None
                        
                        # Phone Reveal Fallback for List Page (only if no detail pages are planned)
                        if not depth_1_fields and any(kw in name.lower() for kw in ("phone", "mobile", "tel", "contact", "number")):
                            if val and is_suspicious_phone_value(str(val)) and matched_el:
                                revealed = await _reveal_phone(_page, target_el=matched_el)
                                if revealed and not is_suspicious_phone_value(str(revealed)):
                                    val = revealed
                                    logger.info(f"   📞 Inline list-reveal for '{name}': {val[:20]}")

                        row[name] = val
                    row["_item_url"] = href
                    if any(v for k, v in row.items() if not k.startswith("_")) or href:
                        results.append(row)
                return results, locked_container, locked_link_sel

        # Container-order iteration with valid_detail_norms preference
        has_any_valid = any(flag for _, _, flag in fb_container_order)
        seen_norm_fb: Set[str] = set()
        for el, el_url, has_valid in fb_container_order:
            if len(results) >= max_items:
                break
            # Skip non-listing containers when we have valid ones
            if fallback_valid_norms and has_any_valid and not has_valid:
                continue

            row: Dict[str, Any] = {}
            for field in depth_0_fields:
                name = field.get("name", "")
                sel = field.get("selector", "")
                attr = field.get("attribute", "text")
                sel_type = field.get("selector_type", "xpath")
                if not sel:
                    row[name] = None
                    continue
                rel_sel = _make_relative(sel)
                try:
                    child = await _query_one(el, rel_sel, sel_type)
                    if child is None and sel != rel_sel:
                        child = await _query_one(el, sel, sel_type)
                    val = await _get_text(child, attr, page=_page, field_name=name)
                    
                    # Phone Reveal Fallback for List Page (only if no detail pages are planned)
                    if not depth_1_fields and any(kw in name.lower() for kw in ("phone", "mobile", "tel", "contact", "number")):
                        if val and is_suspicious_phone_value(str(val)):
                            # Use child (button) or container
                            revealed = await _reveal_phone(_page, target_el=child or el)
                            if revealed and not is_suspicious_phone_value(str(revealed)):
                                val = revealed
                                logger.info(f"   📞 Inline list-reveal for '{name}': {val[:20]}")
                    
                    row[name] = val
                except Exception:
                    row[name] = None

            href = el_url
            # In list-only mode we still want the href so that Source URL is
            # available even though we won't navigate to details later. Previously
            # we wiped out any links that failed the _is_candidate_detail_link
            # check which meant plain listing pages produced no URLs at all.
            if href and depth_1_fields and not _is_candidate_detail_link(href, base_url):
                # only drop the link when we actually care about detail pages
                href = ""
            
            # Dedup
            if href:
                norm = href.split('?')[0].rstrip('/')
                if norm in seen_norm_fb:
                    continue
                seen_norm_fb.add(norm)
            row["_item_url"] = href
            if href:
                row["Source URL"] = href

            # Name fallback from URL slug when list selector misses.
            if href:
                fallback_name = _name_from_url(href)
                if fallback_name and not is_suspicious_name_value(fallback_name):
                    for field in depth_0_fields:
                        name = field.get("name", "")
                        if not is_name_field_name(name):
                            continue
                        existing = row.get(name)
                        if not existing or is_suspicious_name_value(str(existing)):
                            row[name] = fallback_name
                elif href:
                    # if the href-based slug is junk and we already have a value that is
                    # suspicious, clear it rather than letting bogus data persist
                    for field in depth_0_fields:
                        name = field.get("name", "")
                        if is_name_field_name(name) and row.get(name) and is_suspicious_name_value(str(row.get(name))):
                            row[name] = None

            # Keep rows with a discovered item URL so depth-1 fields can still
            # be extracted even if depth-0 selector is sparse.
            if any(v for k, v in row.items() if not k.startswith("_")) or row.get("_item_url"):
                results.append(row)

        # If container-relative extraction failed to produce rows, fallback to
        # strict candidate-link harvesting from page anchors.
        if not results:
            logger.info("   ↩️  Fallback: harvesting candidate detail links from page anchors")
            seen_norm: Set[str] = set()
            try:
                anchors = await _page.query_selector_all("a[href]")
            except Exception:
                anchors = []

            for a_el in anchors[:1500]:
                if len(results) >= max_items:
                    break
                try:
                    href = await a_el.get_attribute("href")
                except Exception:
                    href = None
                if not href or not _is_candidate_detail_link(href, base_url):
                    continue

                full = await abs_href(href, base_url)
                norm = full.split("?")[0].rstrip("/")
                if not norm or norm in seen_norm:
                    continue
                seen_norm.add(norm)

                row = {f.get("name", ""): None for f in depth_0_fields}
                row["_item_url"] = full
                if full:
                    row["Source URL"] = full

                fallback_name = _name_from_url(full)
                if fallback_name and not is_suspicious_name_value(fallback_name):
                    for field in depth_0_fields:
                        name = field.get("name", "")
                        if is_name_field_name(name):
                            row[name] = fallback_name
                else:
                    # clear suspicious names when fallback is not useful
                    for field in depth_0_fields:
                        name = field.get("name", "")
                        if is_name_field_name(name) and row.get(name) and is_suspicious_name_value(str(row.get(name))):
                            row[name] = None

                results.append(row)

        return results, locked_container, locked_link_sel

    async def _find_links_by_structure(self, page: Page, example_url: str, max_links: int = 100) -> List[str]:
        """Delegate to shared find_links_by_structure from scraping_utils."""
        return await find_links_by_structure(page, example_url, max_links)

    # ── Detail page extraction ────────────────────────────────────────────────

    async def _extract_detail_pages(
        self, browser: Browser, items: List[Dict], depth_1_fields: List[Dict],
        stop_event: asyncio.Event, pool: AdaptiveConcurrencyPool,
        delay_range: Tuple[float, float] = (0.05, 0.2),
        base_url: str = "",
        progress_callback: Optional[Callable[[int, int, List[Dict]], None]] = None,
        all_results: Optional[List[Dict]] = None,
        seen_hashes: Optional[Set[str]] = None,
        total_target: int = 0,
        field_order: Optional[List[str]] = None,
        depth_0_fields: Optional[List[Dict]] = None,
        storage_state: Optional[str] = None,
    ) -> None:
        """Extract detail page data with retry. Cancels immediately on stop_event."""

        # Context Pooling: rotate contexts for parallel mode (concurrency > 1) to avoid detection
        # Standard mode stays at 1 context for maximum stability.
        num_contexts = 3 if self.concurrency > 1 else 1
        contexts = [await create_stealth_context(browser, storage_state=storage_state) for _ in range(num_contexts)]
        
        live_emit_lock = asyncio.Lock()
        live_seen_hashes: Set[str] = set()
        live_count = 0

        async def _do_one(item: Dict, idx: int) -> None:
            nonlocal live_count
            if stop_event.is_set():
                return
            href = item.get("_item_url", "")
            if not href:
                return

            await pool.acquire()
            try:
                if stop_event.is_set(): return
                retries = 2
                for attempt in range(retries):
                    detail_page = None
                    try:
                        # Select context from pool to rotate fingerprints
                        detail_page = await contexts[idx % len(contexts)].new_page()
                        await apply_page_stealth(detail_page)

                        nm = NavigationManager(href)
                        success = await nm.navigate(detail_page, href, is_first_page=True)
                        if not success:
                            # 🚨 DETECTION RECOVERY: If blocked, burn this context and get a fresh identity
                            anomaly = await detect_page_anomaly(detail_page)
                            if anomaly in ("captcha", "403"):
                                logger.warning(f"   🛑 Identity Blocked ({anomaly})! Detail extraction for this item will be retried.")
                                # We no longer close contexts mid-batch to avoid 'Connection closed' errors
                                # for concurrent tasks. Next attempt will naturally use another context.
                            
                            raise Exception(f"Navigation failed: {anomaly or 'unknown anomaly'}")

                        if stop_event.is_set(): return

                        await asyncio.sleep(random.uniform(*delay_range))
                        await _close_popups(detail_page)

                        # Fast hydration
                        await _hydrate_dynamic(
                            detail_page,
                            use_wheel=False,
                            scroll_steps=3,
                            scroll_wait=0.4,
                        )

                        if stop_event.is_set(): return

                        # Cache phone reveal result per detail page (call once, reuse)
                        _phone_revealed: Optional[str] = None
                        _phone_reveal_tried = False

                        async def _get_revealed_phone() -> Optional[str]:
                            nonlocal _phone_revealed, _phone_reveal_tried
                            if _phone_reveal_tried:
                                return _phone_revealed
                            _phone_reveal_tried = True
                            _phone_revealed = await _reveal_phone(detail_page, base_url or href)
                            if _phone_revealed and not PHONE_RE.search(str(_phone_revealed)):
                                _phone_revealed = None
                            return _phone_revealed

                        for field in depth_1_fields:
                            if stop_event.is_set(): return
                            name = field.get("name", "")
                            sel = field.get("selector", "")
                            attr = field.get("attribute", "text")
                            sel_type = field.get("selector_type", "xpath")
                            if not sel:
                                item.setdefault(name, None)
                                continue
                            el = await query_one(detail_page, sel, sel_type)
                            val = await get_text(el, attr, page=detail_page, field_name=name)

                            # Coordinates/WhatsApp fallback: page-wide scan doesn't need element
                            if not val and (attr in ("coordinates_url", "whatsapp_url") or "whatsapp" in name.lower()):
                                val = await extract_value(detail_page, None, "whatsapp_url" if "whatsapp" in name.lower() and not val else attr, name)

                            # Phone handling — simplified to match standard engine patterns
                            is_phone = any(kw in name.lower() for kw in ("phone", "mobile", "tel", "contact", "number"))
                            if is_phone:
                                # Prioritize cleaning existing value if it's junk
                                if val and (not PHONE_RE.search(str(val)) or is_suspicious_phone_value(str(val))):
                                    val = None

                                # Fallback: Reveal (Standard Scrapping Fix)
                                if not val:
                                    revealed = await _get_revealed_phone()
                                    if revealed and not is_suspicious_phone_value(str(revealed)):
                                        val = revealed
                                        logger.info(f"   📞 Phone revealed for '{name}': {val[:20]}")

                            # Address fallback
                            is_address = any(kw in name.lower() for kw in ("address", "location", "place"))
                            if is_address and (not val or len(str(val)) < 15):
                                # Strategy A: Domain-specific selectors
                                for addr_sel in get_address_selectors(base_url or href):
                                    try:
                                        addr_el = await detail_page.query_selector(addr_sel)
                                        if addr_el:
                                            addr_val = await extract_value(detail_page, addr_el, "text", name)
                                            if addr_val and len(addr_val) > 15:
                                                val = addr_val
                                                break
                                    except Exception:
                                        pass

                                # Strategy B: Page-wide structured data / schema.org
                                if not val or len(str(val)) < 15:
                                    try:
                                        page_addr = await detail_page.evaluate(r"""() => {
                                            // 1. Schema.org / JSON-LD
                                            const scripts = document.querySelectorAll('script[type="application/ld+json"]');
                                            for (const s of scripts) {
                                                try {
                                                    const data = JSON.parse(s.textContent);
                                                    const items = Array.isArray(data) ? data : [data];
                                                    for (const item of items) {
                                                        const addr = item.address || item.location?.address;
                                                        if (addr) {
                                                            if (typeof addr === 'string' && addr.length > 10) return addr;
                                                            const parts = [addr.streetAddress, addr.addressLocality,
                                                                           addr.addressRegion, addr.postalCode].filter(Boolean);
                                                            if (parts.length >= 2) return parts.join(', ');
                                                        }
                                                    }
                                                } catch(e) {}
                                            }

                                            // 2. Microdata itemprop
                                            const streetEl = document.querySelector('[itemprop="streetAddress"]');
                                            const localEl = document.querySelector('[itemprop="addressLocality"]');
                                            if (streetEl) {
                                                let full = streetEl.textContent.trim();
                                                if (localEl) full += ', ' + localEl.textContent.trim();
                                                const regionEl = document.querySelector('[itemprop="addressRegion"]');
                                                if (regionEl) full += ', ' + regionEl.textContent.trim();
                                                const postalEl = document.querySelector('[itemprop="postalCode"]');
                                                if (postalEl) full += ' ' + postalEl.textContent.trim();
                                                if (full.length > 10) return full;
                                            }

                                            // 3. Common address container classes (broad scan)
                                            const addrCandidates = document.querySelectorAll(
                                                '.address, .full-address, .addr, .adr, .location-info, ' +
                                                '[class*="address"], [class*="addr"], [class*="location"], ' +
                                                '.cont_fl_addr, .lng_add, .adr_address, .mntry, span.mre'
                                            );
                                            let bestAddr = '';
                                            for (const el of addrCandidates) {
                                                const txt = (el.innerText || el.textContent || '').trim();
                                                if (txt.length > 15 && txt.length > bestAddr.length && txt.length < 500) {
                                                    bestAddr = txt;
                                                }
                                            }
                                            if (bestAddr) return bestAddr;

                                            // 4. Text nodes with address patterns (pincode, near/opp)
                                            const walker = document.createTreeWalker(
                                                document.body, NodeFilter.SHOW_TEXT, null);
                                            let node;
                                            while (node = walker.nextNode()) {
                                                const t = node.textContent.trim();
                                                if (t.length > 20 && t.length < 300) {
                                                    if (/\d{6}/.test(t) || /Near |Opp |Beside |Behind /i.test(t)) {
                                                        if (t.includes(',') && t.split(/\s+/).length >= 4) return t;
                                                    }
                                                }
                                            }
                                            return null;
                                        }""")
                                        if page_addr and len(str(page_addr)) > 15:
                                            val = page_addr
                                            logger.info(f"📍 Address found via page-wide scan for '{name}': {str(val)[:60]}")
                                    except Exception as e:
                                        logger.debug(f"   Page-wide address scan failed: {e}")

                            item[name] = val

                        item["_detail_url"] = href

                        if progress_callback:
                            source_url = item.get("_detail_url") or item.get("_item_url") or ""
                            clean = {k: v for k, v in item.items() if not k.startswith("_")}
                            if source_url:
                                clean["Source URL"] = source_url

                            # ── Post-Extraction Healing & Recovery ──
                            for fname in (field_order or []):
                                low_fname = fname.lower()
                                current_val = clean.get(fname)
                                is_name = is_name_field_name(fname)
                                is_addr = any(k in low_fname for k in ("address", "location", "addr", "loc"))
                                
                                # 1. Check if we need to heal Name
                                if is_name:
                                    if not current_val or is_suspicious_name_value(str(current_val)):
                                        logger.info(f"   ⛑️  Attempting Deep Name Recovery for '{fname}'")
                                        healed_name = await detail_page.evaluate("""() => {
                                            const h1 = document.querySelector('h1');
                                            if (h1 && h1.innerText.trim().length > 2) return h1.innerText.trim();
                                            const jdTitle = document.querySelector('.jd-title, .fn, .company-name');
                                            if (jdTitle) return jdTitle.innerText.trim();
                                            return null;
                                        }""")
                                        
                                        if healed_name and len(healed_name) > 2:
                                            # Strip Justdial location noise
                                            preps = r'\s*(?:Opposite|Near|Next to|Behind|Beside|Nr|Bhd|Opp|Next To)\s*'
                                            name_parts = re.split(preps, healed_name, flags=re.IGNORECASE)
                                            if len(name_parts) > 1 and len(name_parts[0].strip()) > 3:
                                                healed_name = name_parts[0].strip()
                                            
                                            loc_clutter = r'\s+(?:Mumbai|Thane|Navi Mumbai|Maharashtra|Khar|Bandra|Andheri|Borivali|Malad|Kandivali|Dahisar|Goregaon|Jogeshwari|Vile Parle|Andheri East|Andheri West|Borivali East|Borivali West|Khar West|Khar East|Road|Station|Circle|Chowk|Naka|Bus Depot|Maharashtra\s*\d*|Pincode\s*\d*)\s*$'
                                            healed_name = re.sub(loc_clutter, '', healed_name, flags=re.IGNORECASE).strip()
                                            healed_name = re.sub(r'\s*-\s*[A-Z].*$', '', healed_name).strip()
                                            
                                            if healed_name:
                                                final_name = healed_name.title()
                                                clean[fname] = final_name
                                                item[fname] = final_name
                                                logger.info(f"   ✓ Name recovered: {final_name}")
                                        
                                        # URL fallback if still missing
                                        if not clean.get(fname) or is_suspicious_name_value(str(clean.get(fname))):
                                            fallback = _name_from_url(source_url)
                                            if fallback and not is_suspicious_name_value(fallback):
                                                clean[fname] = fallback
                                                item[fname] = fallback
                                                logger.info(f"   ✓ Name recovered from URL: {fallback}")

                                # 2. Check if we need to heal Address
                                elif is_addr:
                                    if not current_val or len(str(current_val)) < 10:
                                        logger.info(f"   ⛑️  Attempting Deep Address Recovery for '{fname}'")
                                        healed_addr = await detail_page.evaluate("""() => {
                                            const selectors = [
                                                '.jd_adr', '.address', '.full-address', 
                                                '[data-item*="address"]', '#address', 
                                                '.contact-info-address', '.adr-info'
                                            ];
                                            for (let sel of selectors) {
                                                const el = document.querySelector(sel);
                                                if (el && el.innerText.trim().length > 10) return el.innerText.trim();
                                            }
                                            // Fallback: look for pincode-like pattern in body text
                                            const bodyText = document.body.innerText;
                                            const pinMatch = bodyText.match(/.*\\d{6},?\\s*(Maharashtra|India)?.*/i);
                                            if (pinMatch) return pinMatch[0].trim();
                                            return null;
                                        }""")
                                        if healed_addr:
                                            clean[fname] = healed_addr
                                            item[fname] = healed_addr
                                            logger.info(f"   ✓ Address recovered: {healed_addr[:50]}...")
                                
                                # 3. Check if we need to heal Phone
                                elif any(kw in low_fname for kw in ("phone", "mobile", "tel", "contact", "number")):
                                    if not current_val or is_suspicious_phone_value(str(current_val)):
                                        logger.info(f"   ⛑️  Attempting Deep Phone Recovery for '{fname}'")
                                        healed_phone = await _get_revealed_phone()
                                        if healed_phone and not is_suspicious_phone_value(str(healed_phone)):
                                            clean[fname] = healed_phone
                                            item[fname] = healed_phone
                                            logger.info(f"   ✓ Phone recovered: {healed_phone}")

                            normalize_record_fields(clean, field_order or [])
                            clean = order_fields_in_result(clean, field_order or [])
                            h = _item_hash(clean)

                            async with live_emit_lock:
                                normalize_record_fields(clean, field_order or [])
                                clean = order_fields_in_result(clean, field_order or [])
                                h = _item_hash(clean)

                                # ── QUALITY FILTER ──
                                has_real_detail = True
                                if depth_1_fields:
                                    detail_values = [clean.get(f["name"]) for f in depth_1_fields]
                                    has_real_detail = any(v and str(v).strip() not in ("", "—", "None", "null") for v in detail_values)
                                    
                                if has_real_detail and h and h not in live_seen_hashes:
                                    live_seen_hashes.add(h)
                                    if seen_hashes is not None and h not in seen_hashes:
                                        seen_hashes.add(h)
                                        if all_results is not None:
                                            all_results.append(clean)
                                    
                                    live_count += 1
                                    current = (len(all_results) if all_results is not None else live_count)
                                    if progress_callback:
                                        try:
                                            progress_callback(current, total_target or current, [clean])
                                        except Exception: pass

                        item["_detail_processed"] = True
                        pool.record(True)
                        logger.info(f"   ✓ Item {idx+1}: {href[:60]}")
                        break  # Success, no retry needed

                    except Exception as exc:
                        if attempt < retries - 1:
                            logger.warning(f"   ⟳ Retry {attempt+1} item {idx+1}: {exc}")
                            await asyncio.sleep(0.75 * (attempt + 1))
                        else:
                            item["_detail_processed"] = True
                            pool.record(False)
                            logger.warning(f"   ✗ Item {idx+1} failed ({href[:50]}): {exc}")
                            for field in depth_1_fields:
                                item.setdefault(field.get("name", ""), None)
                    finally:
                        if detail_page:
                            try:
                                await detail_page.close()
                            except Exception:
                                pass
            finally:
                pool.release()

        # Create tasks that can be cancelled on stop
        tasks = []
        for i, item in enumerate(items):
            if stop_event.is_set():
                break
                
            # For strictly sequential mode (concurrency=1), await each item completion
            if self.concurrency <= 1:
                await _do_one(item, i)
                # Small pause between items to keep it human
                await asyncio.sleep(random.uniform(0.5, 1.5))
            else:
                # stagger task starts slightly in parallel mode to avoid burst detection
                await asyncio.sleep(random.uniform(0.05, 0.2))
                tasks.append(asyncio.create_task(_do_one(item, i)))
        detail_started = time.time()
        max_detail_window = max(90.0, min(300.0, (len(items) * 20.0) / max(pool.current, 1)))

        # Wait with cancellation support
        try:
            try:
                # Use asyncio.wait so we can check stop_event and cancel remaining
                pending = set(tasks)
                while pending:
                    if time.time() - detail_started > max_detail_window:
                        logger.warning(
                            f"   ⏱️ Detail extraction window exceeded ({max_detail_window:.0f}s); returning partial detail data"
                        )
                        for t in pending:
                            t.cancel()
                        await asyncio.gather(*pending, return_exceptions=True)
                        break
                    if stop_event.is_set():
                        # Cancel all remaining tasks immediately
                        for t in pending:
                            t.cancel()
                        # Wait briefly for cancellations to propagate
                        await asyncio.gather(*pending, return_exceptions=True)
                        break
                    done, pending = await asyncio.wait(
                        pending, timeout=1.0, return_when=asyncio.FIRST_COMPLETED
                    )
            except Exception:
                # Cancel any still-running tasks
                for t in tasks:
                    if not t.done():
                        t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            for ctx in contexts:
                try:
                    await ctx.close()
                except Exception:
                    pass


# ─────────────────────────────────────────────────────────────────────────────
# Public wrapper (called from main.py)
# ─────────────────────────────────────────────────────────────────────────────

async def run_multi_depth_scrape(
    start_url: str,
    fields: List[Dict],
    main_pattern: Optional[Dict],
    list_url: str,
    max_items: int = 200,
    max_pages: int = 20,
    concurrency: int = 10,
    progress_callback: Optional[Callable] = None,
    stop_event: Optional[asyncio.Event] = None,
    job_id: Optional[str] = None,
    resume: bool = False,
    detail_url_example: Optional[str] = None,
    preview_config: Optional[Dict] = None,
    field_order: Optional[List[str]] = None,
    storage_state: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Wrapper: splits fields by depth, applies domain profile, launches engine.
    Accepts optional preview_config (from preview handoff) and field_order.
    """
    depth_0: List[Dict] = []
    depth_1: List[Dict] = []
    list_base = list_url.split("?")[0].rstrip("/")

    for f in fields:
        d = f.get("depth")
        sel_url = f.get("selection_url", "")
        if d is None and sel_url:
            sel_base = sel_url.split("?")[0].rstrip("/")
            d = 0 if sel_base == list_base else 1
        if d is None:
            d = 0
        (depth_0 if d == 0 else depth_1).append(f)

    logger.info(f"\n🗂  Field split: depth_0={[f['name'] for f in depth_0]}, depth_1={[f['name'] for f in depth_1]}")

    # If caller didn't pass detail_url_example, infer from any depth-1 field's
    # selection_url (same source used during preview selection).
    if not detail_url_example:
        for f in depth_1:
            sel_url = (f.get("selection_url") or "").strip()
            if not sel_url:
                continue
            sel_base = sel_url.split("?")[0].rstrip("/")
            if sel_base and sel_base != list_base:
                detail_url_example = sel_url
                logger.info(f"   🔎 Inferred detail_url_example from field selection: {detail_url_example[:80]}")
                break

    # Apply preview_config handoff (container/link selectors from preview)
    if preview_config:
        if preview_config.get("locked_container") and not (main_pattern or {}).get("container"):
            main_pattern = main_pattern or {}
            main_pattern["container"] = preview_config["locked_container"]
        if preview_config.get("locked_link_sel") and (main_pattern or {}).get("link") in (None, "a"):
            main_pattern = main_pattern or {}
            main_pattern["link"] = preview_config["locked_link_sel"]
        if not detail_url_example and preview_config.get("detail_url_example"):
            detail_url_example = preview_config.get("detail_url_example")
        logger.info(f"   🔗 Preview config applied: container={preview_config.get('locked_container', 'N/A')[:50]}")

    # Apply domain profile concurrency cap
    profile = get_domain_profile(start_url)
    concurrency = min(concurrency, profile["workers"])
    logger.info(f"   🌐 Domain profile: workers={concurrency} | delay={profile['delay']} | scroll={profile['scroll_steps']}×{profile['scroll_wait']}s")

    engine = MultiDepthScrapeEngine(concurrency=concurrency)
    result = await engine.scrape(
        start_url=start_url,
        depth_0_fields=depth_0,
        depth_1_fields=depth_1,
        main_pattern=main_pattern,
        max_items=max_items,
        max_pages=max_pages,
        progress_callback=progress_callback,
        stop_event=stop_event,
        job_id=job_id,
        resume=resume,
        detail_url_example=detail_url_example,
        storage_state=storage_state,
    )

    # Apply field ordering if specified
    if field_order and result.get("data"):
        result["data"] = order_all_results(result["data"], field_order)

    return result
