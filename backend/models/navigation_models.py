"""
Navigation-related data models
"""

from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field, HttpUrl


class NavigationRecordRequest(BaseModel):
    """Request for recording a navigation click"""
    from_url: str
    to_url: str
    click_selector: str
    element_text: Optional[str] = None
    # Ground-truth container selector detected at click time in the browser iframe.
    # When provided, this overrides auto-detection and eliminates container guessing.
    container_selector: Optional[str] = None


class FieldsRecordRequest(BaseModel):
    """Request for recording field selections"""
    url: str
    fields: List[Dict[str, Any]]
    page_type: str = "detail"
    listing_container: Optional[str] = None
    depth: int = Field(default=0, description="Navigation depth: 0=list, 1=detail, 2=deeper")


class ListingContainerRequest(BaseModel):
    """Request for recording listing container"""
    url: str
    container_selector: str
    item_count: int


class TemplateGenerateRequest(BaseModel):
    """Request for generating navigation template"""
    start_url: str
    name: Optional[str] = None


class TemplateReplayRequest(BaseModel):
    """Request for replaying a navigation template"""
    template: Dict[str, Any]
    max_items: Optional[int] = None
    sample_preview: bool = Field(default=False, description="Preview first 3 items only")
    storage_state: Optional[str] = None


class ScrollRecordRequest(BaseModel):
    """Request for recording scroll action"""
    url: str
    scroll_x: int
    scroll_y: int


class URLChangeRecordRequest(BaseModel):
    """Request for recording URL change"""
    from_url: str
    to_url: str
    change_type: str = "navigation"  # 'navigation', 'redirect', 'route_change'
