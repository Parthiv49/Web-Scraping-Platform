"""
Selector Generalizer Module
===========================
Converts specific element selectors into generalized selectors
that can match all similar items in a list.

Key Features:
- Converts index-based selectors to pattern-based selectors
- Generates relative selectors within list items
- Handles XPath and CSS selectors
- Maintains selector stability and uniqueness
"""

import re
import logging
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass
from playwright.async_api import Page, ElementHandle

logger = logging.getLogger(__name__)


@dataclass
class GeneralizedSelector:
    """Represents a generalized selector for list items."""
    original_selector: str
    generalized_selector: str
    selector_type: str  # 'xpath' or 'css'
    item_relative_selector: str
    container_selector: str
    confidence: float
    is_reliable: bool


class SelectorGeneralizer:
    """
    Generalizes selectors to work with all items in a list.
    
    Usage:
        generalizer = SelectorGeneralizer()
        result = await generalizer.generalize_selector(
            page, 
            selector="//div[@class='item'][3]//span[@class='title']",
            container_selector="//div[@class='list']"
        )
        print(result.generalized_selector)  # "//div[@class='item']//span[@class='title']"
    """
    
    def __init__(self):
        self._index_patterns = [
            r'\[(\d+)\]',  # [1], [2], etc.
            r':nth-child\((\d+)\)',
            r':nth-of-type\((\d+)\)',
            r':eq\((\d+)\)',
        ]
    
    async def generalize_selector(
        self,
        page: Page,
        selector: str,
        container_selector: str,
        sample_element: Optional[ElementHandle] = None
    ) -> GeneralizedSelector:
        """
        Convert a specific selector to a generalized one.
        
        Args:
            page: Playwright page
            selector: The original specific selector
            container_selector: The container holding list items
            sample_element: Optional sample element for analysis
            
        Returns:
            GeneralizedSelector with the generalized pattern
        """
        try:
            # Determine selector type
            selector_type = 'xpath' if self._is_xpath(selector) else 'css'
            
            # Remove index-based selectors
            generalized = self._remove_index_selectors(selector, selector_type)
            
            # Generate item-relative selector
            item_relative = await self._make_item_relative(
                page, selector, container_selector, selector_type
            )
            
            # Calculate confidence
            confidence = self._calculate_confidence(selector, generalized, item_relative)
            
            # Check reliability
            is_reliable = confidence >= 0.6 and item_relative is not None
            
            return GeneralizedSelector(
                original_selector=selector,
                generalized_selector=generalized,
                selector_type=selector_type,
                item_relative_selector=item_relative or generalized,
                container_selector=container_selector,
                confidence=confidence,
                is_reliable=is_reliable
            )
            
        except Exception as e:
            logger.error(f"Error generalizing selector: {e}")
            return GeneralizedSelector(
                original_selector=selector,
                generalized_selector=selector,
                selector_type='xpath' if self._is_xpath(selector) else 'css',
                item_relative_selector=selector,
                container_selector=container_selector,
                confidence=0.0,
                is_reliable=False
            )
    
    def _is_xpath(self, selector: str) -> bool:
        """Check if selector is XPath."""
        return (
            selector.startswith('/') or
            selector.startswith('(') or
            'contains(' in selector or
            'text()' in selector or
            '::' in selector or
            selector.startswith('//')
        )
    
    def _remove_index_selectors(self, selector: str, selector_type: str) -> str:
        """Remove index-based selectors to create a pattern."""
        if selector_type == 'xpath':
            # Remove [1], [2], etc. but keep attribute selectors like [@class='item']
            # Pattern: match [number] but not [@...]
            generalized = re.sub(r'\[(\d+)\]', '', selector)
            # Clean up double slashes
            generalized = re.sub(r'/+', '/', generalized)
            return generalized
        else:
            # CSS: Remove :nth-child(), :nth-of-type(), :eq()
            generalized = selector
            for pattern in [r':nth-child\(\d+\)', r':nth-of-type\(\d+\)', r':eq\(\d+\)']:
                generalized = re.sub(pattern, '', generalized)
            return generalized
    
    async def _make_item_relative(
        self,
        page: Page,
        selector: str,
        container_selector: str,
        selector_type: str
    ) -> Optional[str]:
        """
        Create a selector that is relative to a list item.
        
        This converts a global selector like:
            //div[@class='list']/div[3]//span[@class='title']
        To an item-relative selector like:
            .//span[@class='title']
        """
        try:
            if selector_type == 'xpath':
                return self._make_xpath_relative(selector, container_selector)
            else:
                return await self._make_css_relative(page, selector, container_selector)
        except Exception as e:
            logger.debug(f"Error making selector relative: {e}")
            return None
    
    def _make_xpath_relative(
        self,
        selector: str,
        container_selector: str
    ) -> str:
        """Convert XPath to item-relative."""
        # Find the part after the container and item index
        # Example: //div[@class='list']/div[3]//span[@class='title']
        # Should become: .//span[@class='title']
        
        # Remove container prefix if present
        relative = selector
        if container_selector in selector:
            relative = selector.split(container_selector)[-1]
        
        # Remove item index patterns like /div[3]
        relative = re.sub(r'/\w+\[\d+\]', '', relative)
        
        # Ensure it starts with .// for relative XPath
        if not relative.startswith('.'):
            if relative.startswith('/'):
                relative = '.' + relative
            else:
                relative = './/' + relative.lstrip('/')
        
        return relative
    
    async def _make_css_relative(
        self,
        page: Page,
        selector: str,
        container_selector: str
    ) -> Optional[str]:
        """Convert CSS to item-relative."""
        try:
            # For CSS, we need to find the element and determine its path within an item
            element = await page.query_selector(selector)
            if not element:
                return None
            
            # Get the element's classes and attributes
            element_info = await page.evaluate("""(el) => {
                const tag = el.tagName.toLowerCase();
                const classes = Array.from(el.classList).filter(c => 
                    c.length > 3 && !c.startsWith('js-') && !/^\\d+$/.test(c)
                );
                return { tag, classes };
            }""", element)
            
            # Build a simple relative selector
            tag = element_info['tag']
            classes = element_info['classes']
            
            if classes:
                return f"{tag}.{classes[0]}"
            return tag
            
        except Exception as e:
            logger.debug(f"Error making CSS relative: {e}")
            return None
    
    def _calculate_confidence(
        self,
        original: str,
        generalized: str,
        item_relative: Optional[str]
    ) -> float:
        """Calculate confidence in the generalization."""
        confidence = 0.5
        
        # If we successfully created an item-relative selector
        if item_relative and item_relative != original:
            confidence += 0.3
        
        # If generalized is different from original (meaning we removed indices)
        if generalized != original:
            confidence += 0.2
        
        # Check for stability indicators
        if any(indicator in generalized.lower() for indicator in [
            'class=', 'id=', 'data-', 'name='
        ]):
            confidence += 0.1
        
        return min(confidence, 1.0)
    
    async def generalize_for_all_items(
        self,
        page: Page,
        selectors: List[str],
        container_selector: str
    ) -> List[GeneralizedSelector]:
        """
        Generalize multiple selectors for use with all items.
        
        Args:
            page: Playwright page
            selectors: List of original selectors
            container_selector: Container holding list items
            
        Returns:
            List of GeneralizedSelector objects
        """
        results = []
        
        for selector in selectors:
            try:
                generalized = await self.generalize_selector(
                    page, selector, container_selector
                )
                results.append(generalized)
            except Exception as e:
                logger.error(f"Error generalizing selector {selector}: {e}")
                # Add fallback
                results.append(GeneralizedSelector(
                    original_selector=selector,
                    generalized_selector=selector,
                    selector_type='xpath' if self._is_xpath(selector) else 'css',
                    item_relative_selector=selector,
                    container_selector=container_selector,
                    confidence=0.0,
                    is_reliable=False
                ))
        
        return results
    
    def create_container_relative_selector(
        self,
        selector: str,
        container_selector: str
    ) -> str:
        """
        Create a selector that is relative to the container.
        
        Example:
            selector: //div[@class='item'][3]//span[@class='title']
            container: //div[@class='list']
            result: .//div[@class='item']//span[@class='title']
        """
        if self._is_xpath(selector):
            # Remove container prefix and add relative prefix
            relative = selector
            if container_selector in selector:
                relative = selector.split(container_selector)[-1]
            
            # Remove indices
            relative = re.sub(r'\[(\d+)\]', '', relative)
            
            # Ensure relative format
            if not relative.startswith('.'):
                relative = '.' + relative
            
            return relative
        else:
            # For CSS, just return the selector (it's already relative to document)
            return selector
    
    async def validate_generalized_selector(
        self,
        page: Page,
        generalized: GeneralizedSelector,
        expected_item_count: int
    ) -> bool:
        """
        Validate that a generalized selector works across all items.
        
        Args:
            page: Playwright page
            generalized: The generalized selector to validate
            expected_item_count: Expected number of items
            
        Returns:
            True if validation passes
        """
        try:
            # Get all items using container selector
            items = await page.query_selector_all(generalized.container_selector)
            
            if len(items) != expected_item_count:
                logger.warning(
                    f"Item count mismatch: expected {expected_item_count}, "
                    f"found {len(items)}"
                )
                return False
            
            # Test the item-relative selector on each item
            success_count = 0
            for item in items:
                try:
                    if generalized.selector_type == 'xpath':
                        # For XPath, evaluate within the item context
                        found = await item.evaluate("""(el, xpath) => {
                            const result = document.evaluate(
                                xpath, el, null, 
                                XPathResult.FIRST_ORDERED_NODE_TYPE, null
                            );
                            return result.singleNodeValue !== null;
                        }""", generalized.item_relative_selector)
                    else:
                        # For CSS, use query_selector
                        found = await item.query_selector(
                            generalized.item_relative_selector
                        ) is not None
                    
                    if found:
                        success_count += 1
                except Exception as e:
                    logger.debug(f"Error validating on item: {e}")
            
            # Success rate should be high
            success_rate = success_count / len(items) if items else 0
            return success_rate >= 0.8
            
        except Exception as e:
            logger.error(f"Error validating generalized selector: {e}")
            return False


# Global instance
selector_generalizer = SelectorGeneralizer()


async def generalize_selector(
    page: Page,
    selector: str,
    container_selector: str
) -> GeneralizedSelector:
    """Convenience function to generalize a selector."""
    return await selector_generalizer.generalize_selector(
        page, selector, container_selector
    )


def remove_index_selectors(selector: str, selector_type: str = 'xpath') -> str:
    """Convenience function to remove index selectors."""
    return selector_generalizer._remove_index_selectors(selector, selector_type)