"""
Child Element Detection and Selection Service

This service automatically detects and selects child elements within a parent element
when the user selects a parent but the desired data is in a child element.

Features:
- Content analysis of child elements
- Smart child selection based on data type
- Quality assessment for child elements
- Integration with existing selection system
"""

import asyncio
import re
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass, asdict
from enum import Enum
from playwright.async_api import Page, ElementHandle
import logging

from .user_preference_service import UserPreferenceService, QualityPreference, StrategyPreference

logger = logging.getLogger(__name__)

class ChildElementType(Enum):
    """Types of child elements that can be detected"""
    TEXT_CONTENT = "text_content"
    LINK_HREF = "link_href"
    IMAGE_SRC = "image_src"
    DATA_ATTRIBUTE = "data_attribute"
    SEMANTIC_ELEMENT = "semantic_element"
    ICON_ELEMENT = "icon_element"
    BUTTON_CONTENT = "button_content"

@dataclass
class ChildElementAnalysis:
    """Analysis result for a child element"""
    element: ElementHandle
    selector: str
    element_type: ChildElementType
    content: str
    confidence: float
    relevance_score: float
    attributes: Dict[str, str]
    position: Dict[str, float]
    is_most_relevant: bool = False

@dataclass
class ParentChildSelection:
    """Result of parent-child element selection"""
    parent_element: ElementHandle
    selected_child: Optional[ChildElementAnalysis]
    all_children: List[ChildElementAnalysis]
    selection_reason: str
    quality_assessment: Any  # Will be QualityAssessment from enhanced_element_picker
    suggested_selectors: List[Any]  # Will be SelectorOption from enhanced_element_picker
    button_behavior: Optional[Dict[str, Any]] = None  # Button interaction analysis

