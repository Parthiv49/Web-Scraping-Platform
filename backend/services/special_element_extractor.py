"""
Special Element Extractor
Handles advanced extraction scenarios:
1. URL Redirect Scraping - Extracts data from URLs that buttons/links point to
2. Clipboard Data Extraction - Extracts data from copy-to-clipboard buttons
"""

import re
import asyncio
import logging
from typing import Dict, Any, Optional, List, Union
from urllib.parse import urljoin, urlparse
from playwright.async_api import Page, ElementHandle, async_playwright
from services.base_extractor import extract_coords_from_url

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class SpecialElementExtractor:
    """
    Extracts data from special element types:
    - Buttons/links that redirect to URLs (scrapes the target page)
    - Copy-to-clipboard buttons (extracts the copyable data)
    """

    # Patterns to detect copy/clipboard buttons
    CLIPBOARD_PATTERNS = {
        'class_names': [
            r'copy', r'clipboard', r'copy-btn', r'copy-button', r'btn-copy',
            r'copy-icon', r'copy-text', r'copy-link', r'copy-url',
            r'clipboard-btn', r'clipboard-button', r'copy-to-clipboard',
            r'copy-code', r'copy-data', r'copy-value'
        ],
        'attributes': [
            'data-clipboard-text', 'data-copy', 'data-copy-text',
            'data-clipboard-target', 'data-copy-target',
            'data-clipboard-value', 'data-copy-value',
            'data-clipboard', 'data-copy-url', 'data-copy-link'
        ],
        'text_patterns': [
            r'^copy$', r'^copy\s+', r'copy\s+to\s+clipboard',
            r'^copy\s+link', r'^copy\s+url', r'^copy\s+text',
            r'^copy\s+code', r'^copy\s+address', r'^copy\s+phone',
            r'📋', r'📝', r'copy\s+icon', r'duplicate'
        ]
    }

    # Patterns to detect URL redirect buttons
    URL_REDIRECT_PATTERNS = {
        'attributes': [
            'href', 'data-href', 'data-url', 'data-link', 'data-target',
            'data-redirect', 'data-navigation', 'data-page-url'
        ],
        'onclick_patterns': [
            r'location\.href\s*=\s*["\']([^"\']+)["\']',
            r'location\.replace\(["\']([^"\']+)["\']\)',
            r'location\.assign\(["\']([^"\']+)["\']\)',
            r'window\.open\(["\']([^"\']+)["\']',
            r'navigate\(["\']([^"\']+)["\']\)',
            r'goTo\(["\']([^"\']+)["\']\)',
            r'router\.push\(["\']([^"\']+)["\']\)',
            r'router\.navigate\(["\']([^"\']+)["\']\)',
            r'history\.pushState\([^,]+,\s*[^,]+,\s*["\']([^"\']+)["\']\)',
            r'history\.replaceState\([^,]+,\s*[^,]+,\s*["\']([^"\']+)["\']\)'
        ]
    }

    def __init__(self):
        self._cache = {}
        self._cache_ttl = 300  # 5 minutes

    async def extract_special_element(
        self,
        page: Page,
        element: ElementHandle,
        field_name: str = "",
        scrape_target_url: bool = True,
        max_redirect_depth: int = 1
    ) -> Dict[str, Any]:
        """
        Main entry point for special element extraction.

        Args:
            page: Playwright page object
            element: Element to analyze
            field_name: Name of the field being extracted
            scrape_target_url: Whether to scrape data from target URLs
            max_redirect_depth: How deep to follow redirects

        Returns:
            Dictionary with extracted data
        """
        result = {
            "original_text": "",
            "element_type": "unknown",
            "extracted_data": None,
            "target_url": None,
            "clipboard_data": None,
            "is_special_element": False
        }

        try:
            # Get original text
            result["original_text"] = await element.inner_text() or ""
            result["original_text"] = result["original_text"].strip()

            # Check for clipboard functionality
            clipboard_data = await self._extract_clipboard_data(page, element)
            if clipboard_data:
                result["is_special_element"] = True
                result["element_type"] = "clipboard_button"
                result["clipboard_data"] = clipboard_data
                result["extracted_data"] = clipboard_data.get("value") or clipboard_data.get("text")
                logger.info(f"📋 Clipboard data extracted for {field_name}: {result['extracted_data'][:50] if result['extracted_data'] else 'None'}...")
                return result

            # Check for URL redirect
            url_data = await self._extract_redirect_url(page, element)
            if url_data and url_data.get("url"):
                result["is_special_element"] = True
                result["element_type"] = "url_redirect"
                result["target_url"] = url_data["url"]

                # Scrape the target URL if requested
                if scrape_target_url and max_redirect_depth > 0:
                    scraped_data = await self._scrape_target_url(
                        url_data["url"],
                        field_name=field_name
                    )
                    result["scraped_data"] = scraped_data
                    result["extracted_data"] = scraped_data.get("extracted_value") or scraped_data.get("title") or url_data["url"]
                else:
                    result["extracted_data"] = url_data["url"]

                logger.info(f"🔗 URL redirect found for {field_name}: {url_data['url'][:60]}...")
                return result

            return result

        except Exception as e:
            logger.error(f"Error in special element extraction: {e}")
            result["error"] = str(e)
            return result

    async def _extract_clipboard_data(
        self,
        page: Page,
        element: ElementHandle
    ) -> Optional[Dict[str, Any]]:
        """
        Extract data from copy-to-clipboard buttons (RAW).
        """
        try:
            # Method 1: Check direct attributes
            for attr in self.CLIPBOARD_PATTERNS['attributes']:
                value = await element.get_attribute(attr)
                if value:
                    return {
                        "type": "clipboard_attribute",
                        "attribute": attr,
                        "value": value,
                        "source": "element_attribute"
                    }

            # Method 2: Check for explicit clipboard.js target
            data_clipboard_target = await element.get_attribute("data-clipboard-target")
            if data_clipboard_target:
                target_data = await self._extract_from_target_selector(page, data_clipboard_target)
                if target_data:
                    return {
                        "type": "clipboard_target",
                        "target_selector": data_clipboard_target,
                        "value": target_data,
                        "source": "clipboard_target"
                    }

            return None

        except Exception as e:
            logger.debug(f"Clipboard extraction error: {e}")
            return None

    async def _extract_from_target_selector(
        self,
        page: Page,
        selector: str
    ) -> Optional[str]:
        """
        Extract text/value from a target element using a selector.
        """
        try:
            target = await page.query_selector(selector)
            if not target:
                return None

            # Try different attributes
            value = await target.get_attribute("value")
            if value:
                return value

            text = await target.get_attribute("data-value") or await target.get_attribute("data-text")
            if text:
                return text

            # Try inner text
            inner_text = await target.inner_text()
            if inner_text:
                return inner_text.strip()

            return None

        except Exception as e:
            logger.debug(f"Extract from target error: {e}")
            return None

    async def _extract_redirect_url(
        self,
        page: Page,
        element: ElementHandle
    ) -> Optional[Dict[str, Any]]:
        """
        Extract URL that an element redirects to.
        """
        try:
            # Method 1: Direct href attribute
            for attr in ['href', 'data-href', 'data-url', 'data-link', 'data-target']:
                url = await element.get_attribute(attr)
                if url and url != '#' and not url.startswith('javascript:'):
                    absolute_url = urljoin(page.url, url)
                    return {
                        "url": absolute_url,
                        "source": attr,
                        "type": "direct_link"
                    }

            # Method 2: Check for onclick handlers with navigation
            onclick = await element.get_attribute("onclick")
            if onclick:
                for pattern in self.URL_REDIRECT_PATTERNS['onclick_patterns']:
                    match = re.search(pattern, onclick, re.IGNORECASE)
                    if match:
                        url = match.group(1)
                        absolute_url = urljoin(page.url, url)
                        return {
                            "url": absolute_url,
                            "source": "onclick",
                            "type": "javascript_navigation",
                            "pattern": pattern
                        }

            # Method 3: Check for data attributes with URLs
            all_attrs = await page.evaluate("""(element) => {
                const attrs = {};
                for (const attr of element.attributes) {
                    if (attr.value && (
                        attr.value.includes('http') ||
                        attr.value.startsWith('/') ||
                        attr.value.startsWith('./') ||
                        attr.value.startsWith('../')
                    )) {
                        attrs[attr.name] = attr.value;
                    }
                }
                return attrs;
            }""", element)

            if all_attrs:
                for attr_name, attr_value in all_attrs.items():
                    if attr_value and attr_value != '#' and not attr_value.startswith('javascript:'):
                        absolute_url = urljoin(page.url, attr_value)
                        return {
                            "url": absolute_url,
                            "source": f"data_attribute:{attr_name}",
                            "type": "data_attribute_link"
                        }

            # Method 4: Check child anchor tags
            child_anchor = await element.query_selector("a[href]")
            if child_anchor:
                href = await child_anchor.get_attribute("href")
                if href and href != '#' and not href.startswith('javascript:'):
                    absolute_url = urljoin(page.url, href)
                    return {
                        "url": absolute_url,
                        "source": "child_anchor",
                        "type": "nested_link"
                    }

            # Method 5: Check for form submission
            form = await element.evaluate("el => el.closest('form')")
            if form:
                action = await page.evaluate("form => form.getAttribute('action')", form)
                if action:
                    absolute_url = urljoin(page.url, action)
                    return {
                        "url": absolute_url,
                        "source": "form_action",
                        "type": "form_submission"
                    }

            return None

        except Exception as e:
            logger.debug(f"Redirect URL extraction error: {e}")
            return None

    async def _scrape_target_url(
        self,
        url: str,
        field_name: str = "",
        timeout: int = 10000
    ) -> Dict[str, Any]:
        """
        Scrape data from a target URL.
        """
        cache_key = f"scrape:{url}"
        if cache_key in self._cache:
            cached = self._cache[cache_key]
            if asyncio.get_event_loop().time() - cached["timestamp"] < self._cache_ttl:
                return cached["data"]

        result = {
            "url": url,
            "title": None,
            "description": None,
            "extracted_value": None,
            "page_type": "unknown",
            "success": False
        }

        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(
                    headless=True,
                    args=[
                        "--disable-http2",
                        "--disable-gpu",
                        "--disable-dev-shm-usage",
                        "--no-sandbox",
                        "--disable-setuid-sandbox",
                        "--disable-blink-features=AutomationControlled",
                    ]
                )
                context = await browser.new_context(
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
                    ignore_https_errors=True,
                    viewport={"width": 1920, "height": 1080}
                )
                page = await context.new_page()

                try:
                    # Navigate with timeout
                    response = await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
                    await asyncio.sleep(1)  # Brief wait for dynamic content

                    # Extract basic page info
                    title = await page.title()
                    result["title"] = title

                    # Try to extract meaningful data based on URL type
                    url_lower = url.lower()

                    # Google Maps
                    if "google.com/maps" in url_lower or "maps.google.com" in url_lower:
                        result["page_type"] = "google_maps"
                        coords = extract_coords_from_url(url)
                        if coords:
                            result["extracted_value"] = coords
                            result["coordinates"] = coords

                    # Phone/tel links
                    elif url.startswith("tel:"):
                        result["page_type"] = "phone_link"
                        result["extracted_value"] = url.replace("tel:", "")
                        result["phone_number"] = url.replace("tel:", "")

                    # Email/mailto links
                    elif url.startswith("mailto:"):
                        result["page_type"] = "email_link"
                        result["extracted_value"] = url.replace("mailto:", "").split("?")[0]
                        result["email"] = result["extracted_value"]

                    # WhatsApp
                    elif "wa.me" in url_lower or "whatsapp.com" in url_lower:
                        result["page_type"] = "whatsapp"
                        phone_match = re.search(r'\d+', url)
                        if phone_match:
                            result["extracted_value"] = phone_match.group()
                            result["phone_number"] = phone_match.group()

                    # Generic page - extract title and meta description
                    else:
                        result["page_type"] = "generic_page"
                        result["extracted_value"] = title

                        # Try to get meta description
                        try:
                            meta_desc = await page.get_attribute('meta[name="description"]', "content")
                            if meta_desc:
                                result["description"] = meta_desc
                        except:
                            pass

                    result["success"] = True

                finally:
                    await browser.close()

            # Cache result
            self._cache[cache_key] = {
                "data": result,
                "timestamp": asyncio.get_event_loop().time()
            }

            return result

        except Exception as e:
            logger.warning(f"Failed to scrape target URL {url}: {e}")
            result["error"] = str(e)
            result["extracted_value"] = url  # Fallback to URL itself
            return result

    # Removed local _extract_coords_from_url in favor of shared base_extractor version

    def clear_cache(self):
        """Clear the extraction cache."""
        self._cache.clear()


# Convenience function for direct usage
async def extract_special_element(
    page: Page,
    element: ElementHandle,
    field_name: str = "",
    scrape_target_url: bool = True
) -> Dict[str, Any]:
    """
    Convenience function to extract special element data.
    """
    extractor = SpecialElementExtractor()
    return await extractor.extract_special_element(
        page=page,
        element=element,
        field_name=field_name,
        scrape_target_url=scrape_target_url
    )
