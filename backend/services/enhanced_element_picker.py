"""
Enhanced Element Picker Service
Improves user selection data quality and handles element selection where same CSS is applied but elements are different
"""

import asyncio
import re
import json
import logging
from typing import Dict, List, Optional, Tuple, Any
from dataclasses import dataclass, asdict
from enum import Enum
from playwright.async_api import async_playwright, Page, ElementHandle

from services.selector_quality_service import SelectorQualityService, SelectorStability, SelectorOption
from services.multi_element_picker import MultiElementPicker
from services.child_element_detector import ChildElementDetector, ParentChildSelection
from services.event_analysis_service import EventAnalysisService, EventProfile

logger = logging.getLogger(__name__)

class ElementQuality(Enum):
    EXCELLENT = "excellent"
    GOOD = "good"
    MODERATE = "moderate"
    POOR = "poor"
    DUPLICATE = "duplicate"

class SelectionStrategy(Enum):
    UNIQUE_ID = "unique_id"
    SEMANTIC_CLASS = "semantic_class"
    DATA_ATTRIBUTE = "data_attribute"
    CONTEXT_AWARE = "context_aware"
    XPATH_PRECISE = "xpath_precise"
    VISUAL_POSITION = "visual_position"

@dataclass
class ElementQualityAssessment:
    """Quality assessment for an element selection"""
    quality: ElementQuality
    confidence: float  # 0.0 to 1.0
    strategy: SelectionStrategy
    uniqueness_score: float  # 0.0 to 1.0
    stability_score: float  # 0.0 to 1.0
    visual_distinctiveness: float  # 0.0 to 1.0
    context_reliability: float  # 0.0 to 1.0
    issues: List[str]
    suggestions: List[str]

@dataclass
class EnhancedElementInfo:
    """Enhanced element information with quality metrics"""
    element_info: Dict[str, Any]
    quality_assessment: ElementQualityAssessment
    selector_options: List[SelectorOption]
    visual_context: Dict[str, Any]
    sibling_context: Dict[str, Any]
    parent_context: Dict[str, Any]
    content_analysis: Dict[str, Any]

