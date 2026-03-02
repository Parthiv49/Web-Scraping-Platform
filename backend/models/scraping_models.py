"""
Scraping-related data models
"""

from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field, HttpUrl, field_validator
from urllib.parse import urlparse


def validate_url(url: str) -> bool:
    """SSRF protection"""
    try:
        parsed = urlparse(url)
        
        if parsed.scheme not in ['http', 'https']:
            raise ValueError(f"Invalid scheme: {parsed.scheme}")
        
        hostname = parsed.hostname
        if not hostname:
            raise ValueError("Missing hostname")
        
        if hostname.lower() in ['localhost', '127.0.0.1', '0.0.0.0', '::1']:
            raise ValueError("Cannot access localhost")
        
        import ipaddress
        try:
            ip = ipaddress.ip_address(hostname)
            if ip.is_private or ip.is_loopback or ip.is_link_local:
                raise ValueError("Cannot access private IPs")
        except ValueError:
            pass
        
        blocked_domains = ['.local', '.internal', '.lan', '.localhost']
        if any(hostname.endswith(domain) for domain in blocked_domains):
            raise ValueError("Cannot access internal domains")
        
        return True
    except Exception as e:
        raise ValueError(f"Invalid URL: {str(e)}")


class URLAnalysisRequest(BaseModel):
    url: HttpUrl
    
    @field_validator('url')
    @classmethod
    def validate_url_safety(cls, v):
        validate_url(str(v))
        return v


class ElementTag(BaseModel):
    """User-defined tag for element"""
    tag_name: str = Field(..., description="Custom name for the element")
    tag_color: Optional[str] = Field(default="#3b82f6", description="Tag color")


class FieldConfig(BaseModel):
    """Enhanced field configuration with tagging"""
    name: str = Field(..., description="Field name / tag name")
    selector: str = Field(..., description="XPath selector")
    selector_type: str = Field(default="xpath", description="xpath")
    attribute: str = Field(default="text", description="Attribute to extract")
    tag: Optional[ElementTag] = Field(default=None, description="User-defined tag")
    is_list: bool = Field(default=False, description="Extract as list")
    depth: Optional[int] = Field(default=None, description="Depth at which field was selected (0=list, 1=detail)")
    selection_url: Optional[str] = Field(default=None, description="URL where field was selected")
    
    class Config:
        extra = "allow"  # Allow additional fields for flexibility


class ScrapingConfig(BaseModel):
    url: HttpUrl
    fields: List[FieldConfig]
    max_items: int = Field(default=100, ge=0, le=1000000, description="Maximum number of items to scrape. 0 means all data (unlimited).")
    handle_load_more: bool = Field(default=True)
    handle_pagination: bool = Field(default=True)
    handle_infinite_scroll: bool = Field(default=True)
    lazy_load_strategy: str = Field(default="auto", description="auto, scroll, click, wait")
    pagination_strategy: str = Field(default="auto", description="auto, next_button, page_numbers, infinite")
    export_format: str = Field(default="json", description="json, csv, excel, xml")
    headless: bool = Field(default=True)
    session_id: Optional[str] = Field(default=None, description="Session ID for persistence")
    
    # Multi-page pattern
    main_pattern: Optional[Dict[str, str]] = Field(default=None, description="Container and link selector for multi-page scraping")
    is_detail_mode: bool = Field(default=False, description="Did user start selection on a detail page?")
    detail_example_url: Optional[str] = Field(default=None, description="The specific detail page URL where elements were selected")

    @field_validator('url')
    @classmethod
    def validate_url_safety(cls, v):
        validate_url(str(v))
        return v


class MultiPreviewRequest(BaseModel):
    """Request for grouped preview of multiple elements"""
    url: HttpUrl
    fields: List[FieldConfig]
    sample_size: int = Field(default=10)
    is_detail_mode: bool = Field(default=False)
    detail_url: Optional[str] = Field(default=None)
    main_pattern: Optional[Dict[str, str]] = Field(default=None)
    list_url: Optional[str] = Field(default=None, description="Explicit list page URL for depth detection")
    
    def get_list_url(self) -> str:
        """Get the canonical list URL (for depth=0 fields)"""
        if self.list_url:
            return self.list_url
        if not self.is_detail_mode:
            return str(self.url)
        return self.detail_url or str(self.url)
    
    def determine_field_depth(self, field: 'FieldConfig') -> int:
        """Determine the correct depth for a field based on selection URL"""
        if field.depth is not None:
            return field.depth
        if field.selection_url:
            list_url = self.list_url or self.get_list_url()
            list_base = list_url.split('?')[0].rstrip('/')
            sel_base = field.selection_url.split('?')[0].rstrip('/')
            # CRITICAL: If selection URL differs from list URL, it's a detail page field (depth=1)
            if list_base != sel_base:
                return 1
            # If selection URL matches list URL, it's a list page field (depth=0)
            return 0
        return 1 if self.is_detail_mode else 0
    
    @field_validator('url')
    @classmethod
    def validate_url_safety(cls, v):
        validate_url(str(v))
        return v


class JobResponse(BaseModel):
    job_id: str
    status: str
    url: str
    created_at: str


class CrawlConfig(BaseModel):
    start_urls: List[HttpUrl]
    extraction_rules: Dict[str, List[FieldConfig]]
    max_depth: int = Field(default=2, ge=1, le=5)
    max_pages: int = Field(default=50, ge=1, le=500)
    domain_lock: bool = Field(default=True)
    concurrency: int = Field(default=2, ge=1, le=5)
    export_format: str = Field(default="json")

    @field_validator('start_urls')
    @classmethod
    def validate_urls(cls, v):
        for url in v:
            validate_url(str(url))
        return v
