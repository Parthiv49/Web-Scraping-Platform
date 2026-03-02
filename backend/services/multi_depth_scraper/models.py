"""
Universal Multi-Depth Scraping Engine - Data Models
====================================================
All data structures for recording, templating, and replaying navigation.
"""

from typing import List, Dict, Any, Optional, Set
from dataclasses import dataclass, field, asdict
from datetime import datetime
from enum import Enum
import json


class ActionType(str, Enum):
    """Types of recorded actions"""
    CLICK = "click"
    CLICK_ITEM = "click_item"  # Click inside repeating item
    SCROLL = "scroll"
    PAGINATION = "pagination"
    INFINITE_SCROLL = "infinite_scroll"
    LOAD_MORE = "load_more"
    URL_CHANGE = "url_change"
    BACK = "back"
    WAIT = "wait"


class PaginationType(str, Enum):
    """Types of pagination"""
    NEXT_BUTTON = "next_button"
    INFINITE_SCROLL = "infinite_scroll"
    LOAD_MORE = "load_more"
    PAGE_NUMBERS = "page_numbers"
    SPA_NAVIGATION = "spa_navigation"
    NONE = "none"


@dataclass
class RecordedAction:
    """Single recorded user action"""
    type: ActionType
    selector: Optional[str] = None
    url: Optional[str] = None
    within_item: bool = False  # True if action was inside repeating container
    item_container: Optional[str] = None  # Container selector if within_item
    inner_selector: Optional[str] = None  # Selector relative to item
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        return {
            "type": self.type.value if isinstance(self.type, ActionType) else self.type,
            "selector": self.selector,
            "url": self.url,
            "within_item": self.within_item,
            "item_container": self.item_container,
            "inner_selector": self.inner_selector,
            "timestamp": self.timestamp,
            "metadata": self.metadata
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RecordedAction":
        """Create from dictionary"""
        return cls(
            type=ActionType(data["type"]) if isinstance(data.get("type"), str) else data["type"],
            selector=data.get("selector"),
            url=data.get("url"),
            within_item=data.get("within_item", False),
            item_container=data.get("item_container"),
            inner_selector=data.get("inner_selector"),
            timestamp=data.get("timestamp", datetime.now().isoformat()),
            metadata=data.get("metadata", {})
        )


@dataclass
class ExtractRule:
    """Field extraction rule"""
    field: str
    selector: str
    depth: int = 0  # 0 = list page, 1 = detail, 2 = deeper, etc.
    attribute: str = "text"  # text, href, src, etc.
    is_list: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        return {
            "field": self.field,
            "selector": self.selector,
            "depth": self.depth,
            "attribute": self.attribute,
            "is_list": self.is_list,
            "metadata": self.metadata
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExtractRule":
        """Create from dictionary"""
        return cls(
            field=data["field"],
            selector=data["selector"],
            depth=data.get("depth", 0),
            attribute=data.get("attribute", "text"),
            is_list=data.get("is_list", False),
            metadata=data.get("metadata", {})
        )


@dataclass
class RepeatingContainer:
    """Detected repeating container pattern"""
    container_selector: str
    item_selector: str
    item_count: int
    confidence: float = 1.0
    sample_items: List[str] = field(default_factory=list)  # Sample item selectors
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        return {
            "container_selector": self.container_selector,
            "item_selector": self.item_selector,
            "item_count": self.item_count,
            "confidence": self.confidence,
            "sample_items": self.sample_items
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RepeatingContainer":
        """Create from dictionary"""
        return cls(
            container_selector=data["container_selector"],
            item_selector=data["item_selector"],
            item_count=data["item_count"],
            confidence=data.get("confidence", 1.0),
            sample_items=data.get("sample_items", [])
        )


@dataclass
class PaginationConfig:
    """Pagination configuration"""
    type: PaginationType
    next_selector: Optional[str] = None
    load_more_selector: Optional[str] = None
    scroll_threshold: float = 0.8  # For infinite scroll
    max_pages: int = 100
    wait_after_action: float = 2.0  # Seconds to wait after pagination action
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        return {
            "type": self.type.value if isinstance(self.type, PaginationType) else self.type,
            "next_selector": self.next_selector,
            "load_more_selector": self.load_more_selector,
            "scroll_threshold": self.scroll_threshold,
            "max_pages": self.max_pages,
            "wait_after_action": self.wait_after_action
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PaginationConfig":
        """Create from dictionary"""
        return cls(
            type=PaginationType(data["type"]) if isinstance(data.get("type"), str) else data["type"],
            next_selector=data.get("next_selector"),
            load_more_selector=data.get("load_more_selector"),
            scroll_threshold=data.get("scroll_threshold", 0.8),
            max_pages=data.get("max_pages", 100),
            wait_after_action=data.get("wait_after_action", 2.0)
        )


@dataclass
class NavigationTemplate:
    """Complete navigation template for multi-depth scraping"""
    start_url: str
    item_container: Optional[str] = None  # Main repeating container
    item_selector: Optional[str] = None  # Individual item selector
    actions: List[RecordedAction] = field(default_factory=list)
    extract_rules: List[ExtractRule] = field(default_factory=list)
    pagination: Optional[PaginationConfig] = None
    depth_templates: List["NavigationTemplate"] = field(default_factory=list)  # For nested navigation
    max_depth: int = 3
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        return {
            "start_url": self.start_url,
            "item_container": self.item_container,
            "item_selector": self.item_selector,
            "actions": [a.to_dict() for a in self.actions],
            "extract_rules": [r.to_dict() for r in self.extract_rules],
            "pagination": self.pagination.to_dict() if self.pagination else None,
            "depth_templates": [t.to_dict() for t in self.depth_templates],
            "max_depth": self.max_depth,
            "created_at": self.created_at
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "NavigationTemplate":
        """Create from dictionary"""
        template = cls(
            start_url=data["start_url"],
            item_container=data.get("item_container"),
            item_selector=data.get("item_selector"),
            actions=[RecordedAction.from_dict(a) for a in data.get("actions", [])],
            extract_rules=[ExtractRule.from_dict(r) for r in data.get("extract_rules", [])],
            pagination=PaginationConfig.from_dict(data["pagination"]) if data.get("pagination") else None,
            depth_templates=[cls.from_dict(t) for t in data.get("depth_templates", [])],
            max_depth=data.get("max_depth", 3),
            created_at=data.get("created_at", datetime.now().isoformat())
        )
        return template
    
    def to_json(self) -> str:
        """Convert to JSON string"""
        return json.dumps(self.to_dict(), indent=2)
    
    @classmethod
    def from_json(cls, json_str: str) -> "NavigationTemplate":
        """Create from JSON string"""
        return cls.from_dict(json.loads(json_str))


@dataclass
class ScrapedRecord:
    """Single scraped data record (merged from all depths)"""
    url: str
    data: Dict[str, Any] = field(default_factory=dict)
    depth: int = 0
    parent_url: Optional[str] = None
    scraped_at: str = field(default_factory=lambda: datetime.now().isoformat())
    
    def merge(self, other_data: Dict[str, Any]) -> None:
        """Merge additional data into this record"""
        self.data.update(other_data)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        return {
            "url": self.url,
            "data": self.data,
            "depth": self.depth,
            "parent_url": self.parent_url,
            "scraped_at": self.scraped_at
        }


@dataclass
class CrawlProgress:
    """Track crawling progress"""
    total_items: int = 0
    processed_items: int = 0
    current_page: int = 1
    total_pages: int = 0
    current_depth: int = 0
    errors: List[str] = field(default_factory=list)
    started_at: str = field(default_factory=lambda: datetime.now().isoformat())
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        return {
            "total_items": self.total_items,
            "processed_items": self.processed_items,
            "current_page": self.current_page,
            "total_pages": self.total_pages,
            "current_depth": self.current_depth,
            "errors": self.errors,
            "started_at": self.started_at,
            "progress_percent": (self.processed_items / self.total_items * 100) if self.total_items > 0 else 0
        }
