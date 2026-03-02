"""
Depth-Aware Extractor Module
============================
Handles data extraction at different navigation depths.
Merges data from multiple pages into unified records.

Key Features:
- Extracts data at any depth level
- Associates depth-level data with parent items
- Merges multi-page data into unified records
- Handles missing or partial data
"""

import asyncio
import logging
from typing import List, Dict, Any, Optional, Callable
from dataclasses import dataclass, field
from datetime import datetime
from playwright.async_api import Page, ElementHandle

from services.base_extractor import extract_value, get_elements
from services.dom_pattern_detector import DOMPatternDetector, ListPattern
from services.selector_generalizer import SelectorGeneralizer, GeneralizedSelector

logger = logging.getLogger(__name__)


@dataclass
class DepthLevel:
    """Represents a depth level in the navigation chain."""
    level: int  # 0 = root, 1 = first depth, etc.
    page_url: str
    page_type: str  # 'listing', 'detail', 'contact', 'subpage', etc.
    fields: List[Dict[str, Any]]
    navigation_action: Optional[Dict[str, Any]] = None  # Click, scroll, etc.
    parent_level: Optional[int] = None


@dataclass
class ExtractedItem:
    """Represents an extracted item with data from all depths."""
    item_id: str
    root_data: Dict[str, Any]
    depth_data: Dict[int, Dict[str, Any]] = field(default_factory=dict)
    source_urls: List[str] = field(default_factory=list)
    extraction_time: str = field(default_factory=lambda: datetime.now().isoformat())
    
    def merge_data(self) -> Dict[str, Any]:
        """Merge all depth data into a single record."""
        merged = dict(self.root_data)
        
        # Add depth-level data with prefixes
        for level, data in self.depth_data.items():
            if level == 0:
                # Root level - merge directly
                merged.update(data)
            else:
                # Depth level - add prefix to avoid conflicts
                prefix = f"depth{level}_"
                for key, value in data.items():
                    merged[f"{prefix}{key}"] = value
        
        # Add metadata
        merged['_item_id'] = self.item_id
        merged['_source_urls'] = self.source_urls
        merged['_extraction_time'] = self.extraction_time
        
        return merged


@dataclass
class NavigationChain:
    """Represents a chain of navigation steps."""
    start_url: str
    depth_levels: List[DepthLevel]
    item_container_selector: Optional[str] = None
    
    def get_depth(self, level: int) -> Optional[DepthLevel]:
        """Get depth level by index."""
        for dl in self.depth_levels:
            if dl.level == level:
                return dl
        return None
    
    def get_max_depth(self) -> int:
        """Get maximum depth level."""
        return max((dl.level for dl in self.depth_levels), default=0)


