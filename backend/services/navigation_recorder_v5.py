"""
Navigation Recorder V5 - Production Grade
==========================================
Complete implementation of multi-depth navigation recording with:
- Automatic loop detection for list items
- Unlimited depth navigation chains
- Smart pattern detection
- SPA/route change tracking
- Pagination and scroll recording
"""

import asyncio
import logging
import hashlib
import re
from typing import List, Dict, Any, Optional, Callable, Set, Tuple
from dataclasses import dataclass, field, asdict
from datetime import datetime
from urllib.parse import urlparse, urljoin

from playwright.async_api import Page, ElementHandle

logger = logging.getLogger(__name__)


# ==================== Data Models ====================

@dataclass
class NavigationAction:
    """Recorded navigation action."""
    action_type: str  # click, scroll, input, select, wait, url_change
    selector: str = ""
    value: str = ""
    target_url: str = ""
    element_info: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=lambda: datetime.now().timestamp())
    depth_level: int = 0
    is_list_item: bool = False
    item_index: int = -1
    container_selector: str = ""
    
    def to_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v or v == 0}


@dataclass
class ExtractionField:
    """Field to extract at a specific depth."""
    name: str
    selector: str
    attribute: str = "text"
    depth_level: int = 0
    is_list: bool = False
    transform: Optional[str] = None
    
    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DepthLevel:
    """Information about a depth level in navigation."""
    level: int
    url_pattern: str
    page_type: str  # listing, detail, subpage
    actions: List[NavigationAction] = field(default_factory=list)
    fields: List[ExtractionField] = field(default_factory=list)
    container_selector: str = ""
    item_count: int = 0
    pagination_selector: str = ""
    has_infinite_scroll: bool = False
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "level": self.level,
            "url_pattern": self.url_pattern,
            "page_type": self.page_type,
            "actions": [a.to_dict() for a in self.actions],
            "fields": [f.to_dict() for f in self.fields],
            "container_selector": self.container_selector,
            "item_count": self.item_count,
            "pagination_selector": self.pagination_selector,
            "has_infinite_scroll": self.has_infinite_scroll,
        }


@dataclass
class NavigationTemplate:
    """Complete navigation template for scraping."""
    name: str
    start_url: str
    depth_levels: List[DepthLevel] = field(default_factory=list)
    loop_container: str = ""
    loop_item_selector: str = ""
    loop_click_selector: str = ""
    max_depth: int = 0
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "start_url": self.start_url,
            "depth_levels": [d.to_dict() for d in self.depth_levels],
            "loop_container": self.loop_container,
            "loop_item_selector": self.loop_item_selector,
            "loop_click_selector": self.loop_click_selector,
            "max_depth": self.max_depth,
            "created_at": self.created_at,
        }


