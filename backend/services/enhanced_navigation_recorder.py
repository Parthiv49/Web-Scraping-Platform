"""
Enhanced Navigation Recorder v3.0
==================================
Records ALL user navigation actions including:
- Clicks
- Scrolls
- URL changes
- Redirects
- Route changes (SPA)
- Pagination actions
- Form submissions
- Dynamic content loading

Automatically detects repeating patterns and generalizes selectors.
"""

import asyncio
import logging
import json
import uuid
from typing import List, Dict, Any, Optional, Callable, Set, Tuple
from dataclasses import dataclass, field, asdict
from datetime import datetime
from urllib.parse import urlparse, urljoin
from enum import Enum

from playwright.async_api import Page, ElementHandle

from services.dom_pattern_detector import DOMPatternDetector, ListPattern
from services.selector_generalizer import SelectorGeneralizer, GeneralizedSelector

logger = logging.getLogger(__name__)


class ActionType(str, Enum):
    """Types of navigation actions"""
    CLICK = "click"
    SCROLL = "scroll"
    URL_CHANGE = "url_change"
    REDIRECT = "redirect"
    ROUTE_CHANGE = "route_change"
    PAGINATION = "pagination"
    FORM_SUBMIT = "form_submit"
    WAIT = "wait"
    BACK = "back"
    FORWARD = "forward"


@dataclass
class NavigationAction:
    """Represents a single navigation action"""
    action_type: ActionType
    timestamp: str
    from_url: str
    to_url: Optional[str] = None
    selector: Optional[str] = None
    element_text: Optional[str] = None
    scroll_position: Optional[Dict[str, int]] = None
    wait_time: Optional[float] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        return {
            "action_type": self.action_type.value,
            "timestamp": self.timestamp,
            "from_url": self.from_url,
            "to_url": self.to_url,
            "selector": self.selector,
            "element_text": self.element_text,
            "scroll_position": self.scroll_position,
            "wait_time": self.wait_time,
            "metadata": self.metadata
        }


@dataclass
class PageContext:
    """Context information for a page"""
    url: str
    page_type: str  # 'root', 'listing', 'detail', 'subpage', etc.
    fields: List[Dict[str, Any]] = field(default_factory=list)
    listing_container: Optional[str] = None
    item_count: Optional[int] = None
    detected_patterns: List[Dict[str, Any]] = field(default_factory=list)
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        return {
            "url": self.url,
            "page_type": self.page_type,
            "fields": self.fields,
            "listing_container": self.listing_container,
            "item_count": self.item_count,
            "detected_patterns": self.detected_patterns,
            "timestamp": self.timestamp
        }


