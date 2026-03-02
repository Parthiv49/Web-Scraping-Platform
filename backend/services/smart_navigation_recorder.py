"""

================================
Records ALL user navigation actions and automatically detects
loop patterns for repeating list items.

Key Improvements over v3:
- Automatic loop template detection when clicking list items
- Full SPA/route-change tracking
- Unlimited depth navigation chain recording
- Smart pattern matching for item containers
- Pagination action auto-detection
- Scroll position tracking for infinite scroll
"""

import asyncio
import logging
import re
import hashlib
from typing import List, Dict, Any, Optional, Callable, Set, Tuple
from dataclasses import dataclass, field, asdict
from datetime import datetime
from urllib.parse import urlparse, urljoin, parse_qs, urlencode

from playwright.async_api import Page, ElementHandle

logger = logging.getLogger(__name__)


# ============================================================
# Data Classes
# ============================================================

@dataclass
class RecordedAction:
    """Single recorded user action."""
    action_type: str          # click, scroll, url_change, redirect, route_change, pagination, form_submit, wait, back, forward
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    from_url: str = ""
    to_url: str = ""
    selector: str = ""
    element_text: str = ""
    element_tag: str = ""
    element_attrs: Dict[str, str] = field(default_factory=dict)
    scroll_position: Dict[str, int] = field(default_factory=dict)
    wait_time: float = 0.0
    depth_level: int = 0
    is_list_item_click: bool = False
    list_container_selector: str = ""
    item_index: int = -1
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v or v == 0}


@dataclass
class DepthPageInfo:
    """Info about a page at a specific depth level."""
    url: str
    depth_level: int
    page_type: str             # listing, detail, subpage, contact, etc.
    fields: List[Dict[str, Any]] = field(default_factory=list)
    listing_container: str = ""
    item_count: int = 0
    detected_patterns: List[Dict[str, Any]] = field(default_factory=list)
    navigation_action: Optional[RecordedAction] = None
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> Dict[str, Any]:
        result = asdict(self)
        if self.navigation_action:
            result["navigation_action"] = self.navigation_action.to_dict()
        return result


@dataclass
class LoopTemplate:
    """Template for iterating over list items."""
    container_selector: str
    item_selector: str
    click_selector: str       # Relative to item
    estimated_items: int
    navigation_actions: List[Dict[str, Any]] = field(default_factory=list)
    extraction_rules: List[Dict[str, Any]] = field(default_factory=list)
    depth_pages: List[DepthPageInfo] = field(default_factory=list)
    pagination: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        result = {
            "container_selector": self.container_selector,
            "item_selector": self.item_selector,
            "click_selector": self.click_selector,
            "estimated_items": self.estimated_items,
            "navigation_actions": self.navigation_actions,
            "extraction_rules": self.extraction_rules,
            "depth_pages": [dp.to_dict() for dp in self.depth_pages],
        }
        if self.pagination:
            result["pagination"] = self.pagination
        return result


