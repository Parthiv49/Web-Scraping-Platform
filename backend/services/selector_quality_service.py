"""
Enhanced Selector Quality Service
Provides multi-selector generation with quality ratings and real-time validation
"""

import re
import time
from typing import Dict, List, Optional, Tuple, Any
from dataclasses import dataclass
from enum import Enum
import asyncio
from playwright.async_api import async_playwright, Page, ElementHandle

# ── JSX / CSS-in-JS hash detection ────────────────────────────────────────────
# JSX hash classes like "jsx-7d50d902aa5d106a" are build-time generated and
# change between deployments. Selectors containing them will silently break.
JSX_HASH_PATTERN = re.compile(r'\bjsx-[a-f0-9]{8,}\b', re.IGNORECASE)
CSSMODULE_HASH_PATTERN = re.compile(r'\b[A-Za-z_-]+__[A-Za-z_-]+___[a-zA-Z0-9]{4,}\b')

def is_selector_fragile(selector: str) -> bool:
    """Return True if the selector contains unstable JSX/CSS-module hashes."""
    return bool(JSX_HASH_PATTERN.search(selector) or CSSMODULE_HASH_PATTERN.search(selector))

def upgrade_fragile_selector(selector: str, element_context: dict = None) -> Optional[str]:
    """
    Try to produce a stable alternative for a JSX-hash selector.

    Strategies (applied in order):
      1. If it's a phone link (href contains 'tel:') → use //a[contains(@href,'tel:')]
      2. If href contains 'mailto:'                  → use //a[contains(@href,'mailto:')]
      3. If the element has a non-hash semantic class  → use that class
      4. Return None (caller should warn the user)
    """
    ctx = element_context or {}
    tag = ctx.get("tag", "a")
    href = ctx.get("href", "")
    classes: list = ctx.get("classes", [])

    if "tel:" in href:
        return "//a[contains(@href,'tel:')]"
    if "mailto:" in href:
        return "//a[contains(@href,'mailto:')]"

    # Try to find a stable non-hash class on the element
    stable = [
        c for c in classes
        if not JSX_HASH_PATTERN.search(c)
        and not re.match(r'^[a-f0-9]{6,}$', c)
        and len(c) > 2
    ]
    if stable:
        return f"//{tag}[contains(@class,'{stable[0]}')]"

    return None  # No upgrade possible – caller must warn user


def auto_repair_generic_selector(selector: str, page_match_count: int, container_count: int) -> Optional[str]:
    """
    If a selector matches far more elements than there are containers,
    it's probably too generic. Try to tighten it.

    Repair strategies (applied in order):
    1. If matches > 2× container_count: attempt to add [1] positional guard (last resort)
    2. If selector is //tag with no class: cannot repair — return None to force user re-selection

    Returns a repaired selector string, or None if no repair is possible.
    """
    if page_match_count <= container_count * 2:
        return selector  # Not too generic, keep as-is

    # Try: if it's a simple tag-only XPath (e.g. //span), we cannot repair meaningfully
    if re.match(r'^//[a-z]+$', selector):
        return None  # Too generic, user must reselect

    # Try: strip extra whitespace, it won't help but normalise
    return selector.strip() or None


def selector_is_too_generic(selector: str, match_count: int, container_count: int) -> bool:
    """Return True if selector matches far more elements than expected containers."""
    if container_count == 0:
        return False
    return match_count > max(container_count * 3, 20)

class SelectorStability(Enum):
    STABLE = "stable"
    MODERATE = "moderate" 
    BRITTLE = "brittle"
    UNKNOWN = "unknown"

@dataclass
class SelectorOption:
    """Represents a single selector option with quality metrics"""
    selector: str
    selector_type: str  # xpath
    stability: SelectorStability
    confidence: float  # 0.0 to 1.0
    description: str
    element_count: int = 0
    unique_match: bool = False