class EnhancedNavigationRecorder:
    """
    Enhanced navigation recorder that captures all user actions.
    
    Features:
    - Records clicks, scrolls, URL changes, redirects
    - Automatically detects repeating patterns
    - Generalizes selectors for all similar items
    - Tracks navigation depth
    - Handles SPA navigation
    """
    
    def __init__(self, logger: Callable = print):
        self.logger = logger
        self.session_id: str = str(uuid.uuid4())
        self.actions: List[NavigationAction] = []
        self.page_contexts: Dict[str, PageContext] = {}
        self.current_url: Optional[str] = None
        self.navigation_depth: int = 0
        self.visited_urls: Set[str] = set()
        self.pattern_detector = DOMPatternDetector()
        self.selector_generalizer = SelectorGeneralizer()
        self._last_scroll_position: Optional[Dict[str, int]] = None
        
    async def record_click(
        self,
        from_url: str,
        to_url: str,
        selector: str,
        element_text: Optional[str] = None,
        page: Optional[Page] = None
    ) -> NavigationAction:
        """
        Record a click navigation action.
        
        Args:
            from_url: URL where click originated
            to_url: URL after navigation
            selector: Selector used to identify clicked element
            element_text: Text content of clicked element
            page: Optional Playwright page for pattern detection
            
        Returns:
            Recorded NavigationAction
        """
        action = NavigationAction(
            action_type=ActionType.CLICK,
            timestamp=datetime.now().isoformat(),
            from_url=from_url,
            to_url=to_url,
            selector=selector,
            element_text=element_text,
            metadata={"depth": self.navigation_depth}
        )
        
        self.actions.append(action)
        self.current_url = to_url
        self.visited_urls.add(to_url)
        
        # Detect if this is navigation to a deeper level
        if from_url != to_url:
            self.navigation_depth += 1
        
        # Try to detect patterns if page is available
        if page:
            await self._detect_patterns_on_page(page, to_url)
        
        self.logger(f"📝 Recorded click: {from_url[:50]}... → {to_url[:50]}...")
        self.logger(f"   Selector: {selector}")
        self.logger(f"   Depth: {self.navigation_depth}")
        
        return action
    
    async def record_scroll(
        self,
        url: str,
        scroll_position: Dict[str, int],
        page: Optional[Page] = None
    ) -> NavigationAction:
        """
        Record a scroll action.
        
        Args:
            url: Current page URL
            scroll_position: Dict with 'x' and 'y' scroll positions
            page: Optional Playwright page
            
        Returns:
            Recorded NavigationAction
        """
        action = NavigationAction(
            action_type=ActionType.SCROLL,
            timestamp=datetime.now().isoformat(),
            from_url=url,
            to_url=url,
            scroll_position=scroll_position,
            metadata={"depth": self.navigation_depth}
        )
        
        self.actions.append(action)
        self._last_scroll_position = scroll_position
        
        self.logger(f"📝 Recorded scroll on {url[:50]}... at ({scroll_position.get('x', 0)}, {scroll_position.get('y', 0)})")
        
        return action
    
    async def record_url_change(
        self,
        from_url: str,
        to_url: str,
        change_type: str = "navigation"
    ) -> NavigationAction:
        """
        Record a URL change (navigation, redirect, route change).
        
        Args:
            from_url: Previous URL
            to_url: New URL
            change_type: Type of change ('navigation', 'redirect', 'route_change')
            
        Returns:
            Recorded NavigationAction
        """
        action_type_map = {
            "navigation": ActionType.URL_CHANGE,
            "redirect": ActionType.REDIRECT,
            "route_change": ActionType.ROUTE_CHANGE
        }
        
        action = NavigationAction(
            action_type=action_type_map.get(change_type, ActionType.URL_CHANGE),
            timestamp=datetime.now().isoformat(),
            from_url=from_url,
            to_url=to_url,
            metadata={"depth": self.navigation_depth, "change_type": change_type}
        )
        
        self.actions.append(action)
        self.current_url = to_url
        self.visited_urls.add(to_url)
        
        if from_url != to_url:
            self.navigation_depth += 1
        
        self.logger(f"📝 Recorded {change_type}: {from_url[:50]}... → {to_url[:50]}...")
        
        return action
    
    async def record_pagination(
        self,
        url: str,
        pagination_action: str,
        selector: Optional[str] = None
    ) -> NavigationAction:
        """
        Record a pagination action.
        
        Args:
            url: Current page URL
            pagination_action: Type of pagination ('next', 'previous', 'page_number')
            selector: Selector used for pagination
            
        Returns:
            Recorded NavigationAction
        """
        action = NavigationAction(
            action_type=ActionType.PAGINATION,
            timestamp=datetime.now().isoformat(),
            from_url=url,
            selector=selector,
            metadata={"pagination_action": pagination_action, "depth": self.navigation_depth}
        )
        
        self.actions.append(action)
        
        self.logger(f"📝 Recorded pagination: {pagination_action} on {url[:50]}...")
        
        return action
    
    def record_fields(
        self,
        url: str,
        fields: List[Dict[str, Any]],
        page_type: str = "detail",
        listing_container: Optional[str] = None,
        item_count: Optional[int] = None
    ) -> None:
        """
        Record field selections on a page.
        
        Args:
            url: URL of the page
            fields: List of field configurations
            page_type: Type of page ('root', 'listing', 'detail', etc.)
            listing_container: Selector for listing container
            item_count: Number of items in listing
        """
        # Update existing context or create new one
        if url in self.page_contexts:
            context = self.page_contexts[url]
            context.fields = fields
            context.page_type = page_type
            if listing_container:
                context.listing_container = listing_container
            if item_count:
                context.item_count = item_count
        else:
            context = PageContext(
                url=url,
                page_type=page_type,
                fields=fields,
                listing_container=listing_container,
                item_count=item_count
            )
            self.page_contexts[url] = context
        
        self.logger(f"📝 Recorded {len(fields)} fields on {url[:50]}...")
        self.logger(f"   Page type: {page_type}")
        if listing_container:
            self.logger(f"   Listing container: {listing_container}")
            self.logger(f"   Item count: {item_count}")
    
    async def detect_listing_pattern(
        self,
        page: Page,
        url: str,
        sample_element: Optional[ElementHandle] = None
    ) -> Optional[ListPattern]:
        """
        Detect if current page has a listing pattern.
        
        Args:
            page: Playwright page
            url: Current page URL
            sample_element: Optional sample element to analyze
            
        Returns:
            ListPattern if detected, None otherwise
        """
        try:
            if sample_element:
                pattern = await self.pattern_detector.detect_list_pattern(page, sample_element)
            else:
                patterns = await self.pattern_detector.find_all_list_patterns(page)
                pattern = patterns[0] if patterns else None
            
            if pattern:
                # Update page context
                if url in self.page_contexts:
                    self.page_contexts[url].listing_container = pattern.container_selector
                    self.page_contexts[url].item_count = pattern.item_count
                    self.page_contexts[url].detected_patterns.append({
                        "container": pattern.container_selector,
                        "item": pattern.item_selector,
                        "count": pattern.item_count,
                        "confidence": pattern.confidence,
                        "type": pattern.pattern_type
                    })
                else:
                    # Create new context
                    self.page_contexts[url] = PageContext(
                        url=url,
                        page_type="listing",
                        listing_container=pattern.container_selector,
                        item_count=pattern.item_count,
                        detected_patterns=[{
                            "container": pattern.container_selector,
                            "item": pattern.item_selector,
                            "count": pattern.item_count,
                            "confidence": pattern.confidence,
                            "type": pattern.pattern_type
                        }]
                    )
                
                self.logger(f"✅ Detected listing pattern on {url[:50]}...")
                self.logger(f"   Container: {pattern.container_selector}")
                self.logger(f"   Items: {pattern.item_count}")
                self.logger(f"   Confidence: {pattern.confidence:.2f}")
            
            return pattern
            
        except Exception as e:
            logger.error(f"Error detecting listing pattern: {e}")
            return None
    
    async def generalize_selectors_for_page(
        self,
        page: Page,
        url: str,
        selectors: List[str],
        container_selector: Optional[str] = None
    ) -> List[GeneralizedSelector]:
        """
        Generalize selectors for a page.
        
        Args:
            page: Playwright page
            url: Page URL
            selectors: List of selectors to generalize
            container_selector: Container selector (if known)
            
        Returns:
            List of generalized selectors
        """
        try:
            # Get container selector from page context if not provided
            if not container_selector and url in self.page_contexts:
                container_selector = self.page_contexts[url].listing_container
            
            if not container_selector:
                # Try to detect it
                patterns = await self.pattern_detector.find_all_list_patterns(page)
                if patterns:
                    container_selector = patterns[0].container_selector
            
            if not container_selector:
                # Can't generalize without container
                return []
            
            generalized = await self.selector_generalizer.generalize_for_all_items(
                page, selectors, container_selector
            )
            
            self.logger(f"🔄 Generalized {len(generalized)} selectors for {url[:50]}...")
            
            return generalized
            
        except Exception as e:
            logger.error(f"Error generalizing selectors: {e}")
            return []
    
    async def _detect_patterns_on_page(self, page: Page, url: str) -> None:
        """Detect patterns on a page automatically."""
        try:
            patterns = await self.pattern_detector.find_all_list_patterns(page)
            if patterns:
                best_pattern = patterns[0]
                await self.detect_listing_pattern(page, url)
        except Exception as e:
            logger.debug(f"Error detecting patterns: {e}")
    
    def get_navigation_summary(self) -> Dict[str, Any]:
        """Get summary of recorded navigation."""
        return {
            "session_id": self.session_id,
            "total_actions": len(self.actions),
            "navigation_depth": self.navigation_depth,
            "pages_visited": len(self.visited_urls),
            "urls": list(self.visited_urls),
            "page_contexts": len(self.page_contexts),
            "action_types": {
                action_type.value: sum(1 for a in self.actions if a.action_type == action_type)
                for action_type in ActionType
            }
        }
    
    def get_actions_by_type(self, action_type: ActionType) -> List[NavigationAction]:
        """Get all actions of a specific type."""
        return [a for a in self.actions if a.action_type == action_type]
    
    def clear(self) -> None:
        """Clear all recorded navigation."""
        self.actions.clear()
        self.page_contexts.clear()
        self.current_url = None
        self.navigation_depth = 0
        self.visited_urls.clear()
        self._last_scroll_position = None
        self.logger("🗑️ Cleared navigation recording")
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert recorder state to dictionary."""
        return {
            "session_id": self.session_id,
            "actions": [a.to_dict() for a in self.actions],
            "page_contexts": {url: ctx.to_dict() for url, ctx in self.page_contexts.items()},
            "current_url": self.current_url,
            "navigation_depth": self.navigation_depth,
            "visited_urls": list(self.visited_urls)
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any], logger: Callable = print) -> "EnhancedNavigationRecorder":
        """Create recorder from dictionary."""
        recorder = cls(logger=logger)
        recorder.session_id = data.get("session_id", str(uuid.uuid4()))
        recorder.current_url = data.get("current_url")
        recorder.navigation_depth = data.get("navigation_depth", 0)
        recorder.visited_urls = set(data.get("visited_urls", []))
        
        # Restore actions
        for action_data in data.get("actions", []):
            action = NavigationAction(
                action_type=ActionType(action_data["action_type"]),
                timestamp=action_data["timestamp"],
                from_url=action_data["from_url"],
                to_url=action_data.get("to_url"),
                selector=action_data.get("selector"),
                element_text=action_data.get("element_text"),
                scroll_position=action_data.get("scroll_position"),
                wait_time=action_data.get("wait_time"),
                metadata=action_data.get("metadata", {})
            )
            recorder.actions.append(action)
        
        # Restore page contexts
        for url, ctx_data in data.get("page_contexts", {}).items():
            recorder.page_contexts[url] = PageContext(
                url=ctx_data["url"],
                page_type=ctx_data["page_type"],
                fields=ctx_data.get("fields", []),
                listing_container=ctx_data.get("listing_container"),
                item_count=ctx_data.get("item_count"),
                detected_patterns=ctx_data.get("detected_patterns", []),
                timestamp=ctx_data.get("timestamp", datetime.now().isoformat())
            )
        
        return recorder
