"""
Navigation Recording and Replay Engine v2.0

This module enables recording user navigation patterns across multiple pages
and replaying them to scrape similar items automatically.

NEW in v2.0:
- Unlimited depth navigation support
- DOM pattern detection for automatic list identification
- Selector generalization for robust extraction
- Data merging across multiple depths
- SPA navigation handling
- Dynamic loading detection

Key Concepts:
- Navigation Chain: Record of clicks and page transitions during selection
- Navigation Template: A reusable pattern extracted from the navigation chain
- Replay Engine: Executes the template for all similar root items
- Depth Levels: Support for unlimited navigation depth (list → detail → subpage → ...)

Example Usage:
    # User clicks: Root Page → Product A → Details Page → Contact Page
    # System records: navigation_steps = [
    #   {page: "root", click_selector: ".product a", fields: [...]},
    #   {page: "details", click_selector: ".contact-tab", fields: [...]},
    #   {page: "contact", click_selector: None, fields: [...]}
    # ]
    # Replay: Apply same pattern to all products
"""

import asyncio
import logging
import json
import uuid
from typing import List, Dict, Any, Optional, Callable, Set
from dataclasses import dataclass, field, asdict
from datetime import datetime
from urllib.parse import urlparse, urljoin

from playwright.async_api import Page, BrowserContext, async_playwright, ElementHandle

from services.browser_config import (
    create_stealth_browser,
    create_stealth_context,
    apply_page_stealth,
    setup_page_optimization,
    navigate_with_retry,
)
from services.base_extractor import is_xpath_selector, extract_value, get_elements
from services.dom_pattern_detector import DOMPatternDetector, ListPattern, detect_list_pattern
from services.selector_generalizer import SelectorGeneralizer, GeneralizedSelector, generalize_selector
from services.depth_aware_extractor import (
    DepthAwareExtractor, DataMerger, NavigationChain, DepthLevel,
    ExtractedItem, depth_aware_extractor, data_merger
)

logger = logging.getLogger(__name__)


@dataclass
class NavigationStep:
    """
    Represents a single step in the navigation chain.
    
    Attributes:
        step_number: Sequential order of this step (0 = root page)
        page_url: URL of this page
        page_type: Type of page (root, listing, detail, etc.)
        click_selector: Selector used to click through to next page (None for final step)
        fields: List of fields selected on this page
        listing_container: Selector for the container of items on this page
        item_index: Index of the specific item when selecting (for recording)
    """
    step_number: int
    page_url: str
    page_type: str = "detail"
    click_selector: Optional[str] = None
    fields: List[Dict[str, Any]] = field(default_factory=list)
    listing_container: Optional[str] = None
    item_index: Optional[int] = None


