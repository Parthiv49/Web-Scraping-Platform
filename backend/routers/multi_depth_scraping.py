"""
Multi-Depth Universal Scraping Router
======================================
New router for the universal multi-depth scraping engine.

Provides endpoints for:
- Interactive recording mode
- Template-based scraping
- Quick scraping
- Template management
"""

import asyncio
import uuid
import json
from typing import Dict, Any, Optional, List
from datetime import datetime
from fastapi import APIRouter, HTTPException, Request, BackgroundTasks
from pydantic import BaseModel, HttpUrl, Field

from models.scraping_models import ScrapingConfig, FieldConfig, validate_url
from services.browser_manager import BrowserManager
from services.multi_depth_scraper.engine import UniversalScrapingEngine
from services.multi_depth_scraper.models import (
    NavigationTemplate, ExtractRule, PaginationConfig, PaginationType
)
from services.multi_depth_scraper.integration import MultiDepthAdapter

router = APIRouter(prefix="/api/multi-depth", tags=["multi-depth-scraping"])

# Session storage
recording_sessions: Dict[str, Any] = {}
scraping_jobs: Dict[str, Dict[str, Any]] = {}
templates: Dict[str, NavigationTemplate] = {}

# Shared browser manager
browser_manager = BrowserManager()


# ============================================================================
# Request/Response Models
# ============================================================================

class StartRecordingRequest(BaseModel):
    url: HttpUrl
    session_id: Optional[str] = None
    headless: bool = False
    
    class Config:
        json_schema_extra = {
            "example": {
                "url": "https://example.com/products",
                "headless": False
            }
        }


class RecordClickRequest(BaseModel):
    session_id: str
    selector: str
    
    class Config:
        json_schema_extra = {
            "example": {
                "session_id": "abc123",
                "selector": ".product:first-child a"
            }
        }


class AddFieldRequest(BaseModel):
    session_id: str
    field_name: str
    selector: str
    depth: int = 0
    attribute: str = "text"
    is_list: bool = False
    
    class Config:
        json_schema_extra = {
            "example": {
                "session_id": "abc123",
                "field_name": "title",
                "selector": "h2",
                "depth": 0
            }
        }


class BuildTemplateRequest(BaseModel):
    session_id: str
    start_url: HttpUrl
    
    class Config:
        json_schema_extra = {
            "example": {
                "session_id": "abc123",
                "start_url": "https://example.com/products"
            }
        }


class RunScraperRequest(BaseModel):
    template_id: Optional[str] = None
    template: Optional[Dict[str, Any]] = None
    max_items: Optional[int] = None
    session_id: Optional[str] = None
    
    class Config:
        json_schema_extra = {
            "example": {
                "template_id": "template_123",
                "max_items": 100
            }
        }


class QuickScrapeRequest(BaseModel):
    url: HttpUrl
    item_container: str
    item_selector: str
    fields: Dict[str, str]
    max_items: Optional[int] = None
    pagination_type: Optional[str] = None
    next_selector: Optional[str] = None
    
    class Config:
        json_schema_extra = {
            "example": {
                "url": "https://example.com/products",
                "item_container": ".products",
                "item_selector": ".product",
                "fields": {
                    "title": "h2",
                    "price": ".price",
                    "link": "a@href"
                },
                "max_items": 50
            }
        }


class ConvertConfigRequest(BaseModel):
    config: ScrapingConfig


# ============================================================================
# Recording Endpoints
# ============================================================================

