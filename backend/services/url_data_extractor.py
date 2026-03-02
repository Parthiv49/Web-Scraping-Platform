import re
import asyncio
from typing import Dict, Any, Optional, List, Tuple, Union
from urllib.parse import urljoin, urlparse, parse_qs
from playwright.async_api import Page, ElementHandle

class URLDataExtractor:
    """
    Enhanced URL-based data extraction system.
    Automatically extracts data from URLs based on their type and attributes.
    
    Supported URL types:
    - Google Maps (coordinates extraction)
    - Images (dimensions, format, metadata)
    - Videos (duration, resolution, platform)
    - Documents (PDF, DOCX, etc.)
    - Social media links (user info, post data)
    - E-commerce (product info, prices)
    """
    
    # Google Maps URL patterns
    GOOGLE_MAPS_PATTERNS = {
        'query': r'query=([-+]?\d+\.\d+),([-+]?\d+\.\d+)',
        'at_coords': r'@([-+]?\d+\.\d+),([-+]?\d+\.\d+)',
        'll_coords': r'll=([-+]?\d+\.\d+),([-+]?\d+\.\d+)',
        'internal': r'!3d([-+]?\d+\.\d+).*?!4d([-+]?\d+\.\d+)',
        'geo_uri': r'geo:([-+]?\d+\.\d+),([-+]?\d+\.\d+)'
    }
    
    # Image URL patterns
    IMAGE_PATTERNS = {
        'dimensions': r'(\d+)x(\d+)',
        'resolution': r'(\d+)x(\d+)',
        'size': r'(\d+)(?:px|pt|em|rem|%|vh|vw)',
        'format': r'\.(jpg|jpeg|png|gif|webp|svg|bmp|ico)(?:\?|$)',
        'cdn_params': r'(?:w|h|width|height|q|quality|f|format)=([^&]+)'
    }
    
    # Video URL patterns
    VIDEO_PATTERNS = {
        'youtube': r'(?:youtube\.com/watch\?v=|youtu\.be/)([a-zA-Z0-9_-]+)',
        'vimeo': r'vimeo\.com/(\d+)',
        'duration': r'duration=(\d+)',
        'resolution': r'(\d+)p',
        'quality': r'(?:quality|q)=(\w+)'
    }
    
    # Platform-specific patterns
    PLATFORM_PATTERNS = {
        'instagram': r'instagram\.com/(?:p|reel)/([a-zA-Z0-9_-]+)',
        'twitter': r'twitter\.com/[^/]+/status/(\d+)',
        'facebook': r'facebook\.com/[^/]+/posts/(\d+)',
        'linkedin': r'linkedin\.com/posts/([^/]+)',
        'amazon': r'amazon\.[^/]+/dp/([A-Z0-9]{10})',
        'ebay': r'ebay\.[^/]+/itm/(\d+)',
        'github': r'github\.com/([^/]+)/([^/]+)(?:/tree/([^/]+))?',
        'npm': r'npmjs\.com/package/([^/]+)'
    }
    
    # Document patterns
    DOCUMENT_PATTERNS = {
        'pdf': r'\.pdf(?:\?|$)',
        'docx': r'\.(docx?|odt)(?:\?|$)',
        'xlsx': r'\.(xlsx?|ods)(?:\?|$)',
        'pptx': r'\.(pptx?|odp)(?:\?|$)'
    }

    def __init__(self):
        self.cache = {}
        self.cache_ttl = 300  # 5 minutes

    async def extract_url_data(
        self, 
        page: Page, 
        element: ElementHandle, 
        attribute: str = "href",
        target_type: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Main entry point for URL data extraction.
        
        Args:
            page: Playwright page object
            element: Element to extract URL from
            attribute: Attribute containing the URL (href, src, data-href, etc.)
            target_type: Specific type to extract (maps, images, videos, etc.)
        
        Returns:
            Dictionary containing extracted data
        """
        try:
            # Get URL from element
            url = await self._get_url_from_element(page, element, attribute)
            if not url:
                return {"error": "No URL found in element"}
            
            # Check cache
            cache_key = f"{url}:{target_type}"
            if cache_key in self.cache:
                cached_data = self.cache[cache_key]
                if self._is_cache_valid(cached_data):
                    return cached_data["data"]
            
            # Determine URL type and extract data
            url_type = target_type or self._classify_url(url)
            extracted_data = await self._extract_by_type(page, url, url_type)
            
            # Cache result
            self.cache[cache_key] = {
                "data": extracted_data,
                "timestamp": asyncio.get_event_loop().time()
            }
            
            return extracted_data
            
        except Exception as e:
            return {"error": f"Extraction failed: {str(e)}"}

    async def _get_url_from_element(
        self, 
        page: Page, 
        element: ElementHandle, 
        attribute: str
    ) -> Optional[str]:
        """Extract URL from element attribute or descendants"""
        try:
            # Try direct attribute
            url = await element.get_attribute(attribute)
            if url:
                return urljoin(page.url, url)
            
            # Try data-href for dynamic sites
            if attribute == "href":
                data_url = await element.get_attribute("data-href")
                if data_url:
                    return urljoin(page.url, data_url)
            
            # Search descendants for links
            links = await element.query_selector_all("a[href], [data-href]")
            for link in links:
                href = await link.get_attribute("href") or await link.get_attribute("data-href")
                if href:
                    return urljoin(page.url, href)
            
            return None
            
        except Exception:
            return None

    def _classify_url(self, url: str) -> str:
        """Classify URL type based on patterns"""
        if not url:
            return "unknown"
        
        url_lower = url.lower()
        
        # Google Maps
        if any(pattern in url_lower for pattern in ["google.com/maps", "maps.google.com"]):
            return "maps"
        
        # Images
        if any(pattern in url_lower for pattern in [".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg"]):
            return "image"
        
        # Videos
        if any(pattern in url_lower for pattern in ["youtube.com", "vimeo.com", ".mp4", ".webm", ".avi"]):
            return "video"
        
        # Documents
        if any(pattern in url_lower for pattern in [".pdf", ".doc", ".docx", ".xlsx", ".ppt"]):
            return "document"
        
        # Social media
        if "instagram.com" in url_lower:
            return "instagram"
        if "twitter.com" in url_lower:
            return "twitter"
        if "facebook.com" in url_lower:
            return "facebook"
        if "linkedin.com" in url_lower:
            return "linkedin"
        
        # E-commerce
        if "amazon." in url_lower:
            return "amazon"
        if "ebay." in url_lower:
            return "ebay"
        
        # Code repositories
        if "github.com" in url_lower:
            return "github"
        if "npmjs.com" in url_lower:
            return "npm"
        
        return "generic"

    async def _extract_by_type(self, page: Page, url: str, url_type: str) -> Dict[str, Any]:
        """Extract data based on URL type"""
        base_data = {
            "url": url,
            "type": url_type,
            "extracted_at": asyncio.get_event_loop().time()
        }
        
        if url_type == "maps":
            return {**base_data, **await self._extract_maps_data(url)}
        
        elif url_type == "image":
            return {**base_data, **await self._extract_image_data(page, url)}
        
        elif url_type == "video":
            return {**base_data, **await self._extract_video_data(url)}
        
        elif url_type == "document":
            return {**base_data, **await self._extract_document_data(url)}
        
        elif url_type in ["instagram", "twitter", "facebook", "linkedin"]:
            return {**base_data, **await self._extract_social_data(url, url_type)}
        
        elif url_type in ["amazon", "ebay"]:
            return {**base_data, **await self._extract_ecommerce_data(url, url_type)}
        
        elif url_type in ["github", "npm"]:
            return {**base_data, **await self._extract_code_data(url, url_type)}
        
        else:
            return {**base_data, "note": "Generic URL - no specific extraction"}

    def _extract_maps_data(self, url: str) -> Dict[str, Any]:
        """Extract coordinates and location data from Google Maps URLs"""
        data = {"service": "google_maps"}
        
        # Try all coordinate patterns
        for pattern_name, pattern in self.GOOGLE_MAPS_PATTERNS.items():
            match = re.search(pattern, url)
            if match:
                if pattern_name in ["query", "at_coords", "ll_coords", "geo_uri"]:
                    lat, lon = match.groups()
                    data.update({
                        "latitude": float(lat),
                        "longitude": float(lon),
                        "coordinates": f"{lat},{lon}",
                        "coordinate_source": pattern_name
                    })
                elif pattern_name == "internal":
                    lat, lon = match.groups()
                    data.update({
                        "latitude": float(lat),
                        "longitude": float(lon),
                        "coordinates": f"{lat},{lon}",
                        "coordinate_source": "internal_format"
                    })
                break
        
        # Extract place name if present
        place_match = re.search(r'place/([^/]+)', url)
        if place_match:
            data["place_name"] = place_match.group(1).replace('+', ' ')
        
        # Extract query parameters
        parsed = urlparse(url)
        query_params = parse_qs(parsed.query)
        if query_params:
            data["query_params"] = query_params
        
        return data

    async def _extract_image_data(self, page: Page, url: str) -> Dict[str, Any]:
        """Extract image metadata"""
        data = {"service": "image"}
        
        # Extract format
        format_match = re.search(self.IMAGE_PATTERNS['format'], url)
        if format_match:
            data["format"] = format_match.group(1)
        
        # Extract dimensions from URL
        dim_match = re.search(self.IMAGE_PATTERNS['dimensions'], url)
        if dim_match:
            width, height = dim_match.groups()
            data.update({
                "width": int(width),
                "height": int(height),
                "aspect_ratio": round(int(width) / int(height), 2)
            })
        
        # Try to get actual image dimensions via JavaScript
        try:
            dimensions = await page.evaluate(f"""
                () => new Promise((resolve) => {{
                    const img = new Image();
                    img.onload = () => resolve({{
                        naturalWidth: img.naturalWidth,
                        naturalHeight: img.naturalHeight,
                        aspectRatio: img.naturalWidth / img.naturalHeight
                    }});
                    img.onerror = () => resolve(null);
                    img.src = '{url}';
                }})
            """)
            
            if dimensions:
                data.update({
                    "actual_width": dimensions["naturalWidth"],
                    "actual_height": dimensions["naturalHeight"],
                    "actual_aspect_ratio": round(dimensions["aspectRatio"], 2)
                })
        except:
            pass
        
        # Extract CDN parameters
        cdn_params = re.findall(self.IMAGE_PATTERNS['cdn_params'], url)
        if cdn_params:
            data["cdn_params"] = cdn_params
        
        return data

    def _extract_video_data(self, url: str) -> Dict[str, Any]:
        """Extract video metadata"""
        data = {"service": "video"}
        
        # Extract platform and ID
        for platform, pattern in self.VIDEO_PATTERNS.items():
            if platform in ["youtube", "vimeo"]:
                match = re.search(pattern, url)
                if match:
                    data.update({
                        "platform": platform,
                        "video_id": match.group(1)
                    })
                    break
        
        # Extract duration
        duration_match = re.search(self.VIDEO_PATTERNS['duration'], url)
        if duration_match:
            data["duration_seconds"] = int(duration_match.group(1))
        
        # Extract resolution
        resolution_match = re.search(self.VIDEO_PATTERNS['resolution'], url)
        if resolution_match:
            data["resolution"] = f"{resolution_match.group(1)}p"
        
        # Extract quality
        quality_match = re.search(self.VIDEO_PATTERNS['quality'], url)
        if quality_match:
            data["quality"] = quality_match.group(1)
        
        return data

    def _extract_document_data(self, url: str) -> Dict[str, Any]:
        """Extract document metadata"""
        data = {"service": "document"}
        
        # Determine document type
        for doc_type, pattern in self.DOCUMENT_PATTERNS.items():
            if re.search(pattern, url):
                data["document_type"] = doc_type
                break
        
        # Extract filename
        filename_match = re.search(r'/([^/]+)\.(?:pdf|docx?|xlsx?|pptx?)', url)
        if filename_match:
            data["filename"] = filename_match.group(1)
        
        return data

    def _extract_social_data(self, url: str, platform: str) -> Dict[str, Any]:
        """Extract social media post/user data"""
        data = {"service": platform}
        
        # Extract post ID
        pattern = self.PLATFORM_PATTERNS.get(platform)
        if pattern:
            match = re.search(pattern, url)
            if match:
                if platform == "instagram":
                    data["post_id"] = match.group(1)
                elif platform == "twitter":
                    data["tweet_id"] = match.group(1)
                elif platform == "facebook":
                    data["post_id"] = match.group(1)
                elif platform == "linkedin":
                    data["post_id"] = match.group(1)
        
        # Extract username/profile
        username_match = re.search(r'/([^/]+)/', url.replace('www.', ''))
        if username_match:
            username = username_match.group(1)
            if username not in ["posts", "status", "p", "reel"]:
                data["username"] = username
        
        return data

    def _extract_ecommerce_data(self, url: str, platform: str) -> Dict[str, Any]:
        """Extract e-commerce product data"""
        data = {"service": platform}
        
        # Extract product ID
        pattern = self.PLATFORM_PATTERNS.get(platform)
        if pattern:
            match = re.search(pattern, url)
            if match:
                if platform == "amazon":
                    data["product_id"] = match.group(1)
                elif platform == "ebay":
                    data["item_id"] = match.group(1)
        
        # Extract price if present in URL
        price_match = re.search(r'[\$€£¥](\d+(?:\.\d{2})?)', url)
        if price_match:
            data["price"] = float(price_match.group(1))
        
        return data

    def _extract_code_data(self, url: str, platform: str) -> Dict[str, Any]:
        """Extract code repository data"""
        data = {"service": platform}
        
        # Extract repository info
        if platform == "github":
            match = re.search(self.PLATFORM_PATTERNS['github'], url)
            if match:
                data.update({
                    "owner": match.group(1),
                    "repository": match.group(2),
                    "branch": match.group(3) if match.group(3) else "main"
                })
        
        elif platform == "npm":
            match = re.search(self.PLATFORM_PATTERNS['npm'], url)
            if match:
                data["package_name"] = match.group(1)
        
        return data

    def _is_cache_valid(self, cached_data: Dict) -> bool:
        """Check if cached data is still valid"""
        current_time = asyncio.get_event_loop().time()
        return (current_time - cached_data["timestamp"]) < self.cache_ttl

    def clear_cache(self):
        """Clear the extraction cache"""
        self.cache.clear()

    async def extract_from_text(self, text: str) -> List[Dict[str, Any]]:
        """Extract URLs and their data from text content"""
        # Find all URLs in text
        url_pattern = r'https?://[^\s<>"{}|\\^`\[\]]+'
        urls = re.findall(url_pattern, text)
        
        results = []
        for url in urls:
            # Clean URL (remove trailing punctuation)
            clean_url = re.sub(r'[.,;:!?]$', '', url)
            
            # Create a mock page and element for text extraction
            # For text-based extraction, we'll use direct URL analysis
            url_type = self._classify_url(clean_url)
            extracted_data = await self._extract_by_type(None, clean_url, url_type)
            results.append(extracted_data)
        
        return results

    def get_supported_types(self) -> List[str]:
        """Get list of supported URL types"""
        return [
            "maps", "image", "video", "document", 
            "instagram", "twitter", "facebook", "linkedin",
            "amazon", "ebay", "github", "npm", "generic"
        ]