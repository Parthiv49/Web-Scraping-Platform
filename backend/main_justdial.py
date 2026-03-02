"""
Universal Web Scraping Platform - JustDial Multi-City Edition
"""

import sys
import asyncio
import re
from typing import List, Optional, Dict, Any

# JustDial Multi-City Support
JUSTDIAL_CITIES = [
    "Mumbai", "Delhi", "Bangalore", "Hyderabad", "Ahmedabad", "Surat", "Chennai", "Kolkata", "Pune", "Jaipur", "Lucknow",
    "Kanpur", "Nagpur", "Indore", "Thane", "Bhopal", "Visakhapatnam", "Pimpri-Chinchwad", "Patna", "Vadodara", "Ghaziabad",
    "Ludhiana", "Agra", "Nashik", "Faridabad", "Meerut", "Rajkot", "Kalyan-Dombivli", "Vasai-Virar", "Varanasi", "Srinagar",
    "Aurangabad", "Dhanbad", "Amritsar", "Navi Mumbai", "Prayagraj", "Ranchi", "Howrah", "Coimbatore", "Jabalpur", "Gwalior",
    "Vijayawada", "Jodhpur", "Madurai", "Raipur", "Kota", "Guwahati", "Chandigarh", "Solapur", "Hubballi-Dharwad", "Bareilly"
]

def get_justdial_city(url: str) -> Optional[str]:
    """Extract city from JustDial URL"""
    # Matches: justdial.com/Mumbai/Real-Estate-Agents/...
    match = re.search(r'justdial\.com/([^/]+)/', url, re.I)
    if match:
        city_slug = match.group(1)
        # Check if it's in our city list (case-insensitive)
        for c in JUSTDIAL_CITIES:
            if c.lower().replace(" ", "-") == city_slug.lower():
                return c
    return None

def generate_justdial_city_urls(original_url: str) -> List[str]:
    """Generate URLs for all cities based on original URL"""
    city_slug_match = re.search(r'justdial\.com/([^/]+)/', original_url, re.I)
    if not city_slug_match:
        return [original_url]
    
    city_slug = city_slug_match.group(1)
    urls = []
    
    for target_city in JUSTDIAL_CITIES:
        target_slug = target_city.replace(" ", "-")
        # Replace the first occurrence of the city slug
        new_url = original_url.replace(f"justdial.com/{city_slug}/", f"justdial.com/{target_slug}/", 1)
        urls.append(new_url)
    return urls

# Windows fix
if sys.platform == 'win32':
    # Playwright requires ProactorEventLoop on Windows (default in Python 3.8+)
    # SelectorEventLoop does not support subprocesses which causes NotImplementedError
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import os
import time
import json
import uuid
import traceback
from typing import List, Optional, Dict, Any
from datetime import datetime, timedelta
from contextlib import asynccontextmanager
from urllib.parse import urlparse

import concurrent.futures
from fastapi import FastAPI, HTTPException, BackgroundTasks, Request, Body
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, HttpUrl, Field, field_validator, ConfigDict
from playwright.async_api import async_playwright

from services.rendering_detector import RenderingDetector
from services.advanced_scraper_engine import AdvancedScraperEngine
from services.multi_element_picker import MultiElementPicker
from services.export_manager import ExportManager
from services.lazy_load_handler import LazyLoadHandler
from services.universal_content_loader import UniversalContentLoader, ContentLoadingType
from services.crawl_engine import CrawlEngine
from services.parallel_scraper import ParallelScraperEngine
from services.auto_pagination_detector import AutoPaginationDetector
from services.enhanced_element_picker import EnhancedElementPicker
from services.child_element_detector import ChildElementDetector
from services.user_preference_service import user_preference_service, get_user_preferences, update_user_preferences, set_quality_preference, set_strategy_preference
# Import deep navigation modules (lazy loaded to avoid circular deps)
# These are imported within functions as needed
from ai import WebsiteClassifier, get_llm_client

# Import routers
from routers.deep_navigation import router as deep_nav_router
from routers.navigation import router as navigation_router
from routers.deep_navigation_v2 import router as deep_nav_v2_router
from routers.multi_depth_scraping import router as multi_depth_router
from routers.workflow import router as workflow_router

# Import V2 services
from services.preview_service_v2 import PreviewServiceV2
from services.universal_preview_service import UniversalPreviewService
from services.universal_selector_generator import UniversalSelectorGenerator

# Global services
detector = None
scraper_engine = None
multi_picker = None
export_manager = None
lazy_load_handler = None
content_loader = None  # Universal content loader
classifier = None # AI Website Classifier
crawl_engine = None # Multi-page Crawl Engine
parallel_scraper = None # NEW: Super-fast parallel scraper
auto_pagination = None # NEW: Auto pagination detector

# Storage
scraping_jobs = {}
active_stop_events = {} # Dict[job_id, asyncio.Event]
preview_cache = {}
analysis_cache = {} # Cache for analyze-url results
ANALYSIS_CACHE_TTL = 3600 # 1 hour

# Constants
RATE_LIMIT = 100
RATE_LIMIT_WINDOW = 60
JOB_RETENTION_HOURS = 24
request_counts = {}

# Security validation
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
        raise HTTPException(status_code=400, detail=f"Invalid URL: {str(e)}")

async def check_rate_limit(request: Request):
    """Rate limiting by IP"""
    client_ip = request.client.host
    current_time = time.time()
    
    request_counts[client_ip] = [
        ts for ts in request_counts.get(client_ip, [])
        if current_time - ts < RATE_LIMIT_WINDOW
    ]
    
    if len(request_counts.get(client_ip, [])) >= RATE_LIMIT:
        raise HTTPException(status_code=429, detail="Rate limit exceeded")
    
    if client_ip not in request_counts:
        request_counts[client_ip] = []
    request_counts[client_ip].append(current_time)

async def cleanup_old_jobs():
    """Background cleanup task"""
    while True:
        try:
            await asyncio.sleep(3600)
            current_time = datetime.now()
            jobs_to_delete = []
            
            for job_id, job in scraping_jobs.items():
                if job.get("status") in ["completed", "failed"]:
                    created_at = datetime.fromisoformat(job.get("created_at", current_time.isoformat()))
                    if current_time - created_at > timedelta(hours=JOB_RETENTION_HOURS):
                        jobs_to_delete.append(job_id)
            
            for job_id in jobs_to_delete:
                del scraping_jobs[job_id]
            
            if jobs_to_delete:
                print(f"[OK] Cleaned {len(jobs_to_delete)} old jobs")
        except Exception as e:
            print(f"[WARN] Cleanup error: {e}")

@asynccontextmanager
async def lifespan(app: FastAPI):
    global detector, scraper_engine, multi_picker, export_manager, lazy_load_handler, content_loader, classifier, crawl_engine, parallel_scraper, auto_pagination
    
    try:
        detector = RenderingDetector()
        scraper_engine = AdvancedScraperEngine()
        multi_picker = MultiElementPicker()
        export_manager = ExportManager()
        lazy_load_handler = LazyLoadHandler()
        content_loader = UniversalContentLoader()
        classifier = WebsiteClassifier(get_llm_client())
        crawl_engine = CrawlEngine()
        parallel_scraper = ParallelScraperEngine(max_concurrent_pages=10, max_retries=3)
        auto_pagination = AutoPaginationDetector()
        
        # FIX BUG 1: Expose multi_picker on app.state so navigation routers can
        # retrieve auto-detected containers without needing a Playwright page object.
        app.state.multi_picker = multi_picker
        
        print("[OK] All services initialized (Universal Content Loading + Parallel Scraper)")
        cleanup_task = asyncio.create_task(cleanup_old_jobs())
        
    except Exception as e:
        print(f"[ERROR] Initialization error: {e}")
        raise
    
    yield
    
    try:
        cleanup_task.cancel()
        if scraper_engine:
            await scraper_engine.cleanup()
        if multi_picker:
            await multi_picker.cleanup()
        print("[OK] Cleanup completed")
    except Exception as e:
        print(f"[WARN] Cleanup warning: {e}")

app = FastAPI(
    title="Universal Web Scraping Platform",
    version="1.0.0",
    description="Visual element picker, multi-element selection, tagging, previews, lazy loading, pagination, export formats",
    lifespan=lifespan
)

ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://localhost:3001",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:3001",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(deep_nav_router)
app.include_router(navigation_router)
app.include_router(deep_nav_v2_router)
app.include_router(multi_depth_router)
app.include_router(workflow_router)

# ============ Models ============

class URLAnalysisRequest(BaseModel):
    url: HttpUrl
    cookies: Optional[List[Dict]] = None
    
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
    model_config = ConfigDict(extra='allow')
    
    name: str = Field(..., description="Field name / tag name")
    selector: str = Field(..., description="XPath selector")
    selector_type: str = Field(default="xpath", description="xpath")
    attribute: str = Field(default="text", description="Attribute to extract")
    tag: Optional[ElementTag] = Field(default=None, description="User-defined tag")
    is_list: bool = Field(default=False, description="Extract as list")
    depth: Optional[int] = Field(default=None, description="Depth at which field was selected (0=list, 1=detail)")
    metadata: Optional[Dict[str, Any]] = Field(default=None, description="Additional metadata (e.g., depth level)")
    selection_url: Optional[str] = Field(default=None, description="The URL where this field was selected for depth detection")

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
    cookies: Optional[List[Dict]] = Field(default=None, description="Session cookies for authentication")

    @field_validator('url')
    @classmethod
    def validate_url_safety(cls, v):
        validate_url(str(v))
        return v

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

class MultiPreviewRequest(BaseModel):
    """Request for grouped preview of multiple elements"""
    model_config = ConfigDict(extra='allow')
    
    url: HttpUrl
    fields: List[FieldConfig]
    sample_size: int = Field(default=10)
    is_detail_mode: bool = Field(default=False)
    detail_url: Optional[str] = Field(default=None)
    main_pattern: Optional[Dict[str, str]] = Field(default=None)
    list_url: Optional[str] = Field(default=None, description="The list URL for baseline comparison")
    cookies: Optional[List[Dict]] = Field(default=None, description="Session cookies for authentication")
    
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

# ============ API Endpoints ============

@app.get("/health")
async def health_check():
    """Health check"""
    return {
        "status": "healthy",
        "version": "1.0.0",
        "features": [
            "visual_element_selection",
            "multi_element_selection",
            "custom_tagging",
            "live_preview",
            "lazy_loading",
            "smart_pagination",
            "multiple_export_formats"
        ]
    }

@app.get("/")
async def root():
    """Root endpoint"""
    return {
        "message": "Universal Web Scraping Platform API is running",
        "docs": "/docs",
        "health": "/health",
        "version": "1.0.0"
    }