@router.post("/start-recording")
async def start_recording(request: StartRecordingRequest):
    """
    Start a new recording session.
    User can browse the site, and navigation will be recorded.
    """
    try:
        session_id = request.session_id or str(uuid.uuid4())
        
        # Initialize engine
        engine = UniversalScrapingEngine(
            headless=request.headless,
            logger_callback=print
        )
        
        # Start recording
        page = await engine.start_recording_session(str(request.url))
        
        # Store session
        recording_sessions[session_id] = {
            "engine": engine,
            "page": page,
            "started_at": datetime.now().isoformat(),
            "url": str(request.url),
            "extract_fields": []
        }
        
        return {
            "status": "success",
            "session_id": session_id,
            "message": "Recording started - navigate the site freely",
            "url": str(request.url)
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/record-click")
async def record_click(request: RecordClickRequest):
    """Record a click action during recording session."""
    try:
        if request.session_id not in recording_sessions:
            raise HTTPException(status_code=404, detail="Session not found")
        
        session = recording_sessions[request.session_id]
        engine = session["engine"]
        
        # Record click
        await engine.record_click(request.selector)
        
        return {
            "status": "success",
            "message": "Click recorded",
            "selector": request.selector
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/record-pagination")
async def record_pagination(request: Dict[str, Any]):
    """Record a pagination action."""
    try:
        session_id = request.get("session_id")
        selector = request.get("selector")
        pagination_type = request.get("pagination_type", "next")
        
        if session_id not in recording_sessions:
            raise HTTPException(status_code=404, detail="Session not found")
        
        session = recording_sessions[session_id]
        engine = session["engine"]
        
        await engine.record_pagination(selector, pagination_type)
        
        return {
            "status": "success",
            "message": "Pagination recorded",
            "type": pagination_type
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/stop-recording")
async def stop_recording(request: Dict[str, Any]):
    """Stop recording session."""
    try:
        session_id = request.get("session_id")
        
        if session_id not in recording_sessions:
            raise HTTPException(status_code=404, detail="Session not found")
        
        session = recording_sessions[session_id]
        engine = session["engine"]
        
        # Stop recording
        actions = await engine.stop_recording()
        
        session["actions"] = actions
        session["stopped_at"] = datetime.now().isoformat()
        
        return {
            "status": "success",
            "message": "Recording stopped",
            "actions_count": len(actions),
            "actions": [a.to_dict() for a in actions]
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/add-field")
async def add_field(request: AddFieldRequest):
    """Add an extraction field to the session."""
    try:
        if request.session_id not in recording_sessions:
            raise HTTPException(status_code=404, detail="Session not found")
        
        session = recording_sessions[request.session_id]
        engine = session["engine"]
        
        # Add field
        engine.add_extraction_field(
            field_name=request.field_name,
            selector=request.selector,
            depth=request.depth,
            attribute=request.attribute,
            is_list=request.is_list
        )
        
        session["extract_fields"].append({
            "field_name": request.field_name,
            "selector": request.selector,
            "depth": request.depth,
            "attribute": request.attribute,
            "is_list": request.is_list
        })
        
        return {
            "status": "success",
            "message": "Field added",
            "field": request.field_name,
            "depth": request.depth
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/build-template")
async def build_template(request: BuildTemplateRequest):
    """Build navigation template from recording session."""
    try:
        if request.session_id not in recording_sessions:
            raise HTTPException(status_code=404, detail="Session not found")
        
        session = recording_sessions[request.session_id]
        engine = session["engine"]
        
        # Build template
        template = engine.build_template(str(request.start_url))
        
        # Store template
        template_id = str(uuid.uuid4())
        templates[template_id] = template
        
        session["template_id"] = template_id
        session["template"] = template
        
        return {
            "status": "success",
            "message": "Template built successfully",
            "template_id": template_id,
            "template": template.to_dict()
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# Scraping Endpoints
# ============================================================================

@router.post("/scrape")
async def run_scraper(request: RunScraperRequest, background_tasks: BackgroundTasks):
    """Run the scraper with a template."""
    try:
        # Get template
        template = None
        
        if request.template_id and request.template_id in templates:
            template = templates[request.template_id]
        elif request.session_id and request.session_id in recording_sessions:
            session = recording_sessions[request.session_id]
            template = session.get("template")
        elif request.template:
            template = NavigationTemplate.from_dict(request.template)
        
        if not template:
            raise HTTPException(status_code=400, detail="No template provided")
        
        # Create job
        job_id = str(uuid.uuid4())
        scraping_jobs[job_id] = {
            "status": "started",
            "started_at": datetime.now().isoformat(),
            "progress": 0,
            "results": []
        }
        
        # Run scraper in background
        async def run_scraper_task():
            try:
                engine = UniversalScrapingEngine(headless=True)
                await engine.initialize()
                
                results = await engine.run_scraper(template, request.max_items)
                
                scraping_jobs[job_id]["status"] = "completed"
                scraping_jobs[job_id]["completed_at"] = datetime.now().isoformat()
                scraping_jobs[job_id]["results"] = [r.to_dict() for r in results]
                scraping_jobs[job_id]["total"] = len(results)
                
                await engine.close()
                
            except Exception as e:
                scraping_jobs[job_id]["status"] = "failed"
                scraping_jobs[job_id]["error"] = str(e)
        
        background_tasks.add_task(run_scraper_task)
        
        return {
            "status": "success",
            "job_id": job_id,
            "message": "Scraping started"
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/quick-scrape")
async def quick_scrape(request: QuickScrapeRequest, background_tasks: BackgroundTasks):
    """Quick scraping for simple list pages."""
    try:
        from services.multi_depth_scraper.engine import quick_scrape as qs
        
        job_id = str(uuid.uuid4())
        scraping_jobs[job_id] = {
            "status": "started",
            "started_at": datetime.now().isoformat()
        }
        
        async def scrape_task():
            try:
                results = await qs(
                    url=str(request.url),
                    item_container=request.item_container,
                    item_selector=request.item_selector,
                    fields=request.fields,
                    max_items=request.max_items,
                    headless=True
                )
                
                scraping_jobs[job_id]["status"] = "completed"
                scraping_jobs[job_id]["completed_at"] = datetime.now().isoformat()
                scraping_jobs[job_id]["results"] = results
                scraping_jobs[job_id]["total"] = len(results)
                
            except Exception as e:
                scraping_jobs[job_id]["status"] = "failed"
                scraping_jobs[job_id]["error"] = str(e)
        
        background_tasks.add_task(scrape_task)
        
        return {
            "status": "success",
            "job_id": job_id,
            "message": "Quick scrape started"
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/job/{job_id}")
async def get_job_status(job_id: str):
    """Get scraping job status."""
    if job_id not in scraping_jobs:
        raise HTTPException(status_code=404, detail="Job not found")
    
    return scraping_jobs[job_id]


# ============================================================================
# Integration Endpoints
# ============================================================================

@router.post("/convert-config")
async def convert_existing_config(request: ConvertConfigRequest):
    """Convert existing ScrapingConfig to NavigationTemplate."""
    try:
        adapter = MultiDepthAdapter()
        template = adapter.convert_config_to_template(request.config)
        
        # Store template
        template_id = str(uuid.uuid4())
        templates[template_id] = template
        
        return {
            "status": "success",
            "template_id": template_id,
            "template": template.to_dict()
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/scrape-with-config")
async def scrape_with_existing_config(
    config: ScrapingConfig,
    multi_depth_mode: bool = True,
    background_tasks: BackgroundTasks = None
):
    """
    Scrape using existing ScrapingConfig format.
    Compatible with existing API.
    """
    try:
        job_id = str(uuid.uuid4())
        scraping_jobs[job_id] = {
            "status": "started",
            "started_at": datetime.now().isoformat(),
            "mode": "multi_depth" if multi_depth_mode else "legacy"
        }
        
        async def scrape_task():
            try:
                browser = await browser_manager.get_browser()
                adapter = MultiDepthAdapter()
                
                results = await adapter.hybrid_scrape(
                    config=config,
                    browser=browser,
                    multi_depth_mode=multi_depth_mode,
                    max_items=config.max_items
                )
                
                scraping_jobs[job_id]["status"] = "completed"
                scraping_jobs[job_id]["completed_at"] = datetime.now().isoformat()
                scraping_jobs[job_id]["results"] = results
                scraping_jobs[job_id]["total"] = len(results)
                
            except Exception as e:
                scraping_jobs[job_id]["status"] = "failed"
                scraping_jobs[job_id]["error"] = str(e)
        
        if background_tasks:
            background_tasks.add_task(scrape_task)
        else:
            await scrape_task()
        
        return {
            "status": "success",
            "job_id": job_id,
            "mode": "multi_depth" if multi_depth_mode else "legacy"
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# Template Management
# ============================================================================

@router.get("/templates")
async def list_templates():
    """List all saved templates."""
    return {
        "templates": [
            {
                "id": tid,
                "start_url": t.start_url,
                "created_at": t.created_at,
                "max_depth": t.max_depth,
                "fields_count": len(t.extract_rules)
            }
            for tid, t in templates.items()
        ]
    }


@router.get("/template/{template_id}")
async def get_template(template_id: str):
    """Get a specific template."""
    if template_id not in templates:
        raise HTTPException(status_code=404, detail="Template not found")
    
    return templates[template_id].to_dict()


@router.delete("/template/{template_id}")
async def delete_template(template_id: str):
    """Delete a template."""
    if template_id not in templates:
        raise HTTPException(status_code=404, detail="Template not found")
    
    del templates[template_id]
    
    return {"status": "success", "message": "Template deleted"}


# ============================================================================
# Session Management
# ============================================================================

@router.get("/session/{session_id}")
async def get_session(session_id: str):
    """Get recording session info."""
    if session_id not in recording_sessions:
        raise HTTPException(status_code=404, detail="Session not found")
    
    session = recording_sessions[session_id]
    
    return {
        "session_id": session_id,
        "url": session["url"],
        "started_at": session["started_at"],
        "fields_count": len(session["extract_fields"]),
        "template_id": session.get("template_id")
    }


@router.delete("/session/{session_id}")
async def delete_session(session_id: str):
    """Close and delete a recording session."""
    if session_id not in recording_sessions:
        raise HTTPException(status_code=404, detail="Session not found")
    
    session = recording_sessions[session_id]
    
    # Close engine
    try:
        await session["engine"].close()
    except:
        pass
    
    del recording_sessions[session_id]
    
    return {"status": "success", "message": "Session deleted"}
