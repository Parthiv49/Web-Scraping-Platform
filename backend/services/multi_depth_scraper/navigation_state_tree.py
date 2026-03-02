"""
Navigation State Tree
=====================
Tracks navigation as a reusable tree of nodes rather than a one-time click trail.

Every node represents a PAGE TYPE with:
  - how to reach it (action / selector)
  - what kind of page it is (list / detail / pagination)
  - what selectors were used
  - what fields to extract

The tree can then be replayed for ALL items, not just the one the user clicked.

Architecture:
  root (entry page)
   └── list_page_node      (LEVEL 1 – list / category)
         ├── pagination     (optional)
         └── detail_node   (LEVEL 2 – item detail template)
               └── sub_detail_node  (LEVEL 3 – deeper e.g. reviews)
"""

from __future__ import annotations
import uuid
import logging
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field
from enum import Enum

logger = logging.getLogger(__name__)


class PageType(str, Enum):
    """Classified page types"""
    ENTRY = "entry"        # Start / home page
    LIST = "list"          # Repeating items – category, search results, etc.
    DETAIL = "detail"      # Single item detail page
    PAGINATION = "pagination"  # Intermediate pagination hop
    UNKNOWN = "unknown"


@dataclass
class NavigationNode:
    """
    A single node in the navigation state tree.

    Attributes
    ----------
    node_id         : unique identifier
    url             : URL of this page (or URL pattern)
    page_type       : LIST / DETAIL / ENTRY / …
    parent_id       : node_id of the parent node (None = root)
    action_selector : CSS selector that was used to reach this node
                      (e.g. '.product-card a')
    item_selector   : selector for repeating items on LIST pages
    link_selector   : inner selector inside each item that opens the child
    extract_fields  : field_name → CSS selector mapping for this depth
    pagination_selector : selector for "next page" if this is a LIST node
    scroll_required : True if this page needs scroll-to-load
    max_pages       : max pagination pages
    children        : child NavigationNodes (deeper levels)
    repeatable      : True means replay for ALL items, not just the recorded one
    confidence      : detection confidence 0.0–1.0
    metadata        : any extra info
    """
    node_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    url: str = ""
    page_type: PageType = PageType.UNKNOWN
    parent_id: Optional[str] = None

    # How we GOT to this page
    action_selector: Optional[str] = None   # The selector that was clicked
    action_type: str = "click"              # click / scroll / url

    # LIST page specifics
    item_selector: Optional[str] = None     # e.g. '.product-card'
    link_selector: Optional[str] = None     # e.g. 'a' (relative to item)
    pagination_selector: Optional[str] = None
    scroll_required: bool = False
    max_pages: int = 100

    # DETAIL page specifics
    extract_fields: Dict[str, str] = field(default_factory=dict)  # name → selector
    extract_attributes: Dict[str, str] = field(default_factory=dict)  # name → attribute

    # Tree structure
    children: List["NavigationNode"] = field(default_factory=list)

    # Quality
    repeatable: bool = True
    confidence: float = 1.0
    metadata: Dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------ #
    def add_child(self, child: "NavigationNode") -> None:
        """Attach a child node and set its parent_id."""
        child.parent_id = self.node_id
        self.children.append(child)

    def get_depth(self) -> int:
        """Return 0 for root, 1 for first-level children, etc."""
        depth = 0
        node = self
        # We trace via parent_id references stored on the tree
        while node.parent_id is not None:
            depth += 1
            break  # depth is relative, caller walks the tree
        return depth

    def to_dict(self) -> Dict[str, Any]:
        return {
            "node_id": self.node_id,
            "url": self.url,
            "page_type": self.page_type.value,
            "parent_id": self.parent_id,
            "action_selector": self.action_selector,
            "action_type": self.action_type,
            "item_selector": self.item_selector,
            "link_selector": self.link_selector,
            "pagination_selector": self.pagination_selector,
            "scroll_required": self.scroll_required,
            "max_pages": self.max_pages,
            "extract_fields": self.extract_fields,
            "extract_attributes": self.extract_attributes,
            "children": [c.to_dict() for c in self.children],
            "repeatable": self.repeatable,
            "confidence": self.confidence,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "NavigationNode":
        node = cls(
            node_id=data.get("node_id", str(uuid.uuid4())[:8]),
            url=data.get("url", ""),
            page_type=PageType(data.get("page_type", "unknown")),
            parent_id=data.get("parent_id"),
            action_selector=data.get("action_selector"),
            action_type=data.get("action_type", "click"),
            item_selector=data.get("item_selector"),
            link_selector=data.get("link_selector"),
            pagination_selector=data.get("pagination_selector"),
            scroll_required=data.get("scroll_required", False),
            max_pages=data.get("max_pages", 100),
            extract_fields=data.get("extract_fields", {}),
            extract_attributes=data.get("extract_attributes", {}),
            repeatable=data.get("repeatable", True),
            confidence=data.get("confidence", 1.0),
            metadata=data.get("metadata", {}),
        )
        for child_data in data.get("children", []):
            node.children.append(NavigationNode.from_dict(child_data))
        return node


class NavigationStateTree:
    """
    Full navigation tree built from user's recorded session.

    The tree is built incrementally as the user navigates:
        record_navigation(from_url, to_url, selector, page_context)

    Then at scrape-time the RecursiveReplayEngine walks the tree depth-first
    and replays every repeatable action for ALL items.

    Usage
    -----
    tree = NavigationStateTree()
    tree.record_entry("https://example.com/category/shoes")

    # user clicked a product link
    tree.record_navigation(
        from_url="https://example.com/category/shoes",
        to_url="https://example.com/product/123",
        selector=".product-card a",
        within_repeating_container=True,
        item_container=".product-card",
    )

    # on detail page, user selected fields
    tree.add_extract_field(
        url="https://example.com/product/123",
        field_name="title",
        selector="h1.product-title",
    )

    template = tree.to_path_template()
    """

    def __init__(self):
        self.root: Optional[NavigationNode] = None
        self._nodes_by_url: Dict[str, NavigationNode] = {}
        self._current_node: Optional[NavigationNode] = None

    # ------------------------------------------------------------------ #
    # Building the tree                                                    #
    # ------------------------------------------------------------------ #

    def record_entry(self, url: str) -> NavigationNode:
        """Record the entry/starting page."""
        node = NavigationNode(
            url=url,
            page_type=PageType.ENTRY,
        )
        self.root = node
        self._nodes_by_url[url] = node
        self._current_node = node
        logger.info(f"🌱 Navigation tree root: {url}")
        return node

    def record_navigation(
        self,
        from_url: str,
        to_url: str,
        selector: str,
        *,
        within_repeating_container: bool = False,
        item_container: Optional[str] = None,
        item_selector: Optional[str] = None,
        from_page_type: Optional[PageType] = None,
        to_page_type: Optional[PageType] = None,
    ) -> NavigationNode:
        """
        Record a navigation from one page to another.

        If the click was inside a repeating container the action is marked
        repeatable=True so the replay engine can loop over ALL items.

        Parameters
        ----------
        from_url    : URL of the page the user was on
        to_url      : URL of the page navigated TO
        selector    : the selector that was clicked
                      NOTE: store the PATTERN (e.g. '.product-card a'),
                      NOT the fixed URL (/product/123)
        within_repeating_container : True if click was inside a list-item
        item_container : container selector (e.g. '.product-card')
        item_selector  : item selector relative to container (e.g. 'a')
        """
        # Get or create the parent node
        parent_node = self._nodes_by_url.get(from_url)
        if parent_node is None:
            if self.root is None:
                parent_node = self.record_entry(from_url)
            else:
                # Create a node for this URL if we don't have it yet
                parent_node = NavigationNode(url=from_url, page_type=PageType.UNKNOWN)
                self._nodes_by_url[from_url] = parent_node

        # If from_page_type given, update
        if from_page_type and parent_node.page_type == PageType.UNKNOWN:
            parent_node.page_type = from_page_type

        # Update list-page details on parent if within repeating container
        if within_repeating_container and item_container:
            parent_node.page_type = PageType.LIST
            parent_node.item_selector = item_container
            parent_node.link_selector = item_selector or selector
            parent_node.metadata["raw_click_selector"] = selector

        # Create (or update) child node
        child_node = self._nodes_by_url.get(to_url)
        if child_node is None:
            child_node = NavigationNode(
                url=to_url,
                page_type=to_page_type or PageType.UNKNOWN,
                action_selector=selector,
                action_type="click",
                repeatable=within_repeating_container,
            )
            self._nodes_by_url[to_url] = child_node
            parent_node.add_child(child_node)
        else:
            # Update action selector on existing node
            child_node.action_selector = selector
            child_node.repeatable = within_repeating_container

        self._current_node = child_node
        logger.info(
            f"🔗 Recorded navigation: {from_url[:40]} → {to_url[:40]} "
            f"via '{selector}' (repeatable={within_repeating_container})"
        )
        return child_node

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

        Creates the node if not yet tracked.
        """
        node = self._nodes_by_url.get(url)
        if node is None:
            node = NavigationNode(url=url, page_type=PageType.DETAIL)
            self._nodes_by_url[url] = node
            if self._current_node is not None:
                self._current_node.add_child(node)

        node.extract_fields[field_name] = selector
        if attribute != "text":
            node.extract_attributes[field_name] = attribute
        if is_list:
            node.metadata.setdefault("list_fields", []).append(field_name)

    def set_pagination(
        self,
        url: str,
        pagination_selector: str,
        scroll_required: bool = False,
        max_pages: int = 100,
    ) -> None:
        """Set pagination info on a LIST node."""
        node = self._nodes_by_url.get(url)
        if node:
            node.pagination_selector = pagination_selector
            node.scroll_required = scroll_required
            node.max_pages = max_pages
            logger.info(f"📄 Pagination set on {url[:50]}: {pagination_selector}")

    def set_page_type(self, url: str, page_type: PageType) -> None:
        """Explicitly set the page type for a URL."""
        node = self._nodes_by_url.get(url)
        if node:
            node.page_type = page_type

    def record_back_navigation(self, from_url: str, to_url: str) -> None:
        """Record browser back — just update current node pointer."""
        self._current_node = self._nodes_by_url.get(to_url)
        logger.debug(f"⬅️ Back: {from_url[:40]} → {to_url[:40]}")

    # ------------------------------------------------------------------ #
    # Querying                                                             #
    # ------------------------------------------------------------------ #

    def get_node(self, url: str) -> Optional[NavigationNode]:
        return self._nodes_by_url.get(url)

    def get_current_node(self) -> Optional[NavigationNode]:
        return self._current_node

    def get_list_nodes(self) -> List[NavigationNode]:
        """Return all nodes classified as LIST pages."""
        return [n for n in self._nodes_by_url.values() if n.page_type == PageType.LIST]

    def get_detail_nodes(self) -> List[NavigationNode]:
        """Return all nodes classified as DETAIL pages."""
        return [n for n in self._nodes_by_url.values() if n.page_type == PageType.DETAIL]

    def depth_of(self, node: NavigationNode) -> int:
        """Return the depth of a node (root = 0)."""
        depth = 0
        current = node
        while current.parent_id is not None:
            parent = self._find_by_id(current.parent_id)
            if parent is None:
                break
            current = parent
            depth += 1
        return depth

    def _find_by_id(self, node_id: str) -> Optional[NavigationNode]:
        for n in self._nodes_by_url.values():
            if n.node_id == node_id:
                return n
        return None

    # ------------------------------------------------------------------ #
    # Export                                                               #
    # ------------------------------------------------------------------ #

    def to_path_template(self) -> Dict[str, Any]:
        """
        Serialize to the canonical path template format:

        {
          "root_url": "...",
          "path": [
            {
              "level": 0,
              "type": "list",
              "item_selector": ".product-card",
              "link_selector": "a",
              "pagination": ".next",
              "fields": { ... }
            },
            {
              "level": 1,
              "type": "detail",
              "fields": { "title": ".title", "price": ".price" }
            }
          ]
        }
        """
        if self.root is None:
            return {"root_url": "", "path": []}

        path = []
        self._build_path(self.root, 0, path)

        return {
            "root_url": self.root.url,
            "path": path,
        }

    def _build_path(
        self,
        node: NavigationNode,
        level: int,
        path: List[Dict[str, Any]],
    ) -> None:
        entry: Dict[str, Any] = {
            "level": level,
            "node_id": node.node_id,
            "type": node.page_type.value,
            "url": node.url,
            "fields": node.extract_fields,
        }

        if node.page_type == PageType.LIST:
            entry["item_selector"] = node.item_selector
            entry["link_selector"] = node.link_selector
            entry["pagination"] = node.pagination_selector
            entry["scroll_required"] = node.scroll_required
            entry["max_pages"] = node.max_pages

        if node.extract_attributes:
            entry["field_attributes"] = node.extract_attributes

        path.append(entry)

        for child in node.children:
            self._build_path(child, level + 1, path)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "root": self.root.to_dict() if self.root else None,
            "node_count": len(self._nodes_by_url),
            "path_template": self.to_path_template(),
        }

    def __repr__(self) -> str:
        if self.root is None:
            return "NavigationStateTree(empty)"
        return (
            f"NavigationStateTree(root={self.root.url[:40]!r}, "
            f"nodes={len(self._nodes_by_url)})"
        )