@app.post("/api/analyze-url")
async def analyze_url(request: URLAnalysisRequest, req: Request):
    """Analyze URL with enhanced detection"""
    await check_rate_limit(req)
    
    try:
        url_str = str(request.url)
        print(f"\n🔍 Analyzing URL: {url_str}")
        
        # Check cache FIRST
        if url_str in analysis_cache:
            cache_entry = analysis_cache[url_str]
            cache_time = datetime.fromisoformat(cache_entry["timestamp"])
            if datetime.now() - cache_time < timedelta(seconds=ANALYSIS_CACHE_TTL):
                print(f"📦 Using analysis CACHE for: {url_str}")
                return cache_entry["data"]

        # Full analysis for all sites
        analysis = await detector.analyze_url(url_str, cookies=request.cookies)
        
        # Use WebsiteClassifier for framework detection
        raw_html = analysis["analysis"]["raw"].get("html_full", "")
        rendered_html = analysis["analysis"]["rendered"].get("html_full", "")
        
        try:
            headers = analysis["analysis"]["raw"].get("headers", {})
            classif_result = await classifier.classify(
                url=url_str,
                raw_html=raw_html,
                rendered_html=rendered_html,
                headers=headers
            )
            analysis["framework"] = classif_result.framework
            analysis["framework_confidence"] = classif_result.framework_confidence
            
            if classif_result.rendering_confidence > 0.8:
                analysis["rendering_type"] = classif_result.rendering_type.value
                analysis["confidence"] = classif_result.rendering_confidence
        except Exception as e:
            print(f"[WARN] AI Framework detection failed: {e}")
            analysis["framework"] = "None detected"
        
        # Enhanced detection with Universal Content Loader
        print("  🔍 Scanning content loading patterns...")
        all_features = await lazy_load_handler.detect_all(url_str, cookies=request.cookies)
        
        features = {
            "has_lazy_loading": all_features.get("has_lazy_loading", False),
            "has_pagination": all_features.get("has_pagination", False),
            "has_infinite_scroll": all_features.get("has_infinite_scroll", False),
            "has_load_more": all_features.get("has_load_more", False),
            "has_virtual_scroll": all_features.get("has_virtual_scroll", False),
            "content_loading_type": all_features.get("primary_type", "none"),
            "detected_mechanisms": all_features.get("detected_mechanisms", []),
            "recommendations": all_features.get("recommendations", []),
            "recommended_strategy": "dynamic" if analysis["rendering_type"] == "CSR" else "static"
        }
        
        analysis["features"] = features
        print(f"[OK] Analysis complete: {analysis['rendering_type']} | Content: {features['content_loading_type']}")
        
        # Cache the full analysis result
        analysis_cache[url_str] = {
            "data": analysis,
            "timestamp": datetime.now().isoformat()
        }
        
        return analysis
        
    except Exception as e:
        print(f"[ERROR] Analysis error: {e}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/detect-content-loading")