class SelectorQualityService:
    """Service for generating and validating multiple selector options with quality ratings"""
    
    def __init__(self):
        self._browser = None
        self._playwright = None

    async def _get_browser(self):
        """Get or create browser instance"""
        if not self._playwright:
            self._playwright = await async_playwright().start()
        if not self._browser:
            self._browser = await self._playwright.chromium.launch(headless=True)
        return self._browser

    async def generate_selector_options(
        self, 
        page: Page, 
        element: ElementHandle,
        context_elements: List[ElementHandle] = None
    ) -> List[SelectorOption]:
        """
        Generate multiple XPath selector options with quality ratings
        Returns 3-5 different XPath selector approaches ranked by stability
        """
        options = []
        
        # Get element info
        element_info = await self._get_element_info(page, element)
        
        # 1. XPath with ID (highest stability)
        if element_info.get('id') and not self._is_generated_id(element_info['id']):
            xpath_selector = f"//*[@id='{element_info['id']}']"
            stability, confidence = self._assess_id_stability(element_info['id'])
            options.append(SelectorOption(
                selector=xpath_selector,
                selector_type="xpath",
                stability=stability,
                confidence=confidence,
                description=f"XPath ID selector: //*[@id='{element_info['id']}']",
                unique_match=True
            ))

        # 2. XPath with data attributes (high stability)
        data_selectors = self._generate_xpath_data_attribute_selectors(element_info)
        options.extend(data_selectors)

        # 3. XPath with semantic classes (moderate stability)
        class_selectors = self._generate_xpath_semantic_class_selectors(element_info)
        options.extend(class_selectors)

        # 4. XPath with multiple attributes (good stability)
        multi_attr_selectors = await self._generate_xpath_multi_attribute_selectors(page, element, element_info)
        options.extend(multi_attr_selectors)

        # 5. XPath with text content (contextual)
        text_selectors = await self._generate_xpath_with_text(page, element, element_info)
        options.extend(text_selectors)

        # 6. XPath with position and context (fallback)
        position_selectors = await self._generate_xpath_position_selectors(page, element, element_info)
        options.extend(position_selectors)

        # 7. Composite XPath selectors (context-aware)
        if context_elements:
            composite_selectors = await self._generate_xpath_composite_selectors(
                page, element, context_elements, element_info
            )
            options.extend(composite_selectors)

        # Remove duplicates and sort by quality
        options = self._deduplicate_selectors(options)
        options = sorted(options, key=lambda x: (x.confidence, x.stability.value), reverse=True)
        
        # Limit to top 5 options
        return options[:5]

    async def _get_element_info(self, page: Page, element: ElementHandle) -> Dict[str, Any]:
        """Extract comprehensive element information"""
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
                    text: el.textContent?.trim().substring(0, 100) || '',
                    innerHTML: el.innerHTML?.substring(0, 200) || '',
                    position: {
                        top: rect.top,
                        left: rect.left,
                        width: rect.width,
                        height: rect.height
                    },
                    parentTag: el.parentElement?.tagName.toLowerCase() || '',
                    parentClasses: el.parentElement?.className?.split(' ').filter(c => c) || [],
                    siblings: Array.from(el.parentElement?.children || []).length,
                    children: el.children.length
                };
            }""", element)
            
            return info
        except Exception as e:
            print(f"Error getting element info: {e}")
            return {}

    def _is_generated_id(self, id_value: str) -> bool:
        """Check if ID appears to be auto-generated"""
        if not id_value:
            return False
        
        # Common patterns for generated IDs
        patterns = [
            r'^[a-f0-9]{8,}$',  # Hex hashes
            r'^[0-9]{6,}$',     # Numeric IDs
            r'^[a-z]{1,2}[0-9]{4,}$',  # Short prefix + numbers
            r'^css-[a-z0-9]+$',  # CSS-in-JS
            r'^_[a-f0-9]+$',    # Framework prefixes
        ]
        
        for pattern in patterns:
            if re.match(pattern, id_value, re.IGNORECASE):
                return True
        return False

    def _assess_id_stability(self, id_value: str) -> Tuple[SelectorStability, float]:
        """Assess stability of ID-based selector"""
        if not id_value or self._is_generated_id(id_value):
            return SelectorStability.BRITTLE, 0.3
        
        # Semantic IDs are more stable
        semantic_patterns = [
            r'^(header|footer|nav|main|content|sidebar)',
            r'^(product|item|card|list)',
            r'^(title|name|description|content)',
            r'^(button|link|form|input)',
        ]
        
        for pattern in semantic_patterns:
            if re.search(pattern, id_value, re.IGNORECASE):
                return SelectorStability.STABLE, 0.9
        
        return SelectorStability.MODERATE, 0.7

    def _generate_xpath_data_attribute_selectors(self, element_info: Dict) -> List[SelectorOption]:
        """Generate XPath selectors based on data attributes"""
        options = []
        attributes = element_info.get('attributes', {})
        
        # Priority data attributes
        priority_attrs = [
            'data-testid', 'data-test-id', 'data-cy', 'data-qa',
            'data-component', 'data-element', 'data-role'
        ]
        
        for attr in priority_attrs:
            if attr in attributes and attributes[attr]:
                value = attributes[attr]
                if len(value) < 50 and not self._is_generated_value(value):
                    # XPath format for data attributes
                    safe_value = value.replace("'", "\\'")
                    xpath_selector = f"//*[@{attr}='{safe_value}']"
                    stability, confidence = self._assess_data_attr_stability(attr, value)
                    options.append(SelectorOption(
                        selector=xpath_selector,
                        selector_type="xpath",
                        stability=stability,
                        confidence=confidence,
                        description=f"XPath data attribute: @*{attr}='{value}'"
                    ))
        
        return options

    def _assess_data_attr_stability(self, attr_name: str, attr_value: str) -> Tuple[SelectorStability, float]:
        """Assess stability of data attribute selector"""
        # Test ID patterns are very stable
        if attr_name in ['data-testid', 'data-test-id']:
            return SelectorStability.STABLE, 0.9
        
        # Generated values are brittle
        if self._is_generated_value(attr_value):
            return SelectorStability.BRITTLE, 0.3
        
        # Semantic values are stable
        semantic_keywords = ['button', 'link', 'form', 'input', 'title', 'content']
        if any(keyword in attr_value.lower() for keyword in semantic_keywords):
            return SelectorStability.STABLE, 0.8
        
        return SelectorStability.MODERATE, 0.6

    def _is_generated_value(self, value: str) -> bool:
        """Check if attribute value appears auto-generated"""
        if not value:
            return False
        
        patterns = [
            r'^[a-f0-9]{8,}$',  # Hex
            r'^[0-9]{6,}$',     # Numbers
            r'^[a-z]{1,2}[0-9]{4,}$',
            r'^[A-Z][a-zA-Z0-9]*Id$',  # PascalCase IDs
        ]
        
        for pattern in patterns:
            if re.match(pattern, value, re.IGNORECASE):
                return True
        return False


    async def _generate_xpath_selectors(
        self, 
        page: Page, 
        element: ElementHandle, 
        element_info: Dict
    ) -> List[SelectorOption]:
        """Generate XPath selector options"""
        options = []
        
        try:
            # 1. Simple XPath by tag and position
            xpath_simple = await self._generate_simple_xpath(page, element, element_info)
            if xpath_simple:
                options.append(SelectorOption(
                    selector=xpath_simple,
                    selector_type="xpath",
                    stability=SelectorStability.BRITTLE,
                    confidence=0.4,
                    description="Simple XPath by position"
                ))
            
            # 2. XPath with attributes
            xpath_with_attrs = await self._generate_xpath_with_attributes(page, element, element_info)
            if xpath_with_attrs:
                options.append(SelectorOption(
                    selector=xpath_with_attrs,
                    selector_type="xpath", 
                    stability=SelectorStability.MODERATE,
                    confidence=0.6,
                    description="XPath with attributes"
                ))
            
            # 3. XPath with text content
            xpath_with_text = await self._generate_xpath_with_text(page, element, element_info)
            if xpath_with_text:
                options.append(SelectorOption(
                    selector=xpath_with_text,
                    selector_type="xpath",
                    stability=SelectorStability.BRITTLE,
                    confidence=0.3,
                    description="XPath with text content"
                ))
                
        except Exception as e:
            print(f"Error generating XPath selectors: {e}")
        
        return options

    async def _generate_simple_xpath(
        self, 
        page: Page, 
        element: ElementHandle, 
        element_info: Dict
    ) -> Optional[str]:
        """Generate simple XPath based on tag and position"""
        try:
            tag = element_info.get('tag', '')
            if not tag:
                return None
            
            # Get position among siblings
            position = await page.evaluate("""(el) => {
                let index = 1;
                let sibling = el.previousElementSibling;
                while (sibling) {
                    if (sibling.tagName === el.tagName) index++;
                    sibling = sibling.previousElementSibling;
                }
                return index;
            }""", element)
            
            if position == 1:
                return f"//{tag}"
            else:
                return f"//{tag}[{position}]"
                
        except Exception:
            return None

    async def _generate_xpath_with_attributes(
        self, 
        page: Page, 
        element: ElementHandle, 
        element_info: Dict
    ) -> Optional[str]:
        """Generate XPath with stable attributes"""
        try:
            tag = element_info.get('tag', '')
            if not tag:
                return None
            
            attributes = element_info.get('attributes', {})
            stable_attrs = []
            
            # Look for stable attributes
            for attr in ['id', 'data-testid', 'data-test-id', 'class']:
                if attr in attributes and attributes[attr]:
                    if attr == 'id' and not self._is_generated_id(attributes[attr]):
                        stable_attrs.append(f"@{attr}='{attributes[attr]}'")
                    elif attr.startswith('data-') and not self._is_generated_value(attributes[attr]):
                        stable_attrs.append(f"@{attr}='{attributes[attr]}'")
                    elif attr == 'class':
                        semantic_classes = [c for c in attributes[attr].split() if self._is_semantic_class(c)]
                        if semantic_classes:
                            stable_attrs.append(f"contains(@class, '{semantic_classes[0]}')")
            
            if stable_attrs:
                attrs_str = ' and '.join(stable_attrs)
                return f"//{tag}[{attrs_str}]"
                
        except Exception:
            pass
        
        return None

    def _generate_xpath_semantic_class_selectors(self, element_info: Dict) -> List[SelectorOption]:
        """Generate XPath selectors based on semantic CSS classes"""
        options = []
        classes = element_info.get('classes', [])
        
        # Filter for semantic classes
        semantic_classes = []
        for cls in classes:
            if self._is_semantic_class(cls) and not self._is_framework_class(cls):
                semantic_classes.append(cls)
        
        if semantic_classes:
            # Single semantic class XPath
            best_class = semantic_classes[0]
            xpath_selector = f"//*[contains(@class, '{best_class}')]"
            options.append(SelectorOption(
                selector=xpath_selector,
                selector_type="xpath",
                stability=SelectorStability.MODERATE,
                confidence=0.7,
                description=f"XPath semantic class: contains(@class, '{best_class}')"
            ))
            
            # Combined classes XPath if multiple semantic classes exist
            if len(semantic_classes) > 1:
                combined_conditions = " and ".join([f"contains(@class, '{cls}')" for cls in semantic_classes[:3]])
                xpath_combined = f"//*[{combined_conditions}]"
                options.append(SelectorOption(
                    selector=xpath_combined,
                    selector_type="xpath",
                    stability=SelectorStability.MODERATE,
                    confidence=0.8,
                    description=f"XPath combined semantic classes: {len(semantic_classes[:3])} classes"
                ))
        
        return options

    async def _generate_xpath_multi_attribute_selectors(
        self, 
        page: Page, 
        element: ElementHandle, 
        element_info: Dict
    ) -> List[SelectorOption]:
        """Generate XPath selectors with multiple attributes for higher specificity"""
        options = []
        attributes = element_info.get('attributes', {})
        tag = element_info.get('tag', '')
        
        if not tag:
            return options
        
        # Build attribute conditions
        attr_conditions = []
        
        # ID attribute (highest priority)
        if 'id' in attributes and attributes['id'] and not self._is_generated_id(attributes['id']):
            attr_conditions.append(f"@id='{attributes['id']}'")
        
        # Data attributes (high priority)
        data_attrs = ['data-testid', 'data-test-id', 'data-cy', 'data-qa']
        for attr in data_attrs:
            if attr in attributes and attributes[attr] and not self._is_generated_value(attributes[attr]):
                safe_value = attributes[attr].replace("'", "\\'")
                attr_conditions.append(f"@{attr}='{safe_value}'")
        
        # Semantic classes (moderate priority)
        semantic_classes = [c for c in element_info.get('classes', []) if self._is_semantic_class(c)]
        if semantic_classes:
            attr_conditions.append(f"contains(@class, '{semantic_classes[0]}')")
        
        # Generate multi-attribute selectors
        if len(attr_conditions) >= 2:
            # Two attributes
            xpath_2_attrs = f"//{tag}[{attr_conditions[0]} and {attr_conditions[1]}]"
            options.append(SelectorOption(
                selector=xpath_2_attrs,
                selector_type="xpath",
                stability=SelectorStability.STABLE,
                confidence=0.85,
                description=f"XPath with 2 attributes: {tag} + {attr_conditions[0].split('=')[0]} + {attr_conditions[1].split('=')[0]}"
            ))
        
        if len(attr_conditions) >= 3:
            # Three attributes
            xpath_3_attrs = f"//{tag}[{attr_conditions[0]} and {attr_conditions[1]} and {attr_conditions[2]}]"
            options.append(SelectorOption(
                selector=xpath_3_attrs,
                selector_type="xpath",
                stability=SelectorStability.STABLE,
                confidence=0.9,
                description=f"XPath with 3 attributes: {tag} + 3 attributes"
            ))
        
        return options

    async def _generate_xpath_position_selectors(
        self, 
        page: Page, 
        element: ElementHandle, 
        element_info: Dict
    ) -> List[SelectorOption]:
        """Generate XPath selectors based on position and context"""
        options = []
        
        try:
            tag = element_info.get('tag', '')
            if not tag:
                return options
            
            # Get position among siblings
            position = await page.evaluate("""(el) => {
                let index = 1;
                let sibling = el.previousElementSibling;
                while (sibling) {
                    if (sibling.tagName === el.tagName) index++;
                    sibling = sibling.previousElementSibling;
                }
                return index;
            }""", element)
            
            # Simple position-based XPath
            if position:
                xpath_position = f"//{tag}[{position}]"
                options.append(SelectorOption(
                    selector=xpath_position,
                    selector_type="xpath",
                    stability=SelectorStability.BRITTLE,
                    confidence=0.4,
                    description=f"XPath position-based: {tag}[{position}]"
                ))
            
            # Parent context with position
            parent_tag = element_info.get('parentTag', '')
            if parent_tag:
                xpath_parent_position = f"//{parent_tag}//{tag}[{position}]"
                options.append(SelectorOption(
                    selector=xpath_parent_position,
                    selector_type="xpath",
                    stability=SelectorStability.BRITTLE,
                    confidence=0.5,
                    description=f"XPath parent context: {parent_tag}//{tag}[{position}]"
                ))
            
        except Exception as e:
            print(f"Error generating position selectors: {e}")
        
        return options

    async def _generate_xpath_composite_selectors(
        self, 
        page: Page, 
        element: ElementHandle, 
        context_elements: List[ElementHandle],
        element_info: Dict
    ) -> List[SelectorOption]:
        """Generate composite XPath selectors using context with PRECISE paths"""
        options = []
        
        try:
            # Get path relative to nearest stable parent
            relative_info = await self._get_relative_path_to_stable_parent(page, element)
            
            if relative_info:
                parent_selector = relative_info['parent_selector']
                relative_path = relative_info['relative_path']
                
                # Combine them
                # If relative path is empty, it means the element itself is the stable parent
                if not relative_path:
                    full_selector = parent_selector
                else:
                    full_selector = f"{parent_selector}{relative_path}"
                
                options.append(SelectorOption(
                    selector=full_selector,
                    selector_type="xpath",
                    stability=relative_info['stability'],
                    confidence=relative_info['confidence'], # High confidence as it's precise
                    description=f"Precise relative path: {full_selector}",
                    unique_match=True
                ))

            # Fallback to old looser specific parent if needed (but less preferred)
             
        except Exception as e:
            print(f"Error generating composite XPath selectors: {e}")
        
        return options

    async def _get_relative_path_to_stable_parent(self, page: Page, element: ElementHandle) -> Optional[Dict]:
        """Calculate precise XPath relative to the nearest stable parent"""
        try:
            result = await page.evaluate("""(el) => {
                // Helper to get element index
                function getIndex(e) {
                    let index = 1;
                    let sibling = e.previousElementSibling;
                    while (sibling) {
                        if (sibling.tagName === e.tagName) index++;
                        sibling = sibling.previousElementSibling;
                    }
                    return index;
                }

                let current = el;
                let path = [];
                let parent = el.parentElement;
                let foundStable = false;
                let stableSelector = "";
                let stability = "brittle";
                let confidence = 0.5;

                // Traverse up to find stable parent
                while (parent && parent.tagName !== 'BODY') {
                    const tag = current.tagName.toLowerCase();
                    const idx = getIndex(current);
                    const pathSegment = `/${tag}[${idx}]`;
                    path.unshift(pathSegment);

                    // Check if parent is stable
                    // 1. ID
                    if (parent.id && !/^[0-9]+$/.test(parent.id) && parent.id.length > 2) {
                        stableSelector = `//*[@id='${parent.id}']`;
                        foundStable = true;
                        stability = "stable";
                        confidence = 0.95;
                        break;
                    }
                    
                    // 2. Semantic Class (simplified check)
                    if (parent.className) {
                         const classes = parent.className.split(' ');
                         for (const cls of classes) {
                             if (['main', 'header', 'content', 'container', 'wrapper', 'list', 'grid', 'item'].some(k => cls.includes(k))) {
                                 stableSelector = `//*[contains(@class, '${cls}')]`;
                                 foundStable = true;
                                 stability = "moderate";
                                 confidence = 0.75;
                                 break;
                             }
                         }
                         if (foundStable) break;
                    }

                    current = parent;
                    parent = parent.parentElement;
                }

                if (foundStable) {
                    return {
                        parent_selector: stableSelector,
                        relative_path: path.join(''),
                        stability: stability,
                        confidence: confidence
                    };
                }
                
                // If no stable parent found, fall back to body
                return null;
            }""", element)
            
            return result
            
        except Exception as e:
             print(f"Error calculating relative path: {e}")
             return None

    async def _generate_xpath_with_text(
        self, 
        page: Page, 
        element: ElementHandle, 
        element_info: Dict
    ) -> Optional[str]:
        """Generate XPath with text content (brittle but sometimes necessary)"""
        try:
            tag = element_info.get('tag', '')
            text = element_info.get('text', '').strip()
            
            if tag and text and len(text) > 3:
                # Use contains() for partial text matching
                safe_text = text.replace("'", "\\'")
                return f"//{tag}[contains(text(), '{safe_text}')]"
                
        except Exception:
            pass
        
        return None


    async def _find_stable_parent(
        self, 
        page: Page, 
        element: ElementHandle, 
        context_elements: List[ElementHandle]
    ) -> Optional[Dict]:
        """Find the most stable parent element from context"""
        try:
            # Get parent chain
            parent_chain = await page.evaluate("""(el) => {
                const chain = [];
                let current = el.parentElement;
                let depth = 0;
                
                while (current && depth < 5 && current.tagName !== 'BODY') {
                    const info = {
                        tag: current.tagName.toLowerCase(),
                        id: current.id || '',
                        classes: current.className ? current.className.split(' ').filter(c => c) : [],
                        attributes: {}
                    };
                    
                    Array.from(current.attributes).forEach(attr => {
                        info.attributes[attr.name] = attr.value;
                    });
                    
                    chain.push(info);
                    current = current.parentElement;
                    depth++;
                }
                
                return chain;
            }""", element)
            
            # Find most stable parent
            for parent in parent_chain:
                if parent['id'] and not self._is_generated_id(parent['id']):
                    stability, confidence = self._assess_id_stability(parent['id'])
                    return {
                        'selector': f"#{parent['id']}",
                        'stability': stability,
                        'confidence': confidence,
                        'description': f"Parent ID: #{parent['id']}"
                    }
                
                # Check for semantic classes
                semantic_classes = [c for c in parent['classes'] if self._is_semantic_class(c)]
                if semantic_classes:
                    return {
                        'selector': f".{semantic_classes[0]}",
                        'stability': SelectorStability.MODERATE,
                        'confidence': 0.6,
                        'description': f"Parent semantic class: .{semantic_classes[0]}"
                    }
            
        except Exception as e:
            print(f"Error finding stable parent: {e}")
        
        return None

    def _deduplicate_selectors(self, options: List[SelectorOption]) -> List[SelectorOption]:
        """Remove duplicate selectors and keep the best version"""
        seen = set()
        unique_options = []
        
        for option in options:
            # Normalize selector for comparison
            normalized = self._normalize_selector(option.selector)
            if normalized not in seen:
                seen.add(normalized)
                unique_options.append(option)
        
        return unique_options

    def _normalize_selector(self, selector: str) -> str:
        """Normalize selector for comparison"""
        # Remove whitespace and normalize quotes
        return re.sub(r'\s+', ' ', selector.strip())

    async def validate_selector(
        self, 
        page: Page, 
        selector: str
    ) -> Dict[str, Any]:
        """
        Validate an XPath selector and return match information
        """
        try:
            # Always use XPath validation
            elements = await page.locator(f"xpath={selector}").all()
            
            match_count = len(elements)
            
            if match_count == 0:
                return {
                    "valid": False,
                    "match_count": 0,
                    "message": "No elements found"
                }
            elif match_count == 1:
                return {
                    "valid": True,
                    "match_count": 1,
                    "message": "Perfect match - unique element",
                    "unique": True
                }
            else:
                return {
                    "valid": True,
                    "match_count": match_count,
                    "message": f"Multiple matches ({match_count}) - may not be specific enough",
                    "unique": False
                }
                
        except Exception as e:
            return {
                "valid": False,
                "match_count": 0,
                "message": f"Invalid XPath selector: {str(e)}"
            }

    async def cleanup(self):
        """Clean up browser resources"""
        if self._browser:
            await self._browser.close()
            self._browser = None
        if self._playwright:
            await self._playwright.stop()
            self._playwright = None

# Global instance
selector_service = SelectorQualityService()