@dataclass
class NavigationTemplate:
    """Complete navigation template for replay."""
    template_id: str = field(default_factory=lambda: hashlib.md5(datetime.now().isoformat().encode()).hexdigest()[:12])
    name: str = ""
    start_url: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    
    # Root page info
    root_page: Optional[DepthPageInfo] = None
    
    # Loop template (if list-based scraping)
    loop_template: Optional[LoopTemplate] = None
    
    # Navigation chain for depth scraping
    navigation_chain: List[RecordedAction] = field(default_factory=list)
    
    # All depth pages
    depth_pages: List[DepthPageInfo] = field(default_factory=list)
    
    # All extraction rules organized by depth
    extraction_by_depth: Dict[int, List[Dict[str, Any]]] = field(default_factory=dict)
    
    # Pagination config
    pagination_config: Optional[Dict[str, Any]] = None
    
    # Estimated total items
    total_items_estimated: int = 0

    def to_dict(self) -> Dict[str, Any]:
        result = {
            "id": self.template_id,
            "name": self.name,
            "start_url": self.start_url,
            "created_at": self.created_at,
            "total_items_estimated": self.total_items_estimated,
            "navigation_chain": [a.to_dict() for a in self.navigation_chain],
            "depth_pages": [dp.to_dict() for dp in self.depth_pages],
            "extraction_by_depth": self.extraction_by_depth,
        }
        if self.root_page:
            result["root_page"] = self.root_page.to_dict()
        if self.loop_template:
            result["loop_template"] = self.loop_template.to_dict()
        if self.pagination_config:
            result["pagination_config"] = self.pagination_config
        
        # Build legacy-compatible "steps" for backward compatibility
        result["steps"] = self._build_legacy_steps()
        return result

    def _build_legacy_steps(self) -> List[Dict[str, Any]]:
        """Build steps compatible with NavigationReplayEngine."""
        steps = []
        
        # Root step
        if self.root_page:
            root_step = {
                "step_number": 0,
                "page_url": self.start_url,
                "page_type": "root",
                "click_selector": None,
                "fields": self.root_page.fields,
                "listing_container": self.root_page.listing_container,
                "item_container": self.root_page.listing_container,
                "estimated_items": self.root_page.item_count or self.total_items_estimated,
            }
            if self.loop_template:
                root_step["listing_container"] = self.loop_template.item_selector
                root_step["item_container"] = self.loop_template.item_selector
            steps.append(root_step)
        
        # Depth steps
        for i, dp in enumerate(self.depth_pages):
            if dp.depth_level == 0:
                continue  # Skip root
            nav_action = dp.navigation_action
            step = {
                "step_number": i + 1 if not steps else len(steps),
                "page_url": dp.url,
                "page_type": dp.page_type,
                "click_selector": nav_action.selector if nav_action else None,
                "fields": dp.fields,
                "listing_container": dp.listing_container or None,
            }
            steps.append(step)
        
        return steps

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "NavigationTemplate":
        """Reconstruct from dict."""
        tmpl = cls(
            template_id=data.get("id", ""),
            name=data.get("name", ""),
            start_url=data.get("start_url", ""),
            created_at=data.get("created_at", ""),
            total_items_estimated=data.get("total_items_estimated", 0),
            extraction_by_depth=data.get("extraction_by_depth", {}),
            pagination_config=data.get("pagination_config"),
        )
        
        # Reconstruct root page
        if "root_page" in data and data["root_page"]:
            rp = data["root_page"]
            tmpl.root_page = DepthPageInfo(
                url=rp.get("url", ""),
                depth_level=0,
                page_type="listing",
                fields=rp.get("fields", []),
                listing_container=rp.get("listing_container", ""),
                item_count=rp.get("item_count", 0),
            )
        
        # Reconstruct loop template
        if "loop_template" in data and data["loop_template"]:
            lt = data["loop_template"]
            tmpl.loop_template = LoopTemplate(
                container_selector=lt.get("container_selector", ""),
                item_selector=lt.get("item_selector", ""),
                click_selector=lt.get("click_selector", ""),
                estimated_items=lt.get("estimated_items", 0),
                navigation_actions=lt.get("navigation_actions", []),
                extraction_rules=lt.get("extraction_rules", []),
                pagination=lt.get("pagination"),
            )
        
        # Reconstruct navigation chain
        for action_data in data.get("navigation_chain", []):
            tmpl.navigation_chain.append(RecordedAction(**{
                k: v for k, v in action_data.items() 
                if k in RecordedAction.__dataclass_fields__
            }))
        
        # Reconstruct depth pages
        for dp_data in data.get("depth_pages", []):
            tmpl.depth_pages.append(DepthPageInfo(
                url=dp_data.get("url", ""),
                depth_level=dp_data.get("depth_level", 0),
                page_type=dp_data.get("page_type", "detail"),
                fields=dp_data.get("fields", []),
                listing_container=dp_data.get("listing_container", ""),
                item_count=dp_data.get("item_count", 0),
            ))
        
        # If we have legacy steps but no depth_pages, convert
        if not tmpl.depth_pages and "steps" in data:
            for step in data["steps"]:
                dp = DepthPageInfo(
                    url=step.get("page_url", ""),
                    depth_level=step.get("step_number", 0),
                    page_type=step.get("page_type", "detail"),
                    fields=step.get("fields", []),
                    listing_container=step.get("listing_container", ""),
                    item_count=step.get("estimated_items", 0),
                )
                tmpl.depth_pages.append(dp)
                
                if step.get("page_type") == "root" and not tmpl.root_page:
                    tmpl.root_page = dp
                    container = step.get("listing_container") or step.get("item_container", "")
                    if container:
                        tmpl.loop_template = LoopTemplate(
                            container_selector=container,
                            item_selector=container,
                            click_selector="",
                            estimated_items=step.get("estimated_items", 0),
                        )
        
        return tmpl