@dataclass  
class NavigationTemplate:
    """
    A reusable navigation pattern extracted from user interactions.
    
    This template can be replayed to scrape all similar items.
    
    Attributes:
        id: Unique identifier for this template
        start_url: The root URL where scraping begins
        name: Human-readable name for the template
        steps: List of navigation steps in order
        created_at: When the template was created
        total_items_estimated: Estimated number of items to scrape
    """
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    start_url: str = ""
    name: str = ""
    steps: List[Dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    total_items_estimated: int = 0
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for storage/serialization."""
        return {
            "id": self.id,
            "start_url": self.start_url,
            "name": self.name,
            "steps": self.steps,
            "created_at": self.created_at,
            "total_items_estimated": self.total_items_estimated
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "NavigationTemplate":
        """Create from dictionary."""
        return cls(
            id=data.get("id", str(uuid.uuid4())),
            start_url=data.get("start_url", ""),
            name=data.get("name", ""),
            steps=data.get("steps", []),
            created_at=data.get("created_at", datetime.now().isoformat()),
            total_items_estimated=data.get("total_items_estimated", 0)
        )


class NavigationRecorder:
    """
    Records user navigation patterns during the selection phase.
    
    Usage:
        recorder = NavigationRecorder()
        
        # When user clicks on a product link
        await recorder.record_click(
            from_url=current_url,
            to_url=new_url,
            click_selector=selector_used
        )
        
        # When user selects fields on a page
        recorder.record_fields(
            url=current_url,
            fields=[{"name": "price", "selector": ".price", "attribute": "text"}]
        )
        
        # Generate template from recorded navigation
        template = recorder.generate_template()
    """
    
    def __init__(self, logger: Callable = print):
        self.logger = logger
        self.navigation_chain: List[Dict[str, Any]] = []
        self.field_selections: Dict[str, List[Dict[str, Any]]] = {}
        self.current_step = 0
        
    async def record_click(
        self,
        from_url: str,
        to_url: str,
        click_selector: str,
        element_text: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Record a navigation click from one page to another.
        
        Args:
            from_url: URL where the click originated
            to_url: URL after navigation
            click_selector: Selector used to identify the clicked element
            element_text: Text content of the clicked element (optional)
            
        Returns:
            The recorded navigation step
        """
        step = {
            "from_url": from_url,
            "to_url": to_url,
            "click_selector": click_selector,
            "element_text": element_text,
            "timestamp": datetime.now().isoformat(),
            "step_number": len(self.navigation_chain)
        }
        
        self.navigation_chain.append(step)
        self.current_step += 1
        
        self.logger(f"📝 Recorded navigation step {step['step_number']}: {from_url[:50]}... → {to_url[:50]}...")
        self.logger(f"   Click selector: {click_selector}")
        
        return step
    
    def record_fields(
        self,
        url: str,
        fields: List[Dict[str, Any]],
        page_type: str = "detail",
        listing_container: Optional[str] = None
    ) -> None:
        """
        Record field selections on a page.
        
        Args:
            url: URL of the page where fields were selected
            fields: List of field configurations
            page_type: Type of page (root, detail, etc.)
            listing_container: Selector for the container of items
        """
        self.field_selections[url] = {
            "fields": fields,
            "page_type": page_type,
            "listing_container": listing_container,
            "timestamp": datetime.now().isoformat()
        }
        
        self.logger(f"📝 Recorded {len(fields)} fields on {url[:50]}...")
    
    def record_listing_container(
        self,
        url: str,
        container_selector: str,
        item_count: int
    ) -> None:
        """
        Record the listing container on a page.
        
        Args:
            url: URL of the listing page
            container_selector: Selector for the container of items
            item_count: Number of items detected
        """
        if url not in self.field_selections:
            self.field_selections[url] = {}
        
        self.field_selections[url].update({
            "listing_container": container_selector,
            "item_count": item_count,
            "is_listing_page": True
        })
        
        self.logger(f"📝 Recorded listing container on {url[:50]}... ({item_count} items)")
    
    def generate_template(
        self,
        start_url: str,
        name: str = ""
    ) -> NavigationTemplate:
        """
        Generate a navigation template from recorded navigation.
        
        Args:
            start_url: The root URL where scraping begins
            name: Optional name for the template
            
        Returns:
            NavigationTemplate ready for replay
        """
        steps = []
        
        # Build steps from navigation chain and field selections
        for i, nav_step in enumerate(self.navigation_chain):
            from_url = nav_step["from_url"]
            to_url = nav_step["to_url"]
            
            step_data = {
                "step_number": i,
                "page_url": to_url,
                "page_type": self.field_selections.get(to_url, {}).get("page_type", "detail"),
                "click_selector": nav_step["click_selector"],
                "fields": self.field_selections.get(to_url, {}).get("fields", []),
                "listing_container": self.field_selections.get(to_url, {}).get("listing_container")
            }
            
            # For the first step, also include the listing info from the from_url
            if i == 0 and from_url in self.field_selections:
                from_page_data = self.field_selections[from_url]
                step_data["listing_container"] = from_page_data.get("listing_container")
                step_data["page_type"] = "root"
                
                if "item_count" in from_page_data:
                    step_data["estimated_items"] = from_page_data["item_count"]
            
            steps.append(step_data)
        
        # Add final page (last URL visited) if it has fields but no outgoing click
        if self.navigation_chain:
            last_url = self.navigation_chain[-1]["to_url"]
            if last_url in self.field_selections and not any(
                step["to_url"] == last_url and step != self.navigation_chain[-1]
                for step in self.navigation_chain[:-1]
            ):
                # Check if this URL is already in steps
                if not any(s["page_url"] == last_url for s in steps):
                    final_step = {
                        "step_number": len(steps),
                        "page_url": last_url,
                        "page_type": "final",
                        "click_selector": None,
                        "fields": self.field_selections[last_url]["fields"],
                        "listing_container": None
                    }
                    steps.append(final_step)
        
        # Calculate estimated items
        estimated_items = 0
        for step in steps:
            if step.get("estimated_items"):
                estimated_items = step["estimated_items"]
                break
            if step.get("listing_container"):
                estimated_items = 50  # Default estimate
        
        template = NavigationTemplate(
            start_url=start_url,
            name=name or f"Template {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            steps=[asdict(s) if isinstance(s, NavigationStep) else s for s in steps],
            total_items_estimated=estimated_items
        )
        
        self.logger(f"📋 Generated template with {len(steps)} steps")
        self.logger(f"   Estimated items: {estimated_items}")
        
        return template
    
    def get_navigation_summary(self) -> Dict[str, Any]:
        """Get a summary of the recorded navigation."""
        return {
            "total_steps": len(self.navigation_chain),
            "pages_visited": list(set(
                [s["from_url"] for s in self.navigation_chain] + 
                [s["to_url"] for s in self.navigation_chain]
            )),
            "field_selections_count": len(self.field_selections),
            "urls_with_fields": list(self.field_selections.keys())
        }
    
    def clear(self) -> None:
        """Clear all recorded navigation."""
        self.navigation_chain = []
        self.field_selections = {}
        self.current_step = 0
        self.logger("🗑️ Cleared navigation recording")


class NavigationReplayEngine:
    """
    Executes a navigation template to scrape all similar items.
    
    This engine replays the recorded navigation pattern for each item
    in the listing, collecting data from all visited pages.
    
    Usage:
        engine = NavigationReplayEngine(page, template)
        results = await engine.run()
        
        # With progress callback
        results = await engine.run(progress_callback=callback)
    """
    
    def __init__(
        self,
        page: Page,
        template: NavigationTemplate,
        logger: Callable = print,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None
    ):
        self.page = page
        self.template = template
        self.logger = logger
        self.progress_callback = progress_callback
        
    async def run(
        self,
        max_items: Optional[int] = None,
        stop_event: Optional[asyncio.Event] = None
    ) -> Dict[str, Any]:
        """
        Execute the navigation template for all items.
        
        Args:
            max_items: Maximum number of items to scrape (None = all)
            stop_event: Optional event to signal early stoppage
            
        Returns:
            Dictionary containing scraped results and metadata
        """
        start_time = datetime.now()
        results = []
        errors = []
        
        # Get the root step (first step with listing container)
        root_step = None
        for step in self.template.steps:
            if step.get("listing_container"):
                root_step = step
                break
        
        if not root_step:
            # Fallback: use first step as root
            root_step = self.template.steps[0] if self.template.steps else {}
        
        listing_container = root_step.get("listing_container")
        
        if not listing_container:
            # No listing container - treat as single page scrape
            self.logger("⚠️ No listing container found, scraping single page")
            single_result = await self._scrape_single_page()
            return {
                "success": True,
                "data": [single_result] if single_result else [],
                "total_items": 1,
                "template_id": self.template.id,
                "execution_time": (datetime.now() - start_time).total_seconds()
            }
        
        # Navigate to start URL and get items
        await self.page.goto(self.template.start_url, wait_until="domcontentloaded")
        await self.page.wait_for_selector(listing_container, timeout=10000)
        
        # Get all items
        items = await self.page.query_selector_all(listing_container)
        total_items = len(items)
        
        if max_items and max_items < total_items:
            total_items = max_items
        
        self.logger(f"🚀 Starting replay: {total_items} items to scrape")
        
        for i in range(total_items):
            # Check stop event
            if stop_event and stop_event.is_set():
                self.logger(f"🛑 Stopped at item {i + 1}/{total_items}")
                break
            
            item_data = {}
            
            try:
                # Navigate back to root for each item
                await self.page.goto(self.template.start_url, wait_until="domcontentloaded")
                await self.page.wait_for_selector(listing_container, timeout=10000)
                
                # Get items again (fresh page)
                items = await self.page.query_selector_all(listing_container)
                
                if i >= len(items):
                    self.logger(f"⚠️ Item {i} not found, skipping")
                    continue
                
                item_element = items[i]
                
                # Execute navigation steps for this item
                item_data = await self._execute_steps_for_item(
                    item_element, 
                    root_step,
                    i
                )
                
                if item_data:
                    results.append(item_data)
                
                # Report progress
                if self.progress_callback:
                    self.progress_callback({
                        "current": i + 1,
                        "total": total_items,
                        "percentage": int((i + 1) / total_items * 100),
                        "item_data": item_data
                    })
                
                self.logger(f"✅ Scraped item {i + 1}/{total_items}")
                
            except Exception as e:
                error_msg = f"Error scraping item {i + 1}: {str(e)}"
                self.logger(f"❌ {error_msg}")
                errors.append({"item": i + 1, "error": str(e)})
        
        execution_time = (datetime.now() - start_time).total_seconds()
        
        return {
            "success": len(errors) == 0,
            "data": results,
            "total_items": len(results),
            "errors": errors,
            "template_id": self.template.id,
            "execution_time": execution_time,
            "items_per_second": len(results) / execution_time if execution_time > 0 else 0
        }
    
    async def _execute_steps_for_item(
        self,
        item_element: ElementHandle,
        root_step: Dict[str, Any],
        item_index: int
    ) -> Dict[str, Any]:
        """
        Execute all navigation steps for a single item.
        """
        item_data = {}
        
        # Step 1: Click from root to next page
        if root_step.get("click_selector"):
            click_el = await item_element.query_selector(root_step["click_selector"])
            if click_el:
                async with self.page.expect_navigation():
                    await click_el.click()
            else:
                self.logger(f"⚠️ Click element not found for item {item_index}")
                return {}
        
        # Execute remaining steps
        for step in self.template.steps:
            # Skip the root step (already executed)
            if step.get("page_type") == "root":
                continue
            
            # Extract fields from current page
            for field in step.get("fields", []):
                field_name = field.get("name", f"field_{len(item_data)}")
                field_selector = field.get("selector", "")
                field_attr = field.get("attribute", "text")
                
                if field_selector:
                    el = await self.page.query_selector(field_selector)
                    if el:
                        value = await extract_value(self.page, el, field_attr, field_name)
                        item_data[field_name] = value
                    else:
                        item_data[field_name] = None
            
            # Navigate to next page if specified
            if step.get("click_selector"):
                next_el = await self.page.query_selector(step["click_selector"])
                if next_el:
                    async with self.page.expect_navigation():
                        await next_el.click()
                else:
                    # No more navigation - this might be the final page
                    pass
        
        return item_data
    
    async def _scrape_single_page(self) -> Dict[str, Any]:
        """Scrape fields from a single page (no navigation)."""
        data = {}
        
        for step in self.template.steps:
            for field in step.get("fields", []):
                field_name = field.get("name", f"field_{len(data)}")
                field_selector = field.get("selector", "")
                field_attr = field.get("attribute", "text")
                
                if field_selector:
                    el = await self.page.query_selector(field_selector)
                    if el:
                        value = await extract_value(self.page, el, field_attr, field_name)
                        data[field_name] = value
                    else:
                        data[field_name] = None
        
        return data


class NavigationReplayService:
    """
    High-level service for navigation recording and replay.
    
    This service manages the browser context and provides a simple
    interface for recording navigation and executing templates.
    
    Usage:
        service = NavigationReplayService()
        
        # Start recording
        await service.start_recording()
        
        # When user navigates
        await service.record_navigation(from_url, to_url, selector)
        
        # When user selects fields
        service.record_fields(url, fields)
        
        # Generate template
        template = service.generate_template()
        
        # Replay for all items
        results = await service.replay_template(template, progress_callback)
    """
    
    def __init__(self, logger: Callable = print):
        self.logger = logger
        self.recorder = NavigationRecorder(logger)
        self.browser = None
        self.context = None
        self.page = None
    
    async def initialize(self) -> None:
        """Initialize browser and page."""
        self.browser = await async_playwright().start().chromium.launch(headless=True)
        self.context = await self.browser.new_context()
        self.page = await self.context.new_page()
        await setup_page_optimization(self.page)
        await apply_page_stealth(self.page)
        self.logger("🌐 Browser initialized for navigation replay")
    
    async def start_recording(self) -> None:
        """Start recording navigation."""
        self.recorder.clear()
        self.logger("🎬 Started navigation recording")
    
    async def record_navigation(
        self,
        from_url: str,
        to_url: str,
        click_selector: str,
        element_text: Optional[str] = None
    ) -> Dict[str, Any]:
        """Record a navigation step."""
        return await self.recorder.record_click(
            from_url=from_url,
            to_url=to_url,
            click_selector=click_selector,
            element_text=element_text
        )
    
    def record_fields(
        self,
        url: str,
        fields: List[Dict[str, Any]],
        page_type: str = "detail",
        listing_container: Optional[str] = None
    ) -> None:
        """Record field selections on a page."""
        self.recorder.record_fields(
            url=url,
            fields=fields,
            page_type=page_type,
            listing_container=listing_container
        )
    
    def record_listing_container(
        self,
        url: str,
        container_selector: str,
        item_count: int
    ) -> None:
        """Record listing container."""
        self.recorder.record_listing_container(
            url=url,
            container_selector=container_selector,
            item_count=item_count
        )
    
    def generate_template(
        self,
        start_url: str,
        name: str = ""
    ) -> NavigationTemplate:
        """Generate navigation template from recorded data."""
        return self.recorder.generate_template(start_url=start_url, name=name)
    
    async def replay_template(
        self,
        template: NavigationTemplate,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
        max_items: Optional[int] = None,
        stop_event: Optional[asyncio.Event] = None
    ) -> Dict[str, Any]:
        """Execute navigation template for all items."""
        if not self.page:
            await self.initialize()
        
        engine = NavigationReplayEngine(
            page=self.page,
            template=template,
            logger=self.logger,
            progress_callback=progress_callback
        )
        
        return await engine.run(max_items=max_items, stop_event=stop_event)
    
    async def preview_template(
        self,
        template: NavigationTemplate,
        sample_size: int = 3
    ) -> Dict[str, Any]:
        """
        Preview template execution on a sample of items.
        
        Returns sample results to verify the template works correctly.
        """
        if not self.page:
            await self.initialize()
        
        # Preview first few items
        engine = NavigationReplayEngine(
            page=self.page,
            template=template,
            logger=self.logger
        )
        
        return await engine.run(max_items=sample_size)
    
    async def close(self) -> None:
        """Close browser and cleanup."""
        if self.page:
            await self.page.close()
        if self.context:
            await self.context.close()
        if self.browser:
            await self.browser.close()
        self.logger("🔒 Browser closed")


# ============================================================================
# NEW: Enhanced Navigation Template Builder v2.0
# ============================================================================

@dataclass
class NavigationAction:
    """Represents a navigation action (click, scroll, etc.)."""
    action_type: str  # 'click', 'scroll', 'goto', 'wait', 'pagination'
    selector: Optional[str] = None
    url: Optional[str] = None
    wait_time: Optional[int] = None
    description: str = ""


@dataclass
class ExtractionRule:
    """Represents a field extraction rule."""
    field_name: str
    selector: str
    selector_type: str = "xpath"
    attribute: str = "text"
    is_relative: bool = False  # If True, selector is relative to item container


@dataclass
class DepthConfiguration:
    """Configuration for a specific depth level."""
    level: int
    page_type: str  # 'listing', 'detail', 'contact', 'subpage', etc.
    url_pattern: Optional[str] = None
    navigation_action: Optional[NavigationAction] = None
    extraction_rules: List[ExtractionRule] = field(default_factory=list)
    item_container_selector: Optional[str] = None


class NavigationTemplateBuilder:
    """
    Builds navigation templates with support for unlimited depth.
    
    NEW in v2.0:
    - Automatic list pattern detection
    - Selector generalization
    - Multi-depth navigation chains
    - SPA navigation support
    
    Usage:
        builder = NavigationTemplateBuilder()
        
        # Start building from a URL
        await builder.start_from_url("https://example.com/list")
        
        # Record navigation to detail page
        builder.record_depth_level(
            level=0,
            page_type="listing",
            item_container="//div[@class='item']",
            extraction_rules=[
                ExtractionRule("title", ".//h3", "xpath", "text", True)
            ]
        )
        
        # Record navigation to detail page
        builder.record_navigation(
            from_level=0,
            to_level=1,
            action=NavigationAction("click", ".//a[@class='detail-link']")
        )
        
        builder.record_depth_level(
            level=1,
            page_type="detail",
            extraction_rules=[
                ExtractionRule("description", "//div[@class='desc']", "xpath", "text")
            ]
        )
        
        # Build template
        template = builder.build_template()
    """
    
    def __init__(self, logger: Callable = print):
        self.logger = logger
        self.start_url: str = ""
        self.depth_configurations: Dict[int, DepthConfiguration] = {}
        self.navigation_actions: List[Dict[str, Any]] = []
        self.pattern_detector = DOMPatternDetector()
        self.selector_generalizer = SelectorGeneralizer()
        self._visited_urls: Set[str] = set()
        self._current_depth: int = 0
    
    async def start_from_url(self, url: str, page: Optional[Page] = None) -> Dict[str, Any]:
        """
        Start building a template from a URL.
        
        Args:
            url: The starting URL
            page: Optional Playwright page (will create if not provided)
            
        Returns:
            Analysis results including detected patterns
        """
        self.start_url = url
        self._visited_urls.add(url)
        
        analysis = {
            "url": url,
            "detected_patterns": [],
            "suggested_selectors": {}
        }
        
        if page:
            # Detect list patterns on the page
            patterns = await self.pattern_detector.find_all_list_patterns(page)
            analysis["detected_patterns"] = [
                {
                    "container": p.container_selector,
                    "item": p.item_selector,
                    "count": p.item_count,
                    "confidence": p.confidence,
                    "type": p.pattern_type
                }
                for p in patterns[:3]  # Top 3 patterns
            ]
        
        self.logger(f"🎯 Started template building from: {url}")
        return analysis
    
    def record_depth_level(
        self,
        level: int,
        page_type: str,
        extraction_rules: List[ExtractionRule],
        item_container_selector: Optional[str] = None,
        url_pattern: Optional[str] = None
    ) -> None:
        """
        Record extraction rules for a depth level.
        
        Args:
            level: Depth level (0 = root, 1 = first depth, etc.)
            page_type: Type of page ('listing', 'detail', 'contact', etc.)
            extraction_rules: List of extraction rules
            item_container_selector: Selector for item containers (for listing pages)
            url_pattern: URL pattern for this depth level
        """
        config = DepthConfiguration(
            level=level,
            page_type=page_type,
            url_pattern=url_pattern,
            extraction_rules=extraction_rules,
            item_container_selector=item_container_selector
        )
        
        self.depth_configurations[level] = config
        self._current_depth = max(self._current_depth, level)
        
        self.logger(f"📝 Recorded depth level {level} ({page_type})")
        self.logger(f"   Rules: {len(extraction_rules)} fields")
        if item_container_selector:
            self.logger(f"   Container: {item_container_selector}")
    
    def record_navigation(
        self,
        from_level: int,
        to_level: int,
        action: NavigationAction
    ) -> None:
        """
        Record a navigation action between depth levels.
        
        Args:
            from_level: Starting depth level
            to_level: Target depth level
            action: Navigation action to perform
        """
        nav_record = {
            "from_level": from_level,
            "to_level": to_level,
            "action": asdict(action),
            "timestamp": datetime.now().isoformat()
        }
        
        self.navigation_actions.append(nav_record)
        self.logger(f"📝 Recorded navigation: level {from_level} → {to_level}")
        self.logger(f"   Action: {action.action_type}")
        if action.selector:
            self.logger(f"   Selector: {action.selector}")
    
    async def generalize_selectors(
        self,
        page: Page,
        selectors: List[str],
        container_selector: str
    ) -> List[GeneralizedSelector]:
        """
        Generalize selectors to work with all items in a list.
        
        Args:
            page: Playwright page
            selectors: List of specific selectors
            container_selector: Container holding list items
            
        Returns:
            List of generalized selectors
        """
        generalized = await self.selector_generalizer.generalize_for_all_items(
            page, selectors, container_selector
        )
        
        self.logger(f"🔄 Generalized {len(generalized)} selectors")
        return generalized
    
    def build_template(self, name: str = "") -> NavigationTemplate:
        """
        Build the navigation template from recorded configurations.
        
        Args:
            name: Optional template name
            
        Returns:
            NavigationTemplate ready for replay
        """
        steps = []
        
        # Build steps from depth configurations
        for level in sorted(self.depth_configurations.keys()):
            config = self.depth_configurations[level]
            
            step_data = {
                "step_number": level,
                "page_type": config.page_type,
                "url_pattern": config.url_pattern,
                "item_container": config.item_container_selector,
                "fields": [
                    {
                        "name": rule.field_name,
                        "selector": rule.selector,
                        "selector_type": rule.selector_type,
                        "attribute": rule.attribute,
                        "is_relative": rule.is_relative
                    }
                    for rule in config.extraction_rules
                ]
            }
            
            # Add navigation action if present
            for nav in self.navigation_actions:
                if nav["from_level"] == level:
                    step_data["navigation"] = nav["action"]
                    break
            
            steps.append(step_data)
        
        # Calculate estimated items
        estimated_items = 0
        if 0 in self.depth_configurations:
            root_config = self.depth_configurations[0]
            if root_config.item_container_selector:
                estimated_items = 50  # Default estimate
        
        template = NavigationTemplate(
            start_url=self.start_url,
            name=name or f"DeepNav Template {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            steps=steps,
            total_items_estimated=estimated_items
        )
        
        self.logger(f"📋 Built template with {len(steps)} depth levels")
        return template
    
    def build_navigation_chain(self) -> NavigationChain:
        """
        Build a NavigationChain for use with DepthAwareExtractor.
        
        Returns:
            NavigationChain configured for depth-aware extraction
        """
        depth_levels = []
        
        for level in sorted(self.depth_configurations.keys()):
            config = self.depth_configurations[level]
            
            # Find navigation action for this level
            nav_action = None
            for nav in self.navigation_actions:
                if nav["from_level"] == level:
                    nav_action = nav["action"]
                    break
            
            depth_level = DepthLevel(
                level=level,
                page_url=config.url_pattern or "",
                page_type=config.page_type,
                fields=[
                    {
                        "name": rule.field_name,
                        "selector": rule.selector,
                        "selector_type": rule.selector_type,
                        "attribute": rule.attribute,
                        "relative_selector": rule.selector if rule.is_relative else None
                    }
                    for rule in config.extraction_rules
                ],
                navigation_action=nav_action,
                parent_level=level - 1 if level > 0 else None
            )
            
            depth_levels.append(depth_level)
        
        root_config = self.depth_configurations.get(0)
        container_selector = root_config.item_container_selector if root_config else None
        
        return NavigationChain(
            start_url=self.start_url,
            depth_levels=depth_levels,
            item_container_selector=container_selector
        )
    
    def clear(self) -> None:
        """Clear all recorded configurations."""
        self.start_url = ""
        self.depth_configurations.clear()
        self.navigation_actions.clear()
        self._visited_urls.clear()
        self._current_depth = 0
        self.logger("🗑️ Cleared template builder")


# ============================================================================
# NEW: Depth-Aware Navigation Replay Engine v2.0
# ============================================================================

class DepthAwareReplayEngine:
    """
    Enhanced replay engine with unlimited depth support.
    
    Features:
    - Unlimited navigation depth
    - Automatic data merging across depths
    - SPA navigation handling
    - Dynamic content waiting
    - Duplicate detection
    
    Usage:
        engine = DepthAwareReplayEngine(page, template)
        results = await engine.run_with_depth()
    """
    
    def __init__(
        self,
        page: Page,
        template: NavigationTemplate,
        logger: Callable = print,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None
    ):
        self.page = page
        self.template = template
        self.logger = logger
        self.progress_callback = progress_callback
        self.depth_extractor = DepthAwareExtractor()
        self.data_merger = DataMerger()
        self._visited_urls: Set[str] = set()
        self._extracted_items: List[ExtractedItem] = []
    
    async def run_with_depth(
        self,
        max_items: Optional[int] = None,
        stop_event: Optional[asyncio.Event] = None,
        merge_strategy: str = "prefix"
    ) -> Dict[str, Any]:
        """
        Execute the navigation template with full depth support.
        
        Args:
            max_items: Maximum number of items to scrape
            stop_event: Optional event to signal early stoppage
            merge_strategy: Data merge strategy ('overwrite', 'append', 'prefix')
            
        Returns:
            Dictionary with scraped results and metadata
        """
        start_time = datetime.now()
        
        try:
            # Build navigation chain from template
            builder = NavigationTemplateBuilder(self.logger)
            builder.start_url = self.template.start_url
            
            # Convert template steps to depth configurations
            for step in self.template.steps:
                level = step.get("step_number", 0)
                page_type = step.get("page_type", "detail")
                container = step.get("item_container") or step.get("listing_container")
                
                # Convert fields to extraction rules
                fields = step.get("fields", [])
                extraction_rules = [
                    ExtractionRule(
                        field_name=f.get("name", "unknown"),
                        selector=f.get("selector", ""),
                        selector_type=f.get("selector_type", "xpath"),
                        attribute=f.get("attribute", "text"),
                        is_relative=container is not None and level == 0
                    )
                    for f in fields
                ]
                
                builder.record_depth_level(
                    level=level,
                    page_type=page_type,
                    extraction_rules=extraction_rules,
                    item_container_selector=container
                )
                
                # Record navigation if present
                nav = step.get("navigation") or step.get("click_selector")
                if nav and level < len(self.template.steps) - 1:
                    if isinstance(nav, str):
                        action = NavigationAction("click", nav)
                    else:
                        action = NavigationAction(
                            nav.get("type", "click"),
                            nav.get("selector")
                        )
                    
                    builder.record_navigation(level, level + 1, action)
            
            # Build navigation chain
            nav_chain = builder.build_navigation_chain()
            
            # Extract all items with depth
            self._extracted_items = await self.depth_extractor.extract_all_items(
                self.page,
                nav_chain,
                max_items=max_items,
                progress_callback=self.progress_callback
            )
            
            # Merge data
            merged_data = self.data_merger.merge_depth_data(
                self._extracted_items,
                strategy=merge_strategy
            )
            
            # Deduplicate
            final_data = self.data_merger.deduplicate_records(merged_data)
            
            execution_time = (datetime.now() - start_time).total_seconds()
            
            return {
                "success": True,
                "data": final_data,
                "total_items": len(final_data),
                "template_id": self.template.id,
                "execution_time": execution_time,
                "items_per_second": len(final_data) / execution_time if execution_time > 0 else 0,
                "depth_levels": len(self.template.steps),
                "merge_strategy": merge_strategy
            }
            
        except Exception as e:
            self.logger(f"❌ Error in depth-aware replay: {e}")
            return {
                "success": False,
                "error": str(e),
                "data": [],
                "total_items": 0
            }
    
    async def run_with_pagination(
        self,
        max_items: Optional[int] = None,
        max_pages: int = 10,
        stop_event: Optional[asyncio.Event] = None
    ) -> Dict[str, Any]:
        """
        Execute template with pagination support across multiple pages.
        
        Args:
            max_items: Maximum total items to scrape
            max_pages: Maximum pages to process
            stop_event: Optional event to signal early stoppage
            
        Returns:
            Dictionary with all scraped results
        """
        all_results = []
        current_page = 1
        
        while current_page <= max_pages:
            # Check stop event
            if stop_event and stop_event.is_set():
                self.logger("🛑 Stopped by user")
                break
            
            # Run for current page
            page_results = await self.run_with_depth(
                max_items=max_items,
                stop_event=stop_event
            )
            
            if page_results.get("data"):
                all_results.extend(page_results["data"])
            
            # Check if we've reached max items
            if max_items and len(all_results) >= max_items:
                all_results = all_results[:max_items]
                break
            
            # Try to navigate to next page
            has_next = await self._handle_pagination()
            if not has_next:
                break
            
            current_page += 1
            self.logger(f"📄 Moving to page {current_page}")
        
        # Deduplicate final results
        final_results = self.data_merger.deduplicate_records(all_results)
        
        return {
            "success": True,
            "data": final_results,
            "total_items": len(final_results),
            "pages_processed": current_page,
            "template_id": self.template.id
        }
    
    async def _handle_pagination(self) -> bool:
        """Handle pagination to next page."""
        try:
            # Common pagination selectors
            next_selectors = [
                "a[rel='next']",
                "a:has-text('Next')",
                "a:has-text('›')",
                ".pagination-next",
                ".next a",
                "button:has-text('Load More')"
            ]
            
            for selector in next_selectors:
                try:
                    next_el = await self.page.query_selector(selector)
                    if next_el:
                        await next_el.click()
                        await self.page.wait_for_load_state("domcontentloaded")
                        await asyncio.sleep(1)
                        return True
                except:
                    continue
            
            return False
            
        except Exception as e:
            self.logger(f"⚠️ Pagination error: {e}")
            return False


# ============================================================================
# Convenience Functions
# ============================================================================

async def create_deep_navigation_template(
    start_url: str,
    depth_configs: List[Dict[str, Any]],
    name: str = ""
) -> NavigationTemplate:
    """
    Create a deep navigation template from configuration.
    
    Args:
        start_url: Starting URL
        depth_configs: List of depth configurations
        name: Template name
        
    Returns:
        NavigationTemplate
    """
    builder = NavigationTemplateBuilder()
    await builder.start_from_url(start_url)
    
    for config in depth_configs:
        level = config.get("level", 0)
        page_type = config.get("page_type", "detail")
        
        # Convert field configs to extraction rules
        fields = config.get("fields", [])
        extraction_rules = [
            ExtractionRule(
                field_name=f.get("name", "unknown"),
                selector=f.get("selector", ""),
                selector_type=f.get("selector_type", "xpath"),
                attribute=f.get("attribute", "text"),
                is_relative=f.get("is_relative", False)
            )
            for f in fields
        ]
        
        builder.record_depth_level(
            level=level,
            page_type=page_type,
            extraction_rules=extraction_rules,
            item_container_selector=config.get("item_container")
        )
        
        # Record navigation if specified
        nav = config.get("navigation")
        if nav:
            action = NavigationAction(
                action_type=nav.get("type", "click"),
                selector=nav.get("selector"),
                url=nav.get("url")
            )
            builder.record_navigation(level, level + 1, action)
    
    return builder.build_template(name)


async def replay_deep_navigation(
    template: NavigationTemplate,
    max_items: Optional[int] = None,
    merge_strategy: str = "prefix",
    headless: bool = True
) -> Dict[str, Any]:
    """
    Replay a deep navigation template and extract data.
    
    Args:
        template: NavigationTemplate to replay
        max_items: Maximum items to extract
        merge_strategy: Data merge strategy
        headless: Run browser in headless mode
        
    Returns:
        Dictionary with extraction results
    """
    browser = None
    
    try:
        playwright = await async_playwright().start()
        browser = await playwright.chromium.launch(headless=headless)
        context = await browser.new_context()
        page = await context.new_page()
        
        await setup_page_optimization(page)
        await apply_page_stealth(page)
        
        # Use depth-aware engine
        engine = DepthAwareReplayEngine(page, template, logger=print)
        results = await engine.run_with_depth(
            max_items=max_items,
            merge_strategy=merge_strategy
        )
        
        await context.close()
        await browser.close()
        
        return results
        
    except Exception as e:
        logger.error(f"Error replaying deep navigation: {e}")
        if browser:
            await browser.close()
        return {"success": False, "error": str(e), "data": []}