async def detect_content_loading(request: URLAnalysisRequest, req: Request):
    """
    Detailed content loading detection
    Returns comprehensive information about how the page loads content.
    """
    await check_rate_limit(req)
    
    try:
        url_str = str(request.url)
        print(f"\n🔍 Detecting content loading mechanisms: {url_str}")
        
        # Use the lazy_load_handler's comprehensive detection
        detection = await lazy_load_handler.detect_all(url_str, cookies=request.cookies)
        
        return {
            "success": True,
            "url": url_str,
            "detection": detection,
            "has_lazy_loading": detection.get("has_lazy_loading", False),
            "has_infinite_scroll": detection.get("has_infinite_scroll", False),
            "has_virtual_scroll": detection.get("has_virtual_scroll", False),
            "has_load_more": detection.get("has_load_more", False),
            "primary_type": detection.get("primary_type", "none"),
            "recommendations": detection.get("recommendations", []),
            "suggested_strategies": _get_suggested_strategies(detection)
        }
        
    except Exception as e:
        print(f"[ERROR] Content loading detection error: {e}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


def _get_suggested_strategies(detection: Dict) -> Dict[str, str]:
    """Generate suggested scraping strategies based on detection"""
    strategies = {
        "lazy_load_strategy": "auto",
        "pagination_strategy": "auto",
        "recommended_action": "Use auto mode for best results"
    }
    
    if detection.get("has_infinite_scroll"):
        strategies["lazy_load_strategy"] = "scroll"
        strategies["pagination_strategy"] = "infinite"
        strategies["recommended_action"] = "Enable infinite scroll handling, disable pagination"
    elif detection.get("has_load_more"):
        strategies["lazy_load_strategy"] = "click"
        strategies["pagination_strategy"] = "none"
        strategies["recommended_action"] = "Click 'Load More' button to get all content"
    elif detection.get("has_lazy_loading"):
        strategies["lazy_load_strategy"] = "scroll"
        strategies["recommended_action"] = "Scroll to load all images/content"
    
    return strategies

@app.post("/api/load-page-for-selection")
async def load_page_for_selection(request: Dict[str, Any], req: Request):
    """
    Load page with progress tracking - ENHANCED
    Returns page HTML and loading status
    """
    await check_rate_limit(req)
    
    try:
        url = request.get("url")
        if not url:
            raise HTTPException(status_code=400, detail="URL required")
        
        use_playwright = request.get("use_playwright", False)
        force_wait = request.get("force_wait", False)
        cookies = request.get("cookies")
        print(f"📄 Loading page for selection: {url} (Playwright: {use_playwright}, Force Wait: {force_wait})")
        
        # Use multi_picker to load page with progress
        result = await multi_picker.load_page_with_progress(url, use_playwright=use_playwright, force_wait=force_wait, cookies=cookies)
        
        # Prepare HTML through service
        # Also expose detected containers so frontend can show item count badge
        detected_containers = multi_picker.get_detected_containers(url)
        containers_info = [
            {"selector": c.get("item", c.get("container", "")), "count": c.get("count", 0)}
            for c in detected_containers
            if c.get("withLinks", 0) > 0
        ][:3]  # Return top 3 at most

        return {
            "success": True,
            "html": result["html"],
            "final_url": result.get("url", url),
            "load_time": result["load_time"],
            "ready_state": result["ready_state"],
            "detected_features": result.get("features", {}),
            "detected_containers": containers_info,
        }
        
    except Exception as e:
        print(f"[ERROR] Page load error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/select-multi-elements")
async def select_multi_elements(request: Dict[str, Any], req: Request):
    """
    Select multiple elements with custom tags - NEW
    User can select multiple different elements and tag each one
    """
    await check_rate_limit(req)
    
    try:
        url = request.get("url")
        selections = request.get("selections", [])  # [{selector, tag_name, tag_color}]
        
        if not url or not selections:
            raise HTTPException(status_code=400, detail="URL and selections required")
        
        print(f"🎯 Multi-element selection: {len(selections)} elements")
        
        # Process each selection with its tag
        result = await multi_picker.process_multi_selection(url, selections)
        
        return {
            "success": True,
            "elements": result["elements"],
            "total_selected": len(result["elements"]),
            "tags_applied": [elem["tag"] for elem in result["elements"]]
        }
        
    except Exception as e:
        print(f"[ERROR] Multi-select error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/preview-element-data")
async def preview_element_data(request: Dict[str, Any], req: Request):
    """
    Preview what data will be extracted from selected element - NEW
    Shows sample data before scraping
    """
    await check_rate_limit(req)
    
    try:
        url = request.get("url")
        selector = request.get("selector")
        attribute = request.get("attribute", "text")
        sample_size = request.get("sample_size", 5)
        
        if not url or not selector:
            raise HTTPException(status_code=400, detail="URL and selector required")
        
        print(f"👁️ Previewing data for: {selector}")
        
        # Get preview data
        preview = await multi_picker.preview_extraction(
            url=url,
            selector=selector,
            attribute=attribute,
            sample_size=sample_size,
            cookies=request.get("cookies")
        )
        
        # Cache preview for reference
        cache_key = f"{url}:{selector}:{attribute}"
        preview_cache[cache_key] = {
            "preview": preview,
            "timestamp": datetime.now().isoformat()
        }
        
        return {
            "success": True,
            "selector": selector,
            "attribute": attribute,
            "sample_data": preview["samples"],
            "total_matches": preview["total_count"],
            "data_types": preview["data_types"],
            "recommendations": preview.get("recommendations", [])
        }
    except Exception as e:
        print(f"[ERROR] Preview error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/preview-multi-element")
async def preview_multi_element(request_data: Dict[str, Any] = Body(...), req: Request = None):
    """
    UNIVERSAL PREVIEW - Works accurately on ANY website
    Uses smart selector detection and list pattern recognition
    NOW SUPPORTS MULTI-DEPTH PREVIEW WITH PER-FIELD DEPTH TRACKING!
    
    CRITICAL FIX: Each field stores its own depth at selection time.
    Fields are organized by WHERE they were selected:
    - depth=0 fields → extracted from list page items
    - depth=1 fields → extracted from detail pages after navigation
    """
    from fastapi import Request as FastAPIRequest
    if isinstance(req, FastAPIRequest):
        await check_rate_limit(req)
    
    try:
        # request_data is already a dict from JSON body
        if not isinstance(request_data, dict):
            raise ValueError("Invalid request format")
        
        cookies = request_data.get("cookies")
        
        # Extract required fields with validation
        url_str = str(request_data.get('url', ''))
        if not url_str:
            raise ValueError("Missing 'url' in request")
        
        fields_list = request_data.get('fields', [])
        if not isinstance(fields_list, list) or len(fields_list) == 0:
            raise ValueError("'fields' must be a non-empty list")
        
        list_url = request_data.get('list_url') or url_str
        is_detail_mode = request_data.get('is_detail_mode', False)
        detail_url = request_data.get('detail_url')
        main_pattern = request_data.get('main_pattern')
        
        # Organize fields by depth
        fields_by_depth = {}
        print(f"  📍 List URL baseline: {list_url[:70]}")
        
        for i, f_dict in enumerate(fields_list):
            # Ensure field is a dict
            if hasattr(f_dict, 'model_dump'):
                f = f_dict.model_dump()
            elif hasattr(f_dict, 'dict'):
                f = f_dict.dict()
            else:
                f = f_dict or {}
            
            # Detect field depth based on selection URL
            depth = 0
            sel_url = f.get('selection_url')
            
            # PRIORITY: Use explicit depth from field ownership model if provided
            # (set by frontend when user tags the element)
            explicit_depth = f.get('depth')
            if explicit_depth is not None:
                depth = int(explicit_depth)
                print(f"   ✓ Field '{f.get('name', f'field_{i+1}')}': explicit depth={depth} | scope={f.get('container_scope','?')} | mode={f.get('extraction_mode','?')}")
            elif sel_url:
                sel_base = sel_url.split('?')[0].rstrip('/')
                list_base = list_url.split('?')[0].rstrip('/')
                depth = 0 if sel_base == list_base else 1
                print(f"   ℹ️  Field '{f.get('name', f'field_{i+1}')}': inferred depth={depth} from selection_url")
            elif is_detail_mode and detail_url:
                detail_base = detail_url.split('?')[0].rstrip('/')
                list_base = list_url.split('?')[0].rstrip('/')
                depth = 0 if detail_base == list_base else 1
                print(f"   ℹ️  Field '{f.get('name', f'field_{i+1}')}': depth={depth} (detail mode)")
            else:
                print(f"   ℹ️  Field '{f.get('name', f'field_{i+1}')}': depth={depth} (default)")
            
            if depth not in fields_by_depth:
                fields_by_depth[depth] = []
            
            # Store WITH depth and ownership model for correct extraction/merging
            field_data = {
                "name": f.get('name') or f"field_{i+1}",
                "selector": f.get('selector', ''),
                "selector_type": f.get('selector_type', 'xpath'),
                "attribute": f.get('attribute', 'text'),
                "is_list": f.get('is_list', False),
                "_depth": depth,
                "_selection_url": f.get('selection_url') or url_str,
                "_page_url": url_str,
                # Field ownership model: tells preview engine HOW to extract this field
                "container_scope": f.get('container_scope', 'item' if depth == 0 else 'detail'),
                "extraction_mode": f.get('extraction_mode', 'list' if depth == 0 else 'detail'),
            }
            fields_by_depth[depth].append(field_data)
        
        depths = list(fields_by_depth.keys())
        print(f"🔍 MULTI-DEPTH PREVIEW for {len(fields_list)} fields across {len(depths)} depths")
        print(f"📋 URL: {url_str}")
        print(f"📋 Depths: {depths}")
        
        # CRITICAL: Log field distribution for debugging
        for d, fields in fields_by_depth.items():
            print(f"   Depth {d}: {[f['name'] for f in fields]}")
        
        # Import stealth browser config
        from services.browser_config import create_stealth_browser
        
        # Use stealth browser to avoid anti-bot detection
        async with async_playwright() as p:
            browser = await create_stealth_browser(p, headless=True)
            
            try:
                # ALWAYS use MultiDepthPreviewService — it handles lazy-loading, hydration,
                # container detection and per-item extraction far better than the old
                # UniversalPreviewService. The old service stays as a last-resort fallback only.
                if True:  # was: len(depths) > 1 or (len(depths) == 1 and depths[0] > 0)
                    # Multi-depth preview
                    from services.enhanced_multi_depth_preview import MultiDepthPreviewService
                    
                    print(f"🌐 Using MULTI-DEPTH preview mode")
                    print(f"📋 Field distribution by depth:")
                    for d, fields in fields_by_depth.items():
                        print(f"   Depth {d}: {[f['name'] for f in fields]}")
                    
                    # Pull main_pattern from navigation session if not in request
                    _main_pattern = main_pattern
                    _detail_url = detail_url
                    
                    # CRITICAL FIX: Get main_pattern and detail_url from navigation session
                    if not _main_pattern or not _detail_url:
                        try:
                            from routers.navigation import navigation_sessions
                            session_id = req.headers.get("X-Session-ID", "default")
                            recorder = navigation_sessions.get(session_id)
                            if not recorder and navigation_sessions:
                                recorder = list(navigation_sessions.values())[-1]
                            if recorder:
                                # Get detected containers {url: {container_selector, item_count, ...}}
                                containers = getattr(recorder, '_detected_list_containers', {})
                                if containers and not _main_pattern:
                                    # Use the first detected container
                                    for _url, cont_info in containers.items():
                                        container_sel = (
                                            cont_info.get("container_selector") or
                                            cont_info.get("item_selector") or
                                            cont_info.get("selector", "")
                                        )
                                        if container_sel:
                                            _main_pattern = {"container": container_sel, "link": "a"}
                                            print(f"  📦 Got container from session: {container_sel}")
                                            break
                                
                                # Get detail URL from recorded navigation actions
                                if not _detail_url:
                                    actions = getattr(recorder, '_actions', [])
                                    for act in actions:
                                        to_url = getattr(act, 'to_url', '')
                                        from_url_act = getattr(act, 'from_url', '')
                                        if to_url and to_url != url_str and to_url != from_url_act:
                                            _detail_url = to_url
                                            print(f"  🔗 Got detail URL from session: {_detail_url[:60]}")
                                            break
                        except Exception as _e:
                            print(f"  ⚠️ Could not get session main_pattern: {_e}")
                    
                    print(f"  main_pattern={_main_pattern}, detail_url={(_detail_url or '')[:60]}")
                    
                    # CRITICAL FIX: Always pass main_pattern and detail_url to preview service
                    # Also pass the original URL as the list URL for depth-0 fields
                    preview_result = await asyncio.wait_for(
                        MultiDepthPreviewService.preview_multi_depth(
                            browser=browser,
                            list_url=url_str,  # Use original URL for depth-0 fields
                            fields_by_depth=fields_by_depth,
                            max_items=10,  # Always preview up to 10 items
                            main_pattern=_main_pattern or None,
                            detail_url=_detail_url or None,
                            cookies=cookies,
                        ),
                        timeout=90  # 90s timeout per preview
                    )
                    
                    items = preview_result.get("items", [])
                    print(f"✅ Multi-depth preview completed: {len(items)} items with merged data")
                    
                    # CRITICAL FIX: Remove internal tracking fields before returning to user
                    clean_items = []
                    for item in items:
                        clean_item = {k: v for k, v in item.items() if not k.startswith('_')}
                        clean_items.append(clean_item)
                    
                    # Debug: Log actual data extracted
                    if clean_items:
                        print(f"\n📊 PREVIEW DATA SUMMARY:")
                        for idx, item in enumerate(clean_items[:3]):  # Show first 3 items
                            print(f"  Item {idx+1}:")
                            for key, val in item.items():
                                print(f"    {key}: {str(val)[:80] if val else '(None)'}")
                    
                    jd_city = get_justdial_city(url_str)
                    return {
                        "success": True,
                        "url": url_str,
                        "rows": clean_items,
                        "total_items": len(clean_items),
                        "is_list": True,
                        "data_types": {},
                        "isGrouped": True,
                        "preview_mode": "multi_depth",
                        "depths_scraped": preview_result.get("depths_scraped", []),
                        "sample_urls": preview_result.get("sample_urls", {}),
                        "justdial_multi_city_available": jd_city is not None,
                        "justdial_city_detected": jd_city,
                        "justdial_multi_city_url": "/api/scrape-multi-city-justdial" if jd_city else None
                    }
                else:
                    # Single depth preview (original behavior)
                    from services.browser_config import create_stealth_context
                    
                    context = await create_stealth_context(browser, cookies=cookies)
                    page = await context.new_page()
                    
                    try:
                        # Use universal preview
                        all_fields = []
                        for depth_fields in fields_by_depth.values():
                            all_fields.extend(depth_fields)
                        
                        preview_result = await UniversalPreviewService.preview_with_smart_selectors(
                            page,
                            url_str,
                            all_fields,
                            max_items=10
                        )
                        
                        print(f"✅ Preview completed: {len(preview_result.get('data', []))} items extracted")
                        
                        jd_city = get_justdial_city(url_str)
                        return {
                            "success": preview_result.get("success", True),
                            "url": url_str,
                            "rows": preview_result.get("data", []),
                            "total_items": preview_result.get("total_items", 0),
                            "is_list": preview_result.get("is_list", False),
                            "data_types": {},
                            "isGrouped": True,
                            "preview_mode": "universal",
                            "justdial_multi_city_available": jd_city is not None,
                            "justdial_city_detected": jd_city,
                            "justdial_multi_city_url": "/api/scrape-multi-city-justdial" if jd_city else None
                        }
                    finally:
                        await context.close()
            finally:
                await browser.close()
            
    except asyncio.TimeoutError:
        print(f"[TIMEOUT] Preview timed out after 90s")
        raise HTTPException(status_code=408, detail="Preview timed out — the site is too slow or blocking. You can skip preview and go directly to scraping.")
    except Exception as e:
        print(f"[ERROR] Preview error: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))
async def inspect_element_precise(request: Dict[str, Any], req: Request):
    """
    Precise element inspection - ENHANCED
    Better targeting of exact element user wants
    """
    await check_rate_limit(req)
    
    try:
        url = request.get("url")
        clicked_coords = request.get("coordinates")  # {x, y}
        clicked_selector = request.get("selector")
        
        if not url:
            raise HTTPException(status_code=400, detail="URL required")
        
        print(f"🔍 Precise inspection at {clicked_coords or clicked_selector}")
        
        # Get precise element with context
        result = await multi_picker.inspect_precise_element(
            url=url,
            coordinates=clicked_coords,
            selector=clicked_selector,
            cookies=request.get("cookies")
        )
        
        return {
            "success": True,
            "element": result["element"],
            "selector": result["best_selector"],
            "alternative_selectors": result["alternatives"],
            "parent_context": result["parent_info"],
            "siblings": result["siblings"],
            "attributes": result["attributes"],
            "suggested_extraction": result["suggested_extraction"]
        }
        
    except Exception as e:
        print(f"[ERROR] Inspect error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/find-similar-elements")
async def find_similar_elements(request: Dict[str, Any], req: Request):
    """
    Find similar elements with preview - ENHANCED
    Shows what data each similar element contains
    """
    await check_rate_limit(req)
    
    try:
        url = request.get("url")
        reference_selector = request.get("selector")
        
        if not url or not reference_selector:
            raise HTTPException(status_code=400, detail="URL and selector required")
        
        print(f"🔎 Finding similar to: {reference_selector}")
        
        # Find similar with data preview
        result = await multi_picker.find_similar_with_preview(
            url=url,
            reference_selector=reference_selector
        )
        
        return {
            "success": True,
            "similar_elements": result["similar"],
            "common_pattern": result["pattern"],
            "container": result["container"],
            "preview_data": result["preview_samples"]
        }
        
    except Exception as e:
        print(f"[ERROR] Find similar error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/generate-smart-selector")
async def generate_smart_selector(request: Dict[str, Any], req: Request):
    """
    Generate smart selector for an element - UNIVERSAL
    Works on any website, detects list patterns automatically
    """
    await check_rate_limit(req)
    
    try:
        url = request.get("url")
        selector = request.get("selector")
        selector_type = request.get("selector_type", "xpath")
        
        if not url or not selector:
            raise HTTPException(status_code=400, detail="URL and selector required")
        
        print(f"🧠 Generating smart selector for: {selector[:60]}...")
        
        # Use Playwright to analyze the element
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context()
            page = await context.new_page()
            
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(1)
                
                # Find the element
                if selector_type == "xpath":
                    element = await page.locator(f"xpath={selector}").first
                else:
                    element = await page.locator(selector).first
                
                # Generate smart selector
                smart_selector_info = await UniversalSelectorGenerator.generate_smart_selector(
                    page, element, prefer_xpath=True
                )
                
                # Validate the selector
                validation = await UniversalSelectorGenerator.validate_selector(
                    page,
                    smart_selector_info["selector"],
                    smart_selector_info["selector_type"]
                )
                
                print(f"✅ Smart selector generated: {smart_selector_info['strategy']}")
                print(f"   Selector: {smart_selector_info['selector'][:80]}...")
                print(f"   Matches: {validation['count']} elements")
                
                return {
                    "success": True,
                    "smart_selector": smart_selector_info["selector"],
                    "selector_type": smart_selector_info["selector_type"],
                    "is_list": smart_selector_info.get("is_list", False),
                    "container": smart_selector_info.get("container", ""),
                    "item_selector": smart_selector_info.get("item_selector", ""),
                    "total_items": smart_selector_info.get("total_items", 1),
                    "strategy": smart_selector_info.get("strategy", "unknown"),
                    "validation": validation
                }
            finally:
                await context.close()
                await browser.close()
        
    except Exception as e:
        print(f"[ERROR] Smart selector generation error: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/scrape", response_model=JobResponse)
async def create_scraping_job(config: ScrapingConfig, background_tasks: BackgroundTasks, req: Request):
    """Create advanced scraping job with all features"""
    await check_rate_limit(req)
    
    try:
        url_str = str(config.url)
        job_id = str(uuid.uuid4())
        
        job = {
            "job_id": job_id,
            "url": url_str,
            "config": config.dict(),
            "status": "pending",
            "created_at": datetime.now().isoformat(),
            "progress": 0,
            "total_items": 0,
            "error": None,
            "export_format": config.export_format
        }
        
        scraping_jobs[job_id] = job
        
        # Create stop signal
        stop_event = asyncio.Event()
        active_stop_events[job_id] = stop_event
        
        background_tasks.add_task(run_advanced_scraping_job, job_id, config, stop_event)
        
        return JobResponse(
            job_id=job_id,
            status="pending",
            url=url_str,
            created_at=job["created_at"]
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

async def run_advanced_scraping_job(job_id: str, config: ScrapingConfig, stop_event: asyncio.Event = None):
    """
    Advanced background scraping.
    Routes to MultiDepthScrapeEngine when fields carry depth information
    (i.e. user recorded a list→detail navigation), otherwise falls back to
    the legacy ParallelScraperEngine for simple single-page scraping.
    """
    export_path = None
    result = {"data": [], "strategy": "unknown"}

    try:
        scraping_jobs[job_id]["status"] = "running"

        url_str = str(config.url)

        print(f"\n🚀 Starting ADVANCED scraping job: {job_id}")
        print(f"  ├─ URL: {url_str}")
        print(f"  ├─ Fields: {len(config.fields)}")
        print(f"  ├─ Lazy Loading: {config.lazy_load_strategy}")
        print(f"  ├─ Pagination: {config.pagination_strategy}")
        print(f"  └─ Export: {config.export_format}")

        # ── Build field dicts (preserve depth + selection_url) ──────────────
        fields = []
        for i, f in enumerate(config.fields):
            fc = {
                "name": f.name or f"field_{i+1}",
                "selector": f.selector,
                "selector_type": f.selector_type or "xpath",
                "attribute": f.attribute or "text",
                "is_list": f.is_list,
                "depth": f.depth,
                "selection_url": f.selection_url,
            }
            fields.append(fc)
            print(f"    Field {i+1}: {fc['name']} [depth={fc['depth']} attr={fc['attribute']}]")

        def on_progress(current: int, total: int = 0):
            progress = int((current / max(total, 1)) * 100) if total > 0 else 0
            scraping_jobs[job_id]["progress"] = min(progress, 100)
            scraping_jobs[job_id]["total_items"] = current

        # ── Decide engine based on field depth info ──────────────────────────
        has_depth_info = any(
            f.get("depth") is not None or f.get("selection_url") for f in fields
        )
        has_detail_fields = any(f.get("depth", 0) == 1 for f in fields)
        has_multi_depth = has_depth_info and (
            has_detail_fields
            or config.is_detail_mode
            or (config.main_pattern and config.main_pattern.get("container"))
        )

        if has_multi_depth:
            # ── Route A: Full multi-depth engine v3 (Octoparse-style) ────────
            print("🌐 Routing to MultiDepthScrapeEngine v3 (list→detail navigation)")
            from services.multi_depth_engine import run_multi_depth_scrape

            # Each JustDial page has ~20 items; give generous headroom
            if config.max_items > 0:
                max_pages = max(5, (config.max_items + 14) // 15)
            else:
                max_pages = 100  # unlimited

            result = await run_multi_depth_scrape(
                start_url=url_str,
                fields=fields,
                main_pattern=config.main_pattern,
                list_url=url_str,
                max_items=config.max_items or 500,
                max_pages=max_pages,
                concurrency=5,  # will be capped by domain profile
                progress_callback=on_progress,
                stop_event=stop_event,
                job_id=job_id,     # enable job state persistence
                resume=False,      # fresh start (set True for resume endpoint)
                cookies=config.cookies,
            )
        else:
            # ── Route B: Legacy parallel scraper (simple single-depth) ───────
            print("⚡ Routing to ParallelScraperEngine (scroll-based list extraction)")

            # For infinite scroll sites, max_pages=1 is enough (handled internally).
            # For paginated sites, estimate pages needed. Give extra headroom.
            if config.max_items > 0:
                max_pages = max(5, (config.max_items + 19) // 20)
            else:
                max_pages = 100  # unlimited

            scrape_result = await parallel_scraper.scrape_website(
                start_url=url_str,
                fields=fields,
                max_items=config.max_items or 10000,
                max_pages=max_pages,
                auto_pagination=True,
                progress_callback=lambda cur, tot, _: on_progress(cur, tot),
                stop_event=stop_event,
                config={
                    "handle_lazy_loading": True,
                    "page_timeout": 60000,
                    "max_scrolls": 20,
                    "scroll_delay": 0.1,
                    "is_detail_mode": False,
                    "main_pattern": getattr(config, "main_pattern", None),
                },
                cookies=config.cookies
            )
            result = scrape_result
            result.setdefault("metadata", {})

        # ── Post-processing ──────────────────────────────────────────────────
        result["metadata"] = {
            "total_items": len(result.get("data", [])),
            "strategy": result.get("strategy", "unknown"),
        }

        # Export
        if config.export_format != "json":
            export_path = export_manager.export_data(
                data=result["data"],
                format=config.export_format,
                job_id=job_id,
                fields=fields,
            )
            result["export_file"] = export_path

        is_stopped = stop_event and stop_event.is_set()
        scraping_jobs[job_id]["status"] = "stopped" if is_stopped else "completed"
        scraping_jobs[job_id]["progress"] = 100
        scraping_jobs[job_id]["result"] = result
        scraping_jobs[job_id]["completed_at"] = datetime.now().isoformat()

        items_count = len(result.get("data", []))
        print(f"\n[OK] Job completed: {job_id}")
        print(f"  ├─ Items extracted: {items_count}")
        print(f"  ├─ Strategy: {result.get('strategy', 'unknown')}")
        if export_path:
            print(f"  └─ Exported: {export_path}")

    except Exception as e:
        print(f"[ERROR] Job failed: {e}")
        traceback.print_exc()
        scraping_jobs[job_id]["status"] = "failed"
        scraping_jobs[job_id]["error"] = str(e)
    finally:
        if job_id in active_stop_events:
            del active_stop_events[job_id]


@app.post("/api/crawl", response_model=JobResponse)
async def create_crawl_job(config: CrawlConfig, background_tasks: BackgroundTasks, req: Request):
    """Create multi-page intelligent crawl job"""
    await check_rate_limit(req)
    
    try:
        job_id = str(uuid.uuid4())
        
        job = {
            "job_id": job_id,
            "url": str(config.start_urls[0]),
            "type": "crawl",
            "config": config.dict(),
            "status": "pending",
            "created_at": datetime.now().isoformat(),
            "progress": 0,
            "total_items": 0,
            "error": None
        }
        
        scraping_jobs[job_id] = job
        
        background_tasks.add_task(run_crawl_job, job_id, config)
        
        return JobResponse(
            job_id=job_id,
            status="pending",
            url=str(config.start_urls[0]),
            created_at=job["created_at"]
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

async def run_crawl_job(job_id: str, config: CrawlConfig):
    """Run background crawl job"""
    try:
        scraping_jobs[job_id]["status"] = "running"
        print(f"🚀 Starting CRAWL job: {job_id}")
        
        # Convert FieldConfig objects to dicts for the engine
        rules = {}
        for page_type, field_configs in config.extraction_rules.items():
            rules[page_type] = []
            for f in field_configs:
                rules[page_type].append({
                    "name": f.name,
                    "selector": f.selector,
                    "selector_type": f.selector_type,
                    "attribute": f.attribute,
                    "is_list": f.is_list
                })
        
        result = await crawl_engine.start_crawl(
            start_urls=[str(u) for u in config.start_urls],
            extraction_rules=rules,
            max_depth=config.max_depth,
            max_pages=config.max_pages,
            domain_lock=config.domain_lock,
            concurrency=config.concurrency
        )
        
        # Export
        if config.export_format != "json":
            export_path = export_manager.export_data(
                data=result["data"],
                format=config.export_format,
                job_id=job_id,
                fields=[] # Headers inferred from data
            )
            result["export_file"] = export_path
            
        scraping_jobs[job_id]["status"] = "completed"
        scraping_jobs[job_id]["result"] = result
        scraping_jobs[job_id]["total_items"] = result["unique_items"]
        scraping_jobs[job_id]["completed_at"] = datetime.now().isoformat()

        print(f"\n[OK] Crawl job completed: {job_id}")
        print(f"  ├─ Items extracted: {result.get('unique_items', 0)}")
        print(f"  └─ Pages processed: {result.get('pages_processed', 0)}")

    except Exception as e:
        print(f"[ERROR] Crawl failed: {e}")
        traceback.print_exc()
        scraping_jobs[job_id]["status"] = "failed"
        scraping_jobs[job_id]["error"] = str(e)

@app.get("/api/jobs/{job_id}/status")
async def get_job_status(job_id: str):
    """Get job status with progress"""
    if job_id not in scraping_jobs:
        raise HTTPException(status_code=404, detail="Job not found")
    
    job = scraping_jobs[job_id]
    return {
        "job_id": job_id,
        "status": job["status"],
        "progress": job["progress"],
        "total_items": job["total_items"],
        "error": job.get("error")
    }

@app.post("/api/jobs/{job_id}/stop")
async def stop_scraping_job(job_id: str):
    """Stop an ongoing scraping job and recover data"""
    if job_id not in scraping_jobs:
        raise HTTPException(status_code=404, detail="Job not found")
        
    if scraping_jobs[job_id]["status"] != "running":
        return {"success": False, "message": f"Job is in state '{scraping_jobs[job_id]['status']}' and cannot be stopped."}
        
    if job_id in active_stop_events:
        print(f"🛑 Stopping job {job_id}...")
        active_stop_events[job_id].set()
        return {"success": True, "message": "Stop signal sent. Data is being recovered."}
    else:
        scraping_jobs[job_id]["status"] = "stopped"
        return {"success": True, "message": "Job terminated."}


@app.post("/api/jobs/{job_id}/resume")
async def resume_scraping_job(job_id: str, background_tasks: BackgroundTasks):
    """Resume a failed or stopped scraping job from where it left off."""
    from services.job_state_manager import job_state_manager
    from services.multi_depth_engine import run_multi_depth_scrape

    state = job_state_manager.load(job_id)
    if not state:
        raise HTTPException(status_code=404, detail=f"No resumable state found for job {job_id}")
    if state.status == "completed":
        raise HTTPException(status_code=400, detail="Job already completed")

    # Re-create job entry
    new_job_id = job_id  # reuse same ID
    stop_event = asyncio.Event()
    active_stop_events[new_job_id] = stop_event

    scraping_jobs[new_job_id] = {
        "job_id": new_job_id,
        "status": "running",
        "progress": int((state.items_scraped / max(state.max_items, 1)) * 100),
        "total_items": state.items_scraped,
        "created_at": datetime.now().isoformat(),
    }

    async def _resume_job():
        try:
            def on_progress(cur, tot):
                scraping_jobs[new_job_id]["progress"] = min(int(cur / max(tot, 1) * 100), 100)
                scraping_jobs[new_job_id]["total_items"] = cur

            fields = state.fields
            main_pattern = None
            if state.container_selector:
                main_pattern = {"container": state.container_selector, "link": state.link_selector or "a"}

            result = await run_multi_depth_scrape(
                start_url=state.url,
                fields=fields,
                main_pattern=main_pattern,
                list_url=state.url,
                max_items=state.max_items or 500,
                max_pages=state.max_pages,
                concurrency=5,
                progress_callback=on_progress,
                stop_event=stop_event,
                job_id=new_job_id,
                resume=True,
            )
            scraping_jobs[new_job_id]["status"] = "completed"
            scraping_jobs[new_job_id]["progress"] = 100
            scraping_jobs[new_job_id]["result"] = result
        except Exception as e:
            scraping_jobs[new_job_id]["status"] = "failed"
            scraping_jobs[new_job_id]["error"] = str(e)
        finally:
            if new_job_id in active_stop_events:
                del active_stop_events[new_job_id]

    background_tasks.add_task(_resume_job)
    return {"success": True, "job_id": new_job_id, "resumed_from_page": state.current_page, "items_already": state.items_scraped}

@app.get("/api/jobs/{job_id}/results")
async def get_job_results(
    job_id: str,
    page: int = 1,
    page_size: int = 100
):
    """Get job results with pagination"""
    if job_id not in scraping_jobs:
        raise HTTPException(status_code=404, detail="Job not found")
    
    job = scraping_jobs[job_id]
    
    if job["status"] not in ["completed", "stopped"]:
        raise HTTPException(status_code=400, detail=f"Job status: {job['status']}")
    
    result = job.get("result", {"data": []})
    all_data = result.get("data", [])
    
    # Pagination
    start_idx = (page - 1) * page_size
    end_idx = start_idx + page_size
    paginated_data = all_data[start_idx:end_idx]
    
    return {
        "job_id": job_id,
        "status": job["status"],
        "data": paginated_data,
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total_items": len(all_data),
            "total_pages": (len(all_data) + page_size - 1) // page_size
        },
        "metadata": result.get("metadata", {}),
        "export_available": result.get("export_file") is not None
    }

@app.get("/api/jobs/{job_id}/data/all")
async def get_all_job_data(job_id: str):
    """Get all job data without pagination - for download"""
    if job_id not in scraping_jobs:
        raise HTTPException(status_code=404, detail="Job not found")
    
    job = scraping_jobs[job_id]
    
    if job["status"] != "completed":
        raise HTTPException(status_code=400, detail="Job not completed")
    
    result = job.get("result", {})
    data = result.get("data", [])
    
    return {
        "job_id": job_id,
        "status": job["status"],
        "data": data,
        "total_items": len(data),
        "metadata": result.get("metadata", {})
    }

@app.get("/api/jobs/{job_id}/download")
async def download_job_results(job_id: str, format: str = "json"):
    """Download results in specified format"""
    if job_id not in scraping_jobs:
        raise HTTPException(status_code=404, detail="Job not found")
    
    job = scraping_jobs[job_id]
    
    if job["status"] != "completed":
        raise HTTPException(status_code=400, detail="Job not completed")
    
    result = job.get("result", {})
    data = result.get("data", [])
    
    # If no data, return empty file
    if not data:
        raise HTTPException(status_code=400, detail="No data to download")
    
    # For JSON, return directly without file system
    if format == "json":
        import io
        json_str = json.dumps(data, indent=2, ensure_ascii=False)
        json_bytes = json_str.encode('utf-8')
        
        return StreamingResponse(
            io.BytesIO(json_bytes),
            media_type="application/json",
            headers={
                "Content-Disposition": f"attachment; filename=scraping_results_{job_id}.json"
            }
        )
    
    # Check if export file exists
    if result.get("export_file") and os.path.exists(result["export_file"]):
        return FileResponse(
            result["export_file"],
            media_type="application/octet-stream",
            filename=os.path.basename(result["export_file"])
        )
    
    # Generate export on-demand for other formats
    try:
        fields = job["config"]["fields"]
        
        export_path = export_manager.export_data(
            data=data,
            format=format,
            job_id=job_id,
            fields=fields
        )
        
        if not os.path.exists(export_path):
            raise HTTPException(status_code=500, detail=f"Export file not created: {export_path}")
        
        return FileResponse(
            export_path,
            media_type="application/octet-stream",
            filename=os.path.basename(export_path)
        )
    except Exception as e:
        print(f"[ERROR] Export error: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Export failed: {str(e)}")


@app.delete("/api/jobs/{job_id}")
async def delete_job(job_id: str):
    """Delete job and associated files"""
    if job_id in scraping_jobs:
        # Clean up export file if exists
        result = scraping_jobs[job_id].get("result", {})
        if result.get("export_file"):
            try:
                os.remove(result["export_file"])
            except:
                pass
        
        del scraping_jobs[job_id]
        return {"success": True, "message": "Job deleted"}
    raise HTTPException(status_code=404, detail="Job not found")


# ============ NEW: Auto-Pagination & Parallel Scraping Endpoints ============

class FastScrapeConfig(BaseModel):
    """Configuration for super-fast parallel scraping"""
    url: HttpUrl
    fields: List[FieldConfig]
    max_items: int = Field(default=1000, ge=0, le=100000, description="Maximum items to extract (0 = unlimited)")
    max_pages: int = Field(default=50, ge=1, le=200, description="Maximum pages to scrape")
    auto_pagination: bool = Field(default=True, description="Auto-detect and handle pagination")
    concurrency: int = Field(default=10, ge=1, le=20, description="Number of parallel workers")
    is_detail_mode: bool = Field(default=False, description="Whether to scrape detail pages")
    main_pattern: Optional[Dict[str, str]] = Field(default=None, description="Container and link selector for multi-page scraping (e.g., {\"container\": \"//div[@class='item']\", \"link\": \".//a\"})")
    
    @field_validator('url')
    @classmethod
    def validate_url_safety(cls, v):
        validate_url(str(v))
        return v


@app.post("/api/fast-scrape")
async def create_fast_scraping_job(
    config: FastScrapeConfig, 
    background_tasks: BackgroundTasks, 
    req: Request
):
    """
    SUPER-FAST parallel scraping with auto-pagination.
    Automatically detects pagination and scrapes multiple pages concurrently.
    """
    await check_rate_limit(req)
    
    try:
        url_str = str(config.url)
        job_id = str(uuid.uuid4())
        
        job = {
            "job_id": job_id,
            "url": url_str,
            "config": config.dict(),
            "status": "pending",
            "created_at": datetime.now().isoformat(),
            "progress": 0,
            "total_items": 0,
            "error": None,
            "type": "fast_parallel"
        }
        
        scraping_jobs[job_id] = job
        
        # Create stop signal
        stop_event = asyncio.Event()
        active_stop_events[job_id] = stop_event
        
        background_tasks.add_task(run_fast_scraping_job, job_id, config, stop_event)
        
        return {
            "job_id": job_id,
            "status": "pending",
            "url": url_str,
            "created_at": job["created_at"],
            "message": "Fast parallel scraping job created. Auto-pagination enabled."
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


async def run_fast_scraping_job(job_id: str, config: FastScrapeConfig, stop_event: asyncio.Event):
    """Run super-fast parallel scraping job"""
    try:
        scraping_jobs[job_id]["status"] = "running"
        
        url_str = str(config.url)
        
        # Format fields first (needed for auto-detection)
        fields = []
        for i, f in enumerate(config.fields):
            fields.append({
                "name": f.name or f"field_{i+1}",
                "selector": f.selector,
                "selector_type": f.selector_type or "xpath",
                "attribute": f.attribute or "text",
                "is_list": f.is_list
            })
        
        # AUTO-DETECT DETAIL MODE if not explicitly set
        # Check if selectors suggest detail page content
        is_detail_mode = config.is_detail_mode
        
        if not is_detail_mode:
            detail_indicators = [
                "mainContent",     # JustDial detail page
                "@id=",            # Specific ID selectors (usually detail pages)
                "detail",          # Generic detail indicator
                "product",         # E-commerce product page
                "item-page",       # Item detail page
                "single-",         # Single item view
                "article-",        # Article page
            ]
            
            # Check if any selector contains detail page indicators
            for field in fields:
                selector = field.get("selector", "")
                for indicator in detail_indicators:
                    if indicator.lower() in selector.lower():
                        is_detail_mode = True
                        print(f"  🔍 Auto-detected DETAIL MODE (selector contains '{indicator}')")
                        break
                if is_detail_mode:
                    break
            
            # Also check if URL is NOT a listing page pattern
            listing_patterns = ["nct-", "/search", "/category", "/list", "?page=", "&page="]
            is_listing_url = any(pattern in url_str.lower() for pattern in listing_patterns)
            
            if is_listing_url and not is_detail_mode:
                # URL looks like a listing page, but selectors might be for detail pages
                # If selectors have complex XPaths with deep nesting, they're likely for detail pages
                for field in fields:
                    selector = field.get("selector", "")
                    # Count the depth of the XPath (number of / separators)
                    if selector.count("/") > 6:  # Deep nesting suggests detail page
                        is_detail_mode = True
                        print(f"  🔍 Auto-detected DETAIL MODE (deep XPath nesting in selectors)")
                        break
        
        print(f"\n🚀 Starting FAST PARALLEL scraping job: {job_id}")
        print(f"  ├─ URL: {url_str}")
        print(f"  ├─ Max Items: {config.max_items}")
        print(f"  ├─ Max Pages: {config.max_pages}")
        print(f"  ├─ Concurrency: {config.concurrency}")
        print(f"  ├─ Auto-Pagination: {config.auto_pagination}")
        print(f"  └─ Detail Mode: {is_detail_mode}")
        
        # Progress callback
        def on_progress(current: int, total: int, batch_data: list):
            if stop_event and stop_event.is_set():
                return
            
            progress = int((current / max(total, 1)) * 100) if total > 0 else 0
            scraping_jobs[job_id]["progress"] = min(progress, 100)
            scraping_jobs[job_id]["total_items"] = current
        
        # Create parallel scraper with custom concurrency
        scraper = ParallelScraperEngine(
            max_concurrent_pages=config.concurrency,
            max_retries=3
        )
        
        # Run parallel scrape
        result = await scraper.scrape_website(
            start_url=url_str,
            fields=fields,
            max_items=config.max_items,
            max_pages=config.max_pages,
            auto_pagination=config.auto_pagination,
            progress_callback=on_progress,
            stop_event=stop_event,  # NEW: Pass the external stop signal
            config={
                "handle_lazy_loading": True,
                "page_timeout": 60000,
                "max_scrolls": 10,
                "scroll_delay": 0.3,
                "is_detail_mode": is_detail_mode,  # Use auto-detected detail mode
                "main_pattern": config.main_pattern  # Pass user-defined container/link pattern
            }
        )
        
        # Check if stopped
        is_stopped = stop_event and stop_event.is_set()
        
        scraping_jobs[job_id]["status"] = "completed" if not is_stopped else "stopped"
        scraping_jobs[job_id]["progress"] = 100
        scraping_jobs[job_id]["result"] = result
        scraping_jobs[job_id]["data"] = result.get("data", [])  # Store data directly for export endpoint
        scraping_jobs[job_id]["completed_at"] = datetime.now().isoformat()
        
        print(f"\n✅ Fast scraping job completed: {job_id}")
        print(f"  ├─ Items: {result['total_items']}")
        print(f"  ├─ Pages: {result['pages_processed']}")
        print(f"  ├─ Time: {result['execution_time']:.2f}s")
        print(f"  └─ Speed: {result.get('pages_per_second', 0):.2f} pages/sec")
        
    except Exception as e:
        print(f"[ERROR] Fast scraping job failed: {e}")
        traceback.print_exc()
        scraping_jobs[job_id]["status"] = "failed"
        scraping_jobs[job_id]["error"] = str(e)
    finally:
        if job_id in active_stop_events:
            del active_stop_events[job_id]


@app.post("/api/scrape-multi-city-justdial", response_model=JobResponse)
async def create_multi_city_scraping_job(config: ScrapingConfig, background_tasks: BackgroundTasks, req: Request):
    """Create multi-city scraping job for JustDial"""
    await check_rate_limit(req)
    
    url_str = str(config.url)
    city = get_justdial_city(url_str)
    if not city:
        raise HTTPException(status_code=400, detail="Not a valid JustDial city URL")
    
    job_id = str(uuid.uuid4())
    city_urls = generate_justdial_city_urls(url_str)
    
    job = {
        "job_id": job_id,
        "url": url_str,
        "config": config.dict(),
        "status": "pending",
        "created_at": datetime.now().isoformat(),
        "progress": 0,
        "total_items": 0,
        "error": None,
        "is_multi_city": True,
        "cities_count": len(city_urls)
    }
    
    scraping_jobs[job_id] = job
    
    background_tasks.add_task(run_multi_city_justdial_job, job_id, config, city_urls)
    
    return JobResponse(
        job_id=job_id,
        status="pending",
        url=url_str,
        created_at=job["created_at"]
    )

async def run_multi_city_justdial_job(job_id: str, config: ScrapingConfig, city_urls: List[str]):
    """Run background multi-city job by iterating through all cities"""
    try:
        scraping_jobs[job_id]["status"] = "running"
        all_data = []
        total_cities = len(city_urls)
        
        # Standardize fields for parallel scraper
        fields = []
        for i, f in enumerate(config.fields):
            fields.append({
                "name": f.name or f"field_{i+1}",
                "selector": f.selector,
                "selector_type": f.selector_type or "xpath",
                "attribute": f.attribute or "text",
                "is_list": f.is_list
            })
            
        for i, city_url in enumerate(city_urls):
            # Update job status message
            current_city = JUSTDIAL_CITIES[i]
            print(f"🏙️ [{job_id}] Scraping city {i+1}/{total_cities}: {current_city}")
            
            try:
                # Use parallel scraper for each city page
                # We limit to 2 pages per city to avoid blocking and keep speed reasonable
                result = await parallel_scraper.scrape_website(
                    start_url=city_url,
                    fields=fields,
                    max_items=config.max_items or 100,
                    max_pages=2,
                    auto_pagination=True,
                    config={
                        "handle_lazy_loading": True,
                        "page_timeout": 30000,
                        "max_scrolls": 5,
                        "scroll_delay": 0.5
                    },
                    cookies=config.cookies,
                )
                
                # Tag data with city name
                city_data = result.get("data", [])
                for item in city_data:
                    item["scraped_city"] = current_city
                
                all_data.extend(city_data)
                
            except Exception as e:
                print(f"⚠️ Error scraping {current_city}: {e}")
            
            # Update progress
            progress = int(((i + 1) / total_cities) * 100)
            scraping_jobs[job_id]["progress"] = progress
            scraping_jobs[job_id]["total_items"] = len(all_data)
            
            if i < total_cities - 1:
                # Small gap between cities
                await asyncio.sleep(1)
        
        # Save final result
        scraping_jobs[job_id]["status"] = "completed"
        scraping_jobs[job_id]["result"] = {
            "data": all_data,
            "metadata": {
                "total_items": len(all_data),
                "cities_processed": total_cities,
                "strategy": "multi_city_justdial"
            }
        }
        scraping_jobs[job_id]["completed_at"] = datetime.now().isoformat()
        print(f"✅ Multi-city job {job_id} completed with {len(all_data)} items")
        
    except Exception as e:
        print(f"[ERROR] Multi-city job {job_id} failed: {e}")
        traceback.print_exc()
        scraping_jobs[job_id]["status"] = "failed"
        scraping_jobs[job_id]["error"] = str(e)


@app.post("/api/detect-pagination")
async def detect_pagination_endpoint(request: URLAnalysisRequest, req: Request):
    """
    Auto-detect pagination on any website.
    Returns detected pagination strategy and all page URLs.
    """
    await check_rate_limit(req)
    
    try:
        url_str = str(request.url)
        print(f"🔍 Auto-detecting pagination for: {url_str}")
        
        result = await auto_pagination.detect_and_get_pages(url_str, max_pages=50)
        
        return {
            "success": True,
            "url": url_str,
            "strategy": result["strategy"],
            "confidence": result["confidence"],
            "estimated_pages": result["estimated_total"],
            "page_urls": result["urls"][:10],  # Return first 10 as preview
            "total_urls_generated": len(result["urls"]),
            "detection_info": result.get("detection_info", {})
        }
        
    except Exception as e:
        print(f"[ERROR] Pagination detection error: {e}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/jobs/{job_id}/stream")
async def stream_job_results(job_id: str):
    """
    Stream job results in real-time using Server-Sent Events.
    Perfect for showing live progress in the frontend.
    """
    if job_id not in scraping_jobs:
        raise HTTPException(status_code=404, detail="Job not found")
    
    async def event_generator():
        last_progress = -1
        last_items = 0
        
        while True:
            job = scraping_jobs.get(job_id)
            if not job:
                yield f"event: error\ndata: {json.dumps({'message': 'Job not found'})}\n\n"
                break
            
            current_progress = job.get("progress", 0)
            current_items = job.get("total_items", 0)
            status = job.get("status", "unknown")
            
            # Send update if progress changed
            if current_progress != last_progress or current_items != last_items:
                yield f"event: progress\ndata: {json.dumps({'progress': current_progress, 'items': current_items, 'status': status})}\n\n"
                last_progress = current_progress
                last_items = current_items
            
            # Check if job is complete
            if status in ["completed", "failed", "stopped"]:
                result = job.get("result", {})
                yield f"event: complete\ndata: {json.dumps({'status': status, 'total_items': result.get('total_items', 0)})}\n\n"
                break
            
            await asyncio.sleep(0.5)  # Poll every 500ms
    
    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        }
    )


# ============ NEW: Enhanced Element Selection & URL Processing Endpoints ============

class SelectorValidationRequest(BaseModel):
    """Request for validating a selector"""
    url: HttpUrl
    selector: str
    selector_type: str = Field(default="xpath", description="xpath")

class URLPatternDetectionRequest(BaseModel):
    """Request for URL pattern detection"""
    urls: List[HttpUrl]

class URLBatchProcessingRequest(BaseModel):
    """Request for batch URL processing"""
    urls: List[HttpUrl]
    extraction_rules: Optional[Dict[str, Any]] = Field(default=None)
    max_concurrent: int = Field(default=10, ge=1, le=50)
    timeout_per_url: int = Field(default=30, ge=5, le=120)

class URLPatternGenerationRequest(BaseModel):
    """Request for URL pattern generation"""
    pattern: str
    variables: Dict[str, List[str]]

@app.post("/api/validate-selector")
async def validate_selector_endpoint(request: SelectorValidationRequest, req: Request):
    """
    Validate a selector and return match information with quality ratings.
    """
    await check_rate_limit(req)
    
    try:
        url_str = str(request.url)
        selector = request.selector
        selector_type = request.selector_type
        
        print(f"🔍 Validating selector: {selector} ({selector_type})")
        
        # Use selector service for validation
        browser = await selector_service._get_browser()
        context = await browser.new_context()
        page = await context.new_page()
        
        try:
            await page.goto(url_str, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(1)
            
            validation = await selector_service.validate_selector(page, selector, selector_type)
            
            # Generate quality assessment
            if validation.get("valid", False):
                # Get element for quality analysis
                element = await page.query_selector(selector)
                if element:
                    element_info = await selector_service._get_element_info(page, element)
                    
                    # Generate quality score
                    quality_score = 0.0
                    if element_info.get("id"):
                        quality_score += 0.4
                    if element_info.get("classes"):
                        semantic_classes = [c for c in element_info["classes"] if selector_service._is_semantic_class(c)]
                        if semantic_classes:
                            quality_score += 0.3
                    if element_info.get("attributes"):
                        data_attrs = [k for k in element_info["attributes"].keys() if k.startswith("data-")]
                        if data_attrs:
                            quality_score += 0.3
                    
                    validation["quality_score"] = min(quality_score, 1.0)
            
            return {
                "success": True,
                "url": url_str,
                "selector": selector,
                "selector_type": selector_type,
                "validation": validation
            }
            
        finally:
            await context.close()
            
    except Exception as e:
        print(f"[ERROR] Selector validation error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/enhanced-inspect-element")
async def enhanced_inspect_element(request: Dict[str, Any], req: Request):
    """
    Enhanced element inspection with multi-selector options and quality ratings.
    """
    await check_rate_limit(req)
    
    try:
        url = request.get("url")
        coordinates = request.get("coordinates")
        selector = request.get("selector")
        
        if not url:
            raise HTTPException(status_code=400, detail="URL required")
        
        print(f"🔍 Enhanced inspection at {coordinates or selector}")
        
        # Use multi_picker's enhanced inspection
        result = await multi_picker.inspect_precise_element(
            url=url,
            coordinates=coordinates,
            selector=selector
        )
        
        return {
            "success": True,
            "element": result["element"],
            "element_info": result["element_info"],
            "best_selector": result["best_selector"],
            "selector_options": result["selector_options"],
            "parent_info": result["parent_info"],
            "attributes": result["attributes"],
            "suggested_extraction": result["suggested_extraction"],
            "quality_assessment": result["quality_assessment"]
        }
        
    except Exception as e:
        print(f"[ERROR] Enhanced inspection error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/detect-url-patterns")
async def detect_url_patterns_endpoint(request: URLPatternDetectionRequest, req: Request):
    """
    Detect patterns in a list of URLs.
    """
    await check_rate_limit(req)
    
    try:
        urls = [str(url) for url in request.urls]
        print(f"🔍 Detecting patterns in {len(urls)} URLs")
        
        patterns = await batch_processor.detect_patterns_from_urls(urls)
        
        return {
            "success": True,
            "total_urls": len(urls),
            "patterns": [
                {
                    "base_pattern": pattern.base_pattern,
                    "variable_parts": pattern.variable_parts,
                    "examples": pattern.examples,
                    "confidence": pattern.confidence
                }
                for pattern in patterns
            ],
            "pattern_count": len(patterns)
        }
        
    except Exception as e:
        print(f"[ERROR] URL pattern detection error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/process-url-batch")
async def process_url_batch_endpoint(request: URLBatchProcessingRequest, req: Request):
    """
    Process a batch of URLs with parallel processing and pattern detection.
    """
    await check_rate_limit(req)
    
    try:
        urls = [str(url) for url in request.urls]
        print(f"📦 Processing batch of {len(urls)} URLs")
        
        result = await batch_processor.process_url_batch(
            urls=urls,
            extraction_rules=request.extraction_rules,
            max_concurrent=request.max_concurrent,
            timeout_per_url=request.timeout_per_url
        )
        
        return {
            "success": True,
            "total_urls": result.total_urls,
            "processed_urls": result.processed_urls,
            "successful_extractions": result.successful_extractions,
            "failed_extractions": result.failed_extractions,
            "processing_time": result.processing_time,
            "extracted_data": result.extracted_data,
            "patterns": [
                {
                    "base_pattern": pattern.base_pattern,
                    "variable_parts": pattern.variable_parts,
                    "examples": pattern.examples,
                    "confidence": pattern.confidence
                }
                for pattern in result.patterns
            ]
        }
        
    except Exception as e:
        print(f"[ERROR] URL batch processing error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/generate-urls-from-pattern")
async def generate_urls_from_pattern_endpoint(request: URLPatternGenerationRequest, req: Request):
    """
    Generate URLs from a pattern and variable values.
    """
    await check_rate_limit(req)
    
    try:
        pattern = request.pattern
        variables = request.variables
        
        print(f"🔗 Generating URLs from pattern: {pattern}")
        
        urls = await batch_processor.generate_urls_from_pattern(pattern, variables)
        
        return {
            "success": True,
            "pattern": pattern,
            "variables": variables,
            "generated_urls": urls,
            "count": len(urls)
        }
        
    except Exception as e:
        print(f"[ERROR] URL generation error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/normalize-urls")
async def normalize_urls_endpoint(request: Dict[str, Any], req: Request):
    """
    Normalize a list of URLs.
    """
    await check_rate_limit(req)
    
    try:
        urls = request.get("urls", [])
        print(f"🔧 Normalizing {len(urls)} URLs")
        
        normalized = await batch_processor.normalize_url_list(urls)
        
        return {
            "success": True,
            "original_count": len(urls),
            "normalized_urls": normalized
        }
        
    except Exception as e:
        print(f"[ERROR] URL normalization error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/validate-urls")
async def validate_urls_endpoint(request: Dict[str, Any], req: Request):
    """
    Validate URLs and categorize them.
    """
    await check_rate_limit(req)
    
    try:
        urls = request.get("urls", [])
        print(f"✅ Validating {len(urls)} URLs")
        
        validation_result = await batch_processor.validate_urls(urls)
        
        return {
            "success": True,
            "total_urls": len(urls),
            "valid_count": len(validation_result["valid"]),
            "invalid_count": len(validation_result["invalid"]),
            "valid_urls": validation_result["valid"],
            "invalid_urls": validation_result["invalid"]
        }
        
    except Exception as e:
        print(f"[ERROR] URL validation error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============ NEW: Enhanced Element Picker & User Preference Endpoints ============

class EnhancedElementInspectionRequest(BaseModel):
    """Request for enhanced element inspection"""
    url: HttpUrl
    coordinates: Optional[Dict[str, float]] = None
    selector: Optional[str] = None
    user_preferences: Optional[Dict[str, Any]] = None
    
    @field_validator('url')
    @classmethod
    def validate_url_safety(cls, v):
        validate_url(str(v))
        return v

class UserPreferenceRequest(BaseModel):
    """Request for updating user preferences"""
    user_id: str = Field(default="default")
    preferences: Dict[str, Any]

class QualityAnalysisRequest(BaseModel):
    """Request for quality analysis"""
    user_id: str = Field(default="default")
    quality_score: float
    strategy: str

@app.post("/api/enhanced-element-inspection")
async def enhanced_element_inspection_endpoint(
    request: EnhancedElementInspectionRequest, 
    req: Request
):
    """
    Enhanced element inspection with quality assessment and user preferences.
    Provides comprehensive element analysis with differentiation for same CSS elements.
    """
    await check_rate_limit(req)
    
    try:
        url_str = str(request.url)
        coordinates = request.coordinates
        selector = request.selector
        user_preferences = request.user_preferences or {}
        
        print(f"🔍 Enhanced element inspection: {url_str}")
        
        # Initialize enhanced element picker
        enhanced_picker = EnhancedElementPicker()
        browser = await enhanced_picker._get_browser()
        context = await browser.new_context()
        page = await context.new_page()
        
        try:
            await page.goto(url_str, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(1)
            
            # Find element
            element = None
            if coordinates:
                element = await page.evaluate_handle(
                    f"document.elementFromPoint({coordinates['x']}, {coordinates['y']})"
                ).as_element()
            elif selector:
                element = await page.query_selector(selector)
            
            if not element:
                raise HTTPException(status_code=400, detail="Element not found")
            
            # Get context elements for composite selectors
            context_elements = await page.query_selector_all("*")
            
            # Perform enhanced inspection
            enhanced_info = await enhanced_picker.enhanced_inspect_element(
                page=page,
                element=element,
                context_elements=context_elements,
                user_preferences=user_preferences
            )
            
            # Format response
            response = {
                "success": True,
                "url": url_str,
                "element_info": enhanced_info.element_info,
                "quality_assessment": {
                    "quality": enhanced_info.quality_assessment.quality.value,
                    "confidence": enhanced_info.quality_assessment.confidence,
                    "strategy": enhanced_info.quality_assessment.strategy.value,
                    "uniqueness_score": enhanced_info.quality_assessment.uniqueness_score,
                    "stability_score": enhanced_info.quality_assessment.stability_score,
                    "visual_distinctiveness": enhanced_info.quality_assessment.visual_distinctiveness,
                    "context_reliability": enhanced_info.quality_assessment.context_reliability,
                    "issues": enhanced_info.quality_assessment.issues,
                    "suggestions": enhanced_info.quality_assessment.suggestions
                },
                "selector_options": [
                    {
                        "selector": opt.selector,
                        "selector_type": opt.selector_type,
                        "stability": opt.stability.value,
                        "confidence": opt.confidence,
                        "description": opt.description,
                        "unique_match": opt.unique_match
                    }
                    for opt in enhanced_info.selector_options
                ],
                "visual_context": enhanced_info.visual_context,
                "sibling_context": enhanced_info.sibling_context,
                "parent_context": enhanced_info.parent_context,
                "content_analysis": enhanced_info.content_analysis
            }
            
            return response
            
        finally:
            await context.close()
            await enhanced_picker.cleanup()
            
    except Exception as e:
        print(f"[ERROR] Enhanced element inspection error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/user-preferences")
async def update_user_preferences_endpoint(
    request: UserPreferenceRequest, 
    req: Request
):
    """
    Update user preferences for element selection quality and strategies.
    """
    await check_rate_limit(req)
    
    try:
        user_id = request.user_id
        preferences = request.preferences
        
        print(f"🔧 Updating preferences for user: {user_id}")
        
        # Update preferences
        updated_prefs = update_user_preferences(user_id, preferences)
        
        return {
            "success": True,
            "user_id": user_id,
            "preferences": {
                "quality_preference": updated_prefs.quality_preference.value,
                "preferred_strategies": updated_prefs.preferred_strategies,
                "auto_select_best": updated_prefs.auto_select_best,
                "show_quality_warnings": updated_prefs.show_quality_warnings,
                "require_unique_selectors": updated_prefs.require_unique_selectors,
                "min_confidence_threshold": updated_prefs.min_confidence_threshold,
                "max_selector_options": updated_prefs.max_selector_options,
                "enable_visual_context": updated_prefs.enable_visual_context,
                "enable_sibling_analysis": updated_prefs.enable_sibling_analysis,
                "enable_parent_context": updated_prefs.enable_parent_context,
                "strategy_weights": updated_prefs.strategy_weights,
                "last_used_strategy": updated_prefs.last_used_strategy,
                "last_used_url_pattern": updated_prefs.last_used_url_pattern
            }
        }
        
    except Exception as e:
        print(f"[ERROR] User preferences update error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/user-preferences/{user_id}")
async def get_user_preferences_endpoint(user_id: str):
    """
    Get user preferences for element selection.
    """
    try:
        preferences = get_user_preferences(user_id)
        
        return {
            "success": True,
            "user_id": user_id,
            "preferences": {
                "quality_preference": preferences.quality_preference.value,
                "preferred_strategies": preferences.preferred_strategies,
                "auto_select_best": preferences.auto_select_best,
                "show_quality_warnings": preferences.show_quality_warnings,
                "require_unique_selectors": preferences.require_unique_selectors,
                "min_confidence_threshold": preferences.min_confidence_threshold,
                "max_selector_options": preferences.max_selector_options,
                "enable_visual_context": preferences.enable_visual_context,
                "enable_sibling_analysis": preferences.enable_sibling_analysis,
                "enable_parent_context": preferences.enable_parent_context,
                "strategy_weights": preferences.strategy_weights,
                "last_used_strategy": preferences.last_used_strategy,
                "last_used_url_pattern": preferences.last_used_url_pattern
            }
        }
        
    except Exception as e:
        print(f"[ERROR] Get user preferences error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/user-preferences/{user_id}/quality")
async def set_quality_preference_endpoint(user_id: str, quality_preference: str):
    """
    Set user's quality preference for element selection.
    """
    try:
        quality_pref = user_preference_service.QualityPreference(quality_preference)
        updated_prefs = set_quality_preference(user_id, quality_pref)
        
        return {
            "success": True,
            "user_id": user_id,
            "quality_preference": updated_prefs.quality_preference.value,
            "applied_settings": {
                "min_confidence_threshold": updated_prefs.min_confidence_threshold,
                "max_selector_options": updated_prefs.max_selector_options,
                "require_unique_selectors": updated_prefs.require_unique_selectors,
                "show_quality_warnings": updated_prefs.show_quality_warnings
            }
        }
        
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid quality preference")
    except Exception as e:
        print(f"[ERROR] Set quality preference error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/user-preferences/{user_id}/strategy")
async def set_strategy_preference_endpoint(user_id: str, strategy: str):
    """
    Set user's preferred selection strategy.
    """
    try:
        updated_prefs = set_strategy_preference(user_id, strategy)
        
        return {
            "success": True,
            "user_id": user_id,
            "preferred_strategies": updated_prefs.preferred_strategies,
            "last_used_strategy": updated_prefs.last_used_strategy
        }
        
    except Exception as e:
        print(f"[ERROR] Set strategy preference error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/quality-analysis")
async def quality_analysis_endpoint(request: QualityAnalysisRequest, req: Request):
    """
    Analyze selection quality and provide user-specific feedback.
    """
    await check_rate_limit(req)
    
    try:
        user_id = request.user_id
        quality_score = request.quality_score
        strategy = request.strategy
        
        print(f"📊 Quality analysis for user {user_id}: score={quality_score}, strategy={strategy}")
        
        # Get user preferences
        preferences = get_user_preferences(user_id)
        
        # Analyze quality
        analysis = user_preference_service.analyze_selection_quality(
            user_id, quality_score, strategy
        )
        
        return {
            "success": True,
            "user_id": user_id,
            "quality_score": quality_score,
            "strategy": strategy,
            "analysis": analysis,
            "user_threshold": preferences.min_confidence_threshold,
            "recommended_strategies": user_preference_service.get_recommended_strategies(
                user_id, ["unique_id", "semantic_class", "data_attribute", "context_aware", "xpath_precise", "visual_position"]
            )
        }
        
    except Exception as e:
        print(f"[ERROR] Quality analysis error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/user-insights/{user_id}")
async def get_user_insights_endpoint(user_id: str):
    """
    Get insights about user's selection patterns and behavior.
    """
    try:
        insights = user_preference_service.get_user_insights(user_id)
        
        return {
            "success": True,
            "user_id": user_id,
            "insights": insights
        }
        
    except Exception as e:
        print(f"[ERROR] Get user insights error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/save-selection-history")
async def save_selection_history_endpoint(request: Dict[str, Any], req: Request):
    """
    Save user selection history for learning and improvement.
    """
    await check_rate_limit(req)
    
    try:
        user_id = request.get("user_id", "default")
        selection_data = request.get("selection_data", {})
        
        print(f"💾 Saving selection history for user: {user_id}")
        
        user_preference_service.save_user_selection_history(user_id, selection_data)
        
        return {
            "success": True,
            "user_id": user_id,
            "message": "Selection history saved successfully"
        }
        
    except Exception as e:
        print(f"[ERROR] Save selection history error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/detect-child-elements")
async def detect_child_elements_endpoint(request: Dict[str, Any], req: Request):
    """
    Detect and select child elements within a parent element.
    Automatically finds the most relevant child element when user selects a parent.
    """
    await check_rate_limit(req)
    
    try:
        url = request.get("url")
        parent_selector = request.get("selector")
        user_preferences = request.get("user_preferences", {})
        
        if not url or not parent_selector:
            raise HTTPException(status_code=400, detail="URL and parent selector required")
        
        print(f"👶 Detecting child elements for parent: {parent_selector}")
        
        # Initialize child detector
        child_detector = ChildElementDetector()
        browser = await child_detector.enhanced_picker._get_browser()
        context = await browser.new_context()
        page = await context.new_page()
        
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(1)
            
            # Find parent element
            parent_element = await page.query_selector(parent_selector)
            if not parent_element:
                raise HTTPException(status_code=400, detail="Parent element not found")
            
            # Analyze parent for child elements
            child_analyses = await child_detector.analyze_parent_for_child_elements(
                page, parent_element, user_preferences
            )
            
            if not child_analyses:
                return {
                    "success": True,
                    "message": "No child elements detected or parent is optimal",
                    "parent_selector": parent_selector,
                    "has_children": False,
                    "children_count": 0,
                    "recommendation": "Use the parent selector as-is"
                }
            
            # Select the best child element
            best_child = max(child_analyses, key=lambda x: x.relevance_score)
            best_child.is_most_relevant = True
            
            # Generate quality assessment
            quality_assessment = await child_detector._generate_quality_assessment(
                page, best_child, child_analyses, user_preferences
            )
            
            # Generate suggested selectors
            suggested_selectors = await child_detector._generate_suggested_selectors(
                page, best_child, parent_element
            )
            
            # Determine selection reason
            selection_reason = child_detector._determine_selection_reason(best_child)
            
            return {
                "success": True,
                "url": url,
                "parent_selector": parent_selector,
                "has_children": True,
                "children_count": len(child_analyses),
                "best_child_selection": {
                    "selector": best_child.selector,
                    "element_type": best_child.element_type.value,
                    "content": best_child.content,
                    "confidence": best_child.confidence,
                    "relevance_score": best_child.relevance_score,
                    "position": best_child.position,
                    "attributes": best_child.attributes,
                    "selection_reason": selection_reason
                },
                "all_children": [
                    {
                        "selector": child.selector,
                        "element_type": child.element_type.value,
                        "content": child.content,
                        "confidence": child.confidence,
                        "relevance_score": child.relevance_score,
                        "is_most_relevant": child.is_most_relevant
                    }
                    for child in child_analyses
                ],
                "quality_assessment": {
                    "confidence": quality_assessment.confidence,
                    "strategy": quality_assessment.strategy.value,
                    "uniqueness_score": quality_assessment.uniqueness_score,
                    "stability_score": quality_assessment.stability_score,
                    "visual_distinctiveness": quality_assessment.visual_distinctiveness,
                    "context_reliability": quality_assessment.context_reliability,
                    "issues": quality_assessment.issues,
                    "suggestions": quality_assessment.suggestions
                },
                "suggested_selectors": [
                    {
                        "selector": selector.selector,
                        "selector_type": selector.selector_type,
                        "stability": selector.stability,
                        "confidence": selector.confidence,
                        "description": selector.description,
                        "unique_match": selector.unique_match
                    }
                    for selector in suggested_selectors
                ],
                "recommendation": f"Auto-selected child element: {selection_reason}"
            }
            
        finally:
            await context.close()
            await child_detector.cleanup()
            
    except Exception as e:
        print(f"[ERROR] Child element detection error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/differentiate-elements")
async def differentiate_elements_endpoint(request: Dict[str, Any], req: Request):
    """
    Differentiate between elements that have the same CSS but are different elements.
    This endpoint helps solve the issue of same CSS applied to different elements.
    """
    await check_rate_limit(req)
    
    try:
        url = request.get("url")
        base_selector = request.get("selector")
        user_preferences = request.get("user_preferences", {})
        
        if not url or not base_selector:
            raise HTTPException(status_code=400, detail="URL and selector required")
        
        print(f"🎯 Differentiating elements for: {base_selector}")
        
        # Initialize enhanced element picker
        enhanced_picker = EnhancedElementPicker()
        browser = await enhanced_picker._get_browser()
        context = await browser.new_context()
        page = await context.new_page()
        
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(1)
            
            # Find all elements matching the selector
            elements = await page.query_selector_all(base_selector)
            
            if len(elements) <= 1:
                return {
                    "success": True,
                    "message": "Only one element found, no differentiation needed",
                    "elements": [],
                    "recommendation": "Use the selector as-is"
                }
            
            # Analyze each element for differentiation
            differentiated_elements = []
            
            for i, element in enumerate(elements):
                # Get enhanced info for each element
                enhanced_info = await enhanced_picker.enhanced_inspect_element(
                    page=page,
                    element=element,
                    context_elements=elements,
                    user_preferences=user_preferences
                )
                
                # Generate unique selector for this specific element
                unique_selector = await enhanced_picker._generate_unique_selector(
                    page, element, elements, i, enhanced_info
                )
                
                differentiated_elements.append({
                    "index": i,
                    "element_info": enhanced_info.element_info,
                    "quality_assessment": {
                        "quality": enhanced_info.quality_assessment.quality.value,
                        "confidence": enhanced_info.quality_assessment.confidence,
                        "strategy": enhanced_info.quality_assessment.strategy.value
                    },
                    "unique_selector": unique_selector,
                    "visual_context": enhanced_info.visual_context,
                    "content_analysis": enhanced_info.content_analysis,
                    "differentiation_factors": enhanced_info.sibling_context.get("similar_siblings", [])
                })
            
            # Generate recommendations
            recommendations = []
            if len(differentiated_elements) > 3:
                recommendations.append("Consider using position-based selectors (nth-child) for better specificity")
                recommendations.append("Use context-aware selectors with parent elements")
            
            if any(elem["quality_assessment"]["confidence"] < 0.5 for elem in differentiated_elements):
                recommendations.append("Some elements have low confidence - consider alternative selection strategies")
            
            return {
                "success": True,
                "url": url,
                "base_selector": base_selector,
                "total_elements": len(elements),
                "differentiated_elements": differentiated_elements,
                "recommendations": recommendations,
                "suggested_approach": "Use the unique selectors provided above for each specific element"
            }
            
        finally:
            await context.close()
            await enhanced_picker.cleanup()
            
    except Exception as e:
        print(f"[ERROR] Element differentiation error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# Navigation Recording & Replay Endpoints are now in routers/navigation.py





# All navigation endpoints below have been moved to routers/navigation.py
# DELETE marker: the old inline navigation endpoints were here but are no longer needed.
# The following _generate_unique_selector helper remains for backward compat.


# REMOVED: record_navigation_click, record_navigation_fields,
# record_navigation_listing, get_navigation_summary, generate_navigation_template,
# preview_navigation_template, replay_navigation_template, run_navigation_replay_job,
# get_navigation_job_status, get_navigation_job_results,
# clear_navigation_session, delete_navigation_job


# Helper method for generating unique selectors
async def _generate_unique_selector(self, page, element, all_elements, index, enhanced_info):
    """Generate a unique selector for a specific element"""
    try:
        # Try to find unique attributes
        element_info = enhanced_info.element_info
        
        # 1. Check for unique ID
        if element_info.get("id") and not self.selector_service._is_generated_id(element_info["id"]):
            return f"#{element_info['id']}"
        
        # 2. Check for unique data attributes
        for attr_name, attr_value in element_info.get("attributes", {}).items():
            if attr_name.startswith("data-") and attr_value:
                # Check if this value is unique among all elements
                is_unique = True
                for other_element in all_elements:
                    if other_element != element:
                        other_attrs = await self.selector_service._get_element_info(page, other_element)
                        if other_attrs.get("attributes", {}).get(attr_name) == attr_value:
                            is_unique = False
                            break
                
                if is_unique:
                    return f"[{attr_name}=\"{attr_value}\"]"
        
        # 3. Use position-based selector
        tag = element_info["tag"]
        return f"{tag}:nth-of-type({index + 1})"
        
    except Exception:
        return f"{element_info.get('tag', 'div')}:nth-of-type({index + 1})"


# ============ Main Entry Point ============

if __name__ == "__main__":
    import uvicorn

    print("=" * 70)
    print("Universal Web Scraping Platform - ")
    print("   - Visual element selection (point-and-click)")
    print("   - Multi-element selection with custom tags")
    print("   - Live data preview")
    print("   - Advanced lazy loading & pagination")
    print("   - Multiple export formats (JSON, CSV, Excel, XML)")
    print("   - Precise element targeting")
    print("   - FAST SUPER-FAST parallel scraping (10 concurrent workers)")
    print("   - ROBOT Auto-pagination detection (no manual config needed)")
    print("   - CHART Real-time streaming progress updates")
    print("   - Smart scheduling & rate limiting")
    print("=" * 70)
    print("Starting server...")
    print("Backend: http://localhost:8000")
    print("API Docs: http://localhost:8000/docs")
    print(f"Sys Platform: {sys.platform}")
    if sys.platform == 'win32':
        print(f"Event Loop Policy: {asyncio.get_event_loop_policy().__class__.__name__}")
    print("=" * 70)
    
    # NOTE: reload=False is required on Windows with Playwright to avoid 
    # SelectorEventLoop issues in the reloader subprocess.
    uvicorn.run(
        "main:app",
        host="127.0.0.1",
        port=8000,
        reload=False, 
        log_level="info"
    )
