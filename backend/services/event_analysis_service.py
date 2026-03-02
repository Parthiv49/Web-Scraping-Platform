"""
Event Analysis Service
Provides advanced event detection, simulation, and analysis for element selection
"""

import asyncio
import re
import logging
import json
from typing import Dict, List, Any, Optional, Tuple
from dataclasses import dataclass, asdict
from enum import Enum
from playwright.async_api import Page, ElementHandle, async_playwright

logger = logging.getLogger(__name__)

class EventType(Enum):
    """Types of events that can be detected on elements"""
    CLICK = "click"
    Mousedown = "mousedown"
    Mouseup = "mouseup"
    Mouseover = "mouseover"
    Focus = "focus"
    Blur = "blur"
    Change = "change"
    Submit = "submit"
    Keydown = "keydown"
    Keyup = "keyup"

class EventSourceType(Enum):
    """Source types for event handlers"""
    DIRECT_HANDLER = "direct_handler"  # element.onclick
    DATA_ATTRIBUTE = "data_attribute"  # data-click
    JAVASCRIPT_LISTENER = "javascript_listener"  # addEventListener
    INLINE_HANDLER = "inline_handler"  # onclick="..."
    FORM_SUBMISSION = "form_submission"
    UNKNOWN = "unknown"

@dataclass
class EventListener:
    """Represents a detected event listener on an element"""
    event_type: EventType
    source_type: EventSourceType
    handler: str
    is_simulatable: bool = True
    reliability_score: float = 0.0
    timeout: int = 5000

@dataclass
class EventProfile:
    """Complete event profile for an element"""
    element_selector: str
    detected_events: List[EventListener]
    event_simulation_results: Dict[str, Dict[str, Any]]
    special_element_type: Optional[str] = None
    interaction_complexity: str = "simple"  # simple, moderate, complex
    recommended_strategy: str = "standard"
    reliability_score: float = 0.0

