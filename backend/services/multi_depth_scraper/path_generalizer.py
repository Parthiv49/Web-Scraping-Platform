"""
Path Generalizer
================
Converts a one-time click trail into a REUSABLE loop template.

Core Rule (Golden Rule)
-----------------------
When a user clicks ONE item inside a repeating container:
    → Assume they mean ALL items in that container.
    → Convert the click into a for-each loop.

This module:
1. Detects whether a click was inside a repeating container (uses DOM analysis)
2. Generalizes the specific URL clicked to a selector pattern
3. Produces a PathTemplate that the RecursiveReplayEngine can execute

Input (what the recorder gives us)
-----------------------------------
    [
        { from_url: "…/category", to_url: "…/product/123", selector: ".product-card a" },
        { from_url: "…/product/123", selected_fields: { title: "h1", price: ".price" } }
    ]

Output (what path generalizer produces)
-----------------------------------------
    PathTemplate {
        start_url: "…/category",
        levels: [
            {
                type: "list",
                item_selector: ".product-card",
                link_selector: "a",           ← generalized from first click
                pagination_selector: ".next",
                fields: {}                      ← nothing to extract at list level
            },
            {
                type: "detail",
                fields: { title: "h1", price: ".price" }
            }
        ]
    }

Similarity Matching
-------------------
When user selects 2+ items, derive the common pattern:
    item1_selector: "ul.products > li:nth-child(1)"
    item2_selector: "ul.products > li:nth-child(2)"
    → common_parent: "ul.products"
    → item_selector: "li"
"""

import logging
import re
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass, field

from .navigation_state_tree import NavigationNode, NavigationStateTree, PageType

logger = logging.getLogger(__name__)


@dataclass
class PathLevel:
    """A single level in the generalized path."""
    level: int
    page_type: PageType
    item_selector: Optional[str] = None  # e.g. ".product-card"
    link_selector: Optional[str] = None  # e.g. "a"  (relative to item)
    action_selector: Optional[str] = None  # combined selector used for click
    pagination_selector: Optional[str] = None
    scroll_required: bool = False
    max_pages: int = 100
    fields: Dict[str, str] = field(default_factory=dict)       # name → selector
    field_attributes: Dict[str, str] = field(default_factory=dict)  # name → attr
    list_fields: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "level": self.level,
            "type": self.page_type.value,
            "item_selector": self.item_selector,
            "link_selector": self.link_selector,
            "action_selector": self.action_selector,
            "pagination": self.pagination_selector,
            "scroll_required": self.scroll_required,
            "max_pages": self.max_pages,
            "fields": self.fields,
            "field_attributes": self.field_attributes,
            "list_fields": self.list_fields,
        }


