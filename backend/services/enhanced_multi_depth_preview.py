"""

=================================================
Fixes three bugs that caused "Found 0 items on list page":

Bug 1 – main_pattern was never passed from main.py → service had no container
Bug 2 – _extract_list_items tried to find depth-1 selectors on the list page
Bug 3 – _find_detail_url used a[href] index which picked navigation links, not item links

When user selected fields on a DETAIL page (depth=1) and we know the LIST page:

Step 1: Load the list page
Step 2: Find item containers (from main_pattern if given, else auto-detect)
Step 3: Extract item link hrefs from those containers
Step 4: For each of the first N items → navigate to detail page → extract depth-1 fields
Step 5: Merge data and return
"""

import asyncio
import logging
import re
from typing import List, Dict, Any, Optional
from playwright.async_api import Page, Browser
from urllib.parse import urljoin, urlparse
import re as _re

# Must start with digit, contain a comma, and end with digit.
COORDS_RE = _re.compile(r'^-?\d+\.\d+,\s*-?\d+\.\d+$')

from services.browser_config import (
    navigate_with_retry, create_stealth_context, ScrapingSession,
)
from services.base_extractor import extract_value, extract_coords_from_url
from services.scraping_utils import is_name_field_name, is_suspicious_name_value, reveal_phone, is_suspicious_phone_value

logger = logging.getLogger(__name__)