class EventAnalysisService:
    """Service for analyzing and testing event listeners on elements"""
    
    def __init__(self):
        self._browser = None
        self._playwright = None
        
        # Event detection patterns
        self.event_patterns = {
            'click': [
                r'onclick\s*=\s*["\']([^"\']+)["\']',
                r'addEventListener\s*\(\s*["\']click["\']',
                r'click\s*:\s*function'
            ],
            'submit': [
                r'onsubmit\s*=\s*["\']([^"\']+)["\']',
                r'addEventListener\s*\(\s*["\']submit["\']',
                r'submit\s*:\s*function'
            ],
            'change': [
                r'onchange\s*=\s*["\']([^"\']+)["\']',
                r'addEventListener\s*\(\s*["\']change["\']',
                r'change\s*:\s*function'
            ]
        }
        
        # Special element patterns
        self.special_element_patterns = {
            'copy_button': [
                r'copy|clipboard|duplicate',
                r'data-clipboard|data-copy',
                r'copy-btn|clipboard-btn'
            ],
            'navigation_button': [
                r'get directions|directions|navigate|map',
                r'data-href|data-url|data-link',
                r'btn.*nav|nav.*btn'
            ],
            'form_element': [
                r'input|textarea|select|form',
                r'type="submit"|type="button"',
                r'form-control|input-group'
            ],
            'modal_trigger': [
                r'modal|popup|dialog|overlay',
                r'data-toggle|data-target',
                r'modal-btn|popup-btn'
            ]
        }

    async def _get_browser(self):
        """Get or create browser instance"""
        if not self._playwright:
            self._playwright = await async_playwright().start()
        if not self._browser:
            self._browser = await self._playwright.chromium.launch(headless=True)
        return self._browser

    async def analyze_element_events(
        self, 
        page: Page, 
        element: ElementHandle,
        element_selector: str = ""
    ) -> EventProfile:
        """
        Analyze all event listeners on an element
        
        Args:
            page: Playwright page object
            element: Element to analyze
            element_selector: CSS selector for the element
            
        Returns:
            EventProfile with complete event analysis
        """
        try:
            # Get element info
            element_info = await self._get_element_info(page, element)
            selector = element_selector or await self._generate_selector(page, element, element_info)
            
            # Detect events using multiple methods
            detected_events = await self._detect_events(page, element, element_info)
            
            # Analyze special element types
            special_element_type = self._detect_special_element_type(element_info)
            
            # Test event simulation
            simulation_results = await self._test_event_simulation(page, element, detected_events)
            
            # Calculate reliability scores
            reliability_score = self._calculate_reliability_score(detected_events, simulation_results)
            
            # Determine interaction complexity
            interaction_complexity = self._assess_interaction_complexity(detected_events, simulation_results)
            
            # Recommend strategy
            recommended_strategy = self._recommend_strategy(detected_events, special_element_type, reliability_score)
            
            return EventProfile(
                element_selector=selector,
                detected_events=detected_events,
                event_simulation_results=simulation_results,
                special_element_type=special_element_type,
                interaction_complexity=interaction_complexity,
                recommended_strategy=recommended_strategy,
                reliability_score=reliability_score
            )
            
        except Exception as e:
            logger.error(f"Error analyzing element events: {e}")
            return EventProfile(
                element_selector=element_selector,
                detected_events=[],
                event_simulation_results={},
                special_element_type=None,
                interaction_complexity="unknown",
                recommended_strategy="fallback",
                reliability_score=0.0
            )

    async def _get_element_info(self, page: Page, element: ElementHandle) -> Dict[str, Any]:
        """Get comprehensive element information"""
        try:
            info = await page.evaluate("""(el) => {
                const rect = el.getBoundingClientRect();
                const classes = el.className ? el.className.split(' ').filter(c => c) : [];
                const attributes = {};
                Array.from(el.attributes).forEach(attr => {
                    attributes[attr.name] = attr.value;
                });
                
                return {
                    tag: el.tagName.toLowerCase(),
                    id: el.id || '',
                    classes: classes,
                    attributes: attributes,
                    text: el.textContent?.trim() || '',
                    innerHTML: el.innerHTML?.substring(0, 200) || '',
                    position: {
                        top: rect.top,
                        left: rect.left,
                        width: rect.width,
                        height: rect.height
                    },
                    is_form_element: ['input', 'textarea', 'select', 'button', 'form'].includes(el.tagName.toLowerCase()),
                    is_button: el.tagName.toLowerCase() === 'button' || el.type === 'button',
                    is_link: el.tagName.toLowerCase() === 'a' && el.href,
                    parent_tag: el.parentElement?.tagName.toLowerCase() || '',
                    parent_classes: el.parentElement?.className?.split(' ').filter(c => c) || []
                };
            }""", element)
            
            return info
        except Exception as e:
            logger.error(f"Error getting element info: {e}")
            return {}

    async def _detect_events(
        self, 
        page: Page, 
        element: ElementHandle,
        element_info: Dict[str, Any]
    ) -> List[EventListener]:
        """Detect events using multiple detection methods"""
        events = []
        
        # Method 1: Direct event handlers (onclick, onsubmit, etc.)
        direct_events = await self._detect_direct_handlers(page, element, element_info)
        events.extend(direct_events)
        
        # Method 2: Data attributes
        data_events = await self._detect_data_attributes(page, element, element_info)
        events.extend(data_events)
        
        # Method 3: JavaScript event listeners (if accessible)
        listener_events = await self._detect_javascript_listeners(page, element, element_info)
        events.extend(listener_events)
        
        # Method 4: Form submission detection
        form_events = await self._detect_form_submission(page, element, element_info)
        events.extend(form_events)
        
        # Remove duplicates and sort by reliability
        events = self._deduplicate_events(events)
        events.sort(key=lambda x: x.reliability_score, reverse=True)
        
        return events

    async def _detect_direct_handlers(
        self, 
        page: Page, 
        element: ElementHandle,
        element_info: Dict[str, Any]
    ) -> List[EventListener]:
        """Detect direct event handlers (onclick, onsubmit, etc.)"""
        events = []
        tag = element_info.get('tag', '').lower()
        
        # Check for direct event handlers
        direct_events = ['onclick', 'onsubmit', 'onchange', 'onfocus', 'onblur']
        
        for event_attr in direct_events:
            try:
                handler = await element.get_attribute(event_attr)
                if handler and handler.strip():
                    event_type = self._map_attribute_to_event(event_attr)
                    if event_type:
                        reliability = self._calculate_handler_reliability(handler, 'direct')
                        events.append(EventListener(
                            event_type=event_type,
                            source_type=EventSourceType.DIRECT_HANDLER,
                            handler=handler,
                            is_simulatable=True,
                            reliability_score=reliability
                        ))
            except Exception as e:
                logger.debug(f"Error detecting direct handler {event_attr}: {e}")
        
        return events

    async def _detect_data_attributes(
        self, 
        page: Page, 
        element: ElementHandle,
        element_info: Dict[str, Any]
    ) -> List[EventListener]:
        """Detect events from data attributes"""
        events = []
        attributes = element_info.get('attributes', {})
        
        # Check for data attributes that indicate events
        data_event_attrs = [
            'data-click', 'data-submit', 'data-change', 'data-action',
            'data-event', 'data-handler', 'data-behavior'
        ]
        
        for attr_name in data_event_attrs:
            if attr_name in attributes:
                handler = attributes[attr_name]
                if handler and handler.strip():
                    # Determine event type from attribute name
                    if 'click' in attr_name:
                        event_type = EventType.CLICK
                    elif 'submit' in attr_name:
                        event_type = EventType.SUBMIT
                    elif 'change' in attr_name:
                        event_type = EventType.CHANGE
                    else:
                        event_type = EventType.CLICK  # Default fallback
                    
                    reliability = self._calculate_handler_reliability(handler, 'data')
                    events.append(EventListener(
                        event_type=event_type,
                        source_type=EventSourceType.DATA_ATTRIBUTE,
                        handler=handler,
                        is_simulatable=True,
                        reliability_score=reliability
                    ))
        
        return events

    async def _detect_javascript_listeners(
        self, 
        page: Page, 
        element: ElementHandle,
        element_info: Dict[str, Any]
    ) -> List[EventListener]:
        """Detect JavaScript event listeners (if accessible)"""
        events = []
        tag = element_info.get('tag', '').lower()
        
        try:
            # Try to detect common JavaScript patterns in the page
            page_content = await page.content()
            
            # Look for addEventListener calls targeting this element
            # This is a simplified detection - full detection would require AST parsing
            if tag == 'button' or element_info.get('is_button'):
                if 'addEventListener' in page_content and 'click' in page_content:
                    events.append(EventListener(
                        event_type=EventType.CLICK,
                        source_type=EventSourceType.JAVASCRIPT_LISTENER,
                        handler="addEventListener detected",
                        is_simulatable=True,
                        reliability_score=0.7
                    ))
            
            if tag == 'form' or element_info.get('is_form_element'):
                if 'addEventListener' in page_content and 'submit' in page_content:
                    events.append(EventListener(
                        event_type=EventType.SUBMIT,
                        source_type=EventSourceType.JAVASCRIPT_LISTENER,
                        handler="addEventListener detected",
                        is_simulatable=True,
                        reliability_score=0.7
                    ))
                    
        except Exception as e:
            logger.debug(f"Error detecting JavaScript listeners: {e}")
        
        return events

    async def _detect_form_submission(
        self, 
        page: Page, 
        element: ElementHandle,
        element_info: Dict[str, Any]
    ) -> List[EventListener]:
        """Detect form submission events"""
        events = []
        tag = element_info.get('tag', '').lower()
        
        if tag == 'form':
            # Form element - detect submission
            action = element_info.get('attributes', {}).get('action', '')
            method = element_info.get('attributes', {}).get('method', 'get').lower()
            
            if action:
                events.append(EventListener(
                    event_type=EventType.SUBMIT,
                    source_type=EventSourceType.FORM_SUBMISSION,
                    handler=f"Form submission to {action} via {method}",
                    is_simulatable=True,
                    reliability_score=0.9
                ))
        
        elif tag == 'button' and element_info.get('is_form_element'):
            # Form button - check if it's a submit button
            type_attr = element_info.get('attributes', {}).get('type', '').lower()
            if type_attr == 'submit':
                events.append(EventListener(
                    event_type=EventType.SUBMIT,
                    source_type=EventSourceType.FORM_SUBMISSION,
                    handler="Form submit button",
                    is_simulatable=True,
                    reliability_score=0.8
                ))
        
        return events

    def _map_attribute_to_event(self, attribute: str) -> Optional[EventType]:
        """Map HTML attribute to EventType"""
        mapping = {
            'onclick': EventType.CLICK,
            'onsubmit': EventType.SUBMIT,
            'onchange': EventType.CHANGE,
            'onfocus': EventType.FOCUS,
            'onblur': EventType.BLUR,
            'onmouseover': EventType.Mouseover,
            'onmousedown': EventType.Mousedown,
            'onmouseup': EventType.Mouseup
        }
        return mapping.get(attribute.lower())

    def _calculate_handler_reliability(self, handler: str, source_type: str) -> float:
        """Calculate reliability score for an event handler"""
        reliability = 0.5  # Base score
        
        # Length and complexity
        if len(handler) > 10:
            reliability += 0.2
        elif len(handler) > 50:
            reliability += 0.1
        
        # Check for common patterns
        if any(pattern in handler.lower() for pattern in ['location', 'window.open', 'navigate']):
            reliability += 0.2  # Navigation events are usually reliable
        
        if any(pattern in handler.lower() for pattern in ['ajax', 'fetch', 'xmlhttprequest']):
            reliability += 0.1  # AJAX events are moderately reliable
        
        if any(pattern in handler.lower() for pattern in ['alert', 'confirm', 'prompt']):
            reliability -= 0.2  # UI events may be blocked
        
        # Source type adjustments
        if source_type == 'direct':
            reliability += 0.1
        elif source_type == 'data':
            reliability += 0.05
        
        return max(0.0, min(1.0, reliability))

    def _detect_special_element_type(self, element_info: Dict[str, Any]) -> Optional[str]:
        """Detect if element is a special type (copy button, navigation, etc.)"""
        text = element_info.get('text', '').lower()
        classes = ' '.join(element_info.get('classes', [])).lower()
        attributes = element_info.get('attributes', {})
        tag = element_info.get('tag', '').lower()
        
        # Check text content
        for special_type, patterns in self.special_element_patterns.items():
            for pattern in patterns:
                if re.search(pattern, text, re.IGNORECASE) or re.search(pattern, classes, re.IGNORECASE):
                    return special_type
        
        # Check attributes
        for attr_value in attributes.values():
            for special_type, patterns in self.special_element_patterns.items():
                for pattern in patterns:
                    if re.search(pattern, attr_value, re.IGNORECASE):
                        return special_type
        
        # Check tag and context
        if tag == 'button' and ('copy' in text or 'clipboard' in text):
            return 'copy_button'
        elif tag == 'a' and ('direction' in text or 'map' in text):
            return 'navigation_button'
        elif tag in ['form', 'input', 'textarea', 'select']:
            return 'form_element'
        
        return None

    async def _test_event_simulation(
        self, 
        page: Page, 
        element: ElementHandle,
        detected_events: List[EventListener]
    ) -> Dict[str, Dict[str, Any]]:
        """Test event simulation for detected events"""
        results = {}
        
        for event_listener in detected_events:
            try:
                result = await self._simulate_event(page, element, event_listener)
                results[event_listener.event_type.value] = result
            except Exception as e:
                logger.error(f"Error simulating {event_listener.event_type.value}: {e}")
                results[event_listener.event_type.value] = {
                    'success': False,
                    'error': str(e),
                    'duration': 0,
                    'effects': []
                }
        
        return results

    async def _simulate_event(
        self, 
        page: Page, 
        element: ElementHandle,
        event_listener: EventListener
    ) -> Dict[str, Any]:
        """Simulate a specific event on an element"""
        start_time = asyncio.get_event_loop().time()
        effects = []
        
        try:
            # Store initial state
            initial_url = page.url
            initial_title = await page.title()
            initial_content = await page.content()
            
            # Simulate the event based on type
            if event_listener.event_type == EventType.CLICK:
                await element.click(timeout=event_listener.timeout)
            elif event_listener.event_type == EventType.SUBMIT:
                await element.evaluate("el => el.submit()")
            elif event_listener.event_type == EventType.FOCUS:
                await element.focus()
            elif event_listener.event_type == EventType.BLUR:
                await element.evaluate("el => el.blur()")
            elif event_listener.event_type == EventType.CHANGE:
                await element.evaluate("el => { el.dispatchEvent(new Event('change')); }")
            else:
                # Generic event simulation
                await element.click(timeout=event_listener.timeout)
            
            # Wait for any effects
            await asyncio.sleep(0.5)
            
            # Check for effects
            new_url = page.url
            new_title = await page.title()
            new_content = await page.content()
            
            if new_url != initial_url:
                effects.append(f"Navigation: {initial_url} -> {new_url}")
            if new_title != initial_title:
                effects.append(f"Title change: {initial_title} -> {new_title}")
            if new_content != initial_content:
                effects.append("Content changed")
            
            duration = asyncio.get_event_loop().time() - start_time
            
            return {
                'success': True,
                'duration': duration,
                'effects': effects,
                'event_type': event_listener.event_type.value
            }
            
        except Exception as e:
            duration = asyncio.get_event_loop().time() - start_time
            return {
                'success': False,
                'error': str(e),
                'duration': duration,
                'effects': []
            }

    def _calculate_reliability_score(
        self, 
        detected_events: List[EventListener], 
        simulation_results: Dict[str, Dict[str, Any]]
    ) -> float:
        """Calculate overall reliability score for the element"""
        if not detected_events:
            return 0.0
        
        # Base score from event detection
        base_score = sum(event.reliability_score for event in detected_events) / len(detected_events)
        
        # Simulation success bonus
        simulation_success = sum(1 for result in simulation_results.values() if result.get('success', False))
        simulation_rate = simulation_success / len(simulation_results) if simulation_results else 0.0
        
        # Weighted average
        reliability = (base_score * 0.6) + (simulation_rate * 0.4)
        
        return reliability

    def _assess_interaction_complexity(
        self, 
        detected_events: List[EventListener], 
        simulation_results: Dict[str, Dict[str, Any]]
    ) -> str:
        """Assess the complexity of element interaction"""
        event_count = len(detected_events)
        simulation_count = len(simulation_results)
        success_count = sum(1 for result in simulation_results.values() if result.get('success', False))
        
        if event_count == 0:
            return "simple"
        elif event_count == 1 and simulation_count == 1 and success_count == 1:
            return "simple"
        elif event_count <= 2 and success_count >= simulation_count * 0.8:
            return "moderate"
        else:
            return "complex"

    def _recommend_strategy(
        self, 
        detected_events: List[EventListener], 
        special_element_type: Optional[str],
        reliability_score: float
    ) -> str:
        """Recommend the best selection strategy based on analysis"""
        if special_element_type == 'copy_button':
            return "clipboard_extraction"
        elif special_element_type == 'navigation_button':
            return "url_redirect_scraping"
        elif special_element_type == 'form_element':
            return "form_interaction"
        elif special_element_type == 'modal_trigger':
            return "modal_handling"
        elif reliability_score >= 0.8:
            return "standard_selection"
        elif reliability_score >= 0.5:
            return "enhanced_selection"
        else:
            return "fallback_selection"

    def _deduplicate_events(self, events: List[EventListener]) -> List[EventListener]:
        """Remove duplicate events based on type and handler"""
        seen = set()
        unique_events = []
        
        for event in events:
            key = (event.event_type, event.handler)
            if key not in seen:
                seen.add(key)
                unique_events.append(event)
        
        return unique_events

    async def cleanup(self):
        """Clean up browser resources"""
        if self._browser:
            await self._browser.close()
            self._browser = None
        if self._playwright:
            await self._playwright.stop()
            self._playwright = None

# Global instance
event_analysis_service = EventAnalysisService()

# Convenience function for direct usage
async def analyze_element_events(
    page: Page,
    element: ElementHandle,
    element_selector: str = ""
) -> EventProfile:
    """Convenience function to analyze element events"""
    return await event_analysis_service.analyze_element_events(page, element, element_selector)