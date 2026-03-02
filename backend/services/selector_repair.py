"""
Selector Repair - Self-healing selectors with pattern detection
"""
import logging
import re
from typing import Optional, Dict, Any, List
from playwright.async_api import Page, ElementHandle

logger = logging.getLogger(__name__)


# Global instance for standalone usage
_selector_repair_instance = None


async def repair_and_find(page: Page, selector: str) -> Optional[ElementHandle]:
    """
    Repair a broken selector and find the element.
    
    This is a standalone function that delegates to SelectorRepair.
    
    Args:
        page: Playwright page
        selector: The selector to repair
        
    Returns:
        ElementHandle if found, None otherwise
    """
    global _selector_repair_instance
    if _selector_repair_instance is None:
        _selector_repair_instance = SelectorRepair()
    return await _selector_repair_instance.repair_and_find(page, selector)


class SelectorRepair:
    """
    Repair broken selectors by analyzing page structure and finding alternative selectors.
    """
    
    # Dynamic class patterns to avoid
    DYNAMIC_CLASS_PATTERNS = [
        r'_[a-f0-9]{6,}',  # React/Vue hashed classes
        r'css-[a-z0-9]+',  # Styled-components
        r'jss\d+',          # JSS classes
        r'emotion\d+',      # Emotion CSS
        r'--[a-z0-9-]+',   # CSS variables in classes
    ]
    
    # Common semantic attributes
    SEMANTIC_ATTRS = [
        'data-testid',
        'data-test',
        'data-cy',
        'data-qa',
        'data-id',
        'id',
        'name',
        'aria-label',
        'aria-labelledby',
        'role',
    ]
    
    async def repair_and_find(
        self, 
        page: Page, 
        selector: str
    ) -> Optional[ElementHandle]:
        """
        Try to repair a broken selector and find the element.
        
        Strategies:
        1. Remove dynamic class parts
        2. Find element by semantic attributes
        3. Find by text content
        4. Find by position/structure
        """
        try:
            # Strategy 1: Try the original selector first
            element = await page.query_selector(selector)
            if element:
                return element
            
            # Strategy 2: Clean dynamic classes
            cleaned_selector = self._clean_dynamic_classes(selector)
            if cleaned_selector != selector:
                element = await page.query_selector(cleaned_selector)
                if element:
                    logger.info(f"Repaired selector: {selector} -> {cleaned_selector}")
                    return element
            
            # Strategy 3: Extract semantic identifier
            semantic = self._extract_semantic(selector)
            if semantic:
                element = await page.query_selector(semantic)
                if element:
                    logger.info(f"Using semantic selector: {semantic}")
                    return element
            
            # Strategy 4: Try partial class matches
            partial = self._make_partial_class_match(selector)
            if partial:
                element = await page.query_selector(partial)
                if element:
                    logger.info(f"Using partial selector: {partial}")
                    return element
            
            return None
            
        except Exception as e:
            logger.debug(f"Selector repair failed: {e}")
            return None
    
    def _clean_dynamic_classes(self, selector: str) -> str:
        """Remove dynamic/hashed class parts from selector"""
        cleaned = selector
        
        for pattern in self.DYNAMIC_CLASS_PATTERNS:
            # Replace matches with wildcard
            cleaned = re.sub(pattern, '*', cleaned)
        
        # Clean up resulting selector
        cleaned = re.sub(r'\*+', '*', cleaned)
        cleaned = re.sub(r'\s+', ' ', cleaned).strip()
        
        return cleaned if cleaned else selector
    
    def _extract_semantic(self, selector: str) -> Optional[str]:
        """Extract semantic identifier from selector"""
        # Check for data attributes
        match = re.search(r'\[data-([^=]+)="([^"]+)"\]', selector)
        if match:
            attr, value = match.groups()
            return f'[data-{attr}="{value}"]'
        
        # Check for ID
        match = re.search(r'#([a-zA-Z][a-zA-Z0-9_-]*)', selector)
        if match:
            return f'#{match.group(1)}'
        
        # Check for name attribute
        match = re.search(r'\[name="([^"]+)"\]', selector)
        if match:
            return f'[name="{match.group(1)}"]'
        
        return None
    
    def _make_partial_class_match(self, selector: str) -> Optional[str]:
        """Make partial class match by extracting stable class parts"""
        # Extract classes
        classes = re.findall(r'\.([a-zA-Z][a-zA-Z0-9_-]*)', selector)
        
        if not classes:
            return None
        
        # Find longest/most semantic class
        stable_classes = [c for c in classes if not re.search(self.DYNAMIC_CLASS_PATTERNS[0], c)]
        
        if stable_classes:
            return '.' + '.'.join(stable_classes[:2])
        
        # Use first class if no stable ones
        return '.' + classes[0]
    
    async def find_alternatives(
        self, 
        page: Page, 
        selector: str,
        limit: int = 5
    ) -> List[Dict[str, str]]:
        """
        Find alternative selectors for an element.
        Returns list of {selector, type, confidence}
        """
        alternatives = []
        
        try:
            element = await page.query_selector(selector)
            if not element:
                return alternatives
            
            # Get element info
            tag = await element.evaluate_handle('el => el.tagName')
            tag = tag.lower() if tag else 'div'
            
            # Try ID
            element_id = await element.get_attribute('id')
            if element_id:
                alternatives.append({
                    'selector': f'#{element_id}',
                    'type': 'id',
                    'confidence': 1.0
                })
            
            # Try data attributes
            for attr in ['data-testid', 'data-id', 'data-cy', 'data-test']:
                value = await element.get_attribute(attr)
                if value:
                    alternatives.append({
                        'selector': f'[{attr}="{value}"]',
                        'type': 'data-attr',
                        'confidence': 0.95
                    })
                    break
            
            # Try semantic classes
            classes = await element.get_attribute('class')
            if classes:
                class_list = classes.split()[:3]  # Take first 3
                for cls in class_list:
                    if not re.search(self.DYNAMIC_CLASS_PATTERNS[0], cls):
                        alternatives.append({
                            'selector': f'{tag}.{cls}',
                            'type': 'class',
                            'confidence': 0.8
                        })
                        break
            
            # Try name attribute
            name = await element.get_attribute('name')
            if name:
                alternatives.append({
                    'selector': f'{tag}[name="{name}"]',
                    'type': 'name',
                    'confidence': 0.9
                })
            
            # Try text content (for buttons/links)
            text = await element.inner_text()
            if text and len(text.strip()) < 50:
                alternatives.append({
                    'selector': f'{tag}:has-text("{text.strip()[:30]}")',
                    'type': 'text',
                    'confidence': 0.7
                })
            
            # Sort by confidence
            alternatives.sort(key=lambda x: x['confidence'], reverse=True)
            
        except Exception as e:
            logger.debug(f"Find alternatives failed: {e}")
        
        return alternatives[:limit]
