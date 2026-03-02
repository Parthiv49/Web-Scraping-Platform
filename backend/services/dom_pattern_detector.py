"""
DOM Pattern Detector Module
=============================
Detects repeating structures and list patterns in the DOM.
Identifies item containers and generates generalized selectors.

Key Features:
- Detects repeating list structures
- Identifies the parent container for list items
- Generates generalized selectors that match all similar items
- Handles various list patterns (grids, cards, tables, etc.)
"""

import asyncio
import logging
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass
from playwright.async_api import Page, ElementHandle

logger = logging.getLogger(__name__)


@dataclass
class ListPattern:
    """Represents a detected list pattern in the DOM."""
    container_selector: str
    item_selector: str
    item_count: int
    confidence: float
    pattern_type: str  # 'grid', 'list', 'table', 'cards', 'custom'
    sample_structure: Dict[str, Any]
    attributes: Dict[str, Any]


@dataclass
class ElementContext:
    """Context information for an element within a list."""
    element: ElementHandle
    index: int
    parent_container: Optional[ElementHandle]
    siblings: List[ElementHandle]
    selector: str
    is_in_repeating_structure: bool
    repeating_parent: Optional[str]


class DOMPatternDetector:
    """
    Detects DOM patterns and repeating structures.
    
    Usage:
        detector = DOMPatternDetector()
        pattern = await detector.detect_list_pattern(page, sample_element)
        if pattern:
            print(f"Found {pattern.item_count} items in container: {pattern.container_selector}")
    """
    
    def __init__(self):
        self._common_list_classes = [
            'list', 'items', 'grid', 'cards', 'results', 'products',
            'entries', 'posts', 'articles', 'listings', 'catalog',
            'collection', 'gallery', 'thumbnails', 'search-results'
        ]
        self._common_item_classes = [
            'item', 'card', 'product', 'result', 'entry', 'post',
            'article', 'listing', 'cell', 'row', 'element', 'tile'
        ]
    
    async def detect_list_pattern(
        self,
        page: Page,
        sample_element: ElementHandle
    ) -> Optional[ListPattern]:
        """
        Detect if an element is part of a repeating list structure.
        
        Args:
            page: Playwright page
            sample_element: An element from the potential list
            
        Returns:
            ListPattern if detected, None otherwise
        """
        try:
            # Get element info
            element_info = await self._get_element_info(page, sample_element)
            
            # Find the repeating parent container
            container_info = await self._find_repeating_parent(page, sample_element, element_info)
            
            if not container_info:
                return None
            
            container_selector, item_selector, item_count = container_info
            
            # Determine pattern type
            pattern_type = await self._determine_pattern_type(page, container_selector)
            
            # Get sample structure
            sample_structure = await self._analyze_structure(page, sample_element)
            
            # Calculate confidence
            confidence = self._calculate_confidence(item_count, element_info, sample_structure)
            
            return ListPattern(
                container_selector=container_selector,
                item_selector=item_selector,
                item_count=item_count,
                confidence=confidence,
                pattern_type=pattern_type,
                sample_structure=sample_structure,
                attributes=element_info.get('attributes', {})
            )
            
        except Exception as e:
            logger.error(f"Error detecting list pattern: {e}")
            return None
    
    async def find_all_list_patterns(self, page: Page) -> List[ListPattern]:
        """
        Find all list patterns on a page.
        
        Returns:
            List of detected ListPattern objects
        """
        patterns = []
        
        try:
            # Look for common container patterns
            container_selectors = [
                "ul", "ol", "[class*='list']", "[class*='grid']",
                "[class*='cards']", "[class*='results']", "[class*='items']",
                "[class*='products']", "[class*='entries']", "[class*='catalog']",
                "table tbody", ".search-results", ".listing-container"
            ]
            
            for selector in container_selectors:
                try:
                    containers = await page.query_selector_all(selector)
                    for container in containers:
                        pattern = await self._analyze_container(page, container, selector)
                        if pattern and pattern.item_count >= 2:
                            patterns.append(pattern)
                except Exception as e:
                    logger.debug(f"Error analyzing selector {selector}: {e}")
                    continue
            
            # Remove duplicates and sort by confidence
            unique_patterns = self._deduplicate_patterns(patterns)
            unique_patterns.sort(key=lambda p: p.confidence, reverse=True)
            
            return unique_patterns
            
        except Exception as e:
            logger.error(f"Error finding list patterns: {e}")
            return []
    
    async def _get_element_info(
        self,
        page: Page,
        element: ElementHandle
    ) -> Dict[str, Any]:
        """Get comprehensive element information."""
        try:
            return await page.evaluate("""(el) => {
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
                    position: {
                        top: rect.top,
                        left: rect.left,
                        width: rect.width,
                        height: rect.height
                    },
                    parentTag: el.parentElement?.tagName.toLowerCase() || '',
                    parentClasses: el.parentElement?.className?.split(' ').filter(c => c) || [],
                    siblings: Array.from(el.parentElement?.children || []).length
                };
            }""", element)
        except Exception as e:
            logger.error(f"Error getting element info: {e}")
            return {}
    
    async def _find_repeating_parent(
        self,
        page: Page,
        element: ElementHandle,
        element_info: Dict[str, Any]
    ) -> Optional[Tuple[str, str, int]]:
        """
        Find the parent container that holds repeating items.
        
        Returns:
            Tuple of (container_selector, item_selector, item_count) or None
        """
        try:
            # Strategy 1: Look for parent with multiple similar children
            result = await page.evaluate("""(el) => {
                const getSimilarityScore = (el1, el2) => {
                    let score = 0;
                    if (el1.tagName === el2.tagName) score += 2;
                    const classes1 = Array.from(el1.classList);
                    const classes2 = Array.from(el2.classList);
                    const commonClasses = classes1.filter(c => classes2.includes(c));
                    score += commonClasses.length;
                    return score;
                };
                
                const findRepeatingParent = (element) => {
                    let current = element;
                    let depth = 0;
                    const maxDepth = 5;
                    
                    while (current && current.tagName !== 'BODY' && depth < maxDepth) {
                        const parent = current.parentElement;
                        if (!parent) break;
                        
                        const siblings = Array.from(parent.children);
                        if (siblings.length >= 2) {
                            // Check if siblings are similar to current element
                            const similarityScores = siblings.map(sib => 
                                getSimilarityScore(current, sib)
                            );
                            
                            const avgSimilarity = similarityScores.reduce((a, b) => a + b, 0) 
                                                / similarityScores.length;
                            
                            // If average similarity is high, this is likely a list container
                            if (avgSimilarity >= 2) {
                                // Generate selectors
                                const tag = current.tagName.toLowerCase();
                                const classes = Array.from(current.classList);
                                const significantClasses = classes.filter(c => 
                                    c.length > 3 && !c.match(/^\\d+$/) && !c.startsWith('js-')
                                );
                                
                                let itemSelector = tag;
                                if (significantClasses.length > 0) {
                                    itemSelector += '.' + significantClasses[0];
                                }
                                
                                // Container selector
                                let containerSelector = parent.tagName.toLowerCase();
                                const parentClasses = Array.from(parent.classList);
                                const significantParentClasses = parentClasses.filter(c => 
                                    c.length > 3 && !c.match(/^\\d+$/) && !c.startsWith('js-')
                                );
                                
                                if (significantParentClasses.length > 0) {
                                    containerSelector += '.' + significantParentClasses[0];
                                }
                                
                                return {
                                    container: containerSelector,
                                    item: itemSelector,
                                    count: siblings.length,
                                    parent: parent
                                };
                            }
                        }
                        
                        current = parent;
                        depth++;
                    }
                    
                    return null;
                };
                
                return findRepeatingParent(el);
            }""", element)
            
            if result:
                return (result['container'], result['item'], result['count'])
            
            # Strategy 2: Check for semantic list classes
            parent_classes = element_info.get('parentClasses', [])
            for cls in parent_classes:
                cls_lower = cls.lower()
                for list_class in self._common_list_classes:
                    if list_class in cls_lower:
                        # Found a potential list container
                        container_selector = f".{cls}"
                        items = await page.query_selector_all(f"{container_selector} > *")
                        if len(items) >= 2:
                            # Generate item selector based on the sample element
                            tag = element_info.get('tag', 'div')
                            item_classes = element_info.get('classes', [])
                            significant = [c for c in item_classes if len(c) > 3 and not c.startswith('js-')]
                            item_selector = f"{tag}.{significant[0]}" if significant else tag
                            return (container_selector, item_selector, len(items))
            
            return None
            
        except Exception as e:
            logger.error(f"Error finding repeating parent: {e}")
            return None
    
    async def _determine_pattern_type(self, page: Page, container_selector: str) -> str:
        """Determine the type of list pattern."""
        try:
            container = await page.query_selector(container_selector)
            if not container:
                return 'custom'
            
            tag_name = await page.evaluate("el => el.tagName.toLowerCase()", container)
            
            if tag_name == 'ul' or tag_name == 'ol':
                return 'list'
            elif tag_name == 'table' or tag_name == 'tbody':
                return 'table'
            
            # Check for grid layout
            has_grid = await page.evaluate("""(el) => {
                const style = window.getComputedStyle(el);
                return style.display === 'grid' || style.display === 'inline-grid';
            }""", container)
            
            if has_grid:
                return 'grid'
            
            # Check for flex layout with wrapping
            has_flex_wrap = await page.evaluate("""(el) => {
                const style = window.getComputedStyle(el);
                return style.display === 'flex' && style.flexWrap === 'wrap';
            }""", container)
            
            if has_flex_wrap:
                return 'cards'
            
            return 'custom'
            
        except Exception as e:
            logger.debug(f"Error determining pattern type: {e}")
            return 'custom'
    
    async def _analyze_structure(
        self,
        page: Page,
        sample_element: ElementHandle
    ) -> Dict[str, Any]:
        """Analyze the structure of a sample element."""
        try:
            return await page.evaluate("""(el) => {
                const structure = {
                    tag: el.tagName.toLowerCase(),
                    children: [],
                    hasImage: false,
                    hasLink: false,
                    hasText: false,
                    depth: 0
                };
                
                // Check for common child elements
                const children = Array.from(el.children);
                structure.children = children.map(child => ({
                    tag: child.tagName.toLowerCase(),
                    class: child.className || '',
                    hasText: child.textContent?.trim().length > 0
                }));
                
                // Check for images
                structure.hasImage = el.querySelector('img') !== null;
                
                // Check for links
                structure.hasLink = el.querySelector('a') !== null;
                
                // Check for meaningful text
                structure.hasText = el.textContent?.trim().length > 10;
                
                // Calculate depth
                let current = el;
                while (current.parentElement && current.parentElement.tagName !== 'BODY') {
                    structure.depth++;
                    current = current.parentElement;
                }
                
                return structure;
            }""", sample_element)
        except Exception as e:
            logger.error(f"Error analyzing structure: {e}")
            return {}
    
    def _calculate_confidence(
        self,
        item_count: int,
        element_info: Dict[str, Any],
        sample_structure: Dict[str, Any]
    ) -> float:
        """Calculate confidence score for the detected pattern."""
        confidence = 0.0
        
        # More items = higher confidence (up to a point)
        if item_count >= 10:
            confidence += 0.3
        elif item_count >= 5:
            confidence += 0.2
        elif item_count >= 2:
            confidence += 0.1
        
        # Check for semantic classes
        classes = element_info.get('classes', [])
        for cls in classes:
            cls_lower = cls.lower()
            for item_class in self._common_item_classes:
                if item_class in cls_lower:
                    confidence += 0.2
                    break
        
        # Check structure quality
        if sample_structure.get('hasText'):
            confidence += 0.1
        if sample_structure.get('hasLink'):
            confidence += 0.1
        if sample_structure.get('hasImage'):
            confidence += 0.1
        
        # Consistent structure across items
        children = sample_structure.get('children', [])
        if len(children) > 0:
            confidence += 0.1
        
        return min(confidence, 1.0)
    
    async def _analyze_container(
        self,
        page: Page,
        container: ElementHandle,
        selector: str
    ) -> Optional[ListPattern]:
        """Analyze a potential container for list items."""
        try:
            items = await container.query_selector_all(':scope > *')
            
            if len(items) < 2:
                return None
            
            # Get sample item
            sample_item = items[0]
            
            # Generate item selector
            item_info = await self._get_element_info(page, sample_item)
            tag = item_info.get('tag', 'div')
            classes = item_info.get('classes', [])
            significant = [c for c in classes if len(c) > 3 and not c.startswith('js-')]
            
            item_selector = f"{tag}.{significant[0]}" if significant else tag
            
            # Determine pattern type
            pattern_type = await self._determine_pattern_type(page, selector)
            
            # Analyze structure
            sample_structure = await self._analyze_structure(page, sample_item)
            
            # Calculate confidence
            confidence = self._calculate_confidence(len(items), item_info, sample_structure)
            
            return ListPattern(
                container_selector=selector,
                item_selector=item_selector,
                item_count=len(items),
                confidence=confidence,
                pattern_type=pattern_type,
                sample_structure=sample_structure,
                attributes=item_info.get('attributes', {})
            )
            
        except Exception as e:
            logger.debug(f"Error analyzing container: {e}")
            return None
    
    def _deduplicate_patterns(self, patterns: List[ListPattern]) -> List[ListPattern]:
        """Remove duplicate patterns based on container selector."""
        seen = set()
        unique = []
        
        for pattern in patterns:
            key = pattern.container_selector
            if key not in seen:
                seen.add(key)
                unique.append(pattern)
        
        return unique
    
    async def get_element_context(
        self,
        page: Page,
        element: ElementHandle
    ) -> ElementContext:
        """Get the context of an element within the DOM."""
        try:
            element_info = await self._get_element_info(page, element)
            
            # Check if in repeating structure
            pattern = await self.detect_list_pattern(page, element)
            
            return ElementContext(
                element=element,
                index=0,  # Will be set by caller if needed
                parent_container=None,
                siblings=[],
                selector='',  # Will be set by caller
                is_in_repeating_structure=pattern is not None,
                repeating_parent=pattern.container_selector if pattern else None
            )
        except Exception as e:
            logger.error(f"Error getting element context: {e}")
            return ElementContext(
                element=element,
                index=0,
                parent_container=None,
                siblings=[],
                selector='',
                is_in_repeating_structure=False,
                repeating_parent=None
            )


# Global instance
dom_pattern_detector = DOMPatternDetector()


async def detect_list_pattern(
    page: Page,
    sample_element: ElementHandle
) -> Optional[ListPattern]:
    """Convenience function to detect list pattern."""
    return await dom_pattern_detector.detect_list_pattern(page, sample_element)


async def find_all_list_patterns(page: Page) -> List[ListPattern]:
    """Convenience function to find all list patterns."""
    return await dom_pattern_detector.find_all_list_patterns(page)