class EnhancedElementPicker:
    """Enhanced element picker with improved quality assessment and differentiation"""
    
    def __init__(self):
        self.selector_service = SelectorQualityService()
        self.multi_picker = MultiElementPicker()
        self.child_detector = ChildElementDetector()
        self.event_analysis_service = EventAnalysisService()
        self._browser = None
        self._playwright = None

    async def _get_browser(self):
        """Get or create browser instance"""
        if not self._playwright:
            self._playwright = await async_playwright().start()
        if not self._browser:
            self._browser = await self._playwright.chromium.launch(headless=True)
        return self._browser

    async def enhanced_inspect_element(
        self,
        page: Page,
        element: ElementHandle,
        context_elements: List[ElementHandle] = None,
        user_preferences: Dict[str, Any] = None
    ) -> EnhancedElementInfo:
        """
        Enhanced element inspection with quality assessment and differentiation
        """
        try:
            # Check for child element detection
            child_selection = await self._check_for_child_elements(page, element, user_preferences)
            
            # If child elements are detected and selected, use the child instead
            if child_selection and child_selection.selected_child:
                element = child_selection.selected_child.element
                logger.info(f"Auto-selected child element: {child_selection.selection_reason}")
            
            # Get comprehensive element information
            element_info = await self._get_enhanced_element_info(page, element)
            
            # Analyze visual context
            visual_context = await self._analyze_visual_context(page, element, element_info)
            
            # Analyze sibling context
            sibling_context = await self._analyze_sibling_context(page, element, element_info)
            
            # Analyze parent context
            parent_context = await self._analyze_parent_context(page, element, element_info)
            
            # Analyze content
            content_analysis = await self._analyze_content(element_info)
            
            # Generate selector options with quality ratings
            selector_options = await self.selector_service.generate_selector_options(
                page, element, context_elements
            )
            
            # Analyze event handling
            event_profile = await self._analyze_event_handling(page, element, user_preferences)
            
            # Assess element quality
            quality_assessment = self._assess_element_quality(
                element_info, selector_options, visual_context, sibling_context, parent_context, user_preferences, event_profile
            )
            
            # Add child element information to the result
            if child_selection:
                element_info['child_element_detection'] = {
                    'has_child_selection': True,
                    'selection_reason': child_selection.selection_reason,
                    'selected_child': {
                        'selector': child_selection.selected_child.selector,
                        'element_type': child_selection.selected_child.element_type.value,
                        'content': child_selection.selected_child.content,
                        'confidence': child_selection.selected_child.confidence,
                        'relevance_score': child_selection.selected_child.relevance_score
                    },
                    'all_children_count': len(child_selection.all_children),
                    'quality_assessment': asdict(child_selection.quality_assessment),
                    'suggested_selectors': [asdict(selector) for selector in child_selection.suggested_selectors]
                }
            else:
                element_info['child_element_detection'] = {
                    'has_child_selection': False,
                    'selection_reason': 'No child elements detected or parent element is optimal',
                    'selected_child': None,
                    'all_children_count': 0,
                    'quality_assessment': None,
                    'suggested_selectors': []
                }
            
            return EnhancedElementInfo(
                element_info=element_info,
                quality_assessment=quality_assessment,
                selector_options=selector_options,
                visual_context=visual_context,
                sibling_context=sibling_context,
                parent_context=parent_context,
                content_analysis=content_analysis
            )
            
        except Exception as e:
            logger.error(f"Error in enhanced element inspection: {e}")
            raise

    async def _get_enhanced_element_info(self, page: Page, element: ElementHandle) -> Dict[str, Any]:
        """Get enhanced element information"""
        try:
            info = await page.evaluate("""(el) => {
                const rect = el.getBoundingClientRect();
                const classes = el.className ? el.className.split(' ').filter(c => c) : [];
                const attributes = {};
                Array.from(el.attributes).forEach(attr => {
                    attributes[attr.name] = attr.value;
                });
                
                // Enhanced text analysis
                const textContent = el.textContent || '';
                const innerText = el.innerText || '';
                const innerHTML = el.innerHTML || '';
                
                // Calculate text characteristics
                const textLength = textContent.trim().length;
                const wordCount = textContent.trim().split(/\\s+/).length;
                const lineCount = textContent.split('\\n').length;
                
                // Check for dynamic content indicators
                const hasDynamicContent = /\\{\\{|{{|\\[\\[|\\$\\{|\\#\\{/.test(innerHTML);
                const hasDataBinding = /data-bind|v-bind|ng-bind|react-/.test(innerHTML);
                
                // Check for interactive elements
                const isInteractive = ['button', 'a', 'input', 'select', 'textarea'].includes(el.tagName.toLowerCase());
                const hasEventListeners = el.onclick || el.onchange || el.onsubmit;
                
                // Check for semantic meaning
                const semanticIndicators = {
                    title: /title|heading|h[1-6]|label/.test(el.tagName.toLowerCase()) || /title|heading/.test(el.className || ''),
                    description: /description|content|text|body/.test(el.className || ''),
                    price: /price|cost|amount|value/.test(el.className || ''),
                    image: el.tagName.toLowerCase() === 'img' || /image|img/.test(el.className || ''),
                    link: el.tagName.toLowerCase() === 'a' || /link|href/.test(el.className || '')
                };
                
                return {
                    tag: el.tagName.toLowerCase(),
                    id: el.id || '',
                    classes: classes,
                    attributes: attributes,
                    text: textContent.trim(),
                    innerText: innerText.trim(),
                    innerHTML: innerHTML,
                    position: {
                        top: rect.top,
                        left: rect.left,
                        width: rect.width,
                        height: rect.height,
                        center: { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 }
                    },
                    size: {
                        area: rect.width * rect.height,
                        aspect_ratio: rect.width / rect.height
                    },
                    text_analysis: {
                        length: textLength,
                        word_count: wordCount,
                        line_count: lineCount,
                        is_empty: textLength === 0,
                        has_content: textLength > 0
                    },
                    dynamic_indicators: {
                        has_dynamic_content: hasDynamicContent,
                        has_data_binding: hasDataBinding,
                        is_interactive: isInteractive,
                        has_event_listeners: !!hasEventListeners
                    },
                    semantic_indicators: semanticIndicators,
                    parentTag: el.parentElement?.tagName.toLowerCase() || '',
                    parentClasses: el.parentElement?.className?.split(' ').filter(c => c) || [],
                    siblings: Array.from(el.parentElement?.children || []).length,
                    children: el.children.length,
                    depth: self._calculate_depth(el)
                };
            }""", element)
            
            return info
        except Exception as e:
            logger.error(f"Error getting enhanced element info: {e}")
            return {}

    def _calculate_depth(self, element) -> int:
        """Calculate element depth in DOM tree"""
        depth = 0
        current = element
        while current.parentElement:
            depth += 1
            current = current.parentElement
        return depth

    async def _analyze_visual_context(
        self, 
        page: Page, 
        element: ElementHandle, 
        element_info: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Analyze visual context and positioning"""
        try:
            # Get all elements on page for visual analysis
            all_elements = await page.query_selector_all('*')
            
            # Calculate visual relationships
            visual_context = {
                "position_in_viewport": self._calculate_viewport_position(element_info),
                "visual_neighbors": await self._find_visual_neighbors(page, element, element_info, all_elements),
                "visual_distinctiveness": self._calculate_visual_distinctiveness(element_info),
                "layout_context": await self._analyze_layout_context(page, element, element_info),
                "z_index": await self._get_z_index(page, element),
                "visibility": await self._check_visibility(page, element)
            }
            
            return visual_context
        except Exception as e:
            logger.error(f"Error analyzing visual context: {e}")
            return {}

    def _calculate_viewport_position(self, element_info: Dict[str, Any]) -> Dict[str, Any]:
        """Calculate element position relative to viewport"""
        rect = element_info['position']
        viewport_width = 1920  # Default viewport width
        viewport_height = 1080  # Default viewport height
        
        return {
            "horizontal_position": {
                "left": rect['left'],
                "right": rect['left'] + rect['width'],
                "center": rect['left'] + rect['width'] / 2,
                "relative_center": (rect['left'] + rect['width'] / 2) / viewport_width
            },
            "vertical_position": {
                "top": rect['top'],
                "bottom": rect['top'] + rect['height'],
                "center": rect['top'] + rect['height'] / 2,
                "relative_center": (rect['top'] + rect['height'] / 2) / viewport_height
            },
            "quadrant": self._determine_quadrant(rect, viewport_width, viewport_height)
        }

    def _determine_quadrant(self, rect: Dict, width: int, height: int) -> str:
        """Determine which quadrant element is in"""
        center_x = rect['left'] + rect['width'] / 2
        center_y = rect['top'] + rect['height'] / 2
        
        if center_x < width / 2:
            if center_y < height / 2:
                return "top-left"
            else:
                return "bottom-left"
        else:
            if center_y < height / 2:
                return "top-right"
            else:
                return "bottom-right"

    async def _find_visual_neighbors(
        self, 
        page: Page, 
        element: ElementHandle, 
        element_info: Dict[str, Any], 
        all_elements: List[ElementHandle]
    ) -> Dict[str, Any]:
        """Find visually close elements"""
        try:
            element_center = element_info['position']['center']
            neighbors = {
                "closest_elements": [],
                "same_row_elements": [],
                "same_column_elements": [],
                "similar_size_elements": []
            }
            
            # Analyze each element for proximity
            for other_element in all_elements[:50]:  # Limit to first 50 for performance
                if other_element == element:
                    continue
                
                other_info = await self._get_element_position(page, other_element)
                if not other_info:
                    continue
                
                distance = self._calculate_distance(element_center, other_info['center'])
                size_diff = abs(element_info['size']['area'] - other_info['area'])
                
                # Closest elements (within 200px)
                if distance < 200:
                    neighbors["closest_elements"].append({
                        "element": other_element,
                        "distance": distance,
                        "tag": other_info['tag'],
                        "classes": other_info['classes']
                    })
                
                # Same row (vertical difference < 50px)
                if abs(element_center['y'] - other_info['center']['y']) < 50:
                    neighbors["same_row_elements"].append({
                        "element": other_element,
                        "horizontal_distance": abs(element_center['x'] - other_info['center']['x']),
                        "tag": other_info['tag']
                    })
                
                # Same column (horizontal difference < 50px)
                if abs(element_center['x'] - other_info['center']['x']) < 50:
                    neighbors["same_column_elements"].append({
                        "element": other_element,
                        "vertical_distance": abs(element_center['y'] - other_info['center']['y']),
                        "tag": other_info['tag']
                    })
                
                # Similar size (within 50% difference)
                if size_diff < element_info['size']['area'] * 0.5:
                    neighbors["similar_size_elements"].append({
                        "element": other_element,
                        "size_difference": size_diff,
                        "tag": other_info['tag']
                    })
            
            # Sort by distance
            neighbors["closest_elements"].sort(key=lambda x: x['distance'])
            neighbors["same_row_elements"].sort(key=lambda x: x['horizontal_distance'])
            neighbors["same_column_elements"].sort(key=lambda x: x['vertical_distance'])
            neighbors["similar_size_elements"].sort(key=lambda x: x['size_difference'])
            
            return neighbors
            
        except Exception as e:
            logger.error(f"Error finding visual neighbors: {e}")
            return {}

    async def _get_element_position(self, page: Page, element: ElementHandle) -> Optional[Dict]:
        """Get element position and basic info"""
        try:
            info = await page.evaluate("""(el) => {
                const rect = el.getBoundingClientRect();
                return {
                    tag: el.tagName.toLowerCase(),
                    classes: el.className ? el.className.split(' ').filter(c => c) : [],
                    center: { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 },
                    area: rect.width * rect.height
                };
            }""", element)
            return info
        except:
            return None

    def _calculate_distance(self, point1: Dict, point2: Dict) -> float:
        """Calculate Euclidean distance between two points"""
        return ((point1['x'] - point2['x']) ** 2 + (point1['y'] - point2['y']) ** 2) ** 0.5

    def _calculate_visual_distinctiveness(self, element_info: Dict[str, Any]) -> Dict[str, float]:
        """Calculate how visually distinct the element is"""
        try:
            size_score = min(element_info['size']['area'] / 10000, 1.0)  # Normalize to 0-1
            position_score = 1.0 - abs(element_info['position']['relative_center'] - 0.5) * 2  # Center gets lower score
            
            # Text content distinctiveness
            text_length = element_info['text_analysis']['length']
            text_score = min(text_length / 100, 1.0)  # Normalize text length
            
            # Semantic distinctiveness
            semantic_score = 0.0
            if element_info['semantic_indicators']['title']:
                semantic_score += 0.5
            if element_info['semantic_indicators']['description']:
                semantic_score += 0.3
            if element_info['semantic_indicators']['price']:
                semantic_score += 0.4
            if element_info['semantic_indicators']['image']:
                semantic_score += 0.3
            if element_info['semantic_indicators']['link']:
                semantic_score += 0.2
            
            return {
                "size_score": size_score,
                "position_score": position_score,
                "text_score": text_score,
                "semantic_score": min(semantic_score, 1.0),
                "overall_distinctiveness": (size_score + position_score + text_score + semantic_score) / 4
            }
        except Exception:
            return {"overall_distinctiveness": 0.5}

    async def _analyze_layout_context(
        self, 
        page: Page, 
        element: ElementHandle, 
        element_info: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Analyze layout context and structure"""
        try:
            layout_info = await page.evaluate("""(el) => {
                const parent = el.parentElement;
                const siblings = Array.from(parent?.children || []);
                const index = siblings.indexOf(el);
                
                // Check for grid/flex layout
                const parentStyle = window.getComputedStyle(parent);
                const layoutType = parentStyle.display;
                const flexDirection = parentStyle.flexDirection;
                const gridTemplate = parentStyle.gridTemplateColumns;
                
                // Check for list structure
                const isList = ['ul', 'ol', 'dl'].includes(parent?.tagName.toLowerCase());
                const isListItem = ['li', 'dt', 'dd'].includes(el.tagName.toLowerCase());
                
                return {
                    layout_type: layoutType,
                    flex_direction: flexDirection,
                    grid_template: gridTemplate,
                    is_list: isList,
                    is_list_item: isListItem,
                    sibling_index: index,
                    total_siblings: siblings.length,
                    is_first_child: index === 0,
                    is_last_child: index === siblings.length - 1,
                    is_middle_child: index > 0 && index < siblings.length - 1
                };
            }""", element)
            
            return layout_info
        except Exception as e:
            logger.error(f"Error analyzing layout context: {e}")
            return {}

    async def _get_z_index(self, page: Page, element: ElementHandle) -> int:
        """Get element z-index"""
        try:
            z_index = await page.evaluate("""(el) => {
                const style = window.getComputedStyle(el);
                return parseInt(style.zIndex) || 0;
            }""", element)
            return z_index
        except:
            return 0

    async def _check_visibility(self, page: Page, element: ElementHandle) -> Dict[str, bool]:
        """Check element visibility"""
        try:
            visibility = await page.evaluate("""(el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                
                return {
                    visible: style.visibility !== 'hidden' && style.display !== 'none',
                    opacity: parseFloat(style.opacity) > 0,
                    in_viewport: rect.top >= 0 && rect.left >= 0 && 
                                rect.bottom <= window.innerHeight && 
                                rect.right <= window.innerWidth,
                    clipped: rect.width === 0 || rect.height === 0
                };
            }""", element)
            return visibility
        except:
            return {"visible": True, "opacity": True, "in_viewport": True, "clipped": False}

    async def _analyze_sibling_context(
        self, 
        page: Page, 
        element: ElementHandle, 
        element_info: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Analyze sibling elements for differentiation"""
        try:
            siblings_info = await page.evaluate("""(el) => {
                const parent = el.parentElement;
                const siblings = Array.from(parent?.children || []);
                const currentIndex = siblings.indexOf(el);
                
                const sibling_analysis = {
                    total_siblings: siblings.length,
                    similar_siblings: [],
                    unique_siblings: [],
                    pattern_analysis: {
                        has_repeated_pattern: false,
                        pattern_type: '',
                        pattern_confidence: 0
                    }
                };
                
                // Analyze each sibling
                siblings.forEach((sib, index) => {
                    if (sib === el) return;
                    
                    const sibInfo = {
                        tag: sib.tagName.toLowerCase(),
                        classes: sib.className ? sib.className.split(' ').filter(c => c) : [],
                        text: sib.textContent?.trim() || '',
                        index: index
                    };
                    
                    // Check similarity
                    const isSimilar = sib.tagName === el.tagName && 
                                    JSON.stringify(sibInfo.classes) === JSON.stringify(el.className?.split(' ').filter(c => c));
                    
                    if (isSimilar) {
                        sibling_analysis.similar_siblings.push(sibInfo);
                    } else {
                        sibling_analysis.unique_siblings.push(sibInfo);
                    }
                });
                
                // Pattern analysis
                if (sibling_analysis.similar_siblings.length > 2) {
                    sibling_analysis.pattern_analysis.has_repeated_pattern = true;
                    sibling_analysis.pattern_analysis.pattern_type = 'repeated_elements';
                    sibling_analysis.pattern_analysis.pattern_confidence = 
                        sibling_analysis.similar_siblings.length / sibling_analysis.total_siblings;
                }
                
                return sibling_analysis;
            }""", element)
            
            return siblings_info
        except Exception as e:
            logger.error(f"Error analyzing sibling context: {e}")
            return {}

    async def _analyze_parent_context(
        self, 
        page: Page, 
        element: ElementHandle, 
        element_info: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Analyze parent context for better targeting"""
        try:
            parent_info = await page.evaluate("""(el) => {
                const parent = el.parentElement;
                const grandparent = parent?.parentElement;
                
                const context = {
                    immediate_parent: {
                        tag: parent?.tagName.toLowerCase() || '',
                        id: parent?.id || '',
                        classes: parent?.className ? parent.className.split(' ').filter(c => c) : [],
                        attributes: {}
                    },
                    grandparent: {
                        tag: grandparent?.tagName.toLowerCase() || '',
                        id: grandparent?.id || '',
                        classes: grandparent?.className ? grandparent.className.split(' ').filter(c => c) : [],
                        attributes: {}
                    }
                };
                
                // Get parent attributes
                if (parent) {
                    Array.from(parent.attributes || []).forEach(attr => {
                        context.immediate_parent.attributes[attr.name] = attr.value;
                    });
                }
                
                if (grandparent) {
                    Array.from(grandparent.attributes || []).forEach(attr => {
                        context.grandparent.attributes[attr.name] = attr.value;
                    });
                }
                
                return context;
            }""", element)
            
            return parent_info
        except Exception as e:
            logger.error(f"Error analyzing parent context: {e}")
            return {}

    async def _analyze_content(self, element_info: Dict[str, Any]) -> Dict[str, Any]:
        """Analyze element content for quality assessment"""
        try:
            text = element_info['text']
            content_analysis = {
                "content_type": self._detect_content_type(text),
                "content_quality": self._assess_content_quality(text),
                "data_extraction_potential": self._assess_extraction_potential(element_info),
                "semantic_relevance": self._assess_semantic_relevance(element_info),
                "dynamic_content_risk": self._assess_dynamic_content_risk(element_info)
            }
            
            return content_analysis
        except Exception as e:
            logger.error(f"Error analyzing content: {e}")
            return {}

    def _detect_content_type(self, text: str) -> str:
        """Detect content type based on text patterns"""
        if not text:
            return "empty"
        
        text_lower = text.lower()
        
        # Email detection
        if re.search(r'[\w\.-]+@[\w\.-]+\.\w+', text):
            return "email"
        
        # URL detection
        if re.search(r'https?://|www\.', text):
            return "url"
        
        # Price detection
        if re.search(r'[$€£₹¥]|USD|EUR|INR', text):
            return "price"
        
        # Date detection
        if re.search(r'\d{1,4}[-/]\d{1,2}[-/]\d{1,4}', text):
            return "date"
        
        # Phone number detection
        if re.search(r'\+?\d{1,3}[-.\s]?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}', text):
            return "phone"
        
        # Numeric detection
        if re.match(r'^\d{1,3}(,\d{3})*(\.\d+)?$', text) or re.match(r'^\d+$', text):
            return "number"
        
        # Image URL detection
        if re.search(r'\.(jpg|jpeg|png|gif|webp|svg)(\?.*)?$', text, re.IGNORECASE):
            return "image"
        
        # Coordinates detection
        if re.match(r'^[-+]?\d+\.\d+,\s*[-+]?\d+\.\d+$', text):
            return "coordinates"
        
        # Address detection
        if re.search(r'\d+\s+\w+.*(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr)', text):
            return "address"
        
        return "text"

    def _assess_content_quality(self, text: str) -> Dict[str, float]:
        """Assess content quality"""
        if not text:
            return {"quality_score": 0.0, "reasons": ["empty_content"]}
        
        quality_score = 1.0
        reasons = []
        
        # Length assessment
        length = len(text.strip())
        if length < 3:
            quality_score -= 0.3
            reasons.append("too_short")
        elif length > 500:
            quality_score -= 0.2
            reasons.append("too_long")
        
        # Content validity
        if text.strip().count(' ') / max(length, 1) > 0.5:
            quality_score -= 0.2
            reasons.append("too_many_spaces")
        
        # Special characters
        special_chars = sum(1 for c in text if not c.isalnum() and not c.isspace())
        if special_chars / max(length, 1) > 0.3:
            quality_score -= 0.2
            reasons.append("too_many_special_chars")
        
        return {"quality_score": max(0.0, quality_score), "reasons": reasons}

    def _assess_extraction_potential(self, element_info: Dict[str, Any]) -> Dict[str, float]:
        """Assess potential for successful data extraction"""
        potential_score = 0.0
        
        # Text content
        if element_info['text_analysis']['has_content']:
            potential_score += 0.3
        
        # Semantic indicators
        semantic_score = 0.0
        if element_info['semantic_indicators']['title']:
            semantic_score += 0.4
        if element_info['semantic_indicators']['description']:
            semantic_score += 0.3
        if element_info['semantic_indicators']['price']:
            semantic_score += 0.4
        if element_info['semantic_indicators']['image']:
            semantic_score += 0.2
        
        potential_score += min(semantic_score, 0.5)
        
        # Element type
        tag = element_info['tag']
        if tag in ['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'span', 'div', 'a', 'img']:
            potential_score += 0.2
        
        return {"extraction_potential": min(potential_score, 1.0)}

    def _assess_semantic_relevance(self, element_info: Dict[str, Any]) -> Dict[str, float]:
        """Assess semantic relevance for common scraping targets"""
        relevance_score = 0.0
        
        # Check for common scraping targets
        classes = ' '.join(element_info['classes']).lower()
        text = element_info['text'].lower()
        
        # Title indicators
        if any(indicator in classes or indicator in text for indicator in ['title', 'heading', 'name']):
            relevance_score += 0.4
        
        # Description indicators
        if any(indicator in classes or indicator in text for indicator in ['description', 'content', 'text', 'body']):
            relevance_score += 0.3
        
        # Price indicators
        if any(indicator in classes or indicator in text for indicator in ['price', 'cost', 'amount', 'value']):
            relevance_score += 0.4
        
        # Image indicators
        if element_info['tag'] == 'img' or any(indicator in classes for indicator in ['image', 'img', 'photo']):
            relevance_score += 0.3
        
        # Link indicators
        if element_info['tag'] == 'a' or any(indicator in classes for indicator in ['link', 'href']):
            relevance_score += 0.2
        
        return {"semantic_relevance": min(relevance_score, 1.0)}

    def _assess_dynamic_content_risk(self, element_info: Dict[str, Any]) -> Dict[str, float]:
        """Assess risk of dynamic content affecting extraction"""
        risk_score = 0.0
        
        # Dynamic content indicators
        if element_info['dynamic_indicators']['has_dynamic_content']:
            risk_score += 0.4
        
        if element_info['dynamic_indicators']['has_data_binding']:
            risk_score += 0.3
        
        if element_info['dynamic_indicators']['is_interactive']:
            risk_score += 0.2
        
        # Empty content (might be filled by JS)
        if element_info['text_analysis']['is_empty']:
            risk_score += 0.3
        
        return {"dynamic_content_risk": min(risk_score, 1.0)}

    def _assess_element_quality(
        self,
        element_info: Dict[str, Any],
        selector_options: List[SelectorOption],
        visual_context: Dict[str, Any],
        sibling_context: Dict[str, Any],
        parent_context: Dict[str, Any],
        user_preferences: Dict[str, Any] = None
    ) -> ElementQualityAssessment:
        """Assess overall element quality for selection"""
        
        # Calculate individual scores
        uniqueness_score = self._calculate_uniqueness_score(element_info, sibling_context)
        stability_score = self._calculate_stability_score(selector_options)
        visual_distinctiveness = visual_context.get('visual_distinctiveness', {}).get('overall_distinctiveness', 0.5)
        context_reliability = self._calculate_context_reliability(parent_context, sibling_context)
        
        # Determine best strategy
        strategy = self._determine_selection_strategy(
            uniqueness_score, stability_score, visual_distinctiveness, context_reliability, user_preferences
        )
        
        # Calculate overall confidence
        confidence = self._calculate_confidence(
            uniqueness_score, stability_score, visual_distinctiveness, context_reliability, strategy
        )
        
        # Determine quality level
        quality = self._determine_quality_level(confidence)
        
        # Identify issues and suggestions
        issues, suggestions = self._identify_issues_and_suggestions(
            element_info, selector_options, visual_context, sibling_context, parent_context, strategy
        )
        
        return ElementQualityAssessment(
            quality=quality,
            confidence=confidence,
            strategy=strategy,
            uniqueness_score=uniqueness_score,
            stability_score=stability_score,
            visual_distinctiveness=visual_distinctiveness,
            context_reliability=context_reliability,
            issues=issues,
            suggestions=suggestions
        )

    def _calculate_uniqueness_score(self, element_info: Dict[str, Any], sibling_context: Dict[str, Any]) -> float:
        """Calculate uniqueness score based on element characteristics"""
        score = 0.0
        
        # ID uniqueness
        if element_info.get('id') and not self.selector_service._is_generated_id(element_info['id']):
            score += 0.4
        
        # Semantic class uniqueness
        semantic_classes = [c for c in element_info.get('classes', []) if self.selector_service._is_semantic_class(c)]
        if semantic_classes:
            score += 0.3
        
        # Data attribute uniqueness
        data_attrs = [k for k in element_info.get('attributes', {}).keys() if k.startswith('data-')]
        if data_attrs:
            score += 0.2
        
        # Content uniqueness
        text_length = element_info['text_analysis']['length']
        if text_length > 10:
            score += 0.2
        
        # Sibling pattern analysis
        similar_count = len(sibling_context.get('similar_siblings', []))
        total_siblings = sibling_context.get('total_siblings', 1)
        if similar_count == 0:
            score += 0.3
        elif similar_count < total_siblings * 0.3:
            score += 0.1
        
        return min(score, 1.0)

    def _calculate_stability_score(self, selector_options: List[SelectorOption]) -> float:
        """Calculate stability score based on selector options"""
        if not selector_options:
            return 0.0
        
        # Get best selector
        best_selector = selector_options[0]
        
        # Base score from selector confidence
        score = best_selector.confidence
        
        # Adjust based on stability type
        if best_selector.stability == SelectorStability.STABLE:
            score *= 1.0
        elif best_selector.stability == SelectorStability.MODERATE:
            score *= 0.8
        elif best_selector.stability == SelectorStability.BRITTLE:
            score *= 0.5
        
        return score

    def _calculate_context_reliability(self, parent_context: Dict[str, Any], sibling_context: Dict[str, Any]) -> float:
        """Calculate context reliability score"""
        score = 0.0
        
        # Parent context
        parent = parent_context.get('immediate_parent', {})
        if parent.get('id') and not self.selector_service._is_generated_id(parent['id']):
            score += 0.3
        elif parent.get('classes'):
            semantic_classes = [c for c in parent['classes'] if self.selector_service._is_semantic_class(c)]
            if semantic_classes:
                score += 0.2
        
        # Sibling context
        pattern_analysis = sibling_context.get('pattern_analysis', {})
        if not pattern_analysis.get('has_repeated_pattern', False):
            score += 0.3
        elif pattern_analysis.get('pattern_confidence', 0) < 0.5:
            score += 0.1
        
        return min(score, 1.0)

    def _determine_selection_strategy(
        self,
        uniqueness_score: float,
        stability_score: float,
        visual_distinctiveness: float,
        context_reliability: float,
        user_preferences: Dict[str, Any] = None
    ) -> SelectionStrategy:
        """Determine the best selection strategy"""
        
        # User preference override
        if user_preferences and user_preferences.get('preferred_strategy'):
            try:
                return SelectionStrategy(user_preferences['preferred_strategy'])
            except ValueError:
                pass
        
        # Strategy scoring
        strategies = {
            SelectionStrategy.UNIQUE_ID: uniqueness_score * 0.6 + stability_score * 0.4,
            SelectionStrategy.SEMANTIC_CLASS: uniqueness_score * 0.5 + visual_distinctiveness * 0.3 + context_reliability * 0.2,
            SelectionStrategy.DATA_ATTRIBUTE: uniqueness_score * 0.7 + stability_score * 0.3,
            SelectionStrategy.CONTEXT_AWARE: context_reliability * 0.6 + visual_distinctiveness * 0.4,
            SelectionStrategy.XPATH_PRECISE: stability_score * 0.8 + visual_distinctiveness * 0.2,
            SelectionStrategy.VISUAL_POSITION: visual_distinctiveness * 0.7 + context_reliability * 0.3
        }
        
        # Return strategy with highest score
        return max(strategies.keys(), key=lambda k: strategies[k])

    def _calculate_confidence(
        self,
        uniqueness_score: float,
        stability_score: float,
        visual_distinctiveness: float,
        context_reliability: float,
        strategy: SelectionStrategy
    ) -> float:
        """Calculate overall confidence score"""
        
        # Base confidence from scores
        base_confidence = (uniqueness_score + stability_score + visual_distinctiveness + context_reliability) / 4
        
        # Strategy-specific adjustments
        strategy_multipliers = {
            SelectionStrategy.UNIQUE_ID: 1.1,
            SelectionStrategy.SEMANTIC_CLASS: 1.0,
            SelectionStrategy.DATA_ATTRIBUTE: 1.05,
            SelectionStrategy.CONTEXT_AWARE: 0.95,
            SelectionStrategy.XPATH_PRECISE: 0.9,
            SelectionStrategy.VISUAL_POSITION: 0.85
        }
        
        confidence = base_confidence * strategy_multipliers.get(strategy, 1.0)
        
        return min(max(confidence, 0.0), 1.0)

    def _determine_quality_level(self, confidence: float) -> ElementQuality:
        """Determine quality level based on confidence"""
        if confidence >= 0.8:
            return ElementQuality.EXCELLENT
        elif confidence >= 0.6:
            return ElementQuality.GOOD
        elif confidence >= 0.4:
            return ElementQuality.MODERATE
        elif confidence >= 0.2:
            return ElementQuality.POOR
        else:
            return ElementQuality.DUPLICATE

    def _identify_issues_and_suggestions(
        self,
        element_info: Dict[str, Any],
        selector_options: List[SelectorOption],
        visual_context: Dict[str, Any],
        sibling_context: Dict[str, Any],
        parent_context: Dict[str, Any],
        strategy: SelectionStrategy
    ) -> Tuple[List[str], List[str]]:
        """Identify potential issues and provide suggestions"""
        
        issues = []
        suggestions = []
        
        # Check for common issues
        if element_info['text_analysis']['is_empty']:
            issues.append("Element has no text content")
            suggestions.append("Consider selecting a parent element that contains the desired text")
        
        if len(sibling_context.get('similar_siblings', [])) > 3:
            issues.append("Many similar sibling elements detected")
            suggestions.append("Use context-aware selection strategy or add position-based selectors")
        
        if element_info['dynamic_indicators']['has_dynamic_content']:
            issues.append("Element contains dynamic content")
            suggestions.append("Consider waiting for content to load or using data attributes")
        
        if not selector_options:
            issues.append("No reliable selectors generated")
            suggestions.append("Try selecting a different element or use XPath for precise targeting")
        
        # Strategy-specific suggestions
        if strategy == SelectionStrategy.VISUAL_POSITION:
            suggestions.append("Visual positioning may change with responsive design")
        
        if strategy == SelectionStrategy.XPATH_PRECISE:
            suggestions.append("XPath may be brittle if DOM structure changes")
        
        # Content quality suggestions
        content_quality = visual_context.get('content_analysis', {}).get('content_quality', {})
        if content_quality.get('quality_score', 1.0) < 0.5:
            issues.append("Low content quality detected")
            suggestions.append("Consider selecting an element with more substantial content")
        
        return issues, suggestions

    async def _check_for_child_elements(
        self,
        page: Page,
        element: ElementHandle,
        user_preferences: Dict[str, Any] = None
    ) -> Optional[ParentChildSelection]:
        """Check if the selected element has child elements that should be selected instead"""
        try:
            # Analyze the element to see if it's a container with meaningful child content
            element_info = await self._get_element_info(page, element)
            
            # Check if element has children and is likely a container
            if element_info.get('children', 0) == 0:
                return None
            
            # Check if element has text content directly
            direct_text = element_info.get('text', '').strip()
            
            # If element has no direct text content, it's likely a container
            if not direct_text:
                # Use child detector to find the best child element
                child_selection = await self.child_detector.select_best_child_element(
                    page, element, user_preferences
                )
                
                if child_selection and child_selection.selected_child:
                    # Check if the child element is significantly better than the parent
                    if (child_selection.selected_child.relevance_score > 0.6 or 
                        child_selection.selected_child.confidence > 0.7):
                        return child_selection
            
            # If element has direct text content, check if children might be more relevant
            elif direct_text and len(direct_text) < 50:  # Short text might indicate container
                child_selection = await self.child_detector.select_best_child_element(
                    page, element, user_preferences
                )
                
                if child_selection and child_selection.selected_child:
                    # Prefer child if it has much higher relevance or confidence
                    if (child_selection.selected_child.relevance_score > 0.8 or 
                        child_selection.selected_child.confidence > 0.8):
                        return child_selection
            
            return None
            
        except Exception as e:
            logger.error(f"Error checking for child elements: {e}")
            return None

    async def _get_element_info(self, page: Page, element: ElementHandle) -> Dict[str, Any]:
        """Get basic element information (simplified version)"""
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
                    children: el.children.length,
                    position: {
                        top: rect.top,
                        left: rect.left,
                        width: rect.width,
                        height: rect.height
                    }
                };
            }""", element)
            
            return info
        except Exception as e:
            logger.error(f"Error getting element info: {e}")
            return {}

    async def _analyze_event_handling(
        self, 
        page: Page, 
        element: ElementHandle, 
        user_preferences: Dict[str, Any] = None
    ) -> EventProfile:
        """Analyze event handling for the element"""
        try:
            # Check user preferences for event analysis
            if not user_preferences or not user_preferences.get('prefer_event_aware_selectors', True):
                return EventProfile(
                    element_selector="",
                    detected_events=[],
                    event_simulation_results={},
                    special_element_type=None,
                    interaction_complexity="simple",
                    recommended_strategy="standard",
                    reliability_score=0.0
                )
            
            # Analyze events using the event analysis service
            event_profile = await self.event_analysis_service.analyze_element_events(
                page, element, ""
            )
            
            return event_profile
            
        except Exception as e:
            logger.error(f"Error analyzing event handling: {e}")
            return EventProfile(
                element_selector="",
                detected_events=[],
                event_simulation_results={},
                special_element_type=None,
                interaction_complexity="unknown",
                recommended_strategy="fallback",
                reliability_score=0.0
            )

    def _assess_element_quality(
        self,
        element_info: Dict[str, Any],
        selector_options: List[SelectorOption],
        visual_context: Dict[str, Any],
        sibling_context: Dict[str, Any],
        parent_context: Dict[str, Any],
        user_preferences: Dict[str, Any] = None,
        event_profile: EventProfile = None
    ) -> ElementQualityAssessment:
        """Assess overall element quality for selection"""
        
        # Calculate individual scores
        uniqueness_score = self._calculate_uniqueness_score(element_info, sibling_context)
        stability_score = self._calculate_stability_score(selector_options)
        visual_distinctiveness = visual_context.get('visual_distinctiveness', {}).get('overall_distinctiveness', 0.5)
        context_reliability = self._calculate_context_reliability(parent_context, sibling_context)
        
        # Factor in event handling quality if available
        if event_profile and event_profile.reliability_score > 0:
            # Boost scores based on event reliability
            event_boost = event_profile.reliability_score * 0.2
            stability_score = min(stability_score + event_boost, 1.0)
            context_reliability = min(context_reliability + event_boost * 0.5, 1.0)
        
        # Determine best strategy
        strategy = self._determine_selection_strategy(
            uniqueness_score, stability_score, visual_distinctiveness, context_reliability, user_preferences
        )
        
        # Calculate overall confidence
        confidence = self._calculate_confidence(
            uniqueness_score, stability_score, visual_distinctiveness, context_reliability, strategy
        )
        
        # Determine quality level
        quality = self._determine_quality_level(confidence)
        
        # Identify issues and suggestions
        issues, suggestions = self._identify_issues_and_suggestions(
            element_info, selector_options, visual_context, sibling_context, parent_context, strategy
        )
        
        # Add event-specific suggestions
        if event_profile:
            event_issues, event_suggestions = self._identify_event_issues_and_suggestions(event_profile)
            issues.extend(event_issues)
            suggestions.extend(event_suggestions)
        
        return ElementQualityAssessment(
            quality=quality,
            confidence=confidence,
            strategy=strategy,
            uniqueness_score=uniqueness_score,
            stability_score=stability_score,
            visual_distinctiveness=visual_distinctiveness,
            context_reliability=context_reliability,
            issues=issues,
            suggestions=suggestions
        )

    def _identify_event_issues_and_suggestions(
        self, 
        event_profile: EventProfile
    ) -> Tuple[List[str], List[str]]:
        """Identify event-specific issues and suggestions"""
        issues = []
        suggestions = []
        
        # Check for event reliability issues
        if event_profile.reliability_score < 0.5:
            issues.append("Low event reliability detected")
            suggestions.append("Consider using alternative selection strategies")
        
        # Check for special element types
        if event_profile.special_element_type:
            suggestions.append(f"Detected special element type: {event_profile.special_element_type}")
            if event_profile.special_element_type == "copy_button":
                suggestions.append("Use clipboard extraction strategy for copy buttons")
            elif event_profile.special_element_type == "navigation_button":
                suggestions.append("Use URL redirect scraping for navigation elements")
        
        # Check interaction complexity
        if event_profile.interaction_complexity == "complex":
            issues.append("Complex interaction pattern detected")
            suggestions.append("Consider simplifying the interaction or using event simulation")
        
        return issues, suggestions

    async def cleanup(self):
        """Clean up resources"""
        if self._browser:
            await self._browser.close()
            self._browser = None
        if self._playwright:
            await self._playwright.stop()
            self._playwright = None
