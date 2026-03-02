"""
Repeating Container Detector
=============================
Detects repeating containers using pure DOM analysis.
NO AI. Uses structural similarity, tag patterns, and class matching.
"""

import asyncio
import logging
from typing import Dict, Any, List, Optional, Tuple
from playwright.async_api import Page, ElementHandle
from collections import Counter

logger = logging.getLogger(__name__)


class ContainerDetector:
    """
    Detects repeating containers through DOM structure analysis.
    
    Algorithm:
    1. Get clicked element
    2. Walk up DOM tree
    3. Count siblings with similar structure
    4. If count > threshold → repeating container found
    5. Generate selectors for container and items
    """
    
    def __init__(self, min_siblings: int = 3, similarity_threshold: float = 0.7):
        """
        Initialize detector.
        
        Args:
            min_siblings: Minimum number of similar siblings to detect pattern
            similarity_threshold: Minimum structural similarity (0-1)
        """
        self.min_siblings = min_siblings
        self.similarity_threshold = similarity_threshold
    
    async def detect_repeating_container(
        self,
        page: Page,
        clicked_selector: str
    ) -> Optional[Dict[str, Any]]:
        """
        Detect nearest repeating parent container.
        
        Args:
            page: Playwright page
            clicked_selector: Selector of clicked element
            
        Returns:
            Dict with:
                - item_container: Container selector
                - inner_click: Inner element selector (relative)
                - item_count: Number of items
                - confidence: Detection confidence
            Or None if no pattern detected
        """
        try:
            # Get clicked element
            element = await page.query_selector(clicked_selector)
            if not element:
                return None
            
            # Walk up the DOM to find repeating pattern
            current = element
            max_depth = 10
            
            for depth in range(max_depth):
                parent = await current.evaluate_handle("el => el.parentElement")
                if not parent or parent.as_element() is None:
                    break
                
                parent_elem = parent.as_element()
                
                # Get all children of this parent
                children = await parent_elem.query_selector_all(":scope > *")
                
                if len(children) < self.min_siblings:
                    current = parent_elem
                    continue
                
                # Analyze structural similarity
                pattern_info = await self._analyze_siblings(page, children)
                
                if pattern_info and pattern_info["count"] >= self.min_siblings:
                    # Found a repeating pattern!
                    
                    # Generate container selector
                    container_selector = await self._generate_selector(page, parent_elem)
                    
                    # Generate item selector
                    item_selector = pattern_info["item_selector"]
                    
                    # Get relative selector from item to clicked element
                    inner_selector = await self._get_relative_selector(
                        page, element, children[0]
                    )
                    
                    result = {
                        "item_container": container_selector,
                        "item_selector": item_selector,
                        "inner_click": inner_selector,
                        "item_count": pattern_info["count"],
                        "confidence": pattern_info["confidence"]
                    }
                    
                    logger.info(f"✅ Detected repeating container: {pattern_info['count']} items")
                    return result
                
                current = parent_elem
            
            return None
            
        except Exception as e:
            logger.error(f"Error detecting container: {e}")
            return None
    
    async def _analyze_siblings(
        self,
        page: Page,
        elements: List[ElementHandle]
    ) -> Optional[Dict[str, Any]]:
        """
        Analyze siblings for structural similarity.
        
        Returns:
            Dict with count, item_selector, confidence or None
        """
        if len(elements) < self.min_siblings:
            return None
        
        # Get structure signature for each element
        signatures = []
        for elem in elements:
            sig = await self._get_structure_signature(elem)
            signatures.append(sig)
        
        # Find most common signature
        sig_counter = Counter(signatures)
        most_common_sig, count = sig_counter.most_common(1)[0]
        
        if count < self.min_siblings:
            return None
        
        # Calculate confidence
        confidence = count / len(elements)
        
        if confidence < self.similarity_threshold:
            return None
        
        # Generate item selector based on common signature
        item_selector = await self._signature_to_selector(most_common_sig)
        
        return {
            "count": count,
            "item_selector": item_selector,
            "confidence": confidence,
            "signature": most_common_sig
        }
    
    async def _get_structure_signature(self, element: ElementHandle) -> str:
        """
        Get structural signature of an element.
        
        Signature includes:
        - Tag name
        - Class names (sorted)
        - Child count
        - Child tags
        """
        try:
            info = await element.evaluate("""
                el => {
                    const tag = el.tagName.toLowerCase();
                    const classes = Array.from(el.classList).sort().join('.');
                    const childTags = Array.from(el.children).map(c => c.tagName.toLowerCase()).sort().join(',');
                    const childCount = el.children.length;
                    
                    return {
                        tag,
                        classes,
                        childTags,
                        childCount
                    };
                }
            """)
            
            # Create signature string
            sig = f"{info['tag']}"
            if info['classes']:
                sig += f".{info['classes']}"
            sig += f"|children:{info['childCount']}|tags:{info['childTags']}"
            
            return sig
            
        except Exception as e:
            logger.debug(f"Error getting signature: {e}")
            return ""
    
    async def _signature_to_selector(self, signature: str) -> str:
        """Convert structure signature to CSS selector.
        
        FIX BUG 4: Only use the FIRST class, not all classes.
        State/modifier classes (featured, in-stock, new-arrival) are dynamic
        and will only match a subset of items. The base BEM block class
        (first class) is stable across all items.
        """
        parts = signature.split("|")
        tag_part = parts[0] if parts else "div"

        if "." in tag_part:
            tag, classes = tag_part.split(".", 1)
            # Use only the first class — it's the stable base class
            first_class = classes.split(".")[0]
            selector = f"{tag}.{first_class}"
        else:
            selector = tag_part

        return selector
    
    async def _generate_selector(self, page: Page, element: ElementHandle) -> str:
        """
        Generate unique CSS selector for element.
        Uses classes, ID, or nth-child as fallback.
        """
        try:
            selector = await element.evaluate("""
                el => {
                    // Try ID first
                    if (el.id) {
                        return `#${el.id}`;
                    }
                    
                    // Try unique class combination
                    if (el.className && typeof el.className === 'string') {
                        const classes = el.className.trim().split(/\\s+/).filter(c => c);
                        if (classes.length > 0) {
                            const tag = el.tagName.toLowerCase();
                            return `${tag}.${classes.join('.')}`;
                        }
                    }
                    
                    // Fallback to tag + nth-child
                    let path = [];
                    let current = el;
                    while (current && current.tagName) {
                        const tag = current.tagName.toLowerCase();
                        const parent = current.parentElement;
                        
                        if (parent) {
                            const siblings = Array.from(parent.children);
                            const index = siblings.indexOf(current) + 1;
                            path.unshift(`${tag}:nth-child(${index})`);
                        } else {
                            path.unshift(tag);
                        }
                        
                        current = parent;
                        
                        if (path.length > 5) break; // Limit depth
                    }
                    
                    return path.join(' > ');
                }
            """)
            
            return selector
            
        except Exception as e:
            logger.error(f"Error generating selector: {e}")
            return "div"
    
    async def _get_relative_selector(
        self,
        page: Page,
        target: ElementHandle,
        container: ElementHandle
    ) -> str:
        """
        Get selector for target relative to container.
        
        Args:
            target: Target element
            container: Container element
            
        Returns:
            Relative CSS selector
        """
        try:
            # Get selector using :scope
            selector = await page.evaluate("""
                ([target, container]) => {
                    // Try to find target within container
                    const findPath = (el, root) => {
                        if (el === root) return '';
                        if (!root.contains(el)) return null;
                        
                        let path = [];
                        let current = el;
                        
                        while (current && current.tagName) {
                            const tag = current.tagName.toLowerCase();
                            const parent = current.parentElement;
                            
                            // Try class first
                            if (current.className && typeof current.className === 'string') {
                                const classes = current.className.trim().split(/\\s+/).filter(c => c);
                                if (classes.length > 0) {
                                    path.unshift(`${tag}.${classes[0]}`);
                                    current = parent;
                                    continue;
                                }
                            }
                            
                            // Fallback to nth-child
                            if (parent && parent !== root) {
                                const siblings = Array.from(parent.children).filter(c => 
                                    c.tagName === current.tagName
                                );
                                if (siblings.length > 1) {
                                    const index = siblings.indexOf(current) + 1;
                                    path.unshift(`${tag}:nth-of-type(${index})`);
                                } else {
                                    path.unshift(tag);
                                }
                            } else {
                                path.unshift(tag);
                            }
                            
                            current = parent;
                        }
                        
                        return path.join(' > ');
                    };
                    
                    return findPath(target, container);
                }
            """, [target, container])
            
            return selector if selector else "*"
            
        except Exception as e:
            logger.error(f"Error getting relative selector: {e}")
            return "*"
    
    async def find_all_repeating_containers(self, page: Page) -> List[Dict[str, Any]]:
        """
        Find all repeating containers on the page.
        
        FIX: Only considers visible, content-bearing elements. 
        Excludes non-visual structural/metadata tags (script, head, meta, etc.)
        and scores containers by items-with-links so the main listing is ranked highest.

        Returns:
            List of container info dicts, sorted by score descending
        """
        try:
            containers = await page.evaluate("""
                () => {
                    const results = [];
                    const minSiblings = 3;

                    // Non-visual tags to skip entirely — these are NEVER item containers
                    const SKIP_TAGS = new Set([
                        'SCRIPT','STYLE','HEAD','META','LINK','NOSCRIPT','TEMPLATE',
                        'HTML','SVG','DEFS','SYMBOL','G','PATH','CIRCLE','RECT',
                        'POLYGON','POLYLINE','LINE','ELLIPSE','USE','CLIPPATH',
                        'LINEARGRADIENT','RADIALGRADIENT','STOP','FILTER','FEGAUSSIANBLUR',
                        'BR','HR','WBR','BASE','PARAM','SOURCE','TRACK','AREA','COL',
                        'COLGROUP','CAPTION','IFRAME','CANVAS','AUDIO','VIDEO',
                        'OBJECT','EMBED','MAP','PICTURE','DATALIST','OPTGROUP','OPTION',
                        'THEAD','TBODY','TFOOT','TR','TH','TD'
                    ]);

                    // Preferred content tags — list/grid items live inside these
                    const CONTENT_TAGS = new Set([
                        'DIV','UL','OL','SECTION','ARTICLE','MAIN','ASIDE',
                        'NAV','FORM','HEADER','FOOTER','FIGURE','DETAILS'
                    ]);

                    const checked = new Set();
                    const allElements = document.querySelectorAll('*');

                    for (const el of allElements) {
                        if (checked.has(el)) continue;
                        if (SKIP_TAGS.has(el.tagName)) continue;

                        const children = Array.from(el.children);
                        if (children.length < minSiblings) continue;

                        // Group children by tag + first stable class
                        const groups = {};
                        children.forEach(child => {
                            if (SKIP_TAGS.has(child.tagName)) return; // skip non-visual children
                            const cls = Array.from(child.classList)
                                .filter(c => c && c.length > 1 && !/^[0-9]/.test(c))
                                .slice(0, 1).join('');
                            const key = child.tagName + (cls ? '.' + cls : '');
                            if (!groups[key]) groups[key] = [];
                            groups[key].push(child);
                        });

                        // Find the best repeating group in this element
                        for (const [key, group] of Object.entries(groups)) {
                            if (group.length < minSiblings) continue;
                            checked.add(el);

                            // Count how many items have navigable links
                            const withLinks = group.filter(item =>
                                item.querySelector('a[href]') !== null
                            ).length;

                            // Skip groups with no links at all — they won't navigate
                            // (exception: allow if count is very high, might be pagination etc.)
                            if (withLinks === 0 && group.length < 10) continue;

                            // Build item selector from first group member
                            const sample = group[0];
                            const sampleTag = sample.tagName.toLowerCase();
                            const sampleCls = Array.from(sample.classList)
                                .filter(c => c && c.length > 1 && !/[0-9]{4,}/.test(c) && !/(active|selected|first|last|odd|even|hover|focus)/i.test(c))
                                .slice(0, 1).join('');
                            const itemSelector = sampleCls ? `${sampleTag}.${sampleCls}` : sampleTag;

                            // Skip bare-tag item selectors — useless for scraping
                            if (!sampleCls) continue;

                            // Build container selector from parent
                            let containerSelector = el.tagName.toLowerCase();
                            if (el.id) {
                                containerSelector = `#${el.id}`;
                            } else {
                                const elCls = Array.from(el.classList)
                                    .filter(c => c && c.length > 1 && !/[0-9]{4,}/.test(c))
                                    .slice(0, 1).join('');
                                if (elCls) containerSelector = `${el.tagName.toLowerCase()}.${elCls}`;
                            }

                            // Score: items with links are far more valuable
                            const score = withLinks * 3 + group.length;
                            const isContentParent = CONTENT_TAGS.has(el.tagName);

                            results.push({
                                container: containerSelector,
                                item: itemSelector,
                                count: group.length,
                                withLinks: withLinks,
                                score: score + (isContentParent ? 5 : 0)
                            });
                        }
                    }

                    // Sort by score descending — best container first
                    results.sort((a, b) => b.score - a.score);
                    return results;
                }
            """)
            
            return containers
            
        except Exception as e:
            logger.error(f"Error finding containers: {e}")
            return []
