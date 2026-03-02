"""
AI URL Data Extractor - Extract meaningful data from URLs using AI
"""
import logging
from typing import Dict, Any, Optional
from urllib.parse import urlparse, parse_qs, unquote
import re

logger = logging.getLogger(__name__)


# URL patterns for common data types
URL_DATA_PATTERNS = {
    'product_id': [
        r'/product[/-]?(\d+)',
        r'/item[/-]?(\d+)',
        r'/p[/-]?(\d+)',
        r'/id=(\d+)',
        r'[?&]product_id=(\d+)',
    ],
    'category': [
        r'/category/([^/?]+)',
        r'/cat/([^/?]+)',
        r'/c/([^/?]+)',
    ],
    'location': [
        r'll=([-\d.]+),([-\d.]+)',
        r'@([-\d.]+),([-\d.]+)',
        r'center=([-\d.]+),([-\d.]+)',
    ],
    'language': [
        r'/([a-z]{2})/',
        r'[?&]lang=([a-z]{2})',
        r'[?&]locale=([a-z]{2})',
    ],
    'page': [
        r'[?&]page=(\d+)',
        r'/page/(\d+)',
        r'/p/(\d+)',
    ],
}


async def extract_url_data(
    url: str,
    element_text: str = "",
    field_name: str = ""
) -> Dict[str, Any]:
    """
    Extract meaningful data from a URL using pattern matching.
    
    Args:
        url: The URL to extract data from
        element_text: Associated text content from the element
        field_name: Name of the field being extracted
        
    Returns:
        Dict containing extracted data and display value
    """
    try:
        parsed = urlparse(url)
        
        # Extract components
        result = {
            "url": url,
            "path": parsed.path,
            "query": parsed.query,
            "domain": parsed.netloc,
        }
        
        # Extract query parameters
        params = parse_qs(parsed.query)
        result["parameters"] = {k: v[0] if len(v) == 1 else v for k, v in params.items()}
        
        # Apply patterns based on field name
        display_value = element_text or url
        
        field_lower = field_name.lower() if field_name else ""
        
        # Location extraction
        if any(k in field_lower for k in ['location', 'map', 'lat', 'lng', 'coord']):
            coords = extract_coordinates(url)
            if coords:
                result["coordinates"] = coords
                display_value = f"{coords['lat']},{coords['lng']}"
        
        # Product ID extraction
        if any(k in field_lower for k in ['id', 'product', 'item', 'sku']):
            product_id = extract_product_id(url)
            if product_id:
                result["product_id"] = product_id
                display_value = product_id
        
        # Category extraction
        if any(k in field_lower for k in ['category', 'cat']):
            category = extract_category(url)
            if category:
                result["category"] = category
                display_value = category.replace('-', ' ').title()
        
        # Language extraction
        if any(k in field_lower for k in ['lang', 'language', 'locale']):
            lang = extract_language(url)
            if lang:
                result["language"] = lang
                display_value = lang.upper()
        
        # Page number extraction
        if any(k in field_lower for k in ['page', 'num']):
            page = extract_page_number(url)
            if page:
                result["page"] = page
                display_value = f"Page {page}"
        
        # Clean display value
        if display_value and len(display_value) > 100:
            display_value = display_value[:100] + "..."
        
        return {
            "success": True,
            "display_value": display_value,
            "extracted_data": result
        }
        
    except Exception as e:
        logger.error(f"URL data extraction failed: {e}")
        return {
            "success": False,
            "error": str(e),
            "display_value": element_text or url
        }


def extract_coordinates(url: str) -> Optional[Dict[str, str]]:
    """Extract lat/lng coordinates from URL"""
    patterns = [
        r'll=([-+]?\d+\.\d+),([-+]?\d+\.\d+)',
        r'@([-+]?\d+\.\d+),([-+]?\d+\.\d+)',
        r'coords-([-+]?\d+\.\d+),([-+]?\d+\.\d+)',
        r'query=([-+]?\d+\.\d+),([-+]?\d+\.\d+)',
        r'q=([-+]?\d+\.\d+),([-+]?\d+\.\d+)',
        r'center=([-+]?\d+\.\d+),([-+]?\d+\.\d+)',
        r'!3d([-+]?\d+\.\d+).*?!4d([-+]?\d+\.\d+)',
        r"lat=([-+]?\d+\.\d+).+?ln\w*=([-+]?\d+\.\d+)",
        r"latitude=([-+]?\d+\.\d+).+?longitude=([-+]?\d+\.\d+)",
        r"destination=([-+]?\d+\.\d+),([-+]?\d+\.\d+)",
        r"loc=([-+]?\d+\.\d+),([-+]?\d+\.\d+)",
        r"([-+]?\d+\.\d+),\s*([-+]?\d+\.\d+)",
    ]
    
    from urllib.parse import unquote
    url = unquote(url)
    
    for pattern in patterns:
        match = re.search(pattern, url, re.IGNORECASE)
        if match:
            try:
                # Basic validation
                lat, lng = float(match.group(1)), float(match.group(2))
                if -90 <= lat <= 90 and -180 <= lng <= 180:
                    return {
                        "lat": str(lat),
                        "lng": str(lng)
                    }
            except:
                continue
    return None


def extract_product_id(url: str) -> Optional[str]:
    """Extract product/item ID from URL"""
    patterns = [
        r'/product[/-]?(\d+)',
        r'/item[/-]?(\d+)',
        r'/p[/-]?(\d+)',
        r'[?&](?:product_?)?id=(\d+)',
        r'/id/(\d+)',
    ]
    
    for pattern in patterns:
        match = re.search(pattern, url, re.IGNORECASE)
        if match:
            return match.group(1)
    return None


def extract_category(url: str) -> Optional[str]:
    """Extract category from URL"""
    patterns = [
        r'/category/([^/?]+)',
        r'/cat/([^/?]+)',
        r'/c/([^/?]+)',
        r'/collections/([^/?]+)',
    ]
    
    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            category = match.group(1)
            # Decode URL encoding
            return unquote(category)
    return None


def extract_language(url: str) -> Optional[str]:
    """Extract language code from URL"""
    patterns = [
        r'/([a-z]{2})/',
        r'[?&]lang=([a-z]{2})',
        r'[?&]locale=([a-z]{2})',
    ]
    
    for pattern in patterns:
        match = re.search(pattern, url, re.IGNORECASE)
        if match:
            return match.group(1).lower()
    return None


def extract_page_number(url: str) -> Optional[int]:
    """Extract page number from URL"""
    patterns = [
        r'[?&]page=(\d+)',
        r'/page/(\d+)',
        r'/p/(\d+)',
        r'/(\d+)/?(?:\?|$)',
    ]
    
    for pattern in patterns:
        match = re.search(pattern, url, re.IGNORECASE)
        if match:
            try:
                return int(match.group(1))
            except ValueError:
                continue
    return None


def decode_url_path(path: str) -> str:
    """Decode URL-encoded path components"""
    try:
        parts = []
        for part in path.split('/'):
            if part:
                parts.append(unquote(part))
        return '/'.join(parts)
    except Exception:
        return path