class DepthAwareExtractor:
    """
    Extracts data across multiple navigation depths.
    
    Usage:
        extractor = DepthAwareExtractor()
        
        # Define navigation chain
        chain = NavigationChain(
            start_url="https://example.com/list",
            depth_levels=[
                DepthLevel(level=0, page_url="...", page_type="listing", fields=[...]),
                DepthLevel(level=1, page_url="...", page_type="detail", fields=[...]),
            ],
            item_container_selector="//div[@class='item']"
        )
        
        # Extract all items
        results = await extractor.extract_all_items(page, chain)
    """
    
    def __init__(self):
        self.pattern_detector = DOMPatternDetector()
        self.selector_generalizer = SelectorGeneralizer()
        self._extraction_cache: Dict[str, Any] = {}
    
    async def extract_all_items(
        self,
        page: Page,
        navigation_chain: NavigationChain,
        max_items: Optional[int] = None,
        progress_callback: Optional[Callable[[int, int], None]] = None
    ) -> List[ExtractedItem]:
        """
        Extract all items following the navigation chain.
        
        Args:
            page: Playwright page
            navigation_chain: The navigation chain to follow
            max_items: Maximum items to extract
            progress_callback: Callback(current, total)
            
        Returns:
            List of ExtractedItem with merged data from all depths
        """
        results = []
        
        try:
            # Navigate to start URL
            await page.goto(navigation_chain.start_url, wait_until="domcontentloaded")
            await asyncio.sleep(1)
            
            # Get all items from root level
            if not navigation_chain.item_container_selector:
                logger.error("No item container selector provided")
                return []
            
            items = await page.query_selector_all(navigation_chain.item_container_selector)
            total_items = len(items) if not max_items else min(len(items), max_items)
            
            logger.info(f"Found {total_items} items to process")
            
            for i in range(total_items):
                try:
                    # Re-fetch items (page may have changed)
                    await page.goto(navigation_chain.start_url, wait_until="domcontentloaded")
                    await asyncio.sleep(0.5)
                    items = await page.query_selector_all(navigation_chain.item_container_selector)
                    
                    if i >= len(items):
                        logger.warning(f"Item {i} no longer exists, skipping")
                        continue
                    
                    item = items[i]
                    
                    # Extract item following the full chain
                    extracted = await self._extract_single_item(
                        page, item, navigation_chain, i
                    )
                    
                    if extracted:
                        results.append(extracted)
                    
                    # Report progress
                    if progress_callback:
                        progress_callback(i + 1, total_items)
                    
                    logger.info(f"✅ Extracted item {i + 1}/{total_items}")
                    
                except Exception as e:
                    logger.error(f"Error extracting item {i}: {e}")
                    continue
            
            return results
            
        except Exception as e:
            logger.error(f"Error in extract_all_items: {e}")
            return results
    
    async def _extract_single_item(
        self,
        page: Page,
        item_element: ElementHandle,
        navigation_chain: NavigationChain,
        item_index: int
    ) -> Optional[ExtractedItem]:
        """
        Extract a single item following the full navigation chain.
        
        Args:
            page: Playwright page
            item_element: The root item element
            navigation_chain: Navigation chain to follow
            item_index: Index of the item
            
        Returns:
            ExtractedItem with data from all depths
        """
        try:
            item_id = f"item_{item_index}_{datetime.now().strftime('%Y%m%d%H%M%S')}"
            source_urls = [navigation_chain.start_url]
            
            # Get root level data
            root_level = navigation_chain.get_depth(0)
            root_data = {}
            
            if root_level:
                root_data = await self._extract_at_depth(
                    page, item_element, root_level, is_root=True
                )
            
            # Initialize extracted item
            extracted = ExtractedItem(
                item_id=item_id,
                root_data=root_data,
                depth_data={},
                source_urls=source_urls
            )
            
            # Follow navigation chain for deeper levels
            current_element = item_element
            
            for level_num in range(1, navigation_chain.get_max_depth() + 1):
                depth_level = navigation_chain.get_depth(level_num)
                
                if not depth_level:
                    continue
                
                # Perform navigation action
                if depth_level.navigation_action:
                    success = await self._perform_navigation(
                        page, current_element, depth_level.navigation_action
                    )
                    
                    if not success:
                        logger.warning(f"Navigation failed at level {level_num}")
                        break
                    
                    # Update source URLs
                    source_urls.append(page.url)
                    
                    # Wait for page to load
                    await asyncio.sleep(1)
                
                # Extract data at this depth
                depth_data = await self._extract_at_depth(
                    page, None, depth_level, is_root=False
                )
                
                extracted.depth_data[level_num] = depth_data
                
                # Update current element for next navigation
                # (In most cases, we navigate from the page, not a specific element)
                current_element = None
            
            extracted.source_urls = source_urls
            return extracted
            
        except Exception as e:
            logger.error(f"Error extracting single item: {e}")
            return None
    
    async def _extract_at_depth(
        self,
        page: Page,
        item_element: Optional[ElementHandle],
        depth_level: DepthLevel,
        is_root: bool = False
    ) -> Dict[str, Any]:
        """
        Extract data at a specific depth level.
        
        Args:
            page: Playwright page
            item_element: The item element (for root level)
            depth_level: Depth level configuration
            is_root: Whether this is the root level
            
        Returns:
            Dictionary of extracted field data
        """
        data = {}
        
        try:
            for field in depth_level.fields:
                field_name = field.get('name', 'unknown')
                selector = field.get('selector', '')
                attribute = field.get('attribute', 'text')
                
                try:
                    value = None
                    
                    if is_root and item_element:
                        # For root level, extract from the item element
                        # Use relative selector if available
                        relative_selector = field.get('relative_selector', selector)
                        
                        # Try to find element within the item
                        element = await item_element.query_selector(relative_selector)
                        
                        if not element:
                            # Fallback: try XPath evaluation
                            element = await item_element.evaluate("""(el, xpath) => {
                                const result = document.evaluate(
                                    xpath, el, null,
                                    XPathResult.FIRST_ORDERED_NODE_TYPE, null
                                );
                                return result.singleNodeValue;
                            }""", relative_selector)
                        
                        if element:
                            value = await extract_value(page, element, attribute, field_name)
                    else:
                        # For depth levels, extract from the page
                        elements = await get_elements(page, selector)
                        if elements:
                            value = await extract_value(page, elements[0], attribute, field_name)
                    
                    data[field_name] = value
                    
                except Exception as e:
                    logger.debug(f"Error extracting field {field_name}: {e}")
                    data[field_name] = None
            
            return data
            
        except Exception as e:
            logger.error(f"Error extracting at depth: {e}")
            return {}
    
    async def _perform_navigation(
        self,
        page: Page,
        from_element: Optional[ElementHandle],
        navigation_action: Dict[str, Any]
    ) -> bool:
        """
        Perform a navigation action.
        
        Args:
            page: Playwright page
            from_element: Element to navigate from (if applicable)
            navigation_action: Action configuration
            
        Returns:
            True if navigation succeeded
        """
        try:
            action_type = navigation_action.get('type', 'click')
            
            if action_type == 'click':
                selector = navigation_action.get('selector', '')
                
                if from_element:
                    # Click within the element
                    click_element = await from_element.query_selector(selector)
                    if click_element:
                        await click_element.click()
                        await page.wait_for_load_state("domcontentloaded")
                        return True
                else:
                    # Click on the page
                    click_element = await page.query_selector(selector)
                    if click_element:
                        await click_element.click()
                        await page.wait_for_load_state("domcontentloaded")
                        return True
            
            elif action_type == 'goto':
                url = navigation_action.get('url', '')
                if url:
                    await page.goto(url, wait_until="domcontentloaded")
                    return True
            
            elif action_type == 'scroll':
                # Scroll to load more content
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await asyncio.sleep(1)
                return True
            
            elif action_type == 'wait':
                # Wait for specific condition
                wait_time = navigation_action.get('time', 1)
                await asyncio.sleep(wait_time)
                return True
            
            return False
            
        except Exception as e:
            logger.error(f"Error performing navigation: {e}")
            return False
    
    async def extract_with_template(
        self,
        page: Page,
        item_element: ElementHandle,
        template: Dict[str, Any],
        item_index: int
    ) -> Optional[ExtractedItem]:
        """
        Extract data using a navigation template.
        
        Args:
            page: Playwright page
            item_element: The item element to extract from
            template: Navigation template with actions and extractors
            item_index: Index of the item
            
        Returns:
            ExtractedItem with merged data
        """
        try:
            item_id = f"item_{item_index}_{datetime.now().strftime('%Y%m%d%H%M%S')}"
            source_urls = [page.url]
            
            # Extract root data
            root_data = {}
            extract_selectors = template.get('extract', [])
            
            for field_config in extract_selectors:
                field_name = field_config.get('field', 'unknown')
                selector = field_config.get('selector', '')
                attribute = field_config.get('attribute', 'text')
                
                try:
                    element = await item_element.query_selector(selector)
                    if element:
                        value = await extract_value(page, element, attribute, field_name)
                        root_data[field_name] = value
                except Exception as e:
                    logger.debug(f"Error extracting {field_name}: {e}")
                    root_data[field_name] = None
            
            # Initialize extracted item
            extracted = ExtractedItem(
                item_id=item_id,
                root_data=root_data,
                depth_data={},
                source_urls=source_urls
            )
            
            # Follow navigation steps
            navigation_steps = template.get('actions', [])
            
            for step_index, step in enumerate(navigation_steps):
                step_type = step.get('type', 'click')
                selector = step.get('selector', '')
                
                try:
                    # Perform navigation
                    if step_type == 'click':
                        if step_index == 0:
                            # First step: click from item element
                            click_el = await item_element.query_selector(selector)
                        else:
                            # Subsequent steps: click from page
                            click_el = await page.query_selector(selector)
                        
                        if click_el:
                            await click_el.click()
                            await page.wait_for_load_state("domcontentloaded")
                            await asyncio.sleep(1)
                            
                            source_urls.append(page.url)
                    
                    # Extract data at this depth if specified
                    depth_extractors = step.get('extract', [])
                    depth_data = {}
                    
                    for field_config in depth_extractors:
                        field_name = field_config.get('field', 'unknown')
                        field_selector = field_config.get('selector', '')
                        attribute = field_config.get('attribute', 'text')
                        
                        try:
                            elements = await get_elements(page, field_selector)
                            if elements:
                                value = await extract_value(page, elements[0], attribute, field_name)
                                depth_data[field_name] = value
                        except Exception as e:
                            logger.debug(f"Error extracting depth field {field_name}: {e}")
                            depth_data[field_name] = None
                    
                    if depth_data:
                        extracted.depth_data[step_index + 1] = depth_data
                    
                except Exception as e:
                    logger.error(f"Error in navigation step {step_index}: {e}")
                    continue
            
            extracted.source_urls = source_urls
            return extracted
            
        except Exception as e:
            logger.error(f"Error extracting with template: {e}")
            return None