@dataclass
class PathTemplate:
    """
    A fully generalized, replayable path template.

    This is the canonical structure for the RecursiveReplayEngine.
    """
    root_url: str
    levels: List[PathLevel] = field(default_factory=list)
    created_from: str = "generalized"  # "generalized" | "manual" | "loaded"

    # ------------------------------------------------------------------ #
    def get_list_level(self) -> Optional[PathLevel]:
        """Return the first LIST level."""
        for lv in self.levels:
            if lv.page_type == PageType.LIST:
                return lv
        return None

    def get_detail_level(self) -> Optional[PathLevel]:
        """Return the first DETAIL level."""
        for lv in self.levels:
            if lv.page_type == PageType.DETAIL:
                return lv
        return None

    def has_deeper_levels(self) -> bool:
        return len(self.levels) > 2

    def to_dict(self) -> Dict[str, Any]:
        return {
            "root_url": self.root_url,
            "created_from": self.created_from,
            "path": [lv.to_dict() for lv in self.levels],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PathTemplate":
        levels = []
        for lv in data.get("path", []):
            pg = PageType(lv.get("type", "unknown"))
            levels.append(PathLevel(
                level=lv.get("level", 0),
                page_type=pg,
                item_selector=lv.get("item_selector"),
                link_selector=lv.get("link_selector"),
                action_selector=lv.get("action_selector"),
                pagination_selector=lv.get("pagination"),
                scroll_required=lv.get("scroll_required", False),
                max_pages=lv.get("max_pages", 100),
                fields=lv.get("fields", {}),
                field_attributes=lv.get("field_attributes", {}),
                list_fields=lv.get("list_fields", []),
            ))
        return cls(
            root_url=data.get("root_url", ""),
            levels=levels,
            created_from=data.get("created_from", "loaded"),
        )


class PathGeneralizer:
    """
    Converts a NavigationStateTree (or raw action list) into a PathTemplate.

    Key transformations:
    1. Click inside repeating container → loop over all items
    2. Specific URL → selector pattern
    3. Multiple selected items → find common parent/class
    4. Recorded back navigation → confirm detail_page was visited
    """

    # ------------------------------------------------------------------ #
    # Main entry point                                                     #
    # ------------------------------------------------------------------ #

    def generalize(self, tree: NavigationStateTree) -> PathTemplate:
        """
        Convert a NavigationStateTree into a PathTemplate.

        Parameters
        ----------
        tree : NavigationStateTree built by NavigationRecorder

        Returns
        -------
        PathTemplate ready for RecursiveReplayEngine
        """
        if tree.root is None:
            logger.warning("Empty tree – returning minimal template")
            return PathTemplate(root_url="")

        logger.info("🔄 Generalizing navigation tree into path template…")

        path_template = PathTemplate(root_url=tree.root.url)

        # Walk the tree depth-first and build levels
        self._walk_node(tree.root, 0, path_template, tree)

        logger.info(
            f"✅ Path template: {len(path_template.levels)} levels, "
            f"root={path_template.root_url[:50]}"
        )
        return path_template

    # ------------------------------------------------------------------ #
    # Tree walking                                                         #
    # ------------------------------------------------------------------ #

    def _walk_node(
        self,
        node: NavigationNode,
        depth: int,
        template: PathTemplate,
        tree: NavigationStateTree,
    ) -> None:
        """Recursively walk tree and append levels to template."""
        level = self._node_to_level(node, depth)
        template.levels.append(level)

        for child in node.children:
            self._walk_node(child, depth + 1, template, tree)

    def _node_to_level(self, node: NavigationNode, depth: int) -> PathLevel:
        """Convert a NavigationNode to a PathLevel."""
        page_type = node.page_type
        if page_type == PageType.UNKNOWN:
            # Infer from structure
            if node.item_selector:
                page_type = PageType.LIST
            elif node.extract_fields:
                page_type = PageType.DETAIL
            elif depth == 0:
                page_type = PageType.ENTRY
            else:
                page_type = PageType.DETAIL

        lv = PathLevel(
            level=depth,
            page_type=page_type,
            item_selector=node.item_selector,
            link_selector=node.link_selector or self._extract_link_from_selector(node.action_selector),
            action_selector=node.action_selector,
            pagination_selector=node.pagination_selector,
            scroll_required=node.scroll_required,
            max_pages=node.max_pages,
            fields=dict(node.extract_fields),
            field_attributes=dict(node.extract_attributes),
            list_fields=list(node.metadata.get("list_fields", [])),
        )

        # KEY: If action was inside a repeating container, mark it repeatable
        if node.repeatable and node.item_selector:
            logger.info(
                f"  ↳ Level {depth}: converted single click to loop "
                f"over '{node.item_selector}'"
            )

        return lv

    # ------------------------------------------------------------------ #
    # From raw action list (fallback / compatibility)                     #
    # ------------------------------------------------------------------ #

    def generalize_from_actions(
        self,
        actions: List[Dict[str, Any]],
        start_url: str,
        extract_fields: Dict[int, Dict[str, str]],  # depth → {name: selector}
    ) -> PathTemplate:
        """
        Build a PathTemplate directly from a list of recorded actions.

        Useful when you have action dicts without a full NavigationStateTree.

        Parameters
        ----------
        actions       : list of action dicts (from recorder)
        start_url     : start URL
        extract_fields: depth-keyed dict of field_name → selector
        """
        template = PathTemplate(root_url=start_url, created_from="generalized")
        depth = 0
        url_stack: List[str] = [start_url]

        # Level 0: always the entry / list page
        list_level = PathLevel(
            level=0,
            page_type=PageType.LIST,
            fields=extract_fields.get(0, {}),
        )

        for action in actions:
            atype = action.get("type", "")

            if atype in ("click", "click_item"):
                within = action.get("within_item", False)
                container = action.get("item_container")
                inner = action.get("inner_selector")
                selector = action.get("selector", "")

                if within and container:
                    # *** GOLDEN RULE: one click → template for all ***
                    logger.info(
                        f"  ↳ Generalizing click inside '{container}' "
                        f"to loop with link='{inner or selector}'"
                    )
                    list_level.item_selector = container
                    list_level.link_selector = (
                        inner or self._extract_link_from_selector(selector)
                    )
                    list_level.action_selector = selector
                else:
                    # Not inside a container – could be category / tab navigation
                    pass

                # Going deeper
                depth += 1
                url_stack.append(action.get("url", ""))

            elif atype == "back":
                if len(url_stack) > 1:
                    url_stack.pop()
                depth = max(0, depth - 1)

            elif atype == "pagination":
                pag_sel = action.get("selector")
                if pag_sel:
                    list_level.pagination_selector = pag_sel

            elif atype in ("scroll", "infinite_scroll"):
                list_level.scroll_required = True

        # Commit the list level
        if list_level.item_selector:
            template.levels.append(list_level)
        else:
            # No repeating container detected – just entry page
            list_level.page_type = PageType.ENTRY
            template.levels.append(list_level)

        # Add detail level if we navigated deeper
        if depth > 0 or extract_fields.get(1):
            detail_level = PathLevel(
                level=1,
                page_type=PageType.DETAIL,
                fields=extract_fields.get(1, {}),
            )
            template.levels.append(detail_level)

            # Add any deeper levels
            for d in range(2, 6):
                if extract_fields.get(d):
                    template.levels.append(PathLevel(
                        level=d,
                        page_type=PageType.DETAIL,
                        fields=extract_fields[d],
                    ))

        return template

    # ------------------------------------------------------------------ #
    # Similarity matching                                                  #
    # ------------------------------------------------------------------ #

    def derive_container_from_samples(
        self,
        sample_selectors: List[str],
    ) -> Tuple[Optional[str], Optional[str]]:
        """
        Given 2+ CSS selectors for individual items, find:
        - The common container selector
        - The item selector (relative to container)

        Example
        -------
        Inputs:  ["ul.products > li:nth-child(1)", "ul.products > li:nth-child(2)"]
        Returns: ("ul.products", "li")
        """
        if not sample_selectors:
            return None, None

        if len(sample_selectors) == 1:
            # Try to split at last child combinator
            sel = sample_selectors[0]
            parts = [p.strip() for p in re.split(r"\s*>\s*|\s+", sel)]
            if len(parts) >= 2:
                # Remove nth-child from last part
                last = re.sub(r":nth-child\(\d+\)|:nth-of-type\(\d+\)", "", parts[-1])
                container = " > ".join(parts[:-1])
                return container, last
            return None, None

        # Find common prefix across all selectors (stop one before end – last = item)
        tokenized = [
            [p.strip() for p in re.split(r"\s*>\s*|\s+", s)]
            for s in sample_selectors
        ]

        min_len = min(len(t) for t in tokenized)
        common_parts: List[str] = []

        # Stop at min_len - 1 so the final segment becomes the item selector
        for i in range(min_len - 1):
            normalised = [
                re.sub(r":nth-child\(\d+\)|:nth-of-type\(\d+\)", "", t[i])
                for t in tokenized
            ]
            if len(set(normalised)) == 1:
                common_parts.append(normalised[0])
            else:
                break

        # Item selector = the last segment of the path, nth-stripped
        last_parts = [
            re.sub(r":nth-child\(\d+\)|:nth-of-type\(\d+\)", "", t[-1])
            for t in tokenized
        ]
        item_sel = last_parts[0] if len(set(last_parts)) == 1 else last_parts[0]

        if not common_parts:
            return None, item_sel

        # Container = common prefix joined
        container = " > ".join(common_parts)

        logger.info(f"  🔍 Derived container='{container}', item='{item_sel}'")
        return container, item_sel

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _extract_link_from_selector(selector: Optional[str]) -> str:
        """
        Given a full selector like '.product-card a.title',
        return the relative part: 'a.title'
        """
        if not selector:
            return "a"
        parts = [p.strip() for p in selector.split()]
        # Return last part
        return parts[-1] if parts else "a"

    def apply_similarity_matching(
        self,
        template: PathTemplate,
        sample_selectors: List[str],
    ) -> PathTemplate:
        """
        If we have sample selectors from user interactions (e.g. user selected
        item 1 and item 3), use them to improve the container/item selectors
        on the LIST level.
        """
        container, item = self.derive_container_from_samples(sample_selectors)
        list_level = template.get_list_level()
        if list_level and container:
            if not list_level.item_selector:
                list_level.item_selector = container
                logger.info(f"  ✅ Similarity match: container='{container}', item='{item}'")
            if not list_level.link_selector and item:
                list_level.link_selector = item
        return template