class NavigationRecorderV5:
    """
    Records user navigation actions and builds templates.
    
    Usage:
        recorder = NavigationRecorderV5(page)
        await recorder.start_recording()
        # User navigates...
        template = recorder.build_template()
    """
    
    def __init__(self, page: Page, start_url: str):
        self.page = page
        self.start_url = start_url
        self.current_url = start_url
        self.recording = False
        
        # Recording state
        self.actions: List[NavigationAction] = []
        self.depth_levels: List[DepthLevel] = []
        self.current_depth = 0
        self.depth_urls: Dict[int, str] = {0: start_url}
        
        # List detection
        self.detected_containers: Set[str] = set()
        self.list_item_clicks: List[Dict[str, Any]] = []
        
        # Pattern detection
        self.url_history: List[str] = [start_url]
        self.visited_patterns: Set[str] = set()
    
    async def start_recording(self):
        """Start recording navigation actions."""
        self.recording = True
        
        # Inject recording scripts
        await self._inject_recorders()
        
        logger.info(f"🔴 Recording started on {self.start_url}")
    
    async def stop_recording(self):
        """Stop recording."""
        self.recording = False
        logger.info(f"⏹️ Recording stopped. Captured {len(self.actions)} actions")
    
    async def _inject_recorders(self):
        """Inject JS to track user actions."""
        await self.page.evaluate("""
            () => {
                window.__navRecorder = {
                    actions: [],
                    clickedElements: new Set(),
                    scrollPositions: []
                };
                
                // Track clicks
                document.addEventListener('click', (e) => {
                    const el = e.target;
                    const selector = getOptimalSelector(el);
                    const href = el.getAttribute('href') || el.closest('a')?.getAttribute('href');
                    
                    window.__navRecorder.actions.push({
                        type: 'click',
                        selector: selector,
                        text: el.textContent?.trim().substring(0, 50),
                        href: href,
                        tag: el.tagName.toLowerCase(),
                        timestamp: Date.now()
                    });
                    
                    window.__navRecorder.clickedElements.add(selector);
                }, true);
                
                // Track scrolls
                let scrollTimeout;
                window.addEventListener('scroll', () => {
                    clearTimeout(scrollTimeout);
                    scrollTimeout = setTimeout(() => {
                        window.__navRecorder.actions.push({
                            type: 'scroll',
                            position: {
                                x: window.scrollX,
                                y: window.scrollY
                            },
                            timestamp: Date.now()
                        });
                    }, 200);
                });
                
                // Helper: Get optimal selector
                function getOptimalSelector(el) {
                    if (el.id) return `#${el.id}`;
                    
                    const classes = Array.from(el.classList)
                        .filter(c => !c.match(/^(active|selected|hover|focus|ng-|v-)/));
                    if (classes.length > 0) {
                        return `${el.tagName.toLowerCase()}.${classes.join('.')}`;
                    }
                    
                    const parent = el.parentElement;
                    if (parent) {
                        const index = Array.from(parent.children).indexOf(el);
                        const parentSel = parent.id ? `#${parent.id}` : parent.tagName.toLowerCase();
                        return `${parentSel} > ${el.tagName.toLowerCase()}:nth-child(${index + 1})`;
                    }
                    
                    return el.tagName.toLowerCase();
                }
            }
        """)
    
    async def record_click(self, selector: str, element: Optional[ElementHandle] = None):
        """Record a click action with validation and improved selector generation."""
        if not self.recording:
            return
        
        element_info = {}
        is_list_item = False
        container_selector = ""
        item_index = -1
        validation_result = {}
        
        if element:
            # Get element details
            element_info = await element.evaluate("""
                el => ({
                    text: el.textContent?.trim().substring(0, 100),
                    tag: el.tagName.toLowerCase(),
                    href: el.getAttribute('href') || el.closest('a')?.getAttribute('href'),
                    classes: Array.from(el.classList),
                    id: el.id,
                    ariaLabel: el.getAttribute('aria-label'),
                    dataTestId: el.getAttribute('data-testid'),
                    dataCy: el.getAttribute('data-cy')
                })
            """)
            
            # Validate selector uniqueness and quality
            validation_result = await self._validate_selector_quality(self.page, selector, element_info)
            
            # Check if this is a list item
            pattern_info = await self._detect_list_pattern(element)
            if pattern_info:
                is_list_item = True
                container_selector = pattern_info["container"]
                item_index = pattern_info["index"]
                self.detected_containers.add(container_selector)
        
        action = NavigationAction(
            action_type="click",
            selector=selector,
            element_info=element_info,
            depth_level=self.current_depth,
            is_list_item=is_list_item,
            item_index=item_index,
            container_selector=container_selector
        )
        
        # Add validation info to element_info
        if validation_result:
            action.element_info["validation"] = validation_result
        
        self.actions.append(action)
        
        if is_list_item:
            self.list_item_clicks.append({
                "container": container_selector,
                "selector": selector,
                "index": item_index,
                "depth": self.current_depth
            })
    
    async def _validate_selector_quality(self, page: Page, selector: str, element_info: Dict[str, Any]) -> Dict[str, Any]:
        """Validate selector uniqueness and quality, detect bad patterns."""
        try:
            # Check for bad patterns that indicate wrong elements
            bad_patterns = [
                "skip to main content",
                "skip navigation", 
                "accept cookies",
                "loading...",
                "please wait",
                "cookie",
                "banner",
                "modal",
                "overlay",
                "popup"
            ]
            
            text_lower = (element_info.get("text", "") or "").lower()
            is_bad_content = any(pattern in text_lower for pattern in bad_patterns)
            
            # Check selector quality
            selector_quality = "good"
            if selector.startswith("div") or selector.startswith("p") or selector.startswith("li"):
                if not any(char.isdigit() for char in selector):
                    selector_quality = "poor"  # Bare tag selectors are fragile
            
            # Check uniqueness
            elements = await page.query_selector_all(selector)
            is_unique = len(elements) == 1
            match_count = len(elements)
            
            # Generate alternative selectors
            alternatives = await self._generate_alternative_selectors(page, element_info)
            
            return {
                "is_unique": is_unique,
                "match_count": match_count,
                "is_bad_content": is_bad_content,
                "selector_quality": selector_quality,
                "alternatives": alternatives[:3],  # Top 3 alternatives
                "warnings": self._generate_warnings(element_info, is_bad_content, selector_quality)
            }
        except Exception as e:
            logger.warning(f"Selector validation error: {e}")
            return {"error": str(e)}
    
    async def _generate_alternative_selectors(self, page: Page, element_info: Dict[str, Any]) -> List[str]:
        """Generate alternative selectors using robust strategies."""
        alternatives = []
        
        # 1. Data attributes (most reliable)
        if element_info.get("dataTestId"):
            alternatives.append(f'[data-testid="{element_info["dataTestId"]}"]')
        if element_info.get("dataCy"):
            alternatives.append(f'[data-cy="{element_info["dataCy"]}"]')
        
        # 2. ARIA labels
        if element_info.get("ariaLabel"):
            alternatives.append(f'[aria-label="{element_info["ariaLabel"]}"]')
        
        # 3. ID-based
        if element_info.get("id"):
            alternatives.append(f'#{element_info["id"]}')
        
        # 4. Class-based with fallbacks
        if element_info.get("classes"):
            classes = element_info["classes"]
            # Use semantic classes first
            semantic_classes = [c for c in classes if any(keyword in c.lower() for keyword in 
                ["name", "title", "price", "rating", "brand", "phone", "address", "email"])]
            for cls in semantic_classes[:2]:  # Top 2 semantic classes
                alternatives.append(f'.{cls}')
        
        # 5. Tag + position fallback
        tag = element_info.get("tag", "div")
        alternatives.append(f'{tag}:nth-child(1)')
        
        return alternatives
    
    def _generate_warnings(self, element_info: Dict[str, Any], is_bad_content: bool, selector_quality: str) -> List[str]:
        """Generate warnings for poor selections."""
        warnings = []
        
        if is_bad_content:
            warnings.append("⚠️ Content appears to be navigation/skip link - likely wrong element")
        
        if selector_quality == "poor":
            warnings.append("⚠️ Selector uses bare tag - may match multiple elements")
        
        text = element_info.get("text", "")
        if text and len(text) < 3:
            warnings.append("⚠️ Extracted text is very short - may not be meaningful data")
        
        return warnings
    
    async def _detect_list_pattern(self, element: ElementHandle) -> Optional[Dict[str, Any]]:
        """Detect if element is part of a repeating list."""
        try:
            result = await element.evaluate("""
                el => {
                    // Find parent with multiple similar children
                    let parent = el.parentElement;
                    let maxDepth = 5;
                    
                    while (parent && maxDepth > 0) {
                        const children = Array.from(parent.children);
                        if (children.length < 3) {
                            parent = parent.parentElement;
                            maxDepth--;
                            continue;
                        }
                        
                        // Check if children are similar
                        const tags = children.map(c => c.tagName);
                        const classes = children.map(c => Array.from(c.classList).join(' '));
                        
                        const uniqueTags = new Set(tags);
                        const uniqueClasses = new Set(classes);
                        
                        // If >70% have same tag and >50% have same classes
                        if (uniqueTags.size <= 2 && uniqueClasses.size <= Math.ceil(children.length * 0.5)) {
                            const index = children.indexOf(el);
                            const containerSel = parent.id ? `#${parent.id}` : 
                                                  parent.className ? `.${parent.className.split(' ')[0]}` :
                                                  parent.tagName.toLowerCase();
                            const itemTag = el.tagName.toLowerCase();
                            const itemClass = el.className ? `.${el.className.split(' ')[0]}` : '';
                            
                            return {
                                container: containerSel,
                                item: itemTag + itemClass,
                                index: index,
                                total: children.length
                            };
                        }
                        
                        parent = parent.parentElement;
                        maxDepth--;
                    }
                    
                    return null;
                }
            """)
            
            return result
        except Exception as e:
            logger.warning(f"Error detecting list pattern: {e}")
            return None
    
    async def record_url_change(self, new_url: str):
        """Record URL change and update depth."""
        if not self.recording:
            return
        
        old_url = self.current_url
        self.current_url = new_url
        self.url_history.append(new_url)
        
        # Detect depth change
        depth_increased = False
        
        # Check if we clicked a list item (Strongest signal for Drill-Down)
        last_action_was_valid_list_click = False
        if self.actions:
            last = self.actions[-1]
            if last.action_type == 'click' and last.is_list_item:
                # Exclude likely pagination (short numbers or next/prev)
                text = (last.element_info.get('text') or "").strip().lower()
                is_pagination = len(text) < 5 and (text.isdigit() or text in ['next', 'prev', '>', '<', '»', '«'])
                
                if not is_pagination:
                    last_action_was_valid_list_click = True
                    logger.info(f"📍 Depth/Drill-down trigger: List item click detected ('{text[:20]}...')")

        if last_action_was_valid_list_click or self._is_deeper_page(old_url, new_url):
            self.current_depth += 1
            self.depth_urls[self.current_depth] = new_url
            depth_increased = True
        elif new_url in self.depth_urls.values():
            # Going back to a known depth
            for d, u in self.depth_urls.items():
                if u == new_url:
                    self.current_depth = d
                    break
        
        action = NavigationAction(
            action_type="url_change",
            target_url=new_url,
            depth_level=self.current_depth
        )
        self.actions.append(action)
        
        logger.info(f"📍 URL changed: {new_url} (depth: {self.current_depth})")
    
    def _is_deeper_page(self, old_url: str, new_url: str) -> bool:
        """Determine if new URL is a deeper page."""
        old_p = urlparse(old_url)
        new_p = urlparse(new_url)
        
        # 1. If path is identical, it's just a query param change (Sort/Filter) -> Same Depth
        if old_p.path == new_p.path:
            return False

        # 2. Check for pagination (e.g., page-2, page=2) -> Same Depth
        if self._is_pagination(new_url):
            return False

        # 3. Aggressive Drill-Down Detection for Root Level
        # If we are at Depth 0 and path changes (and not pagination), it's almost certainly a Detail Page.
        if self.current_depth == 0:
            logger.info("Aggressive depth increase (0->1) triggered by path change.")
            return True

        # Standard Segment Count Logic for existing depths
        old_segments = [s for s in old_p.path.split('/') if s]
        new_segments = [s for s in new_p.path.split('/') if s]
        
        if len(new_segments) > len(old_segments):
            return True
        
        # Check if new URL has an ID/slug parameter that old one didn't
        # (This heuristic is weak if both have IDs, handled by Aggressive check above for Depth 0)
        if re.search(r'/\d+/?$|/[a-z0-9-]+/?$', new_p.path) and not re.search(r'/\d+/?$|/[a-z0-9-]+/?$', old_p.path):
            return True
        
        return False

    def _is_pagination(self, url: str) -> bool:
        """Check if URL looks like a pagination link."""
        u = url.lower()
        # Query params
        if 'page=' in u or 'p=' in u or 'start=' in u or 'offset=' in u:
            return True
        # Path segments
        path = urlparse(u).path
        segments = path.split('/')
        for seg in segments:
            if seg.startswith('page-') or (seg.isdigit() and len(seg) < 4):
                return True
        return False
    
    async def add_extraction_field(self, name: str, selector: str, attribute: str = "text"):
        """Add a field to extract at current depth."""
        field = ExtractionField(
            name=name,
            selector=selector,
            attribute=attribute,
            depth_level=self.current_depth
        )
        
        # Add to current depth level
        depth_level = self._get_or_create_depth_level(self.current_depth)
        depth_level.fields.append(field)
        
        logger.info(f"➕ Added field '{name}' at depth {self.current_depth}")
    
    def _get_or_create_depth_level(self, depth: int) -> DepthLevel:
        """Get or create depth level."""
        for dl in self.depth_levels:
            if dl.level == depth:
                return dl
        
        url = self.depth_urls.get(depth, "")
        page_type = "listing" if depth == 0 else "detail" if depth == 1 else "subpage"
        
        dl = DepthLevel(
            level=depth,
            url_pattern=self._extract_url_pattern(url),
            page_type=page_type
        )
        self.depth_levels.append(dl)
        return dl
    
    def _extract_url_pattern(self, url: str) -> str:
        """Extract URL pattern by replacing IDs/slugs with placeholders."""
        path = urlparse(url).path
        # Replace numeric IDs
        pattern = re.sub(r'/\d+(?=/|$)', '/{id}', path)
        # Replace slugs
        pattern = re.sub(r'/[a-z0-9-]+(?=/|$)', '/{slug}', pattern)
        return pattern
    
    def build_template(self, name: Optional[str] = None) -> NavigationTemplate:
        """Build the final navigation template."""
        # Detect loop template from list item clicks
        loop_container = ""
        loop_item_selector = ""
        loop_click_selector = ""
        
        if self.detected_containers:
            # Use the most common container
            container_counts = {}
            for click in self.list_item_clicks:
                c = click["container"]
                container_counts[c] = container_counts.get(c, 0) + 1
            
            loop_container = max(container_counts, key=container_counts.get)
            
            # Find the click selector relative to items
            for click in self.list_item_clicks:
                if click["container"] == loop_container:
                    loop_click_selector = click["selector"]
                    break
            
            loop_item_selector = loop_container  # Simplified for now
        
        # Build depth levels from actions
        depth_actions: Dict[int, List[NavigationAction]] = {}
        for action in self.actions:
            depth = action.depth_level
            if depth not in depth_actions:
                depth_actions[depth] = []
            depth_actions[depth].append(action)
        
        # Update depth levels with actions
        for dl in self.depth_levels:
            if dl.level in depth_actions:
                dl.actions = depth_actions[dl.level]
        
        template = NavigationTemplate(
            name=name or f"Template {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            start_url=self.start_url,
            depth_levels=sorted(self.depth_levels, key=lambda x: x.level),
            loop_container=loop_container,
            loop_item_selector=loop_item_selector,
            loop_click_selector=loop_click_selector,
            max_depth=self.current_depth
        )
        
        return template
    
    async def get_recorded_actions(self) -> List[Dict[str, Any]]:
        """Get actions recorded by JS."""
        try:
            js_actions = await self.page.evaluate("""
                () => window.__navRecorder?.actions || []
            """)
            return js_actions
        except:
            return []
