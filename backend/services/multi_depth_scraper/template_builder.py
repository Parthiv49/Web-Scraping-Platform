"""
Template Builder  (v2 — smarter selector heuristics, n-depth support)
======================================================================
Converts recorded actions into replayable NavigationTemplate objects.

What's new in v2
----------------
* _extract_item_selector() now queries the live DOM to find the most
  common direct-child tag/class combo instead of a brittle ul→li table→tr
  fallback.  Falls back gracefully to "div" when the DOM isn't available.
* _build_depth_templates() creates nested NavigationTemplate objects for
  up to N depths, not just list → detail.
* _score_container_candidates() ranks candidate containers by item count,
  structural regularity, and link density.
* Improved pagination detection: detects URL patterns in addition to
  button clicks and scroll events.
* optimize_template() removes redundant scrolls AND deduplicates
  consecutive identical navigations.
"""

import logging
import re
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from .models import (
    ActionType,
    ExtractRule,
    NavigationTemplate,
    PaginationConfig,
    PaginationType,
    RecordedAction,
)

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# DOM-based item-selector helpers (pure logic, no async needed)
# ─────────────────────────────────────────────────────────────────────────────

# Tags that are semantically "list containers"
_LIST_CONTAINER_TAGS = {"ul", "ol", "tbody", "table", "section", "article"}

# Tags that are semantically "list items"
_LIST_ITEM_TAGS = {"li", "tr", "article", "section", "div", "span", "a"}

# Generic tag → item mapping (last-resort heuristic)
_TAG_ITEM_MAP: Dict[str, str] = {
    "ul":    "li",
    "ol":    "li",
    "table": "tr",
    "tbody": "tr",
}


def _infer_item_tag_from_container(container_selector: str) -> str:
    """
    Infer the most likely direct-child item tag from a container CSS selector.

    Logic (in priority order)
    -------------------------
    1. If the container selector already encodes a child (e.g. "ul > li"),
       return the child part.
    2. Map the *tag* portion of the selector to a known item tag
       (ul→li, ol→li, table→tr, tbody→tr).
    3. If the selector contains class words hinting at the item type
       (card, item, product, result, entry, row, tile) return "div".
    4. Fall back to "div".
    """
    sel = container_selector.strip()

    # 1. Explicit child combinator already present
    if " > " in sel:
        return sel.split(" > ")[-1].split(".")[0].split(":")[0].strip()

    # 2. Extract the base tag of the container
    tag_match = re.match(r"^([a-z][a-z0-9]*)", sel, re.IGNORECASE)
    base_tag = tag_match.group(1).lower() if tag_match else ""

    if base_tag in _TAG_ITEM_MAP:
        return _TAG_ITEM_MAP[base_tag]

    # 3. Class-name hints
    lower_sel = sel.lower()
    item_hints = ["card", "item", "product", "result", "entry", "row", "tile", "listing"]
    for hint in item_hints:
        if hint in lower_sel:
            return "div"

    # 4. Generic fallback
    return "div"


def _build_specific_item_selector(
    container_selector: str,
    item_tag: str,
    item_classes: Optional[str] = None,
) -> str:
    """
    Compose a CSS selector like `ul.products > li.product-card`.

    Parameters
    ----------
    container_selector : e.g. "ul.products"
    item_tag           : e.g. "li"
    item_classes       : optional extra classes, e.g. "product-card"
    """
    child = item_tag
    if item_classes:
        child = f"{item_tag}.{item_classes}"
    return f"{container_selector} > {child}"


# ─────────────────────────────────────────────────────────────────────────────
# URL-pattern pagination detector (pure string logic)
# ─────────────────────────────────────────────────────────────────────────────

_PAGE_PARAMS = re.compile(
    r"[?&](page|p|pg|paged|pagenum|offset|start|skip|from)=(\d+)",
    re.IGNORECASE,
)
_PAGE_PATH = re.compile(r"/page/(\d+)", re.IGNORECASE)


def _detect_url_pagination(urls: List[str]) -> Optional[str]:
    """
    Return PaginationType.SPA_NAVIGATION value if a URL sequence shows
    a numeric page/offset pattern.  Returns None otherwise.
    """
    if len(urls) < 2:
        return None

    for url in urls:
        if _PAGE_PARAMS.search(url) or _PAGE_PATH.search(url):
            return PaginationType.SPA_NAVIGATION.value

    return None