class ChildElementDetector:
    """Service for detecting and selecting child elements within parent elements"""
    
    def __init__(self):
        self.enhanced_picker = None
        self.preference_service = UserPreferenceService()
        
        # Content analysis patterns
        self.text_patterns = {
            'price': r'[\$£€¥₹]\s*\d+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?\s*[\$£€¥₹]',
            'email': r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}',
            'phone': r'[\+]?[\d\s\-\(\)]{7,15}',
            'rating': r'\d+(\.\d+)?\s*/\s*\d+|\d+(\.\d+)?\s*stars?',
            'date': r'\d{1,2}[\/\-]\d{1,2}[\/\-]\d{2,4}|\w+\s+\d{1,2},?\s*\d{4}',
            'title': r'.+',
        }
        
        # Semantic element patterns
        self.semantic_patterns = {
            'title': ['h1', 'h2', 'h3', 'h4', 'h5', 'h6', '.title', '.heading', '.name'],
            'price': ['.price', '.cost', '.amount', '.rate', '[data-price]', '[data-cost]'],
            'description': ['.description', '.desc', '.summary', '.excerpt'],
            'image': ['img', '.image', '.photo', '.thumbnail'],
            'link': ['a', '.link', '.url', '[href]'],
            'button': ['button', '.btn', '.button', '[type="button"]'],
            'rating': ['.rating', '.stars', '.score', '[data-rating]'],
            'category': ['.category', '.tag', '.label', '.badge']
        }
        
        # Data attribute patterns
        self.data_attributes = [
            'data-title', 'data-name', 'data-price', 'data-cost', 'data-description',
            'data-href', 'data-link', 'data-image', 'data-src', 'data-rating',
            'data-category', 'data-tag', 'data-label', 'data-value', 'data-content'
        ]

    async def analyze_parent_for_child_elements(
        self, 
        page: Page, 
        parent_element: ElementHandle,
        user_preferences: Optional[Dict[str, Any]] = None
    ) -> List[ChildElementAnalysis]:
        """
        Analyze a parent element and identify all child elements with their content
        
        Args:
            page: Playwright page object
            parent_element: The parent element to analyze
            user_preferences: User preferences for selection
        
        Returns:
            List of analyzed child elements
        """
        try:
            # Get all child elements
            child_elements = await parent_element.query_selector_all('*')
            
            if not child_elements:
                # If no child elements, analyze the parent itself
                return await self._analyze_single_element(page, parent_element, is_parent=True)
            
            # Analyze each child element
            child_analyses = []
            for i, child in enumerate(child_elements):
                analysis = await self._analyze_single_element(
                    page, child, is_parent=False, index=i
                )
                if analysis:
                    child_analyses.extend(analysis)
            
            # If parent has text content directly, include it
            parent_text = await parent_element.text_content()
            if parent_text and parent_text.strip():
                parent_analysis = await self._analyze_single_element(
                    page, parent_element, is_parent=True
                )
                if parent_analysis:
                    child_analyses.extend(parent_analysis)
            
            # Sort by relevance score
            child_analyses.sort(key=lambda x: x.relevance_score, reverse=True)
            
            return child_analyses
            
        except Exception as e:
            logger.error(f"Error analyzing parent element for children: {e}")
            # Fallback: analyze the parent element itself
            try:
                return await self._analyze_single_element(page, parent_element, is_parent=True)
            except Exception as fallback_error:
                logger.error(f"Fallback analysis also failed: {fallback_error}")
                return []

    async def _get_enhanced_picker(self):
        """Lazy load the enhanced picker to avoid circular import"""
        if self.enhanced_picker is None:
            try:
                from .enhanced_element_picker import EnhancedElementPicker
                self.enhanced_picker = EnhancedElementPicker()
            except ImportError as e:
                logger.error(f"Failed to import EnhancedElementPicker: {e}")
                return None
        return self.enhanced_picker

    async def _analyze_single_element(
        self, 
        page: Page, 
        element: ElementHandle,
        is_parent: bool = False,
        index: int = 0
    ) -> Optional[List[ChildElementAnalysis]]:
        """Analyze a single element and return its analysis"""
        try:
            # Get element info
            enhanced_picker = await self._get_enhanced_picker()
            element_info = await enhanced_picker._get_element_info(page, element)
            
            # Get content
            content = await self._extract_element_content(page, element, element_info)
            if not content or not content.strip():
                return None
            
            # Determine element type
            element_type = self._classify_element_type(element_info, content)
            
            # Calculate relevance score
            relevance_score = self._calculate_relevance_score(element_info, content, element_type, is_parent)
            
            # Get confidence score
            confidence = self._calculate_confidence_score(element_info, content, element_type)
            
            # Get position
            position = await self._get_element_position(page, element)
            
            # Get selector
            selector = await self._generate_child_selector(page, element, element_info)
            
            analysis = ChildElementAnalysis(
                element=element,
                selector=selector,
                element_type=element_type,
                content=content,
                confidence=confidence,
                relevance_score=relevance_score,
                attributes=element_info.get('attributes', {}),
                position=position
            )
            
            return [analysis]
            
        except Exception as e:
            logger.error(f"Error analyzing single element: {e}")
            return None

    async def _extract_element_content(
        self, 
        page: Page, 
        element: ElementHandle,
        element_info: Dict[str, Any]
    ) -> str:
        """Extract content from element based on its type"""
        try:
            tag = element_info.get('tag', '').lower()
            
            if tag == 'img':
                # For images, get src attribute
                src = await element.get_attribute('src')
                alt = await element.get_attribute('alt')
                return src or alt or ''
            
            elif tag == 'a':
                # For links, get href and text
                href = await element.get_attribute('href')
                text = await element.text_content()
                return text or href or ''
            
            elif tag in ['input', 'textarea']:
                # For form elements, get value
                value = await element.get_attribute('value')
                if not value:
                    value = await element.input_value()
                return value or ''
            
            else:
                # For other elements, get text content
                text = await element.text_content()
                return text or ''

        except Exception as e:
            logger.error(f"Error extracting element content: {e}")
            return ''

    def _classify_element_type(self, element_info: Dict[str, Any], content: str) -> ChildElementType:
        """Classify the type of child element based on its properties and content"""
        try:
            tag = element_info.get('tag', '').lower()
            classes = element_info.get('classes', [])
            attributes = element_info.get('attributes', {})
            
            # Check for specific element types
            if tag == 'img':
                return ChildElementType.IMAGE_SRC
            elif tag == 'a':
                return ChildElementType.LINK_HREF
            elif tag in ['button', 'input']:
                return ChildElementType.BUTTON_CONTENT
            
            # Check for data attributes
            for attr_name in attributes.keys():
                if attr_name.startswith('data-'):
                    return ChildElementType.DATA_ATTRIBUTE
            
            # Check for semantic classes
            semantic_classes = set()
            for class_name in classes:
                for semantic_type, patterns in self.semantic_patterns.items():
                    for pattern in patterns:
                        if pattern in class_name.lower():
                            semantic_classes.add(semantic_type)
            
            if semantic_classes:
                # Return the most specific semantic type
                priority_order = ['title', 'price', 'description', 'rating', 'category', 'image', 'link', 'button']
                for priority in priority_order:
                    if priority in semantic_classes:
                        return ChildElementType.SEMANTIC_ELEMENT
            
            # Check for button-specific patterns (Get Directions, Copy)
            content_lower = content.lower().strip()
            if any(keyword in content_lower for keyword in ['get directions', 'directions', 'navigate', 'map']):
                return ChildElementType.BUTTON_CONTENT
            elif any(keyword in content_lower for keyword in ['copy', 'clipboard', 'duplicate']):
                return ChildElementType.BUTTON_CONTENT
            
            # Check content patterns
            if any(char in content for char in ['$', '€', '£', '¥', '₹']):
                return ChildElementType.TEXT_CONTENT  # Likely price
            elif '@' in content and '.' in content:
                return ChildElementType.TEXT_CONTENT  # Likely email
            elif any(char.isdigit() for char in content):
                return ChildElementType.TEXT_CONTENT  # Likely contains numbers
            
            # Default to text content
            return ChildElementType.TEXT_CONTENT
            
        except Exception as e:
            logger.error(f"Error classifying element type: {e}")
            return ChildElementType.TEXT_CONTENT

    def _calculate_relevance_score(
        self, 
        element_info: Dict[str, Any], 
        content: str, 
        element_type: ChildElementType,
        is_parent: bool
    ) -> float:
        """Calculate relevance score for an element (0.0 to 1.0)"""
        try:
            score = 0.0
            
            # Base score for having content
            if content and content.strip():
                score += 0.3
            
            # Content quality bonus
            content_length = len(content.strip())
            if content_length > 0:
                # Prefer meaningful content length (not too short, not too long)
                if 3 <= content_length <= 100:
                    score += 0.3
                elif 101 <= content_length <= 500:
                    score += 0.2
                elif content_length > 500:
                    score += 0.1
            
            # Element type bonuses
            type_bonus = {
                ChildElementType.TEXT_CONTENT: 0.2,
                ChildElementType.LINK_HREF: 0.25,
                ChildElementType.IMAGE_SRC: 0.2,
                ChildElementType.DATA_ATTRIBUTE: 0.3,
                ChildElementType.SEMANTIC_ELEMENT: 0.35,
                ChildElementType.BUTTON_CONTENT: 0.3,  # Increased for button content
                ChildElementType.ICON_ELEMENT: 0.1
            }
            score += type_bonus.get(element_type, 0.1)
            
            # Button-specific bonuses
            content_lower = content.lower().strip()
            if element_type == ChildElementType.BUTTON_CONTENT:
                if any(keyword in content_lower for keyword in ['get directions', 'directions', 'navigate', 'map']):
                    score += 0.4  # High bonus for directions buttons
                elif any(keyword in content_lower for keyword in ['copy', 'clipboard', 'duplicate']):
                    score += 0.3  # Good bonus for copy buttons
            
            # Semantic class bonuses
            classes = element_info.get('classes', [])
            for class_name in classes:
                if any(keyword in class_name.lower() for keyword in ['title', 'name', 'heading']):
                    score += 0.2
                elif any(keyword in class_name.lower() for keyword in ['price', 'cost', 'amount']):
                    score += 0.25
                elif any(keyword in class_name.lower() for keyword in ['description', 'desc', 'summary']):
                    score += 0.2
                elif any(keyword in class_name.lower() for keyword in ['btn', 'button', 'link']):
                    score += 0.15
            
            # Data attribute bonuses
            attributes = element_info.get('attributes', {})
            for attr_name in attributes.keys():
                if attr_name.startswith('data-'):
                    score += 0.2
                    if any(keyword in attr_name.lower() for keyword in ['title', 'name', 'price', 'description']):
                        score += 0.1
            
            # Parent element penalty (if this is the parent itself)
            if is_parent:
                score *= 0.7
            
            # Normalize to 0-1 range
            return min(max(score, 0.0), 1.0)
            
        except Exception as e:
            logger.error(f"Error calculating relevance score: {e}")
            return 0.1

    def _calculate_confidence_score(
        self, 
        element_info: Dict[str, Any], 
        content: str, 
        element_type: ChildElementType
    ) -> float:
        """Calculate confidence score for an element (0.0 to 1.0)"""
        try:
            confidence = 0.5  # Base confidence
            
            # Content-based confidence
            if content and content.strip():
                content_length = len(content.strip())
                if content_length > 10:
                    confidence += 0.2
                elif content_length > 5:
                    confidence += 0.1
            
            # Element stability confidence
            tag = element_info.get('tag', '').lower()
            if tag in ['span', 'div', 'p']:
                confidence -= 0.1  # Less stable
            elif tag in ['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'strong', 'em']:
                confidence += 0.1  # More stable
            
            # Class-based confidence
            classes = element_info.get('classes', [])
            if classes:
                # Penalize framework/utility classes
                utility_classes = 0
                semantic_classes = 0
                
                for class_name in classes:
                    if any(keyword in class_name.lower() for keyword in ['css-', 'sc-', 'emotion-', 'jsx-', 'gen-', 'm-', 'p-', 'w-', 'h-', 'bg-']):
                        utility_classes += 1
                    elif any(keyword in class_name.lower() for keyword in ['title', 'name', 'price', 'description', 'btn', 'button']):
                        semantic_classes += 1
                
                if utility_classes > 0:
                    confidence -= 0.2
                if semantic_classes > 0:
                    confidence += 0.2
            
            # ID-based confidence
            if element_info.get('id'):
                confidence += 0.3
            
            # Data attribute confidence
            attributes = element_info.get('attributes', {})
            data_attrs = [k for k in attributes.keys() if k.startswith('data-')]
            if data_attrs:
                confidence += 0.2
            
            # Normalize to 0-1 range
            return min(max(confidence, 0.0), 1.0)
            
        except Exception as e:
            logger.error(f"Error calculating confidence score: {e}")
            return 0.3

    async def _get_element_position(self, page: Page, element: ElementHandle) -> Dict[str, float]:
        """Get element position and size"""
        try:
            rect = await element.bounding_box()
            if rect:
                return {
                    'top': rect['y'],
                    'left': rect['x'],
                    'width': rect['width'],
                    'height': rect['height']
                }
            return {'top': 0, 'left': 0, 'width': 0, 'height': 0}
        except Exception as e:
            logger.error(f"Error getting element position: {e}")
            return {'top': 0, 'left': 0, 'width': 0, 'height': 0}

    async def _generate_child_selector(
        self, 
        page: Page, 
        element: ElementHandle,
        element_info: Dict[str, Any]
    ) -> str:
        """Generate a selector for the child element"""
        try:
            # Try to get a unique selector for this child
            tag = element_info.get('tag', '').lower()
            
            # 1. Try ID first
            if element_info.get('id'):
                return f"#{element_info['id']}"
            
            # 2. Try data attributes
            attributes = element_info.get('attributes', {})
            for attr_name, attr_value in attributes.items():
                if attr_name.startswith('data-') and attr_value and len(attr_value) < 50:
                    return f"[{attr_name}=\"{attr_value}\"]"
            
            # 3. Try semantic classes
            classes = element_info.get('classes', [])
            if classes:
                # Find the most semantic class
                semantic_classes = [c for c in classes if not re.match(r'^(css|sc|emotion|jsx|gen|m|p|w|h|bg)-', c)]
                if semantic_classes:
                    return f"{tag}.{semantic_classes[0]}"
                else:
                    return f"{tag}.{classes[0]}"
            
            # 4. Try position-based selector
            parent = await element.evaluate_handle('el => el.parentElement')
            if parent:
                siblings = await parent.query_selector_all(f'>{tag}')
                index = 0
                for i, sibling in enumerate(siblings):
                    if sibling == element:
                        index = i
                        break
                
                if index > 0:
                    return f"{tag}:nth-child({index + 1})"
            
            # 5. Fallback to tag only
            return tag
            
        except Exception as e:
            logger.error(f"Error generating child selector: {e}")
            return element_info.get('tag', 'div')

    async def select_best_child_element(
        self, 
        page: Page, 
        parent_element: ElementHandle,
        user_preferences: Optional[Dict[str, Any]] = None
    ) -> Optional[ParentChildSelection]:
        """
        Automatically select the best child element from a parent
        
        Args:
            page: Playwright page object
            parent_element: The parent element
            user_preferences: User preferences for selection
        
        Returns:
            ParentChildSelection result with the best child element
        """
        try:
            # Analyze all child elements
            child_analyses = await self.analyze_parent_for_child_elements(
                page, parent_element, user_preferences
            )
            
            if not child_analyses:
                logger.warning("No child elements found for analysis")
                return None
            
            # Select the most relevant child
            best_child = max(child_analyses, key=lambda x: x.relevance_score)
            best_child.is_most_relevant = True
            
            # Generate quality assessment for the selection
            quality_assessment = await self._generate_quality_assessment(
                page, best_child, child_analyses, user_preferences
            )
            
            # Generate suggested selectors
            suggested_selectors = await self._generate_suggested_selectors(
                page, best_child, parent_element
            )
            
            # Determine selection reason
            selection_reason = self._determine_selection_reason(best_child)
            
            # Check for button interaction behavior
            button_behavior = await self._analyze_button_behavior(page, parent_element, best_child)
            
            return ParentChildSelection(
                parent_element=parent_element,
                selected_child=best_child,
                all_children=child_analyses,
                selection_reason=selection_reason,
                quality_assessment=quality_assessment,
                suggested_selectors=suggested_selectors,
                button_behavior=button_behavior
            )
            
        except Exception as e:
            logger.error(f"Error selecting best child element: {e}")
            return None

    async def _analyze_button_behavior(
        self, 
        page: Page, 
        parent_element: ElementHandle,
        best_child: ChildElementAnalysis
    ) -> Dict[str, Any]:
        """
        Analyze button behavior to determine if it redirects or copies content
        
        Args:
            page: Playwright page object
            parent_element: The button element
            best_child: The selected child element
        
        Returns:
            Dictionary with button behavior analysis
        """
        try:
            behavior = {
                'type': 'unknown',
                'action': 'none',
                'target_url': None,
                'javascript_events': [],
                'data_to_copy': None
            }
            
            # Get element info
            enhanced_picker = await self._get_enhanced_picker()
            element_info = await enhanced_picker._get_element_info(page, parent_element)
            
            # Check for href attribute (redirect button)
            href = await parent_element.get_attribute('href')
            if href and href.startswith(('http://', 'https://', '/')):
                behavior['type'] = 'redirect'
                behavior['action'] = 'navigate'
                behavior['target_url'] = href
                return behavior
            
            # Check for onclick attribute (JavaScript redirect)
            onclick = await parent_element.get_attribute('onclick')
            if onclick:
                behavior['type'] = 'javascript'
                behavior['action'] = 'execute'
                behavior['javascript_events'].append({
                    'event': 'click',
                    'handler': onclick,
                    'type': 'onclick'
                })
                
                # Analyze onclick for redirect patterns
                if any(pattern in onclick.lower() for pattern in ['window.location', 'window.open', 'location.href']):
                    behavior['action'] = 'navigate'
                elif any(pattern in onclick.lower() for pattern in ['copy', 'clipboard']):
                    behavior['action'] = 'copy'
                    behavior['data_to_copy'] = best_child.content
            
            # Check for data attributes that might indicate behavior
            attributes = element_info.get('attributes', {})
            for attr_name, attr_value in attributes.items():
                if attr_name.startswith('data-'):
                    if 'action' in attr_name:
                        behavior['action'] = attr_value
                    elif 'url' in attr_name or 'href' in attr_name:
                        behavior['type'] = 'redirect'
                        behavior['action'] = 'navigate'
                        behavior['target_url'] = attr_value
                    elif 'copy' in attr_name or 'clipboard' in attr_name:
                        behavior['action'] = 'copy'
                        behavior['data_to_copy'] = attr_value
            
            # Check content for button type indicators
            content_lower = best_child.content.lower().strip()
            if any(keyword in content_lower for keyword in ['get directions', 'directions', 'navigate', 'map']):
                behavior['type'] = 'redirect'
                behavior['action'] = 'navigate'
            elif any(keyword in content_lower for keyword in ['copy', 'clipboard', 'duplicate']):
                behavior['type'] = 'copy'
                behavior['action'] = 'copy'
                behavior['data_to_copy'] = best_child.content
            
            # Try to detect event listeners (this is more complex and may not always work)
            try:
                # Check if element has event listeners attached via JavaScript
                has_listeners = await page.evaluate('''
                    (element) => {
                        const events = ['click', 'mousedown', 'mouseup'];
                        for (const event of events) {
                            const listeners = getEventListeners ? getEventListeners(element) : null;
                            if (listeners && listeners[event] && listeners[event].length > 0) {
                                return true;
                            }
                        }
                        return false;
                    }
                ''', parent_element)
                
                if has_listeners:
                    behavior['javascript_events'].append({
                        'event': 'click',
                        'handler': 'JavaScript event listener detected',
                        'type': 'event_listener'
                    })
            except Exception as e:
                logger.debug(f"Could not detect event listeners: {e}")
            
            return behavior
            
        except Exception as e:
            logger.error(f"Error analyzing button behavior: {e}")
            return {
                'type': 'unknown',
                'action': 'none',
                'target_url': None,
                'javascript_events': [],
                'data_to_copy': None
            }

    def _determine_selection_reason(self, best_child: ChildElementAnalysis) -> str:
        """Determine why this child element was selected"""
        try:
            reasons = {
                ChildElementType.TEXT_CONTENT: "Contains relevant text content",
                ChildElementType.LINK_HREF: "Contains link with href attribute",
                ChildElementType.IMAGE_SRC: "Contains image with src attribute",
                ChildElementType.DATA_ATTRIBUTE: "Contains meaningful data attributes",
                ChildElementType.SEMANTIC_ELEMENT: "Has semantic class names indicating importance",
                ChildElementType.BUTTON_CONTENT: "Contains button content",
                ChildElementType.ICON_ELEMENT: "Contains icon or visual element"
            }
            
            base_reason = reasons.get(best_child.element_type, "High relevance score")
            confidence_reason = f" (Confidence: {best_child.confidence:.2f})"
            
            return f"{base_reason}{confidence_reason}"
            
        except Exception as e:
            logger.error(f"Error determining selection reason: {e}")
            return "Automatic selection based on content analysis"

    async def _generate_quality_assessment(
        self, 
        page: Page, 
        best_child: ChildElementAnalysis,
        all_children: List[ChildElementAnalysis],
        user_preferences: Optional[Dict[str, Any]]
    ) -> Any:  # Will be QualityAssessment from enhanced_element_picker
        """Generate quality assessment for the child element selection"""
        try:
            # Calculate overall confidence
            overall_confidence = best_child.confidence * 0.7 + best_child.relevance_score * 0.3
            
            # Determine strategy
            strategy = StrategyPreference.CONTEXT_AWARE  # Default for child selection
            
            # Calculate uniqueness (how unique this child is among siblings)
            uniqueness_score = self._calculate_uniqueness_score(best_child, all_children)
            
            # Calculate stability
            stability_score = self._calculate_stability_score(best_child)
            
            # Calculate visual distinctiveness
            visual_score = self._calculate_visual_distinctiveness(best_child)
            
            # Calculate context reliability
            context_score = self._calculate_context_reliability(best_child)
            
            # Generate issues and suggestions
            issues = self._identify_quality_issues(best_child)
            suggestions = self._generate_quality_suggestions(best_child, issues)
            
            # Import QualityAssessment from enhanced_element_picker
            enhanced_picker = await self._get_enhanced_picker()
            QualityAssessment = enhanced_picker.QualityAssessment
            
            return QualityAssessment(
                confidence=overall_confidence,
                strategy=strategy,
                uniqueness_score=uniqueness_score,
                stability_score=stability_score,
                visual_distinctiveness=visual_score,
                context_reliability=context_score,
                issues=issues,
                suggestions=suggestions
            )
            
        except Exception as e:
            logger.error(f"Error generating quality assessment: {e}")
            return QualityAssessment(
                confidence=0.5,
                strategy=StrategyPreference.CONTEXT_AWARE,
                uniqueness_score=0.5,
                stability_score=0.5,
                visual_distinctiveness=0.5,
                context_reliability=0.5,
                issues=["Error generating quality assessment"],
                suggestions=["Manual review recommended"]
            )

    def _calculate_uniqueness_score(
        self, 
        best_child: ChildElementAnalysis,
        all_children: List[ChildElementAnalysis]
    ) -> float:
        """Calculate how unique this child element is among siblings"""
        try:
            if len(all_children) <= 1:
                return 1.0  # Only one child, very unique
            
            # Count similar elements
            similar_count = 0
            for child in all_children:
                if (child.element_type == best_child.element_type and 
                    child.content == best_child.content):
                    similar_count += 1
            
            # Uniqueness is inversely proportional to similarity
            uniqueness = 1.0 - (similar_count - 1) / len(all_children)
            return max(uniqueness, 0.1)
            
        except Exception as e:
            logger.error(f"Error calculating uniqueness score: {e}")
            return 0.5

    def _calculate_stability_score(self, best_child: ChildElementAnalysis) -> float:
        """Calculate how stable this selector is likely to be"""
        try:
            stability = 0.5  # Base stability
            
            # ID-based stability
            if best_child.attributes.get('id'):
                stability += 0.4
            
            # Data attribute stability
            data_attrs = [k for k in best_child.attributes.keys() if k.startswith('data-')]
            if data_attrs:
                stability += 0.3
            
            # Semantic class stability
            classes = best_child.attributes.get('class', '').split()
            semantic_classes = [c for c in classes if not re.match(r'^(css|sc|emotion|jsx|gen|m|p|w|h|bg)-', c)]
            if semantic_classes:
                stability += 0.2
            
            # Position-based penalty
            if 'nth-child' in best_child.selector:
                stability -= 0.2
            
            return min(max(stability, 0.0), 1.0)
            
        except Exception as e:
            logger.error(f"Error calculating stability score: {e}")
            return 0.3

    def _calculate_visual_distinctiveness(self, best_child: ChildElementAnalysis) -> float:
        """Calculate how visually distinct this element is"""
        try:
            distinctiveness = 0.5  # Base distinctiveness
            
            # Size-based distinctiveness
            if best_child.position.get('width', 0) > 100:
                distinctiveness += 0.2
            if best_child.position.get('height', 0) > 20:
                distinctiveness += 0.1
            
            # Content-based distinctiveness
            content_length = len(best_child.content.strip())
            if content_length > 20:
                distinctiveness += 0.2
            elif content_length > 5:
                distinctiveness += 0.1
            
            return min(max(distinctiveness, 0.0), 1.0)
            
        except Exception as e:
            logger.error(f"Error calculating visual distinctiveness: {e}")
            return 0.3

    def _calculate_context_reliability(self, best_child: ChildElementAnalysis) -> float:
        """Calculate how reliable the context is for this element"""
        try:
            reliability = 0.5  # Base reliability
            
            # Semantic context
            if best_child.element_type in [ChildElementType.SEMANTIC_ELEMENT, ChildElementType.DATA_ATTRIBUTE]:
                reliability += 0.3
            
            # Parent context (if we have good parent info)
            reliability += 0.1
            
            return min(max(reliability, 0.0), 1.0)
            
        except Exception as e:
            logger.error(f"Error calculating context reliability: {e}")
            return 0.3

    def _identify_quality_issues(self, best_child: ChildElementAnalysis) -> List[str]:
        """Identify potential quality issues with the selection"""
        issues = []
        
        try:
            # Low confidence
            if best_child.confidence < 0.5:
                issues.append("Low confidence score")
            
            # Low relevance
            if best_child.relevance_score < 0.3:
                issues.append("Low relevance score")
            
            # Position-based selector (less stable)
            if 'nth-child' in best_child.selector:
                issues.append("Position-based selector (may be unstable)")
            
            # Utility classes
            classes = best_child.attributes.get('class', '')
            if any(keyword in classes for keyword in ['css-', 'sc-', 'emotion-', 'jsx-']):
                issues.append("Contains framework utility classes")
            
            # No semantic indicators
            if not any(keyword in best_child.selector.lower() for keyword in ['title', 'name', 'price', 'description', 'btn', 'button']):
                issues.append("No semantic indicators in selector")
            
        except Exception as e:
            logger.error(f"Error identifying quality issues: {e}")
            issues.append("Error analyzing quality")
        
        return issues

    def _generate_quality_suggestions(self, best_child: ChildElementAnalysis, issues: List[str]) -> List[str]:
        """Generate suggestions to improve selection quality"""
        suggestions = []
        
        try:
            if "Low confidence score" in issues:
                suggestions.append("Consider using a more specific selector with ID or data attributes")
            
            if "Position-based selector" in issues:
                suggestions.append("Look for unique attributes or semantic classes instead of position")
            
            if "Contains framework utility classes" in issues:
                suggestions.append("Avoid framework-generated class names for better stability")
            
            if "No semantic indicators" in issues:
                suggestions.append("Use semantic class names or data attributes for better maintainability")
            
            # General suggestions
            if best_child.element_type == ChildElementType.TEXT_CONTENT:
                suggestions.append("Consider extracting this content directly from the parent if it's the main content")
            
            if best_child.element_type == ChildElementType.SEMANTIC_ELEMENT:
                suggestions.append("This is a good selection - semantic elements are reliable")
            
        except Exception as e:
            logger.error(f"Error generating quality suggestions: {e}")
            suggestions.append("Manual review recommended")
        
        return suggestions

    async def _generate_suggested_selectors(
        self, 
        page: Page, 
        best_child: ChildElementAnalysis,
        parent_element: ElementHandle
    ) -> List[Any]:  # Will be SelectorOption from enhanced_element_picker
        """Generate multiple suggested selectors for the child element"""
        try:
            suggestions = []
            
            # Import SelectorOption from enhanced_element_picker
            enhanced_picker = await self._get_enhanced_picker()
            SelectorOption = enhanced_picker.SelectorOption
            
            # 1. Best selector (already calculated)
            suggestions.append(SelectorOption(
                selector=best_child.selector,
                selector_type="xpath",
                stability="good" if best_child.confidence > 0.7 else "moderate",
                confidence=best_child.confidence,
                description="Primary suggestion based on content analysis",
                unique_match=True
            ))
            
            # 2. XPath suggestion
            xpath_selector = await self._generate_xpath_selector(page, best_child.element)
            if xpath_selector:
                suggestions.append(SelectorOption(
                    selector=xpath_selector,
                    selector_type="xpath",
                    stability="moderate",
                    confidence=0.6,
                    description="XPath alternative for precision",
                    unique_match=True
                ))
            
            # 3. Context-aware selector
            context_selector = await self._generate_context_selector(page, best_child.element, parent_element)
            if context_selector and context_selector != best_child.selector:
                suggestions.append(SelectorOption(
                selector=context_selector,
                selector_type="xpath",
                stability="good",
                confidence=0.7,
                description="Context-aware selector using parent",
                unique_match=True
                ))
            
            return suggestions
            
        except Exception as e:
            logger.error(f"Error generating suggested selectors: {e}")
            return []

    async def _generate_xpath_selector(self, page: Page, element: ElementHandle) -> Optional[str]:
        """Generate an XPath selector for the element"""
        try:
            # Use a simple XPath generation approach
            tag = await element.evaluate('el => el.tagName.toLowerCase()')
            id_attr = await element.get_attribute('id')
            
            if id_attr:
                return f"//*[@id='{id_attr}']"
            
            classes = await element.get_attribute('class')
            if classes:
                class_list = classes.split()
                if class_list:
                    return f"//{tag}[@class='{class_list[0]}']"
            
            # Fallback to position-based XPath
            parent = await element.evaluate_handle('el => el.parentElement')
            if parent:
                siblings = await parent.query_selector_all(f'>{tag}')
                index = 0
                for i, sibling in enumerate(siblings):
                    if sibling == element:
                        index = i
                        break
                return f"//{tag}[{index + 1}]"
            
            return None
            
        except Exception as e:
            logger.error(f"Error generating XPath selector: {e}")
            return None

    async def _generate_context_selector(
        self, 
        page: Page, 
        child_element: ElementHandle,
        parent_element: ElementHandle
    ) -> Optional[str]:
        """Generate a context-aware selector using the parent"""
        try:
            # Get parent selector
            parent_selector = await self._generate_child_selector(page, parent_element, {})
            
            # Get child selector
            child_selector = await self._generate_child_selector(page, child_element, {})
            
            return f"{parent_selector} {child_selector}"
            
        except Exception as e:
            logger.error(f"Error generating context selector: {e}")
            return None

    async def cleanup(self):
        """Clean up resources"""
        await self.enhanced_picker.cleanup()