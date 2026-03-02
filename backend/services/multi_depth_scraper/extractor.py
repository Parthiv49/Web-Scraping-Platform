"""
Extraction Engine
=================
Extracts data from pages at different depths.
Merges data from all depth levels into single records.
"""

import asyncio
import logging
from typing import List, Dict, Any, Optional
from playwright.async_api import Page, ElementHandle

from .models import ExtractRule, ScrapedRecord

logger = logging.getLogger(__name__)


class ExtractionEngine:
    """
    Multi-depth data extraction engine.
    
    Features:
    - Extracts data at different depth levels
    - Supports text, attributes, lists
    - Merges depth data into single records
    - Handles dynamic content
    """
    
    def __init__(self):
        self.cache: Dict[str, Any] = {}
    
    async def extract_from_page(
        self,
        page: Page,
        rules: List[ExtractRule],
        depth: int = 0
    ) -> Dict[str, Any]:
        """
        Extract data from current page using rules.
        
        Args:
            page: Playwright page
            rules: Extraction rules to apply
            depth: Current depth level
            
        Returns:
            Dict of extracted field -> value
        """
        data = {}
        
        # Filter rules for this depth
        depth_rules = [r for r in rules if r.depth == depth]
        
        if not depth_rules:
            logger.debug(f"No extraction rules for depth {depth}")
            return data
        
        logger.debug(f"Extracting {len(depth_rules)} fields at depth {depth}")
        
        for rule in depth_rules:
            try:
                value = await self._extract_field(page, rule)
                data[rule.field] = value
                logger.debug(f"  ✓ {rule.field}: {str(value)[:50]}")
            except Exception as e:
                logger.warning(f"  ✗ {rule.field}: {e}")
                data[rule.field] = None
        
        return data
    
    async def extract_from_items(
        self,
        page: Page,
        container_selector: str,
        item_selector: str,
        rules: List[ExtractRule],
        depth: int = 0,
        max_items: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """
        Extract data from multiple items in a container.
        
        Args:
            page: Playwright page
            container_selector: Container CSS selector
            item_selector: Item CSS selector (relative to container)
            rules: Extraction rules
            depth: Current depth
            max_items: Max items to extract
            
        Returns:
            List of extracted data dicts
        """
        results = []
        
        try:
            # Wait for container
            await page.wait_for_selector(container_selector, timeout=5000)
            
            # Get all items
            items = await page.query_selector_all(f"{container_selector} {item_selector}")
            
            if not items:
                logger.warning(f"No items found: {container_selector} {item_selector}")
                return results
            
            # Limit items
            if max_items:
                items = items[:max_items]
            
            logger.info(f"📦 Extracting from {len(items)} items")
            
            # Extract from each item
            for idx, item in enumerate(items):
                item_data = await self._extract_from_element(item, rules, depth)
                
                # Add index
                item_data["_item_index"] = idx
                
                results.append(item_data)
            
            logger.info(f"✅ Extracted {len(results)} items")
            
        except Exception as e:
            logger.error(f"Error extracting items: {e}")
        
        return results
    
    async def _extract_field(
        self,
        page: Page,
        rule: ExtractRule
    ) -> Any:
        """
        Extract a single field from the page.
        
        Args:
            page: Playwright page
            rule: Extraction rule
            
        Returns:
            Extracted value
        """
        if rule.is_list:
            # Extract multiple elements
            elements = await page.query_selector_all(rule.selector)
            values = []
            
            for elem in elements:
                val = await self._extract_value(elem, rule.attribute)
                if val:
                    values.append(val)
            
            return values
        else:
            # Extract single element
            element = await page.query_selector(rule.selector)
            
            if not element:
                return None
            
            return await self._extract_value(element, rule.attribute)
    
    async def _extract_from_element(
        self,
        element: ElementHandle,
        rules: List[ExtractRule],
        depth: int
    ) -> Dict[str, Any]:
        """
        Extract data from a specific element using rules.
        
        Args:
            element: Element to extract from
            rules: Extraction rules
            depth: Current depth
            
        Returns:
            Dict of field -> value
        """
        data = {}
        
        # Filter rules for this depth
        depth_rules = [r for r in rules if r.depth == depth]
        
        for rule in rules:
            try:
                # Query within this element
                if rule.is_list:
                    sub_elements = await element.query_selector_all(rule.selector)
                    values = []
                    for sub_elem in sub_elements:
                        val = await self._extract_value(sub_elem, rule.attribute)
                        if val:
                            values.append(val)
                    data[rule.field] = values
                else:
                    sub_element = await element.query_selector(rule.selector)
                    if sub_element:
                        data[rule.field] = await self._extract_value(sub_element, rule.attribute)
                    else:
                        data[rule.field] = None
                        
            except Exception as e:
                logger.debug(f"Error extracting {rule.field}: {e}")
                data[rule.field] = None
        
        return data
    
    async def _extract_value(
        self,
        element: ElementHandle,
        attribute: str
    ) -> Optional[str]:
        """
        Extract value from element by attribute with validation.
        
        Args:
            element: ElementHandle
            attribute: Attribute name ('text', 'href', 'src', etc.)
            
        Returns:
            Extracted value or None
        """
        try:
            if attribute == "text":
                # Get text content
                text = await element.inner_text()
                return text.strip() if text else None
            
            elif attribute == "html":
                # Get inner HTML
                return await element.inner_html()
            
            elif attribute == "outerHTML":
                # Get outer HTML
                return await element.evaluate("el => el.outerHTML")
            
            else:
                # Get attribute value
                value = await element.get_attribute(attribute)
                return value.strip() if value else None
                
        except Exception as e:
            logger.debug(f"Error extracting attribute {attribute}: {e}")
            return None
    
    def _validate_content(self, value: str, field_name: str = "") -> tuple[bool, str]:
        """Validate extracted content quality."""
        if not value or len(value.strip()) < 2:
            return False, "Empty or too short"
        
        # Blacklist of known bad patterns - expanded list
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
            "popup",
            "close",
            "x",
            "menu",
            "navigation",
            "footer",
            "header",
            "sidebar",
            "advertisement",
            "ad",
            "promo",
            "deal",
            "offer",
            "download",
            "subscribe",
            "sign up",
            "login",
            "register",
            "search",
            "filter",
            "sort",
            "view all",
            "read more",
            "learn more",
            "click here",
            "call now",
            "get quote",
            "book now",
            "buy now",
            "add to cart",
            "cart",
            "checkout",
            "payment",
            "terms",
            "privacy",
            "help",
            "support",
            "contact us",
            "about us",
            "home",
            "back to top",
            "previous",
            "next",
            "page",
            "results",
            "items",
            "showing",
            "of",
            "total",
            "found",
            "search results",
            "no results",
            "not found",
            "error",
            "404",
            "500",
            "server error",
            "connection error",
            "timeout",
            "retry",
            "refresh",
            "reload",
            "try again",
            "under maintenance",
            "coming soon",
            "temporarily unavailable",
            "please try again",
            "we're sorry",
            "technical difficulties",
            "system error"
        ]
        for pattern in bad_patterns:
            if pattern in value.lower():
                return False, f"Contains '{pattern}'"
        
        # Check for excessive whitespace or repeated characters
        if len(value.strip()) != len(value) or len(set(value)) < len(value) / 2:
            return False, "Excessive whitespace or repeated characters"
        
        # Check for placeholder text
        placeholder_patterns = [
            "enter",
            "select",
            "choose",
            "type here",
            "click to",
            "tap to",
            "hover to",
            "scroll to"
        ]
        for pattern in placeholder_patterns:
            if pattern in value.lower():
                return False, f"Contains placeholder text '{pattern}'"
        
        # Field-specific validation
        if "phone" in field_name.lower():
            if not re.search(r'[\d\-()\+\s]{7,}', value):
                return False, "Doesn't look like a phone number"
        
        if "name" in field_name.lower():
            if len(value.strip()) > 100:  # Names shouldn't be this long
                return False, "Name too long"
            # Names shouldn't contain URLs or email-like patterns
            if re.search(r'@|http|www\.|\.com|\.org|\.net', value):
                return False, "Name contains URL or email-like pattern"
        
        if "email" in field_name.lower():
            if "@" not in value or "." not in value:
                return False, "Doesn't look like an email"
            # Basic email format validation
            if not re.match(r'^[^@]+@[^@]+\.[^@]+$', value):
                return False, "Invalid email format"
        
        if "url" in field_name.lower() or "link" in field_name.lower():
            if not re.match(r'^https?://', value) and not re.match(r'^www\.', value):
                return False, "Doesn't look like a valid URL"
        
        if "address" in field_name.lower():
            if len(value.strip()) > 500:  # Addresses shouldn't be this long
                return False, "Address too long"
        
        if "description" in field_name.lower() or "details" in field_name.lower():
            if len(value.strip()) > 2000:  # Descriptions shouldn't be this long
                return False, "Description too long"
        
        return True, "Valid"
    
    async def _extract_with_retry(self, page: Page, selector: str, attribute: str, field_name: str = "") -> Optional[str]:
        """Extract with retry logic and different wait strategies."""
        strategies = [
            {"wait": 0, "description": "Immediate"},
            {"wait": 1000, "description": "1s wait"},
            {"wait": 3000, "description": "3s wait"},
            {"wait": 5000, "description": "5s wait"}
        ]
        
        for strategy in strategies:
            if strategy["wait"] > 0:
                await asyncio.sleep(strategy["wait"] / 1000)
            
            try:
                element = await page.query_selector(selector)
                if element:
                    value = await self._extract_value(element, attribute)
                    if value:
                        is_valid, reason = self._validate_content(value, field_name)
                        if is_valid:
                            return value
                        else:
                            logger.debug(f"Validation failed for {field_name}: {reason}")
            except Exception as e:
                logger.debug(f"Retry strategy '{strategy['description']}' failed: {e}")
        
        return None
    
    def merge_records(
        self,
        base_record: ScrapedRecord,
        new_data: Dict[str, Any]
    ) -> ScrapedRecord:
        """
        Merge new data into existing record.
        
        Args:
            base_record: Base scraped record
            new_data: New data to merge
            
        Returns:
            Updated record
        """
        base_record.merge(new_data)
        return base_record
    
    def create_record(
        self,
        url: str,
        data: Dict[str, Any],
        depth: int = 0,
        parent_url: Optional[str] = None
    ) -> ScrapedRecord:
        """
        Create a new scraped record.
        
        Args:
            url: Record URL
            data: Extracted data
            depth: Navigation depth
            parent_url: Parent page URL
            
        Returns:
            ScrapedRecord
        """
        return ScrapedRecord(
            url=url,
            data=data,
            depth=depth,
            parent_url=parent_url
        )
    
    async def extract_url_from_item(
        self,
        item: ElementHandle,
        link_selector: str
    ) -> Optional[str]:
        """
        Extract URL from item for navigation.
        
        Args:
            item: Item element
            link_selector: Selector for link within item
            
        Returns:
            URL string or None
        """
        try:
            link = await item.query_selector(link_selector)
            if link:
                href = await link.get_attribute("href")
                return href
            return None
        except Exception as e:
            logger.debug(f"Error extracting URL: {e}")
            return None
    
    def get_rules_for_depth(
        self,
        rules: List[ExtractRule],
        depth: int
    ) -> List[ExtractRule]:
        """
        Get all extraction rules for a specific depth.
        
        Args:
            rules: All extraction rules
            depth: Depth level
            
        Returns:
            Filtered rules
        """
        return [r for r in rules if r.depth == depth]
    
    async def wait_for_content(
        self,
        page: Page,
        selector: str,
        timeout: int = 10000
    ) -> bool:
        """
        Wait for content to load.
        
        Args:
            page: Playwright page
            selector: Selector to wait for
            timeout: Timeout in milliseconds
            
        Returns:
            True if found, False otherwise
        """
        try:
            await page.wait_for_selector(selector, timeout=timeout, state="visible")
            return True
        except Exception:
            return False
