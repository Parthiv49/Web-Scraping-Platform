"""
Preview Service V2 - Fixed
============================
Handles element data preview with proper support for:
- Multi-element selection
- List item detection
- Detail page navigation
- Depth-aware previews
"""

import asyncio
import logging
from typing import List, Dict, Any, Optional
from playwright.async_api import Page, ElementHandle

logger = logging.getLogger(__name__)


class PreviewServiceV2:
    """Service for previewing selected element data with quality validation."""
    
    @staticmethod
    async def preview_elements(
        page: Page,
        url: str,
        elements: List[Dict[str, Any]],
        is_detail_mode: bool = False,
        listing_url: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Preview data from selected elements with quality validation.
        
        Args:
            page: Playwright page
            url: URL to load
            elements: List of element configs with selector, tag, attribute
            is_detail_mode: Whether this is a detail page preview
            listing_url: Original listing URL (for detail mode)
        
        Returns:
            Dict with preview data for each element
        """
        try:
            # Navigate to URL
            target_url = listing_url if (is_detail_mode and listing_url) else url
            await page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(1)
            
            # Wait for dynamic content
            await PreviewServiceV2._wait_for_dynamic_content(page)
            
            results = {}
            
            if is_detail_mode and listing_url:
                # Detail mode: Navigate to first item, then extract
                results = await PreviewServiceV2._preview_detail_mode(page, elements)
            else:
                # Standard mode: Extract from current page
                results = await PreviewServiceV2._preview_standard_mode(page, elements)
            
            return {
                "success": True,
                "url": page.url,
                "data": results
            }
            
        except Exception as e:
            logger.error(f"Preview failed: {e}")
            return {
                "success": False,
                "error": str(e),
                "data": {}
            }
    
    @staticmethod
    async def _preview_standard_mode(
        page: Page,
        elements: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """Preview in standard mode (no navigation)."""
        results = {}
        
        for elem_config in elements:
            tag = elem_config.get("tag", "")
            selector = elem_config.get("selector", "")
            attribute = elem_config.get("attribute", "text")
            
            if not selector:
                continue
            
            try:
                # Check if this selector matches multiple elements (list)
                all_matches = await page.query_selector_all(selector)
                
                if len(all_matches) > 1:
                    # Multiple matches - extract all
                    values = []
                    for elem in all_matches[:10]:  # Limit to 10 samples
                        value = await PreviewServiceV2._extract_value(elem, attribute)
                        if value:
                            values.append(value)
                    
                    results[tag] = {
                        "values": values,
                        "count": len(all_matches),
                        "is_list": True
                    }
                else:
                    # Single match
                    elem = await page.query_selector(selector)
                    if elem:
                        value = await PreviewServiceV2._extract_value(elem, attribute)
                        results[tag] = {
                            "value": value,
                            "is_list": False
                        }
                    else:
                        results[tag] = {
                            "value": None,
                            "is_list": False,
                            "error": "Element not found"
                        }
            except Exception as e:
                logger.warning(f"Error previewing element '{tag}': {e}")
                results[tag] = {
                    "value": None,
                    "error": str(e)
                }
        
        return results
    
    @staticmethod
    async def _preview_detail_mode(
        page: Page,
        elements: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """Preview in detail mode (navigate to first item)."""
        results = {}
        
        # Try to find and click first item
        item_clicked = False
        item_selectors = ['article a', '.item a', '.card a', 'li a', 'a[href*="/"]']
        
        for selector in item_selectors:
            try:
                first_item = await page.query_selector(selector)
                if first_item:
                    await first_item.click()
                    await page.wait_for_load_state("domcontentloaded", timeout=10000)
                    await asyncio.sleep(1)
                    item_clicked = True
                    break
            except:
                continue
        
        if not item_clicked:
            return {
                "error": "Could not navigate to detail page",
                "is_detail": True
            }
        
        # Extract from detail page
        for elem_config in elements:
            tag = elem_config.get("tag", "")
            selector = elem_config.get("selector", "")
            attribute = elem_config.get("attribute", "text")
            
            if not selector:
                continue
            
            try:
                elem = await page.query_selector(selector)
                if elem:
                    value = await PreviewServiceV2._extract_value(elem, attribute)
                    results[tag] = {
                        "value": value,
                        "is_detail": True
                    }
                else:
                    results[tag] = {
                        "value": None,
                        "error": "Element not found on detail page"
                    }
            except Exception as e:
                logger.warning(f"Error extracting detail field '{tag}': {e}")
                results[tag] = {
                    "value": None,
                    "error": str(e)
                }
        
        return results
    
    @staticmethod
    async def _extract_value(element: ElementHandle, attribute: str) -> Any:
        """Extract value from element based on attribute."""
        try:
            if attribute == "text":
                text = await element.text_content()
                return text.strip() if text else ""
            elif attribute == "innerText":
                text = await element.inner_text()
                return text.strip() if text else ""
            elif attribute == "innerHTML":
                return await element.inner_html()
            else:
                return await element.get_attribute(attribute)
        except Exception as e:
            logger.warning(f"Error extracting attribute '{attribute}': {e}")
            return None
    
    @staticmethod
    async def _wait_for_dynamic_content(page: Page, timeout: int = 5000):
        """Wait for dynamic content to load."""
        try:
            # Wait for network to settle
            await page.wait_for_load_state("networkidle", timeout=timeout)
            
            # Wait for DOM to stabilize
            await page.evaluate("""
                () => new Promise(resolve => {
                    let stable = 0;
                    const observer = new MutationObserver(() => {
                        stable = 0;
                    });
                    observer.observe(document.body, { childList: true, subtree: true });
                    
                    const interval = setInterval(() => {
                        stable++;
                        if (stable > 5) {
                            observer.disconnect();
                            clearInterval(interval);
                            resolve();
                        }
                    }, 100);
                })
            """)
        except Exception:
            pass  # Timeout is acceptable
    
    @staticmethod
    def _is_valid_content(value: str, field_name: str = "") -> tuple[bool, str]:
        """Check if extracted content looks valid."""
        if not value or len(value.strip()) < 2:
            return False, "Empty or too short"
        
        # Blacklist of known bad patterns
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
        for pattern in bad_patterns:
            if pattern in value.lower():
                return False, f"Contains '{pattern}'"
        
        # Phone number validation
        if "phone" in field_name.lower():
            if not re.search(r'[\d\-()\+\s]{7,}', value):
                return False, "Doesn't look like a phone number"
        
        # Name validation
        if "name" in field_name.lower():
            if len(value.strip()) > 100:  # Names shouldn't be this long
                return False, "Name too long"
        
        return True, "Valid"
    
    @staticmethod
    async def _preview_with_fallbacks(
        page: Page,
        selector: str,
        attribute: str,
        alternatives: List[str] = None
    ) -> Dict[str, Any]:
        """Try multiple selectors until one returns valid content."""
        selectors_to_try = [selector]
        if alternatives:
            selectors_to_try.extend(alternatives)
        
        for sel in selectors_to_try:
            try:
                elements = await page.query_selector_all(sel)
                if elements:
                    # Try first element
                    value = await PreviewServiceV2._extract_value(elements[0], attribute)
                    if value:
                        is_valid, reason = PreviewServiceV2._is_valid_content(value)
                        if is_valid:
                            return {
                                "value": value,
                                "selector_used": sel,
                                "success": True,
                                "validation": {"valid": True, "reason": reason}
                            }
                        else:
                            return {
                                "value": value,
                                "selector_used": sel,
                                "success": False,
                                "validation": {"valid": False, "reason": reason}
                            }
            except Exception:
                continue
        
        return {
            "value": None,
            "selector_used": selector,
            "success": False,
            "validation": {"valid": False, "reason": "No selectors worked"}
        }
    
    @staticmethod
    async def detect_list_patterns(page: Page) -> List[Dict[str, Any]]:
        """Detect repeating list patterns on page."""
        try:
            patterns = await page.evaluate("""
                () => {
                    const patterns = [];
                    const containers = document.querySelectorAll('ul, ol, div, section, article');
                    
                    containers.forEach(container => {
                        const children = Array.from(container.children);
                        if (children.length < 3) return;
                        
                        // Check if children are similar
                        const tags = children.map(c => c.tagName);
                        const classes = children.map(c => c.className);
                        
                        const uniqueTags = new Set(tags);
                        const uniqueClasses = new Set(classes.filter(c => c));
                        
                        // Similar if >70% same tag
                        const similarity = (children.length - uniqueTags.size) / children.length;
                        
                        if (similarity > 0.7) {
                            const containerSel = container.id ? `#${container.id}` : 
                                                container.className ? `.${container.className.split(' ')[0]}` :
                                                container.tagName.toLowerCase();
                            
                            const itemTag = children[0].tagName.toLowerCase();
                            const itemClass = children[0].className ? `.${children[0].className.split(' ')[0]}` : '';
                            
                            patterns.push({
                                container: containerSel,
                                item: itemTag + itemClass,
                                count: children.length,
                                similarity: similarity
                            });
                        }
                    });
                    
                    return patterns.sort((a, b) => b.count - a.count).slice(0, 5);
                }
            """)
            
            return patterns
        except Exception as e:
            logger.error(f"Pattern detection failed: {e}")
            return []