# ============================================================
# Smart Navigation Recorder
# ============================================================

class SmartNavigationRecorder:
    """
    Records all user navigation actions and builds replayable templates.
    
    Key Features:
    - Records clicks, scrolls, URL changes, redirects, route changes
    - Automatically detects when a click is on a list item
    - Converts list item clicks into loop templates
    - Tracks unlimited navigation depth
    - Detects pagination patterns
    - Handles SPA navigation (hash changes, pushState)
    """

    def __init__(self, log_fn: Callable = print):
        self.log = log_fn
        self._actions: List[RecordedAction] = []
        self._depth_pages: Dict[str, DepthPageInfo] = {}
        self._current_depth: int = 0
        self._url_depth_map: Dict[str, int] = {}
        self._url_history: List[str] = []
        self._visited_urls: Set[str] = set()
        self._pagination_patterns: List[Dict[str, Any]] = []
        self._detected_list_containers: Dict[str, Dict[str, Any]] = {}
        self._field_selections: Dict[str, List[Dict[str, Any]]] = {}
        self._is_recording: bool = False
        self._start_url: str = ""
        self._start_time: Optional[str] = None

    # ----------------------------------------------------------
    # Recording lifecycle
    # ----------------------------------------------------------
    def start(self, start_url: str) -> None:
        """Start recording from a URL."""
        self._start_url = start_url
        self._is_recording = True
        self._start_time = datetime.now().isoformat()
        self._url_depth_map[start_url] = 0
        self._url_history = [start_url]
        self._visited_urls.add(start_url)
        self._current_depth = 0
        self.log(f"🎬 Recording started from: {start_url[:60]}...")

    def stop(self) -> None:
        """Stop recording."""
        self._is_recording = False
        self.log("🛑 Recording stopped")

    def clear(self) -> None:
        """Clear all recorded data."""
        self._actions.clear()
        self._depth_pages.clear()
        self._url_depth_map.clear()
        self._url_history.clear()
        self._visited_urls.clear()
        self._pagination_patterns.clear()
        self._detected_list_containers.clear()
        self._field_selections.clear()
        self._current_depth = 0
        self._is_recording = False
        self.log("🗑️ Recorder cleared")

    @property
    def is_recording(self) -> bool:
        return self._is_recording

    # ----------------------------------------------------------
    # Action Recording
    # ----------------------------------------------------------
    async def record_click(
        self,
        from_url: str,
        to_url: str,
        selector: str,
        element_text: str = "",
        element_tag: str = "",
        element_attrs: Optional[Dict[str, str]] = None,
        page: Optional[Page] = None,
    ) -> RecordedAction:
        """Record a click action, with automatic list detection."""
        if not self._is_recording:
            return RecordedAction(action_type="click")

        # Determine depth
        from_depth = self._url_depth_map.get(from_url, self._current_depth)
        is_new_page = to_url != from_url and to_url not in self._visited_urls
        new_depth = from_depth + 1 if is_new_page else from_depth

        # Check if this click is on a list item
        is_list_click = False
        list_container = ""
        item_index = -1

        if page and selector:
            try:
                detection = await self._detect_list_item_click(page, selector)
                if detection:
                    is_list_click = True
                    list_container = detection["container_selector"]
                    item_index = detection.get("item_index", -1)
                    
                    # Store the detected container
                    self._detected_list_containers[from_url] = detection
                    self.log(f"🔄 Detected list item click! Container: {list_container}, Index: {item_index}")
            except Exception as e:
                logger.debug(f"List detection failed: {e}")

        action = RecordedAction(
            action_type="click",
            from_url=from_url,
            to_url=to_url,
            selector=selector,
            element_text=element_text[:200] if element_text else "",
            element_tag=element_tag,
            element_attrs=element_attrs or {},
            depth_level=from_depth,
            is_list_item_click=is_list_click,
            list_container_selector=list_container,
            item_index=item_index,
        )

        self._actions.append(action)
        
        # Update depth tracking
        if is_new_page:
            self._url_depth_map[to_url] = new_depth
            self._current_depth = new_depth
            self._url_history.append(to_url)
            self._visited_urls.add(to_url)

        self.log(f"📝 Click: depth={from_depth}→{new_depth} | {from_url[:40]}... → {to_url[:40]}...")
        return action

    def record_scroll(
        self,
        url: str,
        scroll_x: int,
        scroll_y: int,
    ) -> Optional[RecordedAction]:
        """Record a scroll action (debounced)."""
        if not self._is_recording:
            return None

        # Debounce: skip if last action was also a scroll to nearby position
        if self._actions:
            last = self._actions[-1]
            if last.action_type == "scroll" and last.from_url == url:
                dx = abs(scroll_x - last.scroll_position.get("x", 0))
                dy = abs(scroll_y - last.scroll_position.get("y", 0))
                if dx < 100 and dy < 100:
                    return None

        action = RecordedAction(
            action_type="scroll",
            from_url=url,
            scroll_position={"x": scroll_x, "y": scroll_y},
            depth_level=self._url_depth_map.get(url, self._current_depth),
        )
        self._actions.append(action)
        return action

    def record_url_change(
        self,
        from_url: str,
        to_url: str,
        change_type: str = "navigation",
    ) -> RecordedAction:
        """Record a URL change (navigation, redirect, route_change)."""
        if not self._is_recording:
            return RecordedAction(action_type=change_type)

        # Determine if this is a route change (SPA) vs full navigation
        from_parsed = urlparse(from_url)
        to_parsed = urlparse(to_url)
        
        actual_type = change_type
        if from_parsed.netloc == to_parsed.netloc:
            if from_parsed.path == to_parsed.path and from_parsed.fragment != to_parsed.fragment:
                actual_type = "route_change"
            elif from_parsed.path == to_parsed.path and from_parsed.query != to_parsed.query:
                actual_type = "pagination"  # Likely pagination via query params
        elif change_type == "navigation":
            actual_type = "redirect"

        from_depth = self._url_depth_map.get(from_url, self._current_depth)
        
        # Pagination stays at same depth
        if actual_type == "pagination":
            self._url_depth_map[to_url] = from_depth
            self._detect_pagination_pattern(from_url, to_url)
        elif actual_type == "redirect":
            self._url_depth_map[to_url] = from_depth
        else:
            self._url_depth_map[to_url] = from_depth + 1
            self._current_depth = from_depth + 1

        action = RecordedAction(
            action_type=actual_type,
            from_url=from_url,
            to_url=to_url,
            depth_level=from_depth,
        )
        self._actions.append(action)
        
        self._url_history.append(to_url)
        self._visited_urls.add(to_url)
        
        self.log(f"📝 {actual_type}: {from_url[:40]}... → {to_url[:40]}...")
        return action

    def record_pagination(
        self,
        url: str,
        pagination_type: str,
        selector: str = "",
        next_url: str = "",
    ) -> RecordedAction:
        """Record a pagination action."""
        if not self._is_recording:
            return RecordedAction(action_type="pagination")

        action = RecordedAction(
            action_type="pagination",
            from_url=url,
            to_url=next_url,
            selector=selector,
            depth_level=self._url_depth_map.get(url, 0),
            metadata={"pagination_type": pagination_type},
        )
        self._actions.append(action)

        # Auto-detect pagination pattern
        if next_url:
            self._detect_pagination_pattern(url, next_url)
        if selector:
            self._pagination_patterns.append({
                "type": pagination_type,
                "selector": selector,
                "url": url,
            })

        self.log(f"📝 Pagination ({pagination_type}): {selector or next_url[:40]}")
        return action

    # ----------------------------------------------------------
    # Field Recording
    # ----------------------------------------------------------
    def record_fields(
        self,
        url: str,
        fields: List[Dict[str, Any]],
        page_type: str = "detail",
        listing_container: str = "",
        item_count: int = 0,
        depth: Optional[int] = None,
    ) -> None:
        """Record field selections on a page.
        
        STORES:
        - name: Tag Name provided by user
        - selector: Element thing (path/XPath)
        - _page_url: Page from where it should be extracted
        - _depth: Depth at which it was selected
        """
        if not self._is_recording:
            return

        # Trust passed depth if available, otherwise calculate from map
        recorded_depth = depth if depth is not None else self._url_depth_map.get(url, self._current_depth)
        
        # Sync recorder's internal state with the knowledge from this request
        if depth is not None:
            self._url_depth_map[url] = depth
            if depth > self._current_depth:
                self._current_depth = depth

        fields_with_depth = []
        for field in fields:
            field_copy = field.copy() if isinstance(field, dict) else {"value": field}
            
            # Use field-level depth if it exists (set by frontend), else fallback to page depth
            f_depth = field_copy.get("depth", field_copy.get("_depth", recorded_depth))
            
            # Tag metadata as requested by user
            field_copy["_user_tag_name"] = field_copy.get("name", "unknown")
            field_copy["_element_path"] = field_copy.get("selector", "")
            field_copy["_source_page"] = url
            
            # Internal tracking fields
            field_copy["_depth"] = f_depth
            field_copy["_page_url"] = url
            field_copy["_page_type"] = page_type
            
            fields_with_depth.append(field_copy)
        
        self._field_selections[url] = {
            "fields": fields_with_depth,
            "page_type": page_type,
            "depth_level": recorded_depth,
        }

        # Update or create depth page info
        if url not in self._depth_pages:
            self._depth_pages[url] = DepthPageInfo(
                url=url,
                depth_level=recorded_depth,
                page_type=page_type,
                fields=fields_with_depth,
                listing_container=listing_container,
                item_count=item_count,
            )
        else:
            self._depth_pages[url].fields = fields_with_depth
            self._depth_pages[url].page_type = page_type
            self._depth_pages[url].depth_level = recorded_depth
            if listing_container:
                self._depth_pages[url].listing_container = listing_container
            if item_count:
                self._depth_pages[url].item_count = item_count

        self.log(f"📝 Fields ({len(fields)}) at depth {recorded_depth}: {url[:50]}...")
        # Log each field's depth for debugging
        for f in fields_with_depth:
            self.log(f"   └─ {f.get('name', 'unknown')}: depth={f.get('_depth', recorded_depth)}")

    def record_listing_container(
        self,
        url: str,
        container_selector: str,
        item_count: int,
        item_selector: str = "",  # FIX BUG 1: added item_selector parameter
    ) -> None:
        """Record a listing container detection."""
        if not self._is_recording:
            return

        depth = self._url_depth_map.get(url, 0)
        effective_item_sel = item_selector or container_selector

        if url not in self._depth_pages:
            self._depth_pages[url] = DepthPageInfo(
                url=url,
                depth_level=depth,
                page_type="listing",
                listing_container=effective_item_sel,
                item_count=item_count,
            )
        else:
            self._depth_pages[url].listing_container = effective_item_sel
            self._depth_pages[url].item_count = item_count
            self._depth_pages[url].page_type = "listing"

        self._detected_list_containers[url] = {
            "container_selector": effective_item_sel,
            "item_count": item_count,
        }

        self.log(f"📝 Listing container: {effective_item_sel} ({item_count} items)")

    # ----------------------------------------------------------
    # List Detection
    # ----------------------------------------------------------
    async def _detect_list_item_click(
        self,
        page: Page,
        click_selector: str,
    ) -> Optional[Dict[str, Any]]:
        """Detect if the clicked element is inside a repeating list."""
        try:
            result = await page.evaluate("""(selector) => {
                // Find the clicked element
                let element = null;
                try {
                    if (selector.startsWith('//') || selector.startsWith('.//')) {
                        const result = document.evaluate(selector, document, null, 
                            XPathResult.FIRST_ORDERED_NODE_TYPE, null);
                        element = result.singleNodeValue;
                    } else {
                        element = document.querySelector(selector);
                    }
                } catch(e) { return null; }
                
                if (!element) return null;
                
                // Walk up the DOM to find a repeating parent
                let current = element.parentElement;
                let depth = 0;
                
                while (current && depth < 15) {
                    const parent = current.parentElement;
                    if (!parent) break;
                    
                    // Count siblings with same tag and similar structure
                    const siblings = Array.from(parent.children).filter(
                        c => c.tagName === current.tagName
                    );
                    
                    if (siblings.length >= 3) {
                        // Check structural similarity
                        const refChildCount = current.children.length;
                        const similarCount = siblings.filter(s => {
                            const childDiff = Math.abs(s.children.length - refChildCount);
                            return childDiff <= 2;
                        }).length;
                        
                        if (similarCount >= 3) {
                            // Found a repeating parent!
                            const itemIndex = siblings.indexOf(current);
                            
                            // Generate container selector
                            let containerSelector = '';
                            const tag = current.tagName.toLowerCase();
                            
                            // Try class-based selector
                            if (current.className && typeof current.className === 'string') {
                                const classes = current.className.split(' ').filter(c => 
                                    c && c.length > 2 && !c.match(/[0-9]{5,}/) && !c.match(/[a-f0-9]{8,}/i)
                                );
                                if (classes.length > 0) {
                                    // Use the most specific class
                                    const bestClass = classes.find(c => 
                                        /item|card|product|result|entry|row|listing|post/i.test(c)
                                    ) || classes[0];
                                    containerSelector = `//${tag}[contains(@class,"${bestClass}")]`;
                                }
                            }
                            
                            // Fallback: use parent + child tag
                            if (!containerSelector) {
                                if (parent.id) {
                                    containerSelector = `//*[@id="${parent.id}"]/${tag}`;
                                } else if (parent.className && typeof parent.className === 'string') {
                                    const pClasses = parent.className.split(' ').filter(c => c && c.length > 2);
                                    if (pClasses.length > 0) {
                                        containerSelector = `//${parent.tagName.toLowerCase()}[contains(@class,"${pClasses[0]}")]/${tag}`;
                                    }
                                }
                            }
                            
                            if (!containerSelector) {
                                containerSelector = `//${tag}`;
                            }
                            
                            // Generate click selector relative to item
                            let relativeClickSelector = '';
                            const clickEl = element;
                            const clickTag = clickEl.tagName.toLowerCase();
                            
                            if (clickEl.className && typeof clickEl.className === 'string') {
                                const clickClasses = clickEl.className.split(' ').filter(c => 
                                    c && c.length > 2 && !c.match(/[0-9]{5,}/)
                                );
                                if (clickClasses.length > 0) {
                                    relativeClickSelector = `.//${clickTag}[contains(@class,"${clickClasses[0]}")]`;
                                }
                            }
                            
                            if (!relativeClickSelector) {
                                if (clickTag === 'a') {
                                    relativeClickSelector = './/a';
                                } else {
                                    relativeClickSelector = `.//${clickTag}`;
                                }
                            }
                            
                            return {
                                container_selector: containerSelector,
                                item_count: siblings.length,
                                item_index: itemIndex,
                                relative_click_selector: relativeClickSelector,
                                container_tag: tag,
                                pattern_confidence: similarCount / siblings.length
                            };
                        }
                    }
                    
                    current = parent;
                    depth++;
                }
                
                return null;
            }""", click_selector)

            return result
        except Exception as e:
            logger.debug(f"List item detection error: {e}")
            return None

    def _detect_pagination_pattern(self, from_url: str, to_url: str) -> None:
        """Detect pagination pattern from URL changes."""
        from_parsed = urlparse(from_url)
        to_parsed = urlparse(to_url)

        if from_parsed.netloc != to_parsed.netloc:
            return

        # Check query parameter changes (e.g., ?page=1 -> ?page=2)
        from_params = parse_qs(from_parsed.query)
        to_params = parse_qs(to_parsed.query)

        for key in to_params:
            if key in from_params:
                try:
                    from_val = int(from_params[key][0])
                    to_val = int(to_params[key][0])
                    if to_val == from_val + 1:
                        pattern = {
                            "type": "query_param",
                            "param_name": key,
                            "base_url": f"{to_parsed.scheme}://{to_parsed.netloc}{to_parsed.path}",
                            "current_page": to_val,
                        }
                        self._pagination_patterns.append(pattern)
                        self.log(f"📝 Pagination pattern detected: ?{key}=N")
                        return
                except (ValueError, IndexError):
                    pass

        # Check path-based pagination (e.g., /page/1 -> /page/2)
        from_parts = from_parsed.path.rstrip('/').split('/')
        to_parts = to_parsed.path.rstrip('/').split('/')
        
        if len(from_parts) == len(to_parts):
            diffs = []
            for i, (a, b) in enumerate(zip(from_parts, to_parts)):
                if a != b:
                    diffs.append((i, a, b))
            
            if len(diffs) == 1:
                idx, a, b = diffs[0]
                try:
                    a_num = int(a)
                    b_num = int(b)
                    if b_num == a_num + 1:
                        pattern = {
                            "type": "path_segment",
                            "segment_index": idx,
                            "base_parts": to_parts,
                            "current_page": b_num,
                        }
                        self._pagination_patterns.append(pattern)
                        self.log(f"📝 Path pagination detected at segment {idx}")
                except ValueError:
                    pass

    # ----------------------------------------------------------
    # Template Generation
    # ----------------------------------------------------------
    def generate_template(
        self,
        start_url: str = "",
        name: str = "",
    ) -> NavigationTemplate:
        """Generate a complete navigation template from recorded data."""
        start = start_url or self._start_url
        
        template = NavigationTemplate(
            name=name or f"Template {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            start_url=start,
        )

        # 1. Build root page info
        root_page = self._depth_pages.get(start)
        if root_page:
            template.root_page = root_page
        else:
            template.root_page = DepthPageInfo(
                url=start,
                depth_level=0,
                page_type="listing",
            )

        # 2. Detect loop template from list item clicks
        list_clicks = [a for a in self._actions if a.is_list_item_click]
        if list_clicks:
            first_click = list_clicks[0]
            container = first_click.list_container_selector
            
            # Get the click selector relative to item
            click_selector = first_click.metadata.get("relative_click_selector", first_click.selector)
            
            # Use detected container info
            container_info = self._detected_list_containers.get(first_click.from_url, {})
            
            template.loop_template = LoopTemplate(
                container_selector=container,
                item_selector=container,
                click_selector=click_selector,
                estimated_items=container_info.get("item_count", 0),
            )
            template.root_page.listing_container = container
            template.root_page.item_count = container_info.get("item_count", 0)
            template.total_items_estimated = container_info.get("item_count", 0)
        elif self._detected_list_containers.get(start):
            # We have a listing container but no list clicks (single-page scraping)
            info = self._detected_list_containers[start]
            cont = info.get("container_selector", "")
            template.root_page.listing_container = cont
            template.root_page.item_count = info.get("item_count", 0)
            template.total_items_estimated = info.get("item_count", 0)

        # 3. Build navigation chain
        for action in self._actions:
            if action.action_type in ("click", "pagination"):
                template.navigation_chain.append(action)

        # FIX BUG 3: Check if user scrolled significantly on the start page.
        # If yes, mark scroll_required=True so replay engine knows to scroll.
        start_url_scroll = template.start_url
        meaningful_scrolls = [
            a for a in self._actions
            if a.action_type == "scroll"
            and a.from_url == start_url_scroll
            and a.scroll_position.get("y", 0) > 500
        ]
        if meaningful_scrolls and template.loop_template:
            if template.loop_template.pagination is None:
                template.loop_template.pagination = {}
            template.loop_template.pagination["scroll_required"] = True
            self.log(f"📜 Scroll detected on list page — replay will auto-scroll to load all items")

        # 4. Organize depth pages
        for url, dp in self._depth_pages.items():
            template.depth_pages.append(dp)
            if dp.fields:
                depth_key = str(dp.depth_level)
                if depth_key not in template.extraction_by_depth:
                    template.extraction_by_depth[depth_key] = []
                template.extraction_by_depth[depth_key].extend(dp.fields)

        # 5. Build loop template actions and extraction rules
        if template.loop_template:
            # Find actions that happen after clicking a list item
            in_depth = False
            for action in self._actions:
                if action.is_list_item_click:
                    in_depth = True
                    # The click itself becomes the loop navigation
                    continue
                
                if in_depth and action.action_type == "click":
                    template.loop_template.navigation_actions.append({
                        "type": "click",
                        "selector": action.selector,
                        "depth_level": action.depth_level,
                    })

            # Collect extraction rules from depth pages
            for dp in template.depth_pages:
                if dp.depth_level > 0 and dp.fields:
                    for f in dp.fields:
                        template.loop_template.extraction_rules.append({
                            "field": f.get("name", ""),
                            "selector": f.get("selector", ""),
                            "attribute": f.get("attribute", "text"),
                            "extraction_type": f.get("extraction_type", "standard"),
                            "depth_level": dp.depth_level,
                        })
                    template.loop_template.depth_pages.append(dp)

        # 6. Pagination config
        if self._pagination_patterns:
            template.pagination_config = self._pagination_patterns[0]

        self.log(f"📋 Template generated: {len(template.depth_pages)} depths, "
                 f"{len(template.navigation_chain)} nav steps, "
                 f"~{template.total_items_estimated} items")
        
        return template

    # ----------------------------------------------------------
    # Summary
    # ----------------------------------------------------------
    def get_summary(self) -> Dict[str, Any]:
        """Get recording summary."""
        return {
            "is_recording": self._is_recording,
            "start_url": self._start_url,
            "total_actions": len(self._actions),
            "action_types": dict(self._count_action_types()),
            "depth_pages": len(self._depth_pages),
            "max_depth": max(self._url_depth_map.values()) if self._url_depth_map else 0,
            "visited_urls": len(self._visited_urls),
            "field_selections": {url: len(data.get("fields", [])) for url, data in self._field_selections.items()},
            "has_list_clicks": any(a.is_list_item_click for a in self._actions),
            "detected_containers": len(self._detected_list_containers),
            "pagination_patterns": len(self._pagination_patterns),
        }

    def _count_action_types(self) -> List[Tuple[str, int]]:
        counts: Dict[str, int] = {}
        for a in self._actions:
            counts[a.action_type] = counts.get(a.action_type, 0) + 1
        return list(counts.items())


# ============================================================
# Global instance
# ============================================================
smart_recorder = SmartNavigationRecorder()
