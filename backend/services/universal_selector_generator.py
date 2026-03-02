"""
Universal Smart Selector Generator
===================================
Automatically detects list patterns and generates selectors that work for ALL items.
Works on any website - completely generic.
"""

import logging
from typing import Dict, Any, List, Optional, Tuple
from playwright.async_api import Page, ElementHandle

logger = logging.getLogger(__name__)


class UniversalSelectorGenerator:
    """
    Generates smart selectors that work universally across all websites.
    
    Features:
    - Automatic list pattern detection
    - Relative selectors within item containers
    - Fallback strategies for robustness
    - No website-specific logic
    """
    
    @staticmethod
    async def detect_list_container(page: Page, element: ElementHandle) -> Optional[Dict[str, Any]]:
        """
        Detect if an element is part of a repeating list structure.
        Works universally for any website.
        """
        try:
            pattern_info = await element.evaluate("""
                (el) => {
                    // Find parent with multiple similar children
                    let current = el.parentElement;
                    let depth = 0;
                    const maxDepth = 8;
                    
                    while (current && depth < maxDepth) {
                        const children = Array.from(current.children);
                        
                        // Need at least 2 similar items to be a list
                        if (children.length < 2) {
                            current = current.parentElement;
                            depth++;
                            continue;
                        }
                        
                        // Calculate similarity between children
                        const tags = children.map(c => c.tagName);
                        const tagCounts = {};
                        tags.forEach(t => tagCounts[t] = (tagCounts[t] || 0) + 1);
                        const mostCommonTag = Object.keys(tagCounts).reduce((a, b) => 
                            tagCounts[a] > tagCounts[b] ? a : b
                        );
                        const tagSimilarity = tagCounts[mostCommonTag] / children.length;
                        
                        // Check class similarity
                        const classes = children.map(c => Array.from(c.classList).sort().join(' ')).filter(c => c);
                        const classCounts = {};
                        classes.forEach(c => classCounts[c] = (classCounts[c] || 0) + 1);
                        const mostCommonClass = classes.length > 0 ? Object.keys(classCounts).reduce((a, b) => 
                            classCounts[a] > classCounts[b] ? a : b
                        ) : '';
                        const classSimilarity = classes.length > 0 ? classCounts[mostCommonClass] / classes.length : 0;
                        
                        // If children are >60% similar, this is likely a list container
                        const similarity = Math.max(tagSimilarity, classSimilarity);
                        
                        if (similarity >= 0.6) {
                            // Find index of current element
                            const targetChild = children.find(c => c.contains(el));
                            const itemIndex = children.indexOf(targetChild);
                            
                            // Generate container selector
                            let containerSel = '';
                            if (current.id) {
                                containerSel = `#${current.id}`;
                            } else if (current.className) {
                                const classes = current.className.split(' ').filter(c => 
                                    c && !c.match(/^(active|selected|hover|focus|ng-|v-|_)/)
                                );
                                if (classes.length > 0) {
                                    containerSel = `.${classes[0]}`;
                                }
                            }
                            if (!containerSel) {
                                containerSel = current.tagName.toLowerCase();
                            }
                            
                            // Generate item selector
                            const itemElement = children[itemIndex];
                            let itemSel = itemElement.tagName.toLowerCase();
                            if (itemElement.className) {
                                const itemClasses = itemElement.className.split(' ').filter(c => 
                                    c && !c.match(/^(active|selected|hover|focus|ng-|v-|_)/)
                                );
                                if (itemClasses.length > 0) {
                                    itemSel += `.${itemClasses[0]}`;
                                }
                            }
                            
                            return {
                                found: true,
                                containerSelector: containerSel,
                                itemSelector: itemSel,
                                itemIndex: itemIndex,
                                totalItems: children.length,
                                similarity: similarity
                            };
                        }
                        
                        current = current.parentElement;
                        depth++;
                    }
                    
                    return { found: false };
                }
            """)
            
            return pattern_info if pattern_info.get("found") else None
            
        except Exception as e:
            logger.warning(f"Error detecting list container: {e}")
            return None
    
    @staticmethod
    async def generate_smart_selector(
        page: Page,
        element: ElementHandle,
        prefer_xpath: bool = True
    ) -> Dict[str, Any]:
        """
        Generate a smart selector that works for the element.
        If part of a list, generates relative selector.
        """
        try:
            # First, detect if this is part of a list
            list_info = await UniversalSelectorGenerator.detect_list_container(page, element)
            
            if list_info:
                # Generate relative selector within the item
                relative_selector = await UniversalSelectorGenerator._generate_relative_selector(
                    element,
                    list_info
                )
                
                return {
                    "selector": relative_selector["selector"],
                    "selector_type": relative_selector["type"],
                    "is_list": True,
                    "container": list_info["containerSelector"],
                    "item_selector": list_info["itemSelector"],
                    "total_items": list_info["totalItems"],
                    "strategy": "relative_to_item"
                }
            else:
                # Single element - generate absolute selector
                absolute_selector = await UniversalSelectorGenerator._generate_absolute_selector(
                    element,
                    prefer_xpath
                )
                
                return {
                    "selector": absolute_selector["selector"],
                    "selector_type": absolute_selector["type"],
                    "is_list": False,
                    "strategy": "absolute"
                }
                
        except Exception as e:
            logger.error(f"Error generating smart selector: {e}")
            # Fallback to simple selector
            return {
                "selector": "*",
                "selector_type": "css",
                "is_list": False,
                "strategy": "fallback",
                "error": str(e)
            }
    
    @staticmethod
    async def _generate_relative_selector(
        element: ElementHandle,
        list_info: Dict[str, Any]
    ) -> Dict[str, str]:
        """Generate selector relative to the list item container."""
        try:
            result = await element.evaluate("""
                (el, listInfo) => {
                    // Find the item container
                    let itemContainer = el;
                    while (itemContainer && !itemContainer.matches(listInfo.itemSelector)) {
                        itemContainer = itemContainer.parentElement;
                    }
                    
                    if (!itemContainer) {
                        return { selector: el.tagName.toLowerCase(), type: 'css' };
                    }
                    
                    // Generate path from item container to element
                    const path = [];
                    let current = el;
                    
                    while (current && current !== itemContainer) {
                        const parent = current.parentElement;
                        if (!parent) break;
                        
                        const siblings = Array.from(parent.children).filter(c => c.tagName === current.tagName);
                        
                        if (siblings.length === 1) {
                            // Only child of this type
                            path.unshift(current.tagName.toLowerCase());
                        } else {
                            // Multiple siblings - use class or index
                            if (current.className) {
                                const classes = current.className.split(' ').filter(c => 
                                    c && !c.match(/^(active|selected|hover|focus|ng-|v-|_)/)
                                );
                                if (classes.length > 0) {
                                    path.unshift(`${current.tagName.toLowerCase()}.${classes[0]}`);
                                } else {
                                    const index = siblings.indexOf(current) + 1;
                                    path.unshift(`${current.tagName.toLowerCase()}:nth-of-type(${index})`);
                                }
                            } else {
                                const index = siblings.indexOf(current) + 1;
                                path.unshift(`${current.tagName.toLowerCase()}:nth-of-type(${index})`);
                            }
                        }
                        
                        current = parent;
                    }
                    
                    // Add the element itself
                    let elemSel = el.tagName.toLowerCase();
                    if (el.id) {
                        elemSel = `#${el.id}`;
                    } else if (el.className) {
                        const classes = el.className.split(' ').filter(c => 
                            c && !c.match(/^(active|selected|hover|focus|ng-|v-|_)/)
                        );
                        if (classes.length > 0) {
                            elemSel += `.${classes[0]}`;
                        }
                    }
                    path.push(elemSel);
                    
                    const cssSelector = path.join(' > ');
                    
                    return {
                        selector: cssSelector,
                        type: 'css'
                    };
                }
            """, list_info)
            
            return result
            
        except Exception as e:
            logger.error(f"Error generating relative selector: {e}")
            return {"selector": "*", "type": "css"}
    
    @staticmethod
    async def _generate_absolute_selector(
        element: ElementHandle,
        prefer_xpath: bool = True
    ) -> Dict[str, str]:
        """Generate absolute selector for single element."""
        try:
            result = await element.evaluate("""
                (el, preferXPath) => {
                    // Try ID first
                    if (el.id) {
                        return {
                            selector: preferXPath ? `//*[@id="${el.id}"]` : `#${el.id}`,
                            type: preferXPath ? 'xpath' : 'css'
                        };
                    }
                    
                    // Try unique class
                    if (el.className) {
                        const classes = el.className.split(' ').filter(c => 
                            c && !c.match(/^(active|selected|hover|focus|ng-|v-|_)/)
                        );
                        if (classes.length > 0) {
                            const cls = classes[0];
                            const sameClass = document.querySelectorAll(`.${cls}`);
                            if (sameClass.length === 1) {
                                return {
                                    selector: preferXPath ? `//*[contains(@class,"${cls}")]` : `.${cls}`,
                                    type: preferXPath ? 'xpath' : 'css'
                                };
                            }
                        }
                    }
                    
                    // Generate path from root
                    const path = [];
                    let current = el;
                    
                    while (current && current.tagName) {
                        const tag = current.tagName.toLowerCase();
                        const parent = current.parentElement;
                        
                        if (!parent) {
                            path.unshift(tag);
                            break;
                        }
                        
                        const siblings = Array.from(parent.children).filter(c => c.tagName === current.tagName);
                        
                        if (siblings.length === 1) {
                            path.unshift(tag);
                        } else {
                            const index = siblings.indexOf(current) + 1;
                            if (preferXPath) {
                                path.unshift(`${tag}[${index}]`);
                            } else {
                                path.unshift(`${tag}:nth-of-type(${index})`);
                            }
                        }
                        
                        current = parent;
                    }
                    
                    if (preferXPath) {
                        return {
                            selector: '//' + path.join('/'),
                            type: 'xpath'
                        };
                    } else {
                        return {
                            selector: path.join(' > '),
                            type: 'css'
                        };
                    }
                }
            """, prefer_xpath)
            
            return result
            
        except Exception as e:
            logger.error(f"Error generating absolute selector: {e}")
            return {"selector": "*", "type": "css"}
    
    @staticmethod
    async def validate_selector(
        page: Page,
        selector: str,
        selector_type: str = "css"
    ) -> Dict[str, Any]:
        """
        Validate that a selector works and returns expected number of elements.
        """
        try:
            if selector_type == "xpath":
                elements = await page.locator(f"xpath={selector}").all()
            else:
                elements = await page.locator(selector).all()
            
            return {
                "valid": len(elements) > 0,
                "count": len(elements),
                "is_unique": len(elements) == 1
            }
        except Exception as e:
            return {
                "valid": False,
                "count": 0,
                "is_unique": False,
                "error": str(e)
            }
