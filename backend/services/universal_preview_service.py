"""
Universal Preview Service - Fixed
==================================
Accurate preview for ANY website using smart selector generation.
No website-specific logic.
"""

import asyncio
import logging
from typing import List, Dict, Any, Optional
from playwright.async_api import Page

from services.universal_selector_generator import UniversalSelectorGenerator
from services.browser_config import navigate_with_retry, apply_page_stealth

logger = logging.getLogger(__name__)


class UniversalPreviewService:
    """
    Universal preview service that works accurately on any website.
    """
    
    @staticmethod
    async def preview_with_smart_selectors(
        page: Page,
        url: str,
        fields: List[Dict[str, Any]],
        max_items: int = 10
    ) -> Dict[str, Any]:
        """
        Preview data using smart selector detection.
        Works universally for any website.
        """
        try:
            # Apply stealth measures
            await apply_page_stealth(page)
            
            # Navigate with retry logic (handles HTTP2 errors, timeouts, etc.)
            await navigate_with_retry(page, url, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(2)  # Wait for dynamic content
            
            # Scroll to load lazy content
            await UniversalPreviewService._scroll_to_load(page)
            
            results = []
            
            # Detect if we're dealing with a list
            is_list_scraping = await UniversalPreviewService._detect_if_list(page, fields)
            
            if is_list_scraping:
                # List scraping mode
                results = await UniversalPreviewService._preview_list_mode(
                    page, fields, max_items
                )
            else:
                # Single item mode
                single_result = await UniversalPreviewService._preview_single_mode(
                    page, fields
                )
                if single_result:
                    results = [single_result]
            
            return {
                "success": True,
                "data": results,
                "total_items": len(results),
                "is_list": is_list_scraping
            }
            
        except Exception as e:
            logger.error(f"Preview failed: {e}")
            import traceback
            traceback.print_exc()
            return {
                "success": False,
                "error": str(e),
                "data": []
            }
    
    @staticmethod
    async def _detect_if_list(page: Page, fields: List[Dict[str, Any]]) -> bool:
        """
        Detect if we're scraping a list by checking if selectors match multiple elements.
        """
        try:
            for field in fields:
                selector = field.get("selector", "")
                selector_type = field.get("selector_type", "css")
                
                if not selector:
                    continue
                
                # Count matching elements
                if selector_type == "xpath":
                    count = await page.locator(f"xpath={selector}").count()
                else:
                    count = await page.locator(selector).count()
                
                # If any selector matches 2+ elements, it's a list
                if count >= 2:
                    return True
            
            return False
        except:
            return False
    
    @staticmethod
    async def _preview_list_mode(
        page: Page,
        fields: List[Dict[str, Any]],
        max_items: int
    ) -> List[Dict[str, Any]]:
        """
        Preview in list mode - extract from multiple items.
        """
        results = []
        
        try:
            # Find the common container for all items
            container_info = await UniversalPreviewService._find_list_container(page, fields)
            
            if not container_info:
                # Fallback: try direct extraction
                return await UniversalPreviewService._preview_direct_extraction(
                    page, fields, max_items
                )
            
            container_selector = container_info["containerSelector"]
            item_selector = container_info["itemSelector"]
            
            # Get all items
            items = await page.locator(f"{container_selector} {item_selector}").all()
            items = items[:max_items]
            
            logger.info(f"Found {len(items)} items in container '{container_selector}'")
            
            # Extract from each item
            for i, item in enumerate(items):
                item_data = {}
                
                for field in fields:
                    field_name = field.get("name", f"field_{i}")
                    selector = field.get("selector", "")
                    attribute = field.get("attribute", "text")
                    selector_type = field.get("selector_type", "css")
                    
                    try:
                        # Try to find element within the item
                        if selector_type == "xpath":
                            # For XPath, find relative to item
                            elements = await item.locator("xpath=.//*").all()
                            # Filter by matching the selector pattern
                            value = await UniversalPreviewService._extract_from_xpath_in_item(
                                item, selector, attribute
                            )
                        else:
                            # For CSS, find within item
                            elem = item.locator(selector).first
                            value = await UniversalPreviewService._extract_value(elem, attribute)
                        
                        item_data[field_name] = value
                    except Exception as e:
                        logger.warning(f"Could not extract '{field_name}' from item {i}: {e}")
                        item_data[field_name] = None
                
                if any(v for v in item_data.values()):
                    results.append(item_data)
            
            return results
            
        except Exception as e:
            logger.error(f"List mode preview failed: {e}")
            # Fallback to direct extraction
            return await UniversalPreviewService._preview_direct_extraction(
                page, fields, max_items
            )
    
    @staticmethod
    async def _preview_direct_extraction(
        page: Page,
        fields: List[Dict[str, Any]],
        max_items: int
    ) -> List[Dict[str, Any]]:
        """
        Direct extraction - find all matching elements for each field.
        """
        results = []
        
        # Get the maximum number of items from any field
        max_count = 0
        field_elements = {}
        
        for field in fields:
            field_name = field.get("name", "")
            selector = field.get("selector", "")
            selector_type = field.get("selector_type", "css")
            
            try:
                if selector_type == "xpath":
                    elements = await page.locator(f"xpath={selector}").all()
                else:
                    elements = await page.locator(selector).all()
                
                field_elements[field_name] = elements[:max_items]
                max_count = max(max_count, len(field_elements[field_name]))
            except:
                field_elements[field_name] = []
        
        # Build results by index
        for i in range(min(max_count, max_items)):
            item_data = {}
            
            for field in fields:
                field_name = field.get("name", "")
                attribute = field.get("attribute", "text")
                
                elements = field_elements.get(field_name, [])
                
                if i < len(elements):
                    try:
                        value = await UniversalPreviewService._extract_value(
                            elements[i], attribute
                        )
                        item_data[field_name] = value
                    except:
                        item_data[field_name] = None
                else:
                    item_data[field_name] = None
            
            if any(v for v in item_data.values()):
                results.append(item_data)
        
        return results
    
    @staticmethod
    async def _preview_single_mode(
        page: Page,
        fields: List[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        """
        Preview in single item mode.
        """
        result = {}
        
        for field in fields:
            field_name = field.get("name", "")
            selector = field.get("selector", "")
            attribute = field.get("attribute", "text")
            selector_type = field.get("selector_type", "css")
            
            try:
                if selector_type == "xpath":
                    elem = page.locator(f"xpath={selector}").first
                else:
                    elem = page.locator(selector).first
                
                value = await UniversalPreviewService._extract_value(elem, attribute)
                result[field_name] = value
            except:
                result[field_name] = None
        
        return result if any(v for v in result.values()) else None
    
    @staticmethod
    async def _find_list_container(
        page: Page,
        fields: List[Dict[str, Any]]
    ) -> Optional[Dict[str, Any]]:
        """
        Find the common list container by analyzing the first field.
        """
        try:
            for field in fields:
                selector = field.get("selector", "")
                selector_type = field.get("selector_type", "css")
                
                if not selector:
                    continue
                
                # Get first matching element
                if selector_type == "xpath":
                    elem = page.locator(f"xpath={selector}").first
                else:
                    elem = page.locator(selector).first
                
                # Use UniversalSelectorGenerator to detect container
                container_info = await UniversalSelectorGenerator.detect_list_container(
                    page, elem
                )
                
                if container_info:
                    return container_info
            
            return None
        except Exception as e:
            logger.warning(f"Could not find list container: {e}")
            return None
    
    @staticmethod
    async def _extract_from_xpath_in_item(item, xpath_selector: str, attribute: str) -> Optional[str]:
        """
        Extract value using XPath within an item container.
        """
        try:
            # Convert absolute XPath to relative
            relative_xpath = xpath_selector
            if xpath_selector.startswith("//"):
                relative_xpath = "." + xpath_selector
            elif not xpath_selector.startswith("."):
                relative_xpath = ".//" + xpath_selector.split("//", 1)[-1]
            
            elem = item.locator(f"xpath={relative_xpath}").first
            return await UniversalPreviewService._extract_value(elem, attribute)
        except:
            # Fallback: try to find by tag/class within item
            try:
                # Extract meaningful parts from XPath
                if "class" in xpath_selector:
                    # Extract class name
                    import re
                    class_match = re.search(r'contains\(@class,"([^"]+)"\)', xpath_selector)
                    if class_match:
                        class_name = class_match.group(1)
                        elem = item.locator(f".{class_name}").first
                        return await UniversalPreviewService._extract_value(elem, attribute)
                
                # Try simple tag extraction
                tag_match = re.search(r'//(\w+)', xpath_selector)
                if tag_match:
                    tag = tag_match.group(1)
                    elem = item.locator(tag).first
                    return await UniversalPreviewService._extract_value(elem, attribute)
            except:
                pass
            
            return None
    
    @staticmethod
    async def _extract_value(element, attribute: str) -> Optional[str]:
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
        except:
            return None
    
    @staticmethod
    async def _scroll_to_load(page: Page):
        """Scroll page to load lazy content."""
        try:
            await page.evaluate("""
                async () => {
                    const scrollHeight = document.body.scrollHeight;
                    const viewportHeight = window.innerHeight;
                    const scrollStep = viewportHeight / 2;
                    
                    for (let y = 0; y < scrollHeight; y += scrollStep) {
                        window.scrollTo(0, y);
                        await new Promise(resolve => setTimeout(resolve, 100));
                    }
                    
                    window.scrollTo(0, 0);
                }
            """)
        except:
            pass