class DataMerger:
    """
    Merges data from multiple depths into unified records.
    
    Usage:
        merger = DataMerger()
        merged = merger.merge_depth_data(extracted_items)
    """
    
    def __init__(self):
        self._merge_strategies = {
            'overwrite': self._merge_overwrite,
            'append': self._merge_append,
            'prefix': self._merge_prefix,
        }
    
    def merge_depth_data(
        self,
        items: List[ExtractedItem],
        strategy: str = 'prefix'
    ) -> List[Dict[str, Any]]:
        """
        Merge depth data from all items.
        
        Args:
            items: List of ExtractedItem
            strategy: Merge strategy ('overwrite', 'append', 'prefix')
            
        Returns:
            List of merged dictionaries
        """
        merger_func = self._merge_strategies.get(strategy, self._merge_prefix)
        
        return [merger_func(item) for item in items]
    
    def _merge_overwrite(self, item: ExtractedItem) -> Dict[str, Any]:
        """Merge by overwriting (later depths override earlier)."""
        merged = dict(item.root_data)
        
        for level, data in item.depth_data.items():
            merged.update(data)
        
        merged['_item_id'] = item.item_id
        merged['_source_urls'] = item.source_urls
        
        return merged
    
    def _merge_append(self, item: ExtractedItem) -> Dict[str, Any]:
        """Merge by appending values to lists."""
        merged = {}
        
        # Collect all values for each field
        field_values: Dict[str, List[Any]] = {}
        
        for key, value in item.root_data.items():
            if key not in field_values:
                field_values[key] = []
            field_values[key].append(value)
        
        for level, data in item.depth_data.items():
            for key, value in data.items():
                if key not in field_values:
                    field_values[key] = []
                field_values[key].append(value)
        
        # Convert to final format
        for key, values in field_values.items():
            if len(values) == 1:
                merged[key] = values[0]
            else:
                merged[key] = values
        
        merged['_item_id'] = item.item_id
        merged['_source_urls'] = item.source_urls
        
        return merged
    
    def _merge_prefix(self, item: ExtractedItem) -> Dict[str, Any]:
        """Merge by adding depth prefixes to field names."""
        merged = dict(item.root_data)
        
        for level, data in item.depth_data.items():
            prefix = f"depth{level}_"
            for key, value in data.items():
                merged[f"{prefix}{key}"] = value
        
        merged['_item_id'] = item.item_id
        merged['_source_urls'] = item.source_urls
        merged['_extraction_time'] = item.extraction_time
        
        return merged
    
    def deduplicate_records(
        self,
        records: List[Dict[str, Any]],
        key_fields: Optional[List[str]] = None
    ) -> List[Dict[str, Any]]:
        """
        Remove duplicate records based on key fields.
        
        Args:
            records: List of record dictionaries
            key_fields: Fields to use for deduplication
            
        Returns:
            Deduplicated list
        """
        if not key_fields:
            # Use all fields except metadata
            key_fields = [k for k in records[0].keys() if not k.startswith('_')]
        
        seen = set()
        unique = []
        
        for record in records:
            # Create key from specified fields
            key_parts = []
            for field in key_fields:
                value = record.get(field, '')
                if value:
                    key_parts.append(str(value))
            
            key = '|'.join(key_parts)
            
            if key not in seen:
                seen.add(key)
                unique.append(record)
        
        return unique


# Global instances
depth_aware_extractor = DepthAwareExtractor()
data_merger = DataMerger()


async def extract_all_items(
    page: Page,
    navigation_chain: NavigationChain,
    max_items: Optional[int] = None
) -> List[ExtractedItem]:
    """Convenience function to extract all items."""
    return await depth_aware_extractor.extract_all_items(
        page, navigation_chain, max_items
    )


def merge_depth_data(
    items: List[ExtractedItem],
    strategy: str = 'prefix'
) -> List[Dict[str, Any]]:
    """Convenience function to merge depth data."""
    return data_merger.merge_depth_data(items, strategy)