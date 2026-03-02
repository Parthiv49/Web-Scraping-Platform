"""
Unified Navigation Template Builder v3.0
=========================================
Converts user navigation actions into replayable templates.
Supports unlimited depth navigation with automatic pattern detection.
"""

import logging
import uuid
from typing import List, Dict, Any, Optional, Callable
from dataclasses import dataclass, field, asdict
from datetime import datetime

from services.navigation_template_replay import (
    NavigationTemplate, NavigationAction as NavAction, 
    ExtractionRule, DepthConfiguration
)
from services.enhanced_navigation_recorder import (
    EnhancedNavigationRecorder, ActionType, PageContext
)
from services.dom_pattern_detector import ListPattern
from services.selector_generalizer import GeneralizedSelector

logger = logging.getLogger(__name__)


@dataclass
class UnifiedTemplate:
    """
    Unified navigation template that can be replayed for all items.
    
    Structure:
    {
        item_container: ".card",
        navigation_steps: [
            { type: "click", selector: ".open-detail" },
            { type: "click", selector: ".contact-tab" }
        ],
        extraction_rules: [
            { field: "name", selector: ".name" },
            { field: "phone", selector: ".phone" },
            { field: "email", selector: ".email" }
        ]
    }
    """
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    start_url: str = ""
    name: str = ""
    item_container_selector: Optional[str] = None
    navigation_steps: List[Dict[str, Any]] = field(default_factory=list)
    extraction_rules: List[Dict[str, Any]] = field(default_factory=list)
    depth_levels: List[Dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    estimated_items: int = 0
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary"""
        return {
            "id": self.id,
            "start_url": self.start_url,
            "name": self.name,
            "item_container_selector": self.item_container_selector,
            "navigation_steps": self.navigation_steps,
            "extraction_rules": self.extraction_rules,
            "depth_levels": self.depth_levels,
            "created_at": self.created_at,
            "estimated_items": self.estimated_items
        }
    
    def to_navigation_template(self) -> NavigationTemplate:
        """Convert to NavigationTemplate format"""
        steps = []
        
        # Build steps from depth levels
        for level_config in self.depth_levels:
            step = {
                "step_number": level_config.get("level", 0),
                "page_type": level_config.get("page_type", "detail"),
                "page_url": level_config.get("url", ""),
                "item_container": level_config.get("item_container") or self.item_container_selector,
                "click_selector": None,
                "fields": level_config.get("fields", [])
            }
            
            # Add navigation action if present
            nav_action = level_config.get("navigation_action")
            if nav_action:
                step["click_selector"] = nav_action.get("selector")
            
            steps.append(step)
        
        return NavigationTemplate(
            id=self.id,
            start_url=self.start_url,
            name=self.name,
            steps=steps,
            total_items_estimated=self.estimated_items
        )


class UnifiedNavigationBuilder:
    """
    Builds unified navigation templates from recorded actions.
    
    Automatically:
    - Detects repeating patterns
    - Generalizes selectors
    - Organizes navigation steps by depth
    - Merges extraction rules
    """
    
    def __init__(self, logger: Callable = print):
        self.logger = logger
    
    def build_from_recorder(
        self,
        recorder: EnhancedNavigationRecorder,
        start_url: str,
        name: Optional[str] = None
    ) -> UnifiedTemplate:
        """
        Build unified template from navigation recorder.
        
        Args:
            recorder: EnhancedNavigationRecorder with recorded actions
            start_url: Starting URL for scraping
            name: Optional template name
            
        Returns:
            UnifiedTemplate ready for replay
        """
        template = UnifiedTemplate(
            start_url=start_url,
            name=name or f"Template {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        )
        
        # Find root page (first page with listing container)
        root_url = self._find_root_page(recorder, start_url)
        if root_url and root_url in recorder.page_contexts:
            root_context = recorder.page_contexts[root_url]
            template.item_container_selector = root_context.listing_container
            template.estimated_items = root_context.item_count or 0
        
        # Build depth levels from page contexts
        depth_levels = self._build_depth_levels(recorder, start_url)
        template.depth_levels = depth_levels
        
        # Build navigation steps from actions
        navigation_steps = self._build_navigation_steps(recorder)
        template.navigation_steps = navigation_steps
        
        # Build extraction rules from all page contexts
        extraction_rules = self._build_extraction_rules(recorder)
        template.extraction_rules = extraction_rules
        
        self.logger(f"📋 Built unified template: {len(depth_levels)} depth levels, {len(navigation_steps)} navigation steps")
        
        return template
    
    def _find_root_page(
        self,
        recorder: EnhancedNavigationRecorder,
        start_url: str
    ) -> Optional[str]:
        """Find the root listing page."""
        # Check if start_url has a listing container
        if start_url in recorder.page_contexts:
            context = recorder.page_contexts[start_url]
            if context.listing_container:
                return start_url
        
        # Find first page with listing container
        for url, context in recorder.page_contexts.items():
            if context.listing_container:
                return url
        
        return start_url
    
    def _build_depth_levels(
        self,
        recorder: EnhancedNavigationRecorder,
        start_url: str
    ) -> List[Dict[str, Any]]:
        """Build depth level configurations."""
        levels = []
        visited_urls = set()
        url_to_level = {}
        
        # Assign level 0 to root
        root_url = self._find_root_page(recorder, start_url)
        if root_url:
            url_to_level[root_url] = 0
        
        # Build navigation graph from actions
        for action in recorder.actions:
            if action.action_type == ActionType.CLICK and action.to_url:
                from_url = action.from_url
                to_url = action.to_url
                
                # Assign levels based on navigation
                if from_url in url_to_level:
                    level = url_to_level[from_url] + 1
                else:
                    level = 1
                
                if to_url not in url_to_level:
                    url_to_level[to_url] = level
        
        # Build level configurations
        for url, context in recorder.page_contexts.items():
            level = url_to_level.get(url, 0 if url == root_url else 1)
            
            # Find navigation action to this level
            nav_action = None
            for action in recorder.actions:
                if action.action_type == ActionType.CLICK and action.to_url == url:
                    nav_action = {
                        "type": "click",
                        "selector": action.selector,
                        "from_url": action.from_url
                    }
                    break
            
            level_config = {
                "level": level,
                "page_type": context.page_type,
                "url": url,
                "item_container": context.listing_container if level == 0 else None,
                "fields": context.fields,
                "navigation_action": nav_action,
                "detected_patterns": context.detected_patterns
            }
            
            levels.append(level_config)
        
        # Sort by level
        levels.sort(key=lambda x: x["level"])
        
        return levels
    
    def _build_navigation_steps(
        self,
        recorder: EnhancedNavigationRecorder
    ) -> List[Dict[str, Any]]:
        """Build navigation steps from actions."""
        steps = []
        
        for action in recorder.actions:
            if action.action_type in [ActionType.CLICK, ActionType.PAGINATION]:
                step = {
                    "type": action.action_type.value,
                    "from_url": action.from_url,
                    "to_url": action.to_url,
                    "selector": action.selector,
                    "element_text": action.element_text,
                    "metadata": action.metadata
                }
                steps.append(step)
        
        return steps
    
    def _build_extraction_rules(
        self,
        recorder: EnhancedNavigationRecorder
    ) -> List[Dict[str, Any]]:
        """Build extraction rules from all page contexts."""
        rules = []
        seen_fields = set()
        
        for url, context in recorder.page_contexts.items():
            for field in context.fields:
                # Create unique key
                field_key = (field.get("name"), field.get("selector"))
                if field_key not in seen_fields:
                    seen_fields.add(field_key)
                    rules.append({
                        "field": field.get("name"),
                        "selector": field.get("selector"),
                        "selector_type": field.get("selector_type", "xpath"),
                        "attribute": field.get("attribute", "text"),
                        "page_url": url,
                        "page_type": context.page_type,
                        "is_relative": context.listing_container is not None
                    })
        
        return rules
    
    def enhance_with_pattern_detection(
        self,
        template: UnifiedTemplate,
        detected_patterns: List[ListPattern]
    ) -> UnifiedTemplate:
        """Enhance template with detected patterns."""
        if detected_patterns:
            best_pattern = detected_patterns[0]
            template.item_container_selector = best_pattern.container_selector
            template.estimated_items = best_pattern.item_count
        
        return template
    
    def enhance_with_generalized_selectors(
        self,
        template: UnifiedTemplate,
        generalized_selectors: List[GeneralizedSelector]
    ) -> UnifiedTemplate:
        """Enhance template with generalized selectors."""
        # Update extraction rules with generalized selectors
        selector_map = {
            gs.original_selector: gs.generalized_selector
            for gs in generalized_selectors
        }
        
        for rule in template.extraction_rules:
            original = rule.get("selector")
            if original in selector_map:
                rule["selector"] = selector_map[original]
                rule["generalized"] = True
        
        # Update navigation steps
        for step in template.navigation_steps:
            selector = step.get("selector")
            if selector in selector_map:
                step["selector"] = selector_map[selector]
                step["generalized"] = True
        
        return template