class MultiDepthPreviewService:
    """
    Enhanced preview service for multi-depth scraping.

    Handles:
    - List page fields (depth 0)
    - Detail page fields (depth 1+)
    - Auto-detects item containers when main_pattern is missing
    - Extracts item links correctly
    - Merges data from all depths
    """

    @staticmethod
    async def preview_multi_depth(
        browser: Browser,
        list_url: str,
        fields_by_depth: Dict[int, List[Dict[str, Any]]],
        max_items: int = 3,
        detail_url_pattern: Optional[str] = None,  # kept for compat
        main_pattern: Optional[Dict[str, str]] = None,
        detail_url: Optional[str] = None,
        storage_state: Optional[str] = None,
        session: Optional[ScrapingSession] = None,
    ) -> Dict[str, Any]:
        """
        Preview data across multiple depth levels.

        ``session`` lets the caller hand us a context that a site already trusts
        (the attached Chrome's own profile).  Anti-bot sites serve an empty stub
        to any context they have not seen before, so borrowing beats creating.
        """
        owns_session = session is None
        if owns_session:
            context = await create_stealth_context(browser, storage_state=storage_state)
            session = ScrapingSession(browser, context, owns_browser=False,
                                      owns_context=True, attached=False)
        try:
            page = await session.new_page()

            # ── Step 1: ALWAYS load the ROOT LIST PAGE first ──────────────────────
            # CRITICAL FIX: Never start from detail page context
            logger.info(f"📄 Loading ROOT LIST page: {list_url}")
            logger.info(f"   ⚠️  CRITICAL: Always starting from root list page for preview")
            # Navigation with increased timeout for list pages
            timeout = 60000 if "justdial" in list_url.lower() else 45000
            await navigate_with_retry(page, list_url, timeout=timeout)
            await asyncio.sleep(0.5)
            await MultiDepthPreviewService._close_popups(page)
            
            # Verify we're on the list page
            current_url = page.url
            logger.info(f"   ✓ Loaded list page: {current_url[:60]}")

            # A "successful" navigation can still be an empty stub: anti-bot edges
            # answer with HTTP 200 and a body like "<HTML></HTML>".  Extracting from
            # that yields a table of blanks, which reads as a broken selector rather
            # than as the block it actually is - so detect it and say so.
            stub_error = await MultiDepthPreviewService._ensure_real_page(page, list_url)
            if stub_error:
                return {"items": [], "total_items": 0, "error": stub_error}
            
            # ── Step 1.5: DEEP HYDRATION for lazy-loaded content ──────────────────────
            # Only hibernate if needed, and do it faster
            logger.info(f"   🔄 Deep hydrating lazy content on list page...")
            await MultiDepthPreviewService._hydrate_lazy_content(page, fast=True)

            # CRITICAL FIX: Reorganize fields by their INDIVIDUAL _depth attribute
            # This handles the case where fields were selected at different depths
            depth_0_fields = []   # extracted from list page containers (item-scoped)
            depth_1_fields = []   # extracted from detail pages
            
            for depth, fields in fields_by_depth.items():
                for field in fields:
                    field_depth = field.get("_depth", depth)
                    if field_depth == 0:
                        depth_0_fields.append(field)
                    elif field_depth >= 1:
                        depth_1_fields.append(field)
            
            # Fallback: if no _depth attributes, use the original grouping
            if not depth_0_fields and not depth_1_fields:
                depth_0_fields = fields_by_depth.get(0, [])
                depth_1_fields = fields_by_depth.get(1, [])

            # Separate depth-0 fields by extraction mode:
            # container_scope="item"  → must be extracted per container element
            # container_scope="detail" or "page" → extracted from full page
            item_scoped_fields = [f for f in depth_0_fields if f.get("container_scope", "item") == "item"]
            page_scoped_fields = [f for f in depth_0_fields if f.get("container_scope", "item") != "item"]
            logger.info(f"   📋 item-scoped depth-0: {[f['name'] for f in item_scoped_fields]}")
            logger.info(f"   📋 page-scoped depth-0: {[f['name'] for f in page_scoped_fields]}")
            
            logger.info(f"   📋 Field distribution: depth_0={len(depth_0_fields)}, depth_1={len(depth_1_fields)}")
            for f in depth_0_fields:
                logger.info(f"      depth_0: {f.get('name', 'unknown')}")
            for f in depth_1_fields:
                logger.info(f"      depth_1: {f.get('name', 'unknown')}")

            if not depth_0_fields and not depth_1_fields:
                return {"items": [], "total_items": 0, "error": "No fields provided"}

            results = []
            cached_page_data: Dict[str, Any] = {}
            detail_url_example = detail_url or detail_url_pattern

            # ── Step 2: Find item links on LIST page ────────────────────────
            # CRITICAL: This must be done on the LIST page, not detail page
            item_links = await MultiDepthPreviewService._get_item_links(
                page,
                main_pattern=main_pattern,
                detail_url_example=detail_url or detail_url_pattern,
                max_items=max_items,
            )
            logger.info(f"Found {len(item_links)} item links on LIST page")

            if not item_links and not depth_0_fields:
                # Can't find items AND no list-level fields – bail out gracefully
                return {
                    "items": [],
                    "total_items": 0,
                    "error": (
                        "Could not detect item container on list page. "
                        "Please make sure the scraper recorded your navigation "
                        "click (click on an item card/row before selecting fields)."
                    ),
                }

            # ── Step 3: Extract depth-0 fields from list page ─────────────────
            # item_scoped_fields → must be extracted FROM each container element (relative query)
            # page_scoped_fields → extracted globally from the list page
            # This mirrors the real scrape loop exactly.

            # Fields whose depth-0 selectors turned out to be detail-only; filled in
            # below when we can tell.  Declared out here because the detail pass runs
            # for list pages with and without discoverable item links.
            fields_to_extract_from_detail = []

            if not item_links:
                # No item links found — try to do per-container extraction using XPath selectors
                # This handles list pages where users didn't navigate to a detail page
                if item_scoped_fields:
                    # Try to detect container from the first XPath selector
                    per_item_results = await MultiDepthPreviewService._extract_per_item_from_xpath(
                        page, item_scoped_fields, max_items
                    )
                    if per_item_results:
                        logger.info(f"  ✅ Per-item XPath extraction: {len(per_item_results)} items")
                        results.extend(per_item_results)
                    else:
                        # Final fallback: single-page global extraction
                        logger.warning(f"  ⚠️ Per-item extraction failed, falling back to global extraction")
                        item_data = await MultiDepthPreviewService._extract_single_page(page, depth_0_fields)
                        results.append(item_data)
                elif depth_0_fields:
                    item_data = await MultiDepthPreviewService._extract_single_page(page, depth_0_fields)
                    results.append(item_data)
            else:
                # Build href→container_element map for item-scoped extraction
                # Strategy: use main_pattern container if given, else auto-detect from the
                # depth-0 XPath selectors directly (each XPath match IS one item container)
                container_sel = (main_pattern or {}).get("container", "")
                items_els = []

                if container_sel:
                    # Use the explicit container selector from navigation recording
                    if container_sel.startswith("//") or container_sel.startswith("(//"):
                        items_els = await page.query_selector_all(f"xpath={container_sel}")
                    else:
                        items_els = await page.query_selector_all(container_sel)
                    logger.info(f"  📦 Container '{container_sel[:50]}' → {len(items_els)} elements")

                # CRITICAL: Fallback if container_sel was provided but returned 0 (e.g. selector stale or slightly different on this page)
                if not items_els:
                    if container_sel:
                        logger.warning(f"  ⚠️ Provided container '{container_sel}' returned 0 elements, trying auto-detect fallback...")
                    
                    # No main_pattern or it failed — auto-detect container by working UP from the
                    # first depth-0 XPath selector match to find the repeating parent
                    if item_scoped_fields:
                        first_field = item_scoped_fields[0]
                        first_sel = first_field.get("selector", "")
                        first_sel_type = first_field.get("selector_type", "xpath")
                        try:
                            first_els = await MultiDepthPreviewService._query_all(page, first_sel, first_sel_type)
                            if first_els:
                                # Walk UP from first match to find the repeating li/div card element
                                items_handle = await page.evaluate_handle("""(elements) => {
                                    if (!elements || elements.length === 0) return [];
                                    const sample = elements[0];
                                    // Walk up to find a repeating parent (li, article, div with siblings)
                                    let el = sample.parentElement;
                                    for (let depth = 0; depth < 6 && el; depth++) {
                                        const parent = el.parentElement;
                                        if (!parent) break;
                                        const siblings = Array.from(parent.children).filter(c =>
                                            c.tagName === el.tagName &&
                                            c.className === el.className
                                        );
                                        if (siblings.length >= 3) {
                                            // Found the repeating level - collect all siblings
                                            return siblings;
                                        }
                                        el = parent;
                                    }
                                    return [];
                                }""", first_els)
                                
                                # Convert handle to list of element handles
                                items_els = []
                                length = await items_handle.evaluate("arr => arr.length")
                                for i in range(length):
                                    el_handle = await items_handle.evaluate_handle(f"arr => arr[{i}]")
                                    items_els.append(el_handle.as_element())
                                
                                logger.info(f"  📦 Auto-detected container from XPath → {len(items_els)} elements")
                        except Exception as e:
                            logger.warning(f"  Auto-detect container failed: {e}")
                            items_els = []

                    # If auto-detect failed, try the page's auto-detect container method
                    if not items_els:
                        detected = await MultiDepthPreviewService._auto_detect_container(page)
                        if detected:
                            det_sel = detected.get("container", "")
                            if det_sel:
                                try:
                                    items_els = await page.query_selector_all(det_sel)
                                    logger.info(f"  📦 Fallback auto-detected '{det_sel}' → {len(items_els)} elements")
                                except Exception:
                                    pass

                # Sanity check: items_els MUST contain ElementHandles
                # This prevents 'str' object has no attribute 'query_selector_all' errors
                before_count = len(items_els)
                items_els = [el for el in items_els if hasattr(el, 'query_selector_all')]
                if len(items_els) < before_count:
                    logger.warning(f"  ⚠️ Filtered out {before_count - len(items_els)} non-element objects from items_els")

                link_to_element: Dict[str, Any] = {}
                for el in items_els:
                    try:
                        a_el = await el.query_selector("a[href]")
                        if a_el:
                            href_val = await a_el.get_attribute("href")
                            if href_val:
                                if href_val.startswith("/"):
                                    parsed_base = urlparse(list_url)
                                    href_val = f"{parsed_base.scheme}://{parsed_base.netloc}{href_val}"
                                elif not href_val.startswith("http"):
                                    href_val = urljoin(list_url, href_val)
                                href_key = href_val.split("?")[0].rstrip("/")
                                if href_key not in link_to_element:
                                    link_to_element[href_key] = el
                    except Exception:
                        continue
                logger.info(f"  📦 href→element map: {len(link_to_element)} entries")

                # ── CONTAINER-SCOPED EXTRACTION (v4) ──
                # KEY INSIGHT: Global XPath queries (e.g. //span[@class='name']) can match
                # elements in ads, promoted sections, or other parts of the page that are NOT
                # inside the item containers. Using global index (els[idx]) to pair with
                # containers causes misalignment.
                #
                # FIX: For each container, extract depth-0 fields WITHIN that container
                # using scoped/relative XPath queries. This guarantees Name[i] and URL[i]
                # come from the same DOM element.

                # Helper: convert absolute XPath to container-relative
                def _to_relative_selector(sel: str, sel_type: str) -> tuple:
                    """Convert //foo to .//foo for container-scoped queries."""
                    if sel_type == "xpath" or sel.startswith("//") or sel.startswith("(//"):
                        if sel.startswith("//"):
                            return ("." + sel, "xpath")
                        elif sel.startswith("(//"):
                            return ("(." + sel[1:], "xpath")
                    return (sel, sel_type)

                # Detect when depth-0 selectors DON'T work on list page at all
                need_detail_extraction = False
                fields_to_extract_from_detail = []
                if item_scoped_fields and item_links:
                    # Quick check: does the first depth-0 selector find ANY elements?
                    for field in item_scoped_fields:
                        fsel = field.get("selector", "")
                        fsel_type = field.get("selector_type", "xpath")
                        if fsel:
                            try:
                                test_els = await MultiDepthPreviewService._query_all(page, fsel, fsel_type)
                                if len(test_els) == 0:
                                    need_detail_extraction = True
                                    logger.warning(f"  ⚠️ depth-0 selector '{fsel[:40]}' found 0 elements → moving to detail extraction")
                                    break
                            except Exception:
                                need_detail_extraction = True
                                break
                
                if need_detail_extraction and item_links:
                    fields_to_extract_from_detail = item_scoped_fields.copy()
                    item_scoped_fields = []
                    logger.info(f"  🔄 Moved {len(fields_to_extract_from_detail)} fields to detail page extraction")

                # Pre-build a set of valid item_links for quick lookup
                item_links_set = set()
                for link in item_links:
                    item_links_set.add(link.split("?")[0].rstrip("/").lower())

                # Determine row count from containers
                anchor_count = 0
                if items_els:
                    anchor_count = len(items_els)
                else:
                    anchor_count = len(item_links)
                
                anchor_count = min(anchor_count, max_items)
                logger.info(f"  🏁 Building {anchor_count} preview rows using CONTAINER-SCOPED strategy")

                # Track used URLs to avoid duplicates
                used_item_links: set = set()

                for idx in range(anchor_count):
                    item_data: Dict[str, Any] = {}
                    container_el = items_els[idx] if (items_els and idx < len(items_els)) else None
                    
                    # ── 1. FIND THE DETAIL URL FIRST (from this container) ──
                    href = None
                    if container_el and hasattr(container_el, 'query_selector_all'):
                        valid_links = []
                        try:
                            all_a = await container_el.query_selector_all("a[href]")
                            for a in all_a:
                                h = await a.get_attribute("href")
                                if h and not h.startswith("#") and len(h) > 5:
                                    h_full = urljoin(list_url, h)
                                    h_norm = h_full.split("?")[0].rstrip("/").lower()
                                    if h_norm in item_links_set:
                                        valid_links.append(h_full)
                                    elif detail_url_example:
                                        validated = await MultiDepthPreviewService._validate_links_by_structure(page, [h_full], detail_url_example)
                                        if validated:
                                            valid_links.append(h_full)
                        except Exception as e:
                            logger.warning(f"  ⚠️ Container {idx} link scan failed: {e}")
                        
                        if valid_links:
                            for vl in valid_links:
                                vl_norm = vl.split("?")[0].rstrip("/").lower()
                                if vl_norm not in used_item_links:
                                    href = vl
                                    used_item_links.add(vl_norm)
                                    break
                            # If every link here already belongs to an earlier row the
                            # containers overlap.  Claiming one anyway would staple another
                            # listing's phone and address onto this name, so leave the row
                            # without a detail URL and let the list-page fields stand alone.

                        if not href:
                            try:
                                # Fallback 1: Ancestor <a> tag
                                ancestor_href = await container_el.evaluate("el => el.closest('a[href]')?.href")
                                if ancestor_href:
                                    h_full = urljoin(list_url, ancestor_href)
                                    if h_full.split("?")[0].rstrip("/").lower() not in used_item_links:
                                        href = h_full
                                        used_item_links.add(href.split("?")[0].rstrip("/").lower())
                                if not href:
                                    # Fallback 2: Ancestor container's first <a> tag
                                    parent_link = await container_el.evaluate("el => el.closest('li, article, .resultbox, .card, [class*=\"item\"], [class*=\"card\"]')?.querySelector('a[href]')?.href")
                                    if parent_link:
                                        h_full = urljoin(list_url, parent_link)
                                        if h_full.split("?")[0].rstrip("/").lower() not in used_item_links:
                                            href = h_full
                                            used_item_links.add(href.split("?")[0].rstrip("/").lower())
                            except Exception:
                                pass

                    # ── 1.5. LINK-BASED FALLBACK (only when this row has no container) ──
                    # item_links is a page-wide list whose order need not line up with
                    # the detected containers, so indexing into it for a row that DOES
                    # have a container pairs that row's name with a different listing's
                    # detail page.  Rows built purely from links are safe - they are the
                    # same list, in the same order.
                    if not href and not container_el and item_links and idx < len(item_links):
                        link_val = item_links[idx]
                        link_norm = link_val.split("?")[0].rstrip("/").lower()
                        if link_norm not in used_item_links:
                            href = link_val
                            used_item_links.add(link_norm)
                        else:
                            for l in item_links:
                                l_norm = l.split("?")[0].rstrip("/").lower()
                                if l_norm not in used_item_links:
                                    href = l
                                    used_item_links.add(l_norm)
                                    break
                    
                    if not href:
                        if item_scoped_fields:
                            # We still want to include this row for listing-only previews;
                            # just record an empty URL so downstream code can populate
                            # 'Source URL' as None/empty.
                            item_data["_item_url"] = ""
                            item_data["Source URL"] = ""
                            logger.info(f"  🔗 Row {idx}: (no href)")
                        else:
                            logger.info(f"  ⏭️ Row {idx}: No valid detail URL in container, skipping")
                            continue
                    else:
                        item_data["_item_url"] = href
                        item_data["Source URL"] = href
                        logger.info(f"  🔗 Row {idx}: {href[:70]}...")

                    # ── 2. Extract depth-0 fields FROM WITHIN this container ──
                    if item_scoped_fields and container_el:
                        for field in item_scoped_fields:
                            fname = field.get("name", "")
                            attribute = field.get("attribute", "text")
                            fsel = field.get("selector", "")
                            fsel_type = field.get("selector_type", "xpath")
                            
                            if not fsel:
                                item_data[fname] = None
                                continue
                            
                            rel_sel, rel_type = _to_relative_selector(fsel, fsel_type)
                            try:
                                if rel_type == "xpath":
                                    el = await container_el.query_selector(f"xpath={rel_sel}")
                                else:
                                    el = await container_el.query_selector(rel_sel)
                                
                                if el:
                                    val = await extract_value(page, el, attribute, fname)
                                    item_data[fname] = val
                                    logger.info(f"    ✓ '{fname}' (container-scoped): {str(val)[:50]}")
                                else:
                                    # Fallback: try common name/title selectors inside container
                                    if any(k in fname.lower() for k in ("name", "title", "company")):
                                        name_fallback_selectors = [".lng_cont_name", "[id^='listing_name']", ".listing-name", "h2", "h3", ".name", ".title"]
                                        for nfs in name_fallback_selectors:
                                            fb_el = await container_el.query_selector(nfs)
                                            if fb_el:
                                                val = await extract_value(page, fb_el, "text", fname)
                                                if val and len(str(val)) > 2:
                                                    item_data[fname] = val
                                                    logger.info(f"    ✓ '{fname}' found via LOCAL fallback '{nfs}': {str(val)[:50]}")
                                                    break
                                    
                                    if fname not in item_data or not item_data[fname]:
                                        item_data[fname] = None
                                        logger.warning(f"    ✗ '{fname}': selector found nothing in container {idx}")
                            except Exception as e:
                                item_data[fname] = None
                                logger.warning(f"    ✗ '{fname}' extraction error: {e}")

                        # ── 2b. Name fallback from URL slug ──
                        for fname in item_data:
                            if any(k in fname.lower() for k in ("name", "title", "company")) and not item_data[fname]:
                                slug_name = MultiDepthPreviewService._name_from_url(href)
                                if slug_name:
                                    item_data[fname] = slug_name
                                    logger.info(f"    💡 Inferred '{fname}' from URL: '{slug_name}'")

                    # ── 3. Extract page-scoped (depth-0) global fields ──
                    if page_scoped_fields:
                        for field in page_scoped_fields:
                            fname = field.get("name", "")
                            is_per_item_type = any(k in fname.lower() for k in ("price", "rating", "review", "name", "title", "address", "phone"))
                            
                            val = None
                            if container_el and is_per_item_type:
                                try:
                                    val = await MultiDepthPreviewService._extract_from_element(page, container_el, [field])
                                    if val and val.get(fname):
                                        item_data[fname] = val[fname]
                                        continue
                                except Exception:
                                    pass
                            
                            if fname not in cached_page_data:
                                extracted_page = await MultiDepthPreviewService._extract_single_page(page, [field])
                                cached_page_data[fname] = extracted_page.get(fname)
                            
                            item_data[fname] = cached_page_data.get(fname)

                    results.append(item_data)

            # ── 4. Extract detail page fields in PARALLEL (Superfast Mode) ──
            # Identify rows that need detail extraction
            detail_tasks = []
            # Concurrency limit for detail page previews (set to 10)
            semaphore = asyncio.Semaphore(10)

            async def _scrape_detail_task(idx: int, item_rec: dict):
                async with semaphore:
                    href = item_rec.get("_item_url")
                    if not href or not (fields_to_extract_from_detail or depth_1_fields):
                        return

                    detail_url_full = href
                    if detail_url_full.startswith("/"):
                        parsed = urlparse(list_url)
                        detail_url_full = f"{parsed.scheme}://{parsed.netloc}{detail_url_full}"
                            
                    logger.info(f"  → Item {idx+1}: Parallel navigation to {detail_url_full[:70]}...")
                    # Use same context for preview to save startup time
                    detail_page = await session.new_page()
                    try:
                        # Faster navigation settings for preview
                        # Try navigating to detail page with high timeout & 'commit' strategy for heavy sites
                        detail_timeout = 60000 if "justdial" in detail_url_full.lower() else 45000
                        wait_strategy = "commit" if "justdial" in detail_url_full.lower() else "domcontentloaded"
                        await navigate_with_retry(detail_page, detail_url_full, wait_until=wait_strategy, timeout=detail_timeout)
                        await asyncio.sleep(0.3)
                        await MultiDepthPreviewService._close_popups(detail_page)
                            
                        logger.info(f"     🔄 Item {idx+1}: Hydrating...")
                        await MultiDepthPreviewService._hydrate_lazy_content(detail_page, fast=True)

                        # 4a. Detail fallback (for lists that failed extraction)
                        if fields_to_extract_from_detail:
                            detail_data_fallback = await MultiDepthPreviewService._extract_single_page(
                                detail_page, fields_to_extract_from_detail
                            )
                            for key, val in detail_data_fallback.items():
                                if val is not None:
                                    item_rec[key] = val

                        # 4b. Explicit depth-1 fields
                        if depth_1_fields:
                            detail_data = await MultiDepthPreviewService._extract_single_page(
                                detail_page, depth_1_fields
                            )
                            logger.info(f"     📊 Item {idx+1} data: {detail_data}")

                            # ── SELF-HEALING: Check for suspicious static values ──
                            for field in depth_1_fields:
                                fname = field.get("name", "")
                                val = detail_data.get(fname)
                                    
                                is_suspicious = False
                                if isinstance(val, str):
                                    val_str = val.strip()
                                    if len(val_str) < 30 and len(val_str) > 2:
                                        if "address" in fname.lower() and (len(val_str) < 15 or "," not in val_str):
                                            is_suspicious = True
                                        elif "phone" in fname.lower() and not any(c.isdigit() for c in val_str):
                                            is_suspicious = True
                                    
                                if is_suspicious:
                                    logger.info(f"     🔧 Item {idx+1}: Repairing suspicious '{fname}'...")
                                    try:
                                        repaired_val = await MultiDepthPreviewService._attempt_smart_repair(detail_page, field, val)
                                        if repaired_val and repaired_val != val:
                                            detail_data[fname] = repaired_val
                                    except Exception:
                                        pass

                            for key, val in detail_data.items():
                                if val is not None and (not isinstance(val, str) or val.strip()):
                                    item_rec[key] = val

                            # ── DEEP NAME HEALING ──
                            # If the name extracted so far is suspicious (obfuscated '022Pxx22...'),
                            # attempt to heal it from the detail page (H1 is the most reliable).
                            for fname in item_rec.keys():
                                if not is_name_field_name(fname):
                                    continue
                                    
                                # If name is missing or looks like an ID/mask
                                current_val = item_rec.get(fname)
                                if not current_val or is_suspicious_name_value(str(current_val)):
                                    logger.info(f"     🔧 Item {idx+1}: Attempting Deep Name Healing for '{fname}'...")
                                    try:
                                        # H1 is usually the clean business name; .jd-title/company-name are backups
                                        healed_name = await detail_page.evaluate("""() => {
                                            const h1 = document.querySelector('h1');
                                            if (h1 && h1.innerText.trim().length > 2) return h1.innerText.trim();
                                            const jdTitle = document.querySelector('.jd-title, .fn, .company-name, [class*="company_name"]');
                                            if (jdTitle) return jdTitle.innerText.trim();
                                            return null;
                                        }""")
                                            
                                        if healed_name and not is_suspicious_name_value(healed_name):
                                            # Strip common location noise often appended to Justdial titles
                                            healed_name = re.sub(
                                                r'\s+(?:Near|Opp|Beside|Behind|Next To|Opposite|Ahead Of|Inside|At|In)\s+.*$', 
                                                '', healed_name, flags=re.IGNORECASE
                                            ).strip()
                                            # Also strip city names if stuck at the end
                                            healed_name = re.sub(r'\s+(?:Mumbai|Thane|Navi Mumbai|Maharashtra|India)\s*$', '', healed_name, flags=re.IGNORECASE).strip()
                                                
                                            logger.info(f"     ✅ Healed Name: '{current_val}' → '{healed_name}'")
                                            item_rec[fname] = healed_name
                                        elif not current_val:
                                            # If we still have nothing, try the URL slug (best-effort)
                                            slug_name = MultiDepthPreviewService._name_from_url(detail_url_full)
                                            if slug_name and not is_suspicious_name_value(slug_name):
                                                item_rec[fname] = slug_name
                                    except Exception as heal_err:
                                        logger.warning(f"     Deep healing failed: {heal_err}")

                            item_rec["_detail_url"] = detail_url_full
                    except Exception as e:
                        logger.error(f"     ❌ Item {idx+1} failed ({detail_url_full[:40]}): {e}")
                        item_rec["_detail_error"] = str(e)
                    finally:
                        await detail_page.close()

            # Start parallel tasks
            for i, res_item in enumerate(results):
                detail_tasks.append(_scrape_detail_task(i, res_item))
                
            if detail_tasks:
               logger.info(f"  ⚡ Launching {len(detail_tasks)} detail extraction tasks in parallel (limit 10)...")
               await asyncio.gather(*detail_tasks)

            # ── CRITICAL: Ensure all field names are present in results ──────────────
            # This ensures the frontend shows empty columns for fields that weren't extracted
            all_field_names = set()
            for depth, fields in fields_by_depth.items():
                for field in fields:
                    all_field_names.add(field['name'])
            
            # Ensure Source URL is always in the field names list
            all_field_names.add("Source URL")
            
            # Add missing field value to each result
            for result in results:
                # Ensure Source URL column is populated from internal tracking if missing
                if not result.get("Source URL") and (result.get("_detail_url") or result.get("_item_url")):
                    result["Source URL"] = result.get("_detail_url") or result.get("_item_url")

                for field_name in all_field_names:
                    if field_name not in result:
                        result[field_name] = None

            # ── Deduplicate and validate results ──────────────────────
            # For depth-0 only (list page scraping), skip content-fingerprint dedup:
            # sites like JustDial intentionally show the same masked phone for all items
            # in preview mode — that's not a real duplicate, they're different listings.
            # Content-fingerprint dedup only makes sense when we have detail page data.
            import hashlib as _hashlib, json as _json
            deduplicated = []
            seen_urls: set = set()
            seen_fingerprints: set = set()
            is_depth0_only = not depth_1_fields  # True when only list-page fields

            def _content_fingerprint(record: dict) -> str:
                content = {k: v for k, v in record.items() if not k.startswith("_") and v is not None}
                raw = _json.dumps(content, sort_keys=True, default=str)
                return _hashlib.md5(raw.encode()).hexdigest()

            for result in results:
                item_url = result.get("_item_url", "")
                if item_url and item_url in seen_urls:
                    logger.debug(f"  Allowing duplicate URL to preserve preview count: {item_url[:50]}")
                    # We no longer continue here, to ensure we reach 10 items if the page genuinely lists the item twice.

                has_valid_data = any(
                    v is not None and (not isinstance(v, str) or v.strip())
                    for k, v in result.items()
                    if not k.startswith("_")
                )
                # Detail extraction has already run by this point, so a row that is
                # still empty is empty for good - usually an ad or banner card the
                # container detector picked up.  Showing it as a blank line just looks
                # like the selectors are broken.
                if not has_valid_data:
                    logger.debug(f"  Skipping empty result: {item_url[:50]}")
                    continue

                # Only apply content fingerprint dedup when scraping detail pages
                # (depth-1 fields present). For list-only scraping, trust the per-item
                # index ordering — duplicate content just means the site masks data.
                if not is_depth0_only:
                    fp = _content_fingerprint(result)
                    if fp in seen_fingerprints:
                        # Fallback for when deduplicating is too aggressive: count unique valid keys
                        valid_keys = sum(1 for v in result.values() if v and isinstance(v, str) and len(v.strip()) > 0)
                        if valid_keys > 1:
                           # Only skip if it's identical
                           duplicate = False
                           for dup in deduplicated:
                               if _content_fingerprint(dup) == fp:
                                   duplicate = True
                                   break
                           if duplicate:
                               logger.debug(f"  Skipping content duplicate (promoted/featured listing): {item_url[:50]}")
                               continue
                    seen_fingerprints.add(fp)

                if item_url:
                    seen_urls.add(item_url)
                deduplicated.append(result)
            
            logger.info(f"  Deduplication: {len(results)} -> {len(deduplicated)} items")
            logger.info(f"  Final result fields: {all_field_names}")

            return {
                "items": deduplicated,
                "total_items": len(deduplicated),
                "depths_scraped": list(fields_by_depth.keys()),
                "sample_urls": {
                    "list_page": list_url,
                    "detail_pages": [r.get("_detail_url") for r in deduplicated if r.get("_detail_url")],
                },
            }

        except Exception as e:
            logger.error(f"Multi-depth preview failed: {e}", exc_info=True)
            return {"items": [], "total_items": 0, "error": str(e)}
        finally:
            await MultiDepthPreviewService._release(session, owns_session)

    # ─────────────────────────────────────────────────────────────────────── #
    # Item link discovery                                                      #
    # ─────────────────────────────────────────────────────────────────────── #

    @staticmethod
    async def _release(session: ScrapingSession, owns_session: bool) -> None:
        """Give back the browser resources, keeping the user's own context alive."""
        try:
            if owns_session:
                await session.close()
            else:
                await session.close_pages()
        except Exception:
            pass

    @staticmethod
    async def _ensure_real_page(page: Page, url: str) -> Optional[str]:
        """Turn an empty anti-bot stub into a real page, or explain why we can't.

        Returns None once the page carries content, otherwise a message for the
        user.  Recovery goes through the site's own client-side router, which is
        how a visitor reaches the page and often the only path the edge serves.
        """
        from services.multi_element_picker import (
            _is_stub_document, spa_route_push, recover_blocked_page,
        )

        try:
            html = await page.content()
        except Exception:
            return None
        if not _is_stub_document(html):
            return None

        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}/"
        logger.warning("   ⚠️ List page came back empty (anti-bot stub), warming the session and retrying...")
        if await recover_blocked_page(page, url, origin) is not None:
            logger.info("   ✓ Recovered real content after warming the session")
            return None

        logger.warning("   ⚠️ Still empty, trying the site's own router...")
        try:
            await page.goto(origin, wait_until="domcontentloaded", timeout=45000)
            await asyncio.sleep(2)
        except Exception:
            pass
        recovered, reason = await spa_route_push(page, url, origin)
        if recovered:
            logger.info("   ✓ Recovered real content via in-app navigation")
            return None

        return reason or (
            f"{parsed.netloc} kept returning an empty page even after warming the session — "
            f"it is rate-limiting or challenging this browser. Open the page in the live view "
            f"and let it finish loading, wait a minute, then preview again."
        )

    @staticmethod
    async def _get_item_links(
        page: Page,
        main_pattern: Optional[Dict[str, str]],
        detail_url_example: Optional[str],
        max_items: int = 5,
    ) -> List[str]:
        """
        Find item URLs on the list page.

        Strategy order (best-first):
        0. URL-structure matching vs detail_url_example  <- MOST RELIABLE, ALWAYS FIRST
        1. main_pattern container selector (only if specific: has class/id/attribute)
        2. Auto-detect container (only if specific)
        3. Legacy prefix-based URL matching

        Bare-tag selectors ('div', 'p', 'li' with no class) are ALWAYS rejected:
        they match hundreds of elements and the first few are nav/category links, not items.
        """

        def is_specific_selector(sel: str) -> bool:
            if not sel:
                return False
            return "." in sel or "#" in sel or "[" in sel or "//" in sel

        # Strategy 0: URL-structure matching - ALWAYS RUN FIRST when we have an example URL
        # This is the MOST RELIABLE method because it directly matches the URL pattern
        # that the user navigated to, ignoring wrong containers like footer links.
        if detail_url_example:
            try:
                pattern_links = await MultiDepthPreviewService._find_links_by_structure(
                    page, detail_url_example, max_items
                )
                if pattern_links:
                    # NORMALIZE and DEDUPLICATE links before returning
                    # Amazon/sites often have multiple links with different query params for same product
                    unique_links = []
                    seen_paths = set()
                    for l in pattern_links:
                        # Normalize: strip query params and trailing slashes
                        norm = l.split('?')[0].split('#')[0].rstrip('/')
                        if norm not in seen_paths:
                            seen_paths.add(norm)
                            unique_links.append(l)
                    
                    logger.info(f"  ✅ URL-structure match -> {len(pattern_links)} links ({len(unique_links)} unique) (PRIMARY STRATEGY)")
                    return unique_links[:max_items]
                else:
                    logger.info(f"  ⚠️ URL-structure match found 0 links, trying container strategies...")
            except Exception as e:
                logger.warning(f"  URL-structure strategy failed: {e}")

        links: List[str] = []

        # Strategy 1: main_pattern container (only if has a class/id/xpath)
        # CRITICAL FIX: Validate that extracted links match the detail URL pattern!
        if main_pattern and main_pattern.get("container"):
            container_sel = main_pattern["container"]
            link_sel = main_pattern.get("link", "a")

            NON_VISUAL = {"script", "style", "head", "meta", "link", "noscript", "template"}
            tag_part = container_sel.split(".")[0].lower().lstrip("#").split("[")[0]

            if tag_part in NON_VISUAL:
                logger.debug(f"  Skipping non-visual container: {container_sel}")
            elif not is_specific_selector(container_sel):
                logger.info(f"  Skipping bare-tag '{container_sel}' — too generic, rejecting")
            else:
                try:
                    is_xpath = container_sel.startswith("//") or container_sel.startswith("(//")
                    if is_xpath:
                        items = await page.query_selector_all(f"xpath={container_sel}")
                    else:
                        items = await page.query_selector_all(container_sel)
                    logger.info(f"  Container '{container_sel[:60]}' -> {len(items)} items found")

                    if len(items) > 100:
                        logger.info(f"  Container too broad ({len(items)} elements), skipping")
                    else:
                        for item in items[: max_items * 2]:
                            link = None
                            if link_sel and link_sel.startswith(".//"):
                                link = await item.query_selector(f"xpath={link_sel}")
                            else:
                                link = await item.query_selector(link_sel)
                            if not link:
                                link = await item.query_selector("a")
                            if link:
                                href = await link.get_attribute("href")
                                if href and href not in links and not href.startswith("#") and len(href) > 5:
                                    links.append(href)
                            if len(links) >= max_items * 3:  # Get more for validation
                                break

                        # CRITICAL FIX: Validate links against detail URL pattern
                        # This ensures we don't return footer/nav links
                        if links and detail_url_example:
                            validated = await MultiDepthPreviewService._validate_links_by_structure(
                                page, links, detail_url_example
                            )
                            if validated and len(validated) > 0:
                                logger.info(f"  Strategy 1 validated {len(validated)} links")
                                return validated[:max_items]
                            else:
                                logger.info(f"  ⚠️ Strategy 1 found {len(links)} links but NONE matched detail URL pattern - skipping container")
                                links = []
                        elif links:
                            # No detail URL to validate against - return as-is
                            return links[:max_items]
                except Exception as e:
                    logger.debug(f"  main_pattern strategy failed: {e}")
                    links = []

        # Strategy 2: Auto-detect (only if specific selector)
        try:
            detected = await MultiDepthPreviewService._auto_detect_container(page)
            if detected:
                container_sel = detected["container"]
                link_sel = detected.get("link", "a")
                if not is_specific_selector(container_sel):
                    logger.info(f"  Skipping bare-tag auto-detected container '{container_sel}'")
                else:
                    items = await page.query_selector_all(container_sel)
                    logger.info(f"  Auto-detected '{container_sel}' -> {len(items)} items")
                    if len(items) <= 100:
                        for item in items[: max_items * 2]:
                            link = await item.query_selector(link_sel)
                            if not link:
                                link = await item.query_selector("a")
                            if link:
                                href = await link.get_attribute("href")
                                if href and href not in links and not href.startswith("#"):
                                    links.append(href)
                            if len(links) >= max_items:
                                break
                        if links:
                            return links
        except Exception as e:
            logger.debug(f"  Auto-detect strategy failed: {e}")

        # Strategy 3: Legacy prefix-based URL matching
        if detail_url_example:
            try:
                pattern_links = await MultiDepthPreviewService._find_links_by_pattern(
                    page, detail_url_example, max_items
                )
                if pattern_links:
                    logger.info(f"  URL-prefix fallback -> {len(pattern_links)} links")
                    return pattern_links
            except Exception as e:
                logger.debug(f"  URL-prefix strategy failed: {e}")

        return links


    @staticmethod
    async def _auto_detect_container(page: Page) -> Optional[Dict[str, str]]:
        """
        Auto-detect the main repeating container using DOM analysis.

        FIX: Previously returned the PARENT selector (e.e. '#mainContent') as 'container'.
        The calling code does query_selector_all(container) which matched 1 wrapper element,
        then found only 1 link — hence 'Preview Results (1 items)'.

        Now returns the ITEM selector (e.g. 'li.resultbox_info') so
        query_selector_all returns all individual card elements directly.
        """
        result = await page.evaluate("""
            () => {
                const MIN = 3;
                let best = null;
                let bestScore = 0;

                const SKIP_TAGS = new Set([
                    'SCRIPT','STYLE','HEAD','META','LINK','NOSCRIPT','TEMPLATE',
                    'HTML','SVG','DEFS','BR','HR','IFRAME','CANVAS'
                ]);

                function itemSelector(el) {
                    const tag = el.tagName.toLowerCase();
                    const cls = Array.from(el.classList)
                        .filter(c => c && c.length > 1
                            && !/^[0-9]/.test(c)
                            && !/(active|selected|first|last|odd|even|hover|focus|hidden|show)/i.test(c)
                        )
                        .slice(0, 1).join('');
                    return cls ? `${tag}.${cls}` : tag;
                }

                for (const parent of document.querySelectorAll('ul,ol,div,section,main,article')) {
                    if (SKIP_TAGS.has(parent.tagName)) continue;
                    const children = Array.from(parent.children);
                    if (children.length < MIN) continue;

                    const groups = {};
                    children.forEach(c => {
                        if (SKIP_TAGS.has(c.tagName)) return;
                        const key = itemSelector(c);
                        if (!groups[key]) groups[key] = [];
                        groups[key].push(c);
                    });

                    for (const [sel, group] of Object.entries(groups)) {
                        if (group.length < MIN) continue;
                        const withLinks = group.filter(el => el.querySelector('a[href]')).length;
                        const withText  = group.filter(el => (el.textContent || '').trim().length > 10).length;
                        const score = withLinks * 4 + withText * 2 + group.length;
                        if (score > bestScore) {
                            bestScore = score;
                            best = {
                                container: sel,   // ITEM selector — not parent
                                link: 'a',
                                count: group.length,
                                withLinks,
                                withText
                            };
                        }
                    }
                }
                return best;
            }
        """)
        return result

    @staticmethod
    async def _find_links_by_structure(
        page: Page,
        example_url: str,
        max_items: int = 5,
    ) -> List[str]:
        """
        Find links whose URL STRUCTURE matches the example detail URL.

        Key insight: detail URLs and category/nav URLs have structurally different
        last path segments even when they share the same path depth.

        Examples on JustDial:
          Item detail:  /Mumbai/DentistName/022PXX22-XX22-170504124730-A9Z5_BZDET
          Category:     /Mumbai/Dentists/nct-10156331
          Other cat:    /Mumbai/Doctors-For-Dental-Implantation/nct-11311983

        The detail URL last segment is long (>20 chars), contains multi-digit timestamps,
        and often has a structured ID format. Category segments are short and start with 'nct-'.

        This method extracts "structural fingerprints" from the example and filters all
        page links to those matching the same fingerprint pattern.
        """
        parsed = urlparse(example_url)
        base_origin = f"{parsed.scheme}://{parsed.netloc}"
        path_parts = [p for p in parsed.path.split("/") if p]
        if len(path_parts) < 1:
            logger.info(f"  URL-structure: No path parts in example URL")
            return []

        last_segment = path_parts[-1]
        seg_depth = len(path_parts)
        
        logger.info(f"  URL-structure: Analyzing example URL")
        logger.info(f"    - path_depth={seg_depth}, last_segment='{last_segment[:40]}...'")

        # Extract structural fingerprint from last segment:
        # - length (long IDs tend to be item pages)
        # - contains long digit run (timestamp-like)
        # - specific suffix patterns (e.g. _BZDET on JustDial)
        import re as _re
        has_long_digits = bool(_re.search(r"\d{8,}", last_segment))
        # Segment length: only enforce if truly long (>30). 15-25 char slugs are normal.
        segment_is_long = len(last_segment) > 30
        
        # Suffix is ADVISORY but strong for sites like JustDial
        suffix_pattern = last_segment.split("_")[-1] if "_" in last_segment and len(last_segment.split("_")[-1]) >= 3 else ""
        
        # NCT Check (JustDial specific but generally useful)
        is_nct = "nct-" in last_segment.lower()
        
        # ID prefix used only for structural pattern (char-type sequence), not exact match
        id_prefix = last_segment[:6] if len(last_segment) > 6 else ""
        
        logger.info(f"    - has_long_digits={has_long_digits}, suffix_pattern='{suffix_pattern}', id_prefix='{id_prefix}', is_nct={is_nct}")

        result: Dict[str, Any] = await page.evaluate(
            """([origin, segDepth, segIsLong, hasLongDigits, suffixPattern, idPrefix, isNctExample]) => {
                function normalize(url) {
                    try {
                        const u = new URL(url.startsWith('http') ? url : (url.startsWith('//') ? 'https:' + url : origin + url));
                        return u.pathname.endsWith('/') ? u.pathname.slice(0, -1) : u.pathname;
                    } catch(e) { return url; }
                }
                function pathParts(url) {
                    try {
                        const full = url.startsWith('http') ? url : (url.startsWith('//') ? 'https:' + url : origin + url);
                        return new URL(full).pathname.split('/').filter(p => p);
                    } catch(e) { return []; }
                }
                
                // Collect stats for debugging
                const stats = { total: 0, depthMatch: 0, shortSeg: 0, lengthFail: 0, digitFail: 0, suffixFail: 0, nctFail: 0, prefixFail: 0, passed: 0 };
                
                function looksLikeItem(href) {
                    stats.total++;
                    const parts = pathParts(href);
                    // Must have same path depth as example
                    if (parts.length !== segDepth) return false;
                    stats.depthMatch++;
                    
                    // Keep both cases: the nct/suffix tests are case-insensitive, but the
                    // ID fingerprint below classifies characters, so it needs the original
                    // casing - lowercasing first turned every 'U' into an 'L' and made the
                    // check reject every link on sites with upper-case IDs (JustDial).
                    const segRaw = parts[parts.length - 1];
                    const seg = segRaw.toLowerCase();
                    
                    // ── NCT Exclusion ──
                    // If example isn't an 'nct-' link (category), reject all 'nct-' links
                    if (!isNctExample && seg.includes('nct-')) {
                        stats.nctFail++;
                        return false;
                    }

                    // Reject very short last segments
                    if (seg.length < 5) { stats.shortSeg++; return false; }
                    // Length check
                    if (segIsLong && seg.length < 15) { stats.lengthFail++; return false; }
                    // Long digit run check
                    if (hasLongDigits && !/[0-9]{8,}/.test(seg)) { stats.digitFail++; return false; }
                    
                    // Suffix pattern tracker
                    if (suffixPattern) {
                        const lowSuffix = suffixPattern.toLowerCase();
                        if (!seg.endsWith(lowSuffix) && !seg.includes('_' + lowSuffix)) {
                            stats.suffixFail++;
                            // Hard reject if we have a very specific suffix and it doesn't match
                            if (suffixPattern.length >= 5) return false;
                        }
                    }
                    
                    // ID prefix check
                    if (idPrefix && idPrefix.length > 3) {
                        const exPat = idPrefix.split('').map(c => /[0-9]/.test(c) ? 'D' : /[A-Z]/.test(c) ? 'U' : /[a-z]/.test(c) ? 'L' : c).join('');
                        const sgPat = segRaw.substring(0, idPrefix.length).split('').map(c => /[0-9]/.test(c) ? 'D' : /[A-Z]/.test(c) ? 'U' : /[a-z]/.test(c) ? 'L' : c).join('');
                        if (exPat !== sgPat) { stats.prefixFail++; return false; }
                    }
                    
                    stats.passed++;
                    return true;
                }

                const seen = new Set();
                const results = [];
                for (const a of document.querySelectorAll('a[href]')) {
                    const href = a.getAttribute('href');
                    if (!href || href.startsWith('#') || href.startsWith('javascript:')) continue;
                    
                    if (looksLikeItem(href)) {
                        const full = href.startsWith('http') ? href : (href.startsWith('//') ? 'https:' + href : origin + href);
                        const norm = normalize(full);
                        if (seen.has(norm)) continue;
                        seen.add(norm);
                        results.push(full);
                    }
                }
                return { results: results, stats: stats };
            }""",
            [base_origin, seg_depth, segment_is_long, has_long_digits,
             suffix_pattern, id_prefix, is_nct]
        )
        
        # Handle result
        stats = result.get("stats", {})
        links = result.get("results", [])
        logger.info(f"    - Stats: total={stats.get('total', 0)}, depth_match={stats.get('depthMatch', 0)}, passed={stats.get('passed', 0)}")
        logger.info(f"    - Failures: short_seg={stats.get('shortSeg', 0)}, length={stats.get('lengthFail', 0)}, digits={stats.get('digitFail', 0)}, suffix={stats.get('suffixFail', 0)}, nct={stats.get('nctFail', 0)}, prefix={stats.get('prefixFail', 0)}")
            
        if links:
            logger.info(f"    - Found {len(links)} matching links: {[l[-40:] for l in links[:3]]}")
        
        return links

    @staticmethod
    async def _validate_links_by_structure(
        page: Page,
        links: List[str],
        example_url: str,
    ) -> List[str]:
        """Filter a list of links to only those matching the example URL structure.
        """
        if not links or not example_url:
            return links
        try:
            parsed = urlparse(example_url)
            path_parts = [p for p in parsed.path.split("/") if p]
            if not path_parts:
                return links
            last_segment = path_parts[-1]
            seg_depth = len(path_parts)
            import re as _re
            has_long_digits = bool(_re.search(r"\d{8,}", last_segment))
            suffix_pattern = last_segment.split("_")[-1] if "_" in last_segment and len(last_segment.split("_")[-1]) >= 3 else ""
            is_nct_example = "nct-" in last_segment.lower()
            
            logger.info(f"  Validating {len(links)} links: depth={seg_depth}, suffix='{suffix_pattern}', is_nct={is_nct_example}")

            validated = []
            for href in links:
                if href.startswith("http"):
                    href_parsed = urlparse(href)
                    href_parts = [p for p in href_parsed.path.split("/") if p]
                else:
                    href_parts = [p for p in href.split("/") if p and not p.startswith("http")]
                
                if len(href_parts) != seg_depth:
                    continue
                    
                seg = href_parts[-1].lower()
                
                # NCT check
                if not is_nct_example and "nct-" in seg:
                    continue

                if has_long_digits and not _re.search(r"\d{8,}", seg):
                    continue
                    
                if suffix_pattern and len(suffix_pattern) >= 5:
                    if not seg.endswith(suffix_pattern.lower()) and not seg.endswith("_" + suffix_pattern.lower()):
                        continue
                    
                validated.append(href)
                
            logger.info(f"  Validated {len(validated)} links matching detail URL pattern")
            return validated
        except Exception as e:
            logger.warning(f"  Validation error: {e}")
            return []



    @staticmethod
    async def _find_links_by_pattern(
        page: Page,
        example_url: str,
        max_items: int = 5,
    ) -> List[str]:
        """
        Find links whose URL pattern matches the example detail URL.

        e.g. if example is /product/nike-air-1, look for all /product/* links.
        """
        parsed = urlparse(example_url)
        # Build a pattern: match up to the second-to-last path segment
        path_parts = [p for p in parsed.path.split("/") if p]
        if len(path_parts) < 2:
            return []

        # Common prefix = everything except the last segment
        prefix = "/" + "/".join(path_parts[:-1]) + "/"
        base_origin = f"{parsed.scheme}://{parsed.netloc}"

        all_links: List[str] = await page.evaluate(
            """([prefix, origin]) => {
                return Array.from(document.querySelectorAll('a[href]'))
                    .map(a => a.getAttribute('href'))
                    .filter(h => {
                        if (!h) return false;
                        const full = h.startsWith('http') ? h : origin + h;
                        return full.includes(prefix) && !full.includes('#');
                    })
                    .filter((v, i, a) => a.indexOf(v) === i);  // dedupe
            }""",
            [prefix, base_origin]
        )
        return all_links[:max_items]

    # ─────────────────────────────────────────────────────────────────────── #
    # Field extraction                                                         #
    # ─────────────────────────────────────────────────────────────────────── #

    @staticmethod
    async def _extract_per_item_from_xpath(
        page: Page,
        fields: List[Dict[str, Any]],
        max_items: int = 10,
    ) -> List[Dict[str, Any]]:
        """
        For depth-0 list scraping (no navigation needed):
        Uses the first XPath selector to find all matching elements,
        then groups them with the other fields to produce per-item rows.

        Works by:
        1. Finding all elements matching field[0]'s XPath → gives us N items
        2. For each item index, extracting all other fields by index too
        This handles sites like JustDial where items are repeating XPath matches.
        """
        if not fields:
            return []

        results = []
        try:
            # Collect all elements for each field
            field_elements: Dict[str, List] = {}
            for field in fields:
                name = field.get("name", "field")
                selector = field.get("selector", "")
                selector_type = field.get("selector_type", "xpath")
                if not selector:
                    field_elements[name] = []
                    continue
                try:
                    els = await MultiDepthPreviewService._query_all(page, selector, selector_type)
                    field_elements[name] = els
                    logger.info(f"  📋 Field '{name}': {len(els)} elements found")
                except Exception as e:
                    logger.warning(f"  Field '{name}' query failed: {e}")
                    field_elements[name] = []

            # Determine number of items from the field with most elements
            n_items = max((len(v) for v in field_elements.values()), default=0)
            if n_items == 0:
                return []

            n_items = min(n_items, max_items)
            logger.info(f"  📊 Per-item extraction: {n_items} items across {len(fields)} fields")

            for i in range(n_items):
                row: Dict[str, Any] = {}
                # Try to find a Source URL (detail link) for each item
                item_href = None
                
                # Scan elements to find best link nearby
                for field in fields:
                    name = field.get("name", "field")
                    els = field_elements.get(name, [])
                    if i < len(els) and not item_href:
                        try:
                            # 1. Is this element itself an <a>?
                            href = await els[i].get_attribute("href")
                            if not href or href.startswith("#"):
                                # 2. Is there an <a> nearby?
                                href = await els[i].evaluate("el => el.closest('a[href]')?.href || el.querySelector('a[href]')?.href")
                            
                            if href and not href.startswith("#") and len(href) > 5:
                                item_href = urljoin(page.url, href)
                                break
                        except Exception: pass

                if item_href:
                    row["_item_url"] = item_href
                    row["Source URL"] = item_href

                for field in fields:
                    name = field.get("name", "field")
                    attribute = field.get("attribute", "text")
                    els = field_elements.get(name, [])
                    if i < len(els):
                        try:
                            val = await extract_value(page, els[i], attribute, name)
                            row[name] = val
                        except Exception:
                            row[name] = None
                    else:
                        row[name] = None
                # Only include rows that have at least one non-empty value
                if any(v for k, v in row.items() if v and str(v).strip() and not k.startswith("_")):
                    results.append(row)

        except Exception as e:
            logger.error(f"_extract_per_item_from_xpath failed: {e}", exc_info=True)

        return results

    @staticmethod
    async def _extract_single_page(
        page: Page,
        fields: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Extract fields from the current page (any depth).
        
        For phone-like fields: tries click-to-reveal (JustDial hides phones behind
        a tap event), validates the result looks like a phone number, and rejects
        non-phone text matches from selectors that are too generic.
        """
        import re as _re
        PHONE_RE = _re.compile(r"(?<!\w)[\+\d][\d\s\-\(\)\.]{6,}[\d](?!\w)")  # must start AND end with digit/+, ≥7 digits total

        data: Dict[str, Any] = {}
        page_title = await page.title()
        logger.debug(f"     📄 Page title: {page_title[:80]}")

        for field in fields:
            name = field.get("name", "field")
            selector = field.get("selector", "")
            attribute = field.get("attribute", "text")
            is_list = field.get("is_list", False)
            selector_type = field.get("selector_type", "xpath")

            # ── Auto-upgrade fragile JSX/CSS-module selectors ─────────────────
            try:
                from services.selector_quality_service import is_selector_fragile, upgrade_fragile_selector
                if is_selector_fragile(selector):
                    ctx = {}
                    upgraded = upgrade_fragile_selector(selector, ctx)
                    if upgraded:
                        logger.info(f"     🔧 Upgraded JSX selector for '{name}': {selector[:50]} → {upgraded}")
                        selector = upgraded
            except Exception:
                pass

            # Guess if this field is phone-like from its name
            is_phone_field = any(kw in name.lower() for kw in ("phone", "mobile", "tel", "contact", "number"))
            # Guess for address field
            is_address_field = any(kw in name.lower() for kw in ("address", "location", "place", "city"))

            try:
                if is_list:
                    elements = await MultiDepthPreviewService._query_all(page, selector, selector_type)
                    vals = [v for el in elements if (v := await extract_value(page, el, attribute, name))]
                    data[name] = vals
                else:
                    # For phone fields: try click-to-reveal first (JustDial hides behind tap)
                    val = None
                    if is_phone_field:
                        try:
                            # Enhanced phone selectors with JustDial specifics
                            phone_selectors = [
                                "a.callnow", "span.callcontent", ".contact-no", ".phone-no",
                                "a[href^='tel:']", "span[class*='call']", "span[class*='phone']",
                                "a[class*='call']", ".jdicon-call + span", ".callnow-btn",
                                ".mobilesv", ".tel", ".phn", ".contact-info", ".mob-no",
                                "[itemprop='telephone']", ".phone", "span[class*='mob']"
                            ]
                            for ph_sel in phone_selectors:
                                try:
                                    ph_el = await page.query_selector(ph_sel)
                                    if ph_el:
                                        # Click anything that looks like a call bridge or masked number
                                        if await ph_el.is_visible():
                                            # JustDial often requires a click to reveal the full number
                                            await ph_el.click(timeout=1500)
                                            await asyncio.sleep(0.6)
                                        
                                        # Try getting text after click
                                        ph_val = await extract_value(page, ph_el, "text", name)
                                        if ph_val and PHONE_RE.search(str(ph_val)):
                                            val = ph_val
                                            logger.info(f"     ✓ Phone revealed via click on '{ph_sel}': {val}")
                                            break
                                        
                                        # Try href="tel:..." (most reliable if present)
                                        href_attr = await ph_el.get_attribute("href") or ""
                                        if href_attr.startswith("tel:"):
                                            val = href_attr.replace("tel:", "").split("?")[0].strip()
                                            logger.info(f"     ✓ Phone from tel: href: {val}")
                                            break
                                except Exception:
                                    continue
                        except Exception as e:
                            logger.debug(f"     Phone revelation error: {e}")

                    # Fallback to the user's selector
                    if not val:
                        el = await MultiDepthPreviewService._query_picked(
                            page, selector, selector_type, field
                        )
                        if el:
                            val = await extract_value(page, el, attribute, name)

                    # For phone fields — reject text that doesn't look like a number
                    if is_phone_field and val and not PHONE_RE.search(str(val)):
                        logger.warning(f"     ✗ Rejected non-phone value for '{name}': {str(val)[:60]}")
                        # Try harder: scan all elements matching selector for a phone-looking value
                        all_els = await MultiDepthPreviewService._query_all(page, selector, selector_type)
                        for candidate_el in all_els[:15]: # Increased scan depth
                            candidate = await extract_value(page, candidate_el, attribute, name)
                            if candidate and PHONE_RE.search(str(candidate)):
                                val = candidate
                                logger.info(f"     ✓ Found phone in candidate[{all_els.index(candidate_el)}]: {val}")
                                break
                            # Also try text content if attribute failed
                            if attribute != "text":
                                candidate_text = await extract_value(page, candidate_el, "text", name)
                                if candidate_text and PHONE_RE.search(str(candidate_text)):
                                    val = candidate_text
                                    logger.info(f"     ✓ Found phone in candidate text[{all_els.index(candidate_el)}]: {val}")
                                    break
                        else:
                            val = None  # Give up — don't store garbage
                    
                    # SMART FIX: Coordinate extraction heuristics
                    is_coordinate_field = any(kw in name.lower() for kw in ("coord", "lat", "lng")) or attribute == "coordinates_url"
                    
                    # Reject values that don't look like lat,lng (e.g. addresses, IDs)
                    if is_coordinate_field and val:
                        val_str = str(val).strip()
                        if not COORDS_RE.search(val_str):
                            logger.info(f"     🔧 Coordinate field '{name}' contains non-coordinate text. Triggering recovery...")
                            val = None # Force repair

                    if is_coordinate_field and (not val or val == "" or len(str(val)) < 5):
                        logger.info(f"     ⚠️ Coordinate field '{name}' empty or invalid - attempting recovery")
                        
                        # Fallback: find any element that looks like a map/direction button
                        coord_btn_selectors = [
                            ".address_action_btn", ".get_directions", "a[href*='maps.google.com']",
                            "button:has-text('Directions')", ".directions", ".map-link", ".view-map"
                        ]
                        for cb_sel in coord_btn_selectors:
                            try:
                                cb_el = await page.query_selector(cb_sel)
                                if cb_el:
                                    logger.info(f"     🔧 Found map-related button '{cb_sel}', attempting extraction...")
                                    val = await extract_value(page, cb_el, "coordinates_url", name)
                                    if val and COORDS_RE.search(str(val)):
                                        break
                                    val = None # reset if extraction failed
                            except Exception: continue
                            
                        if not val:
                            recovered_coords = await MultiDepthPreviewService._attempt_smart_repair(page, field, val or "")
                            if recovered_coords and COORDS_RE.search(str(recovered_coords)):
                                val = recovered_coords
                                logger.info(f"     ✨ Coordinates RECOVERED via smart scan: {val}")
                            else:
                                val = None  # Don't show non-coordinate data in coordinate column

                    # SMART FIX: Address extraction heuristics
                    if is_address_field:
                        # 1. If we got a URL but wanted an address, try getting text instead
                        if val and (val.startswith("http") or val.startswith("/")):
                            logger.info(f"     ⚠️ Address field '{name}' returned URL '{val}' - attempting to extract text instead")
                            el = await MultiDepthPreviewService._query_one(page, selector, selector_type)
                            if el:
                                text_val = await extract_value(page, el, "text", name)
                                if text_val and len(text_val) > 5 and not text_val.startswith("http"):
                                    val = text_val
                                    logger.info(f"     ✓ Recovered address text: {val}")
                        
                        # 2. If valid address not found, try common address selectors
                        is_suspicious = False
                        if val:
                            val_str = str(val).strip()
                            if len(val_str) < 15 or ("," not in val_str and len(val_str) < 25):
                                # Likely just a city name or category
                                is_suspicious = True
                        
                        if not val or val.startswith("http") or is_suspicious:
                            address_selectors = [
                                ".address", ".full-address", ".addr", "[itemprop='address']",
                                ".contact-info .address", ".location", "#address", ".cont_fl_addr",
                                # JustDial specific patterns (enhanced)
                                "span.mre", ".adr.lng_add", ".mntry", ".adr", ".address-info", 
                                ".lng_add", ".add", ".address-details", ".adr_address", 
                                "#fulladdress", "span[itemprop='streetAddress']",
                                ".resultbox_info .address", ".cont_details .address"
                            ]
                            for addr_sel in address_selectors:
                                try:
                                    addr_el = await page.query_selector(addr_sel)
                                    if addr_el:
                                        # Use 'text' for fallback as that's most reliable for structure scanning
                                        addr_val = await extract_value(page, addr_el, "text", name)
                                        if addr_val and len(addr_val) > 10:
                                            # Clean up the address text
                                            cleaned_addr = MultiDepthPreviewService._clean_address(addr_val)
                                            if cleaned_addr and len(cleaned_addr) > 10:
                                                val = cleaned_addr
                                                logger.info(f"     ✓ Address found via fallback '{addr_sel}': {val[:60]}...")
                                                break
                                except Exception: pass
                            
                            # Final boss: Smart Repair (if still suspicious or missing)
                            if not val or (isinstance(val, str) and len(val) < 20):
                                repairing = await MultiDepthPreviewService._attempt_smart_repair(page, field, val or "")
                                if repairing and len(repairing) > len(str(val or "")):
                                    val = repairing
                                    logger.info(f"     ✨ Address REPAIRED via smart detection: {val[:60]}...")

                    if val is not None:
                        logger.info(f"     ✓ Page field '{name}' = {str(val)[:60]}")
                    else:
                        logger.warning(f"     ✗ Page field '{name}': NO ELEMENT FOUND (selector: {selector[:60]})")
                    data[name] = val
            except Exception as e:
                logger.error(f"Field '{name}' error: {e} | selector: {selector[:60]}")
                data[name] = None
        return data

    @staticmethod
    async def _attempt_smart_repair(page: Page, field: Dict[str, Any], bad_value: str) -> Optional[str]:
        """
        Attempt to repair a field that returned a suspicious/generic value (e.g., 'Surat' for an Address).
        
        Strategy:
        1. Find the element that yielded the bad value.
        2. Look at its PARENT. Does the parent contain the bad value PLUS distinct text?
           (e.g., parent text = "123 Main St, Surat" vs child text = "Surat")
        3. Look for better semantic matches nearby (using class/id heuristics).
        4. If all else fails, try extracting from the entire page using address-specific patterns.
        """
        try:
            import re
            selector = field.get("selector", "")
            selector_type = field.get("selector_type", "xpath")
            name = field.get("name", "").lower()

            # ── 1. Coordinate Recovery (Semantic Strategy) ──
            # If the user is trying to extract coordinates/location but got nothing,
            # perform a deep page-wide scan for Google Maps links.
            if any(kw in name for kw in ("coord", "lat", "lng", "location", "maps")):
                logger.info(f"       🔧 Attempting Deep Coordinate Recovery for field '{name}'...")
                # Global page scan for Google Maps links (the most reliable source of coordinates)
                maps_links = await page.evaluate("""() => {
                    const results = [];
                    // Check all <a> tags for maps URLs
                    for (const a of document.querySelectorAll('a[href]')) {
                        const h = a.href || a.getAttribute('href') || '';
                        if (h.includes('google.com/maps') || h.includes('maps/search') || h.includes('maps/place')) {
                            results.push(h);
                        }
                    }
                    // Also check onclick handlers and relative data-urls
                    for (const el of document.querySelectorAll('[onclick*="maps"], [data-url*="maps"], .get_directions, [class*="map"], [id*="map"]')) {
                        const onclick = el.getAttribute('onclick') || '';
                        const durl = el.getAttribute ? (el.getAttribute('data-url') || '') : '';
                        const dhref = el.getAttribute ? (el.getAttribute('data-href') || '') : '';
                        const dlat = el.getAttribute ? (el.getAttribute('data-lat') || '') : '';
                        const dlng = el.getAttribute ? (el.getAttribute('data-lng') || '') : '';
                        
                        if (onclick) results.push(onclick);
                        if (durl) results.push(durl);
                        if (dhref) results.push(dhref);
                        if (dlat && dlng) results.push(dlat + "," + dlng);
                    }
                    // Meta tags
                    const mLat = document.querySelector('meta[property*="latitude"], meta[name*="latitude"]');
                    const mLng = document.querySelector('meta[property*="longitude"], meta[name*="longitude"]');
                    if (mLat && mLng) results.push(mLat.content + "," + mLng.content);
                    
                    return results;
                }""")
                
                for link in (maps_links or []):
                    # Basic check to see if it's a URL or Justdial JS segment
                    if not link or not isinstance(link, str) or len(link) < 3: continue
                    # If it's already a lat,lng string from data-lat,dlng
                    if COORDS_RE.search(link):
                        logger.info(f"       ✅ Successfully recovered coordinates from data attributes: {link}")
                        return link
                        
                    coords = extract_coords_from_url(link)
                    if coords:
                        logger.info(f"       ✅ Successfully recovered coordinates from global page link: {coords}")
                        return coords
                
                # Final check: look for any JSON-LD or script context containing coordinates
                script_coords = await page.evaluate("""() => {
                    const scripts = document.querySelectorAll('script[type="application/ld+json"]');
                    for (const s of scripts) {
                        try {
                            const data = JSON.parse(s.textContent);
                            if (data.geo && data.geo.latitude && data.geo.longitude) {
                                return data.geo.latitude + "," + data.geo.longitude;
                            }
                            if (data.location && data.location.geo) {
                                return data.location.geo.latitude + "," + data.location.geo.longitude;
                            }
                        } catch(e) {}
                    }
                    return null;
                }""")
                if script_coords and COORDS_RE.search(str(script_coords)):
                    logger.info(f"       ✅ Recovered coordinates from JSON-LD: {script_coords}")
                    return script_coords
                
                # If we are here and the field is STRONGLY coordinate-related (lat/lng/coords),
                # do NOT fall back to address search or parent expansion.
                if any(kw in name for kw in ("coord", "lat", "lng")):
                    logger.warning(f"       ✗ Deep recovery failed to find valid coordinates for '{name}'. Stopping here to avoid address leakage.")
                    return None

            # ── 1b. Phone Recovery (Semantic Strategy) ──
            if any(kw in name for kw in ("phone", "mobile", "tel", "contact", "number")):
                logger.info(f"       🔧 Attempting Deep Phone Recovery for field '{name}'...")
                revealed = await reveal_phone(page, page.url)
                if revealed and not is_suspicious_phone_value(str(revealed)):
                    logger.info(f"       ✅ Successfully recovered phone via revelation: {revealed}")
                    return revealed
                
                # If revelation failed, try page-wide regex as last resort
                content = await page.content()
                # Use the phone regex defined in scraping_utils (already handled via is_suspicious_phone_value's internal logic)
                # For simplicity here, we'll just check if reveal_phone found something.

            # ── 2. Address Semantic Search ──
            if "address" in name or "location" in name:
                # Try common address structure selectors
                common_selectors = [
                    "[itemprop='address']", ".address", ".full-address", ".adr", ".lng_add", 
                    "#fulladdress", ".itemInfo .address", ".cont_fl_addr", "span.mre",
                    ".mntry", ".cntanr .add", "#address", ".location-info", ".contact-info"
                ]
                for sel in common_selectors:
                    try:
                        candidate = await page.query_selector(sel)
                        if candidate:
                            txt = await candidate.inner_text()
                            if txt:
                                cleaned = MultiDepthPreviewService._clean_address(txt)
                                if cleaned and len(cleaned) > 15:
                                    logger.info(f"       Using semantic fallback '{sel}': '{cleaned[:60]}...'")
                                    return cleaned
                    except Exception:
                        continue

            # 2. Start with the original element if we can find it
            el = await MultiDepthPreviewService._query_one(page, selector, selector_type)
            if not el: return None

            # Get clean version of bad value for comparison
            bad_clean = bad_value.strip().lower()
            
            # 3. Check PARENT & GRANDPARENT (Context Expansion)
            # Often user clicks 'City' (<span>) but meant 'Address' (<div> wrapping span)
            # We check up to 2 levels up, but we filter out common "greedy" text blocks.
            current = el
            for _ in range(2):
                parent = await current.evaluate_handle("el => el.parentElement")
                if not parent: break
                
                parent_text = await parent.inner_text()
                if parent_text:
                    p_clean = MultiDepthPreviewService._clean_address(parent_text)
                    # If parent text contains the bad value AND is significantly longer (has more info)
                    if p_clean and bad_clean in p_clean.lower() and len(p_clean) > len(bad_value) + 10:
                        # Extra check: if it's JustDial, parent often contains business name + categories
                        # Valid address usually contains digits/commas/landmark names.
                        if "," in p_clean or re.search(r'\d{3,}', p_clean) or re.search(r'(Near|Opp|Behind|Next to)', p_clean, re.I):
                            logger.info(f"       Using cleaned parent text (Context Expansion): '{p_clean[:60]}...'")
                            return p_clean
                current = parent

            # 4. Page-wide address extraction as last resort
            # Look for elements that contain address-like patterns
            address_patterns = [
                r'\d+,\s*[\w\s]{3,}(?:Street|St|Road|Rd|Avenue|Ave|Lane|Ln|Boulevard|Blvd|Drive|Dr|Circle|Cir|Court|Ct|Bldg|Building|Plaza|Complex|Marg|Path|Chowk)',
                r'(?:Shop|Plot|Survey|House|Flat|Gala|Building|Bldg)\s*No\.?\s*\d+',
                r'[A-Za-z0-9\s.,-]{10,},\s*[A-Za-z\s]{3,},\s*[A-Za-z\s]{3,}\s+\d{6}', # Indian format with PIN
                r'(?:Near|Opp|Opposite|Behind|Next to|Beside|In front of)\s+[A-Za-z\s]{3,},', # Landmarks
                r'[\w\s]{5,},\s*[A-Z][a-z]+,\s*[A-Z][a-z]+\s*-\s*\d{6}', # PIN with dash
            ]
            
            # Get all text elements on the page (filtered)
            all_texts = await page.evaluate("""() => {
                const results = [];
                const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, null, false);
                let node;
                while (node = walker.nextNode()) {
                    const text = node.textContent.trim();
                    if (text.length > 20 && text.length < 300) {
                        results.push(text);
                    }
                }
                return results;
            }""")
            
            for text in all_texts:
                # Basic cleaning
                text = re.sub(r'\s+', ' ', text).strip()
                # Check if it matches address patterns
                for pattern in address_patterns:
                    if re.search(pattern, text, re.IGNORECASE):
                        # Ensure it's not a navigation link or generic block
                        if ',' in text and len(text.split()) >= 4:
                            return text

            return None
            
        except Exception as e:
            logger.debug(f"Smart repair failed: {e}")
            return None

    @staticmethod
    async def _extract_from_element(
        page: Page,
        element: Any,
        fields: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        Extract fields scoped to a container element.

        Strategy:
        1. Convert absolute XPath (//tag) to container-relative (.//tag)
        2. Try CSS class selector if XPath fails
        3. Log clearly so failures are visible
        """
        if not element or not hasattr(element, "query_selector"):
            logger.warning(f"  ⚠️ _extract_from_element skip: element is not a handle (type: {type(element)})")
            return {}

        data: Dict[str, Any] = {}
        for field in fields:
            name = field.get("name", "field")
            selector = field.get("selector", "")
            attribute = field.get("attribute", "text")
            is_list = field.get("is_list", False)
            selector_type = field.get("selector_type", "xpath")

            try:
                # ── Convert absolute XPath → relative ──────────────────────────────
                is_xpath = selector_type == "xpath" or selector.startswith("//") or selector.startswith("(//")
                if is_xpath:
                    if selector.startswith("(//"):
                        rel = f"(.//{selector[3:]}"   # keep trailing )
                    elif selector.startswith("//"):
                        rel = f".//{selector[2:]}"
                    else:
                        rel = selector

                    logger.debug(f"  _extract_from_element '{name}': {selector[:60]} → {rel[:60]}")

                    if is_list:
                        els = await element.query_selector_all(f"xpath={rel}")
                        val = [await extract_value(page, e, attribute, name) for e in els]
                    else:
                        el = await element.query_selector(f"xpath={rel}")
                        if el:
                            val = await extract_value(page, el, attribute, name)
                        else:
                            # Fallback: try extracting a CSS class from the XPath and query by that
                            import re as _re
                            cls_match = _re.search(r'contains\(@class,\s*["\']([^"\']+)["\']\)', selector)
                            if cls_match:
                                css_sel = f"[class*='{cls_match.group(1)}']"
                                el = await element.query_selector(css_sel)
                                if el:
                                    val = await extract_value(page, el, attribute, name)
                                    logger.info(f"  ✓ '{name}' found via CSS fallback: {css_sel}")
                                else:
                                    logger.warning(f"  ✗ '{name}': XPath rel + CSS fallback both failed")
                            else:
                                logger.warning(f"  ✗ '{name}': relative XPath found no element, no CSS fallback available")
                else:
                    # CSS selector
                    if is_list:
                        els = await element.query_selector_all(selector)
                        val = [await extract_value(page, e, attribute, name) for e in els]
                    else:
                        el = await element.query_selector(selector)
                        val = await extract_value(page, el, attribute, name) if el else None

                if val is not None and (not isinstance(val, str) or val.strip()):
                    logger.info(f"  ✓ Container field '{name}' = {str(val)[:60]}")
                else:
                    logger.warning(f"  ✗ Container field '{name}' returned empty (selector: {selector[:60]})")

            except Exception as e:
                logger.warning(f"  ✗ Container field '{name}' exception: {e}")
                val = None

            data[name] = val
        return data

    @staticmethod
    def _clean_address(text: str) -> str:
        """
        Clean address text by removing common breadcrumbs, SEO keywords, and noise.
        """
        if not text:
            return ""
        
        # Replace multiple spaces/newlines
        text = re.sub(r'\s+', ' ', text).strip()
        
        # Site-specific junk
        # JustDial: Mumbai | Estate Agents For... | Category Name | Business Name
        junk_patterns = [
            r'^[A-Z][a-z]+ \| ', # "Mumbai | "
            r'Estate Agents For [^|]+',
            r'[A-Za-z\s]+ in [A-Z][a-z]+', # "Dentists in Mumbai"
            r'Share via [A-Za-z]+',
            r'Show Map',
            r'\bGet Directions\b',
            r'\bCopy\b',
            r'View Photos',
            r'Ratings? & Reviews?',
            r'Verified',
            r'Jd Pay',
            r'Justdial',
            r'Shop Online',
            r'Click to reveal',
            r'Edit this listing',
            r'Report an error'
        ]
        
        # Split by newlines or pipes or "Get Directions" if they exist as separators
        # Some addresses have "Get Directions" appended without a separator
        text = re.sub(r'\s*Get Directions\s*Copy\s*$', '', text, flags=re.IGNORECASE)
        text = re.sub(r'\s*Get Directions\s*$', '', text, flags=re.IGNORECASE)
        
        parts = re.split(r'[\n|]', text)
        cleaned_parts = []
        
        for part in parts:
            part = part.strip()
            if not part: continue
            
            # Skip short parts that are likely just city names without context
            if len(part) < 5 and part.lower() in ('mumbai', 'surat', 'delhi', 'pune', 'thane', 'india'):
                continue
                
            # Skip parts that match junk patterns
            is_junk = False
            for pattern in junk_patterns:
                if re.search(pattern, part, re.IGNORECASE) and len(part) < 60:
                    is_junk = True
                    break
            
            if not is_junk:
                cleaned_parts.append(part)
        
        if not cleaned_parts:
            # If everything was filtered out, return original but stripped
            return text.strip()
            
        return ", ".join(cleaned_parts)

    # ─────────────────────────────────────────────────────────────────────── #
    # Selector helpers (CSS + XPath)                                           #
    # ─────────────────────────────────────────────────────────────────────── #

    @staticmethod
    async def _query_picked(page: Page, selector: str, selector_type: str, field: Dict[str, Any]):
        """Resolve the element the user actually clicked, not just the first match.

        The picker records where the clicked element sat among everything its
        selector matches.  On a detail page a class-based selector routinely
        matches several unrelated elements - a phone number and a category link
        can share the same classes - so taking match zero silently extracts a
        different value than the one previewed.

        Only applies to page-scoped fields.  Item-scoped fields are extracted
        inside their own container, where a page-wide index means nothing.
        """
        index = field.get("match_index")
        if (
            not isinstance(index, int)
            or index <= 0
            or field.get("container_scope") == "item"
        ):
            return await MultiDepthPreviewService._query_one(page, selector, selector_type)

        elements = await MultiDepthPreviewService._query_all(page, selector, selector_type)
        if not elements:
            return None
        if index < len(elements):
            logger.info(f"     ↳ Using match #{index} of {len(elements)} (the element the user picked)")
            return elements[index]
        return elements[0]

    @staticmethod
    async def _query_one(page: Page, selector: str, selector_type: str = "css"):
        """Query single element – supports both CSS and XPath.
        
        CRITICAL: Validate that selector is not too generic before querying.
        """
        try:
            # Check if selector is overly generic
            is_generic = False
            # Fix: Sanitize triple slashes
            if selector.startswith("///"):
                selector = selector.replace("///", "//")
                
            if selector_type == "xpath" or selector.startswith("//") or selector.startswith("(//"):
                # Check for known generic patterns
                # FIX: Don't flag 'contains' or specific attributes as generic
                generic_patterns = [
                    "//a[1]",  # First link on entire page
                    "//a[",     # Any indexed link - CAREFUL with this one
                    "//div[1]", # First div
                    "//p[1]",   # First paragraph
                ]
                
                for pattern in generic_patterns:
                    # FIX: Strict check - only flag if it literally matches the generic pattern at the end
                    # or if it's an indexed selector like //a[123]
                    if pattern in selector:
                        # Exclude false positives like //a[contains(@class...)]
                        # The pattern "//a[" matches "//a[contains" -> we must avoid this
                        if pattern == "//a[" and ("contains" in selector or "@" in selector):
                            continue
                            
                        is_generic = True
                        logger.warning(f"⚠️  GENERIC SELECTOR DETECTED: {selector}")
                        logger.warning(f"    This selector gets the FIRST match on the page, not the desired element!")
                        logger.warning(f"    Consider using a more specific selector with class/id/attribute")
                        break
                
                result = await page.query_selector(f"xpath={selector}")
            else:
                result = await page.query_selector(selector)
            return result
        except Exception as e:
            logger.debug(f"Query error for selector '{selector}': {e}")
            return None

    @staticmethod
    async def _query_all(page: Page, selector: str, selector_type: str = "css"):
        """Query all elements – supports both CSS and XPath."""
        try:
            if selector_type == "xpath" or selector.startswith("//") or selector.startswith("(//"):
                result = await page.query_selector_all(f"xpath={selector}")
            else:
                result = await page.query_selector_all(selector)
            return result
        except Exception:
            return []


    # ─────────────────────────────────────────────────────────────────────── #
    # Lazy content hydration                                                   #
    # ─────────────────────────────────────────────────────────────────────── #

    @staticmethod
    async def _hydrate_lazy_content(page: Page, fast: bool = False) -> None:
        """
        Hydrate lazy-loaded content by scrolling.
        fast=True: ultra-fast 3-step scroll for preview speed.
        """
        try:
            if fast:
                # Fast path: 4 quick scrolls to trigger lazy loaders
                # Justdial/Amazon often need a bit more than 2000px
                for pos in (800, 1800, 3500, 0):
                    try:
                        await page.evaluate(f"window.scrollTo(0, {pos})")
                        await asyncio.sleep(0.12)
                    except Exception:
                        break
                logger.info("   ✓ Fast hydration complete (4 steps)")
                return

            # Full hydration
            page_height = await page.evaluate(
                "() => Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)"
            )
            total_scroll = min(int(page_height * 0.8), 4000)
            step = 600
            scroll_count = 0
            for scroll_top in range(0, total_scroll + step, step):
                try:
                    await page.evaluate(f"window.scrollTo(0, {scroll_top})")
                    await asyncio.sleep(0.07)
                    scroll_count += 1
                except Exception as scroll_err:
                    if "Execution context was destroyed" in str(scroll_err):
                        break
                    raise
            try:
                await page.evaluate("window.scrollTo(0, 0)")
                await asyncio.sleep(0.15)
            except Exception:
                pass
            logger.info(f"   ✓ Hydrated lazy content ({scroll_count} scroll steps)")

        except Exception as e:
            logger.warning(f"  - Lazy hydration error (non-critical): {e}")

    # ─────────────────────────────────────────────────────────────────────── #
    # Popup handling                                                           #
    # ─────────────────────────────────────────────────────────────────────── #

    @staticmethod
    async def _close_popups(page: Page) -> None:
        """Close common popups, modals, and cookie banners."""
        close_selectors = [
            # Generic close buttons
            'button[aria-label*="close" i]',
            'button[aria-label*="dismiss" i]',
            '[data-dismiss="modal"]',
            '.modal .close',
            '.popup .close',
            '[class*="close-btn"]',
            '[class*="closeBtn"]',
            # JustDial specific
            '.jd-overlay-close',
            '.close-pop',
            '#close_pop',
            # Cookie banners
            'button:has-text("Accept")',
            'button:has-text("Got it")',
            'button:has-text("OK")',
            # Generic × buttons
            'button:has-text("×")',
            'button:has-text("✕")',
            # Notification opt-out
            'button:has-text("No thanks")',
            'button:has-text("Not now")',
        ]
        for selector in close_selectors:
            try:
                btn = await page.query_selector(selector)
                if btn and await btn.is_visible():
                    await btn.click()
                    await asyncio.sleep(0.4)
                    logger.info(f"Closed popup: {selector}")
            except Exception:
                continue

    @staticmethod
    def _name_from_url(href: str) -> Optional[str]:
        """Infer a title/name from a URL slug."""
        if not href: return None
        try:
            from urllib.parse import urlparse
            path = urlparse(href).path
            parts = [p for p in path.split("/") if p]
            if not parts: return None
            
            # Use last or second-to-last segment
            slug = parts[-1]
            
            # IMPROVEMENT: If last segment looks like an ID (JustDial format: 022PXX...), use the previous one
            is_id = bool(re.search(r'\d{10,}', slug)) or bool(re.search(r'[A-Z0-9]{15,}', slug))
            if is_id or len(slug) < 3:
                slug = parts[-2] if len(parts) > 1 else slug
                
            # Clean up: remove ID-like suffixes, replace dashes
            slug = re.sub(r"-[0-9a-fA-F0-9]{12,}$", "", slug) # hex IDs
            slug = re.sub(r"-[A-Z0-9_]{6,}$", "", slug)      # uppercase IDs
            
            # Simple dash/underscore to space
            txt = slug.replace("-", " ").replace("_", " ").strip()
            # Capitalize
            result = " ".join([w.capitalize() for w in txt.split() if w])
            # Final sanity check: if it still looks like a long ID, return None
            if re.search(r'\d{8,}', result.replace(" ", "")) and len(result) > 15:
                return None
            return result
        except Exception:
            return None