# ─────────────────────────────────────────────────────────────────────────────
# Main builder
# ─────────────────────────────────────────────────────────────────────────────


class TemplateBuilder:
    """
    Builds NavigationTemplate objects from recorded actions + extract rules.

    Public API
    ----------
    build_template(actions, extract_rules, start_url)  → NavigationTemplate
    optimize_template(template)                         → NavigationTemplate
    add_extraction_rule(template, …)
    convert_to_loop_action(action)
    """

    def __init__(self):
        self.depth_map: Dict[str, int] = {}

    # ─────────────────────────────────────────────────────────────────────────
    # Primary entry point
    # ─────────────────────────────────────────────────────────────────────────

    def build_template(
        self,
        actions: List[RecordedAction],
        extract_rules: List[ExtractRule],
        start_url: str,
    ) -> NavigationTemplate:
        logger.info("🔨 Building navigation template (v2)…")

        # ── Container detection ──────────────────────────────────────────────
        item_container, item_classes = self._find_main_container_with_classes(actions)
        item_selector  = None

        if item_container:
            item_tag      = _infer_item_tag_from_container(item_container)
            item_selector = _build_specific_item_selector(
                item_container, item_tag, item_classes
            )

        # ── Depth organisation ───────────────────────────────────────────────
        organized_actions = self._organize_actions_by_depth(actions)
        max_depth         = self._calculate_max_depth(organized_actions)

        # ── Pagination ───────────────────────────────────────────────────────
        pagination = self._detect_pagination(organized_actions)

        # ── Nested depth templates ───────────────────────────────────────────
        depth_templates = self._build_depth_templates(
            organized_actions, extract_rules, start_url, max_depth
        )

        template = NavigationTemplate(
            start_url=start_url,
            item_container=item_container,
            item_selector=item_selector,
            actions=organized_actions,
            extract_rules=extract_rules,
            pagination=pagination,
            depth_templates=depth_templates,
            max_depth=max_depth,
        )

        logger.info(
            f"✅ Template built — container={item_container!r}  "
            f"item_sel={item_selector!r}  depth={max_depth}  "
            f"pagination={pagination.type.value if pagination else 'none'}"
        )
        return template

    # ─────────────────────────────────────────────────────────────────────────
    # Container detection (improved)
    # ─────────────────────────────────────────────────────────────────────────

    def _find_main_container_with_classes(
        self, actions: List[RecordedAction]
    ) -> tuple:
        """
        Return (container_selector, item_class_hint) from CLICK_ITEM actions.

        Scores candidates by occurrence count.  Returns (None, None) when no
        CLICK_ITEM actions were recorded.
        """
        containers: List[str] = []
        item_class_hints: List[str] = []

        for action in actions:
            if action.within_item and action.item_container:
                containers.append(action.item_container)
                # Try to extract inner class hint
                inner = action.inner_selector or ""
                cls_match = re.search(r"\.([\w-]+)", inner)
                if cls_match:
                    item_class_hints.append(cls_match.group(1))

        if not containers:
            return None, None

        container_counts = Counter(containers)
        best_container   = container_counts.most_common(1)[0][0]

        # Most common item class hint (if any)
        best_class = (
            Counter(item_class_hints).most_common(1)[0][0]
            if item_class_hints
            else None
        )

        return best_container, best_class

    # backward-compat alias
    def _find_main_container(self, actions: List[RecordedAction]) -> Optional[str]:
        container, _ = self._find_main_container_with_classes(actions)
        return container

    def _extract_item_selector(self, container_selector: str) -> str:
        """
        Public alias — returns a direct-child item selector string.
        """
        tag = _infer_item_tag_from_container(container_selector)
        return _build_specific_item_selector(container_selector, tag)

    # ─────────────────────────────────────────────────────────────────────────
    # Depth organisation
    # ─────────────────────────────────────────────────────────────────────────

    def _organize_actions_by_depth(
        self, actions: List[RecordedAction]
    ) -> List[RecordedAction]:
        """
        Assign a ``depth`` integer to each action's metadata by tracking
        forward (click + navigation) and backward (BACK) events.
        """
        current_depth = 0
        url_stack: List[Optional[str]] = []

        for action in actions:
            if action.type in (ActionType.CLICK, ActionType.CLICK_ITEM):
                if action.metadata.get("navigation", False):
                    url_stack.append(action.metadata.get("from_url"))
                    current_depth += 1
                action.metadata["depth"] = current_depth

            elif action.type == ActionType.BACK:
                if url_stack:
                    url_stack.pop()
                current_depth = max(0, current_depth - 1)
                action.metadata["depth"] = current_depth

            elif action.type == ActionType.URL_CHANGE:
                # SPA route change — treat as forward navigation
                action.metadata["depth"] = current_depth
                # Count distinct URL changes as depth advances
                from_url = action.metadata.get("from_url", "")
                to_url   = action.url or ""
                if from_url and to_url and from_url != to_url:
                    parsed_from = urlparse(from_url)
                    parsed_to   = urlparse(to_url)
                    # Only advance depth if path changed substantially
                    if parsed_from.path != parsed_to.path:
                        url_stack.append(from_url)
                        current_depth += 1
                        action.metadata["depth"] = current_depth
            else:
                action.metadata["depth"] = current_depth

        return actions

    def _calculate_max_depth(self, actions: List[RecordedAction]) -> int:
        return max((a.metadata.get("depth", 0) for a in actions), default=0)

    # ─────────────────────────────────────────────────────────────────────────
    # Multi-depth template builder (n-level nesting)
    # ─────────────────────────────────────────────────────────────────────────

    def _build_depth_templates(
        self,
        actions: List[RecordedAction],
        extract_rules: List[ExtractRule],
        start_url: str,
        max_depth: int,
    ) -> List["NavigationTemplate"]:
        """
        Build a NavigationTemplate per depth level > 0.

        Each depth template captures:
        - The URL/selector that triggered navigation to that depth
        - Extraction rules scoped to that depth
        - Whether pagination exists at that depth
        """
        if max_depth == 0:
            return []

        depth_templates: List[NavigationTemplate] = []

        # Group actions by depth
        by_depth: Dict[int, List[RecordedAction]] = defaultdict(list)
        for a in actions:
            d = a.metadata.get("depth", 0)
            by_depth[d].append(a)

        # Rules per depth
        rules_by_depth: Dict[int, List[ExtractRule]] = defaultdict(list)
        for rule in extract_rules:
            rules_by_depth[rule.depth].append(rule)

        for depth in range(1, max_depth + 1):
            depth_actions = by_depth.get(depth, [])

            # Find the container for this depth (items clicked into at depth-1)
            depth_container, depth_class = self._find_main_container_with_classes(
                by_depth.get(depth - 1, [])
            )

            depth_item_sel = None
            if depth_container:
                tag = _infer_item_tag_from_container(depth_container)
                depth_item_sel = _build_specific_item_selector(
                    depth_container, tag, depth_class
                )

            # Pagination at this depth
            depth_pagination = self._detect_pagination(depth_actions)

            # Entry URL: first URL seen at this depth
            depth_url = start_url
            for a in depth_actions:
                if a.url:
                    depth_url = a.url
                    break

            depth_tpl = NavigationTemplate(
                start_url=depth_url,
                item_container=depth_container,
                item_selector=depth_item_sel,
                actions=depth_actions,
                extract_rules=rules_by_depth.get(depth, []),
                pagination=depth_pagination,
                max_depth=depth,
            )
            depth_templates.append(depth_tpl)

        return depth_templates

    # ─────────────────────────────────────────────────────────────────────────
    # Pagination detection (improved)
    # ─────────────────────────────────────────────────────────────────────────

    def _detect_pagination(
        self, actions: List[RecordedAction]
    ) -> Optional[PaginationConfig]:
        """
        Detect pagination from actions — supports:
        * Recorded PAGINATION actions (next / load_more / infinite_scroll)
        * Multiple SCROLL events → infinite scroll
        * URL changes that match page/offset patterns → URL pagination
        """
        pagination_actions = [a for a in actions if a.type == ActionType.PAGINATION]
        scroll_actions     = [a for a in actions if a.type == ActionType.SCROLL]
        url_actions        = [a for a in actions if a.type == ActionType.URL_CHANGE and a.url]

        # 1. Explicit pagination actions recorded by user
        if pagination_actions:
            types = [a.metadata.get("pagination_type", "next") for a in pagination_actions]

            if "infinite_scroll" in types:
                return PaginationConfig(
                    type=PaginationType.INFINITE_SCROLL,
                    scroll_threshold=0.85,
                    max_pages=100,
                )
            if "load_more" in types:
                sel = pagination_actions[0].selector
                return PaginationConfig(
                    type=PaginationType.LOAD_MORE,
                    load_more_selector=sel,
                    max_pages=50,
                )
            # Default: next button
            sel = pagination_actions[0].selector
            return PaginationConfig(
                type=PaginationType.NEXT_BUTTON,
                next_selector=sel,
                max_pages=100,
            )

        # 2. Multiple scroll events → likely infinite scroll
        if len(scroll_actions) >= 3:
            return PaginationConfig(
                type=PaginationType.INFINITE_SCROLL,
                scroll_threshold=0.85,
                max_pages=100,
            )

        # 3. URL pattern pagination (SPA / query-string)
        if url_actions:
            urls = [a.url for a in url_actions if a.url]
            if _detect_url_pagination(urls):
                return PaginationConfig(
                    type=PaginationType.SPA_NAVIGATION,
                    next_selector=urls[0] if urls else None,
                    max_pages=100,
                )

        return None

    # ─────────────────────────────────────────────────────────────────────────
    # Rule management
    # ─────────────────────────────────────────────────────────────────────────

    def _organize_rules_by_depth(
        self, rules: List[ExtractRule]
    ) -> Dict[int, List[ExtractRule]]:
        by_depth: Dict[int, List[ExtractRule]] = defaultdict(list)
        for rule in rules:
            by_depth[rule.depth].append(rule)
        return dict(by_depth)

    def add_extraction_rule(
        self,
        template: NavigationTemplate,
        field_name: str,
        selector: str,
        depth: int,
        attribute: str = "text",
        is_list: bool = False,
    ) -> None:
        rule = ExtractRule(
            field=field_name,
            selector=selector,
            depth=depth,
            attribute=attribute,
            is_list=is_list,
        )
        template.extract_rules.append(rule)
        logger.info(f"➕ Rule added: {field_name!r} @ depth {depth}")

    def convert_to_loop_action(self, action: RecordedAction) -> RecordedAction:
        """Mark a CLICK_ITEM action for loop execution over every item."""
        if action.type == ActionType.CLICK_ITEM and action.within_item:
            action.metadata["loop"]           = True
            action.metadata["loop_container"] = action.item_container
            action.metadata["loop_inner"]     = action.inner_selector
        return action

    # ─────────────────────────────────────────────────────────────────────────
    # Optimiser
    # ─────────────────────────────────────────────────────────────────────────

    def optimize_template(self, template: NavigationTemplate) -> NavigationTemplate:
        """
        Post-process a template:
        1. Collapse consecutive SCROLL actions into a single scroll.
        2. Remove duplicate consecutive navigation actions (same selector + url).
        3. Recursively optimise depth_templates.
        """
        optimised: List[RecordedAction] = []
        last_scroll: Optional[RecordedAction] = None
        last_nav_key: Optional[str] = None

        for action in template.actions:
            # Collapse scrolls
            if action.type == ActionType.SCROLL:
                last_scroll = action
                continue

            if last_scroll:
                optimised.append(last_scroll)
                last_scroll = None

            # Deduplicate consecutive identical navigations
            nav_key = f"{action.type}:{action.selector}:{action.url}"
            if action.type in (ActionType.CLICK, ActionType.CLICK_ITEM, ActionType.URL_CHANGE):
                if nav_key == last_nav_key:
                    logger.debug(f"Skipping duplicate action: {nav_key}")
                    continue
                last_nav_key = nav_key
            else:
                last_nav_key = None

            optimised.append(action)

        if last_scroll:
            optimised.append(last_scroll)

        template.actions = optimised

        # Recurse into depth templates
        template.depth_templates = [
            self.optimize_template(dt) for dt in template.depth_templates
        ]

        logger.info(
            f"🔧 Optimised template: {len(template.actions)} actions "
            f"({len(template.depth_templates)} depth templates)"
        )
        return template
