"""
Updated Deep Navigation API Router
===================================
Fixed endpoints for preview and scraping with V5 services.
"""

import asyncio
import uuid
import logging
from typing import Dict, Any, Optional, List
from datetime import datetime
from fastapi import APIRouter, HTTPException, BackgroundTasks
from pydantic import BaseModel, HttpUrl
from playwright.async_api import async_playwright

from services.navigation_recorder_v5 import NavigationRecorderV5
from services.template_replay_engine_v5 import TemplateReplayEngineV5
from services.preview_service_v2 import PreviewServiceV2
from services.browser_config import setup_page_optimization, apply_page_stealth

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2", tags=["deep-navigation-v2"])

# Storage
active_sessions: Dict[str, Any] = {}
scraping_jobs: Dict[str, Dict[str, Any]] = {}


# ==================== Models ====================

class StartRecordingRequest(BaseModel):
    url: HttpUrl
    session_id: Optional[str] = None


class AddFieldRequest(BaseModel):
    session_id: str
    field_name: str
    selector: str
    attribute: str = "text"


class BuildTemplateRequest(BaseModel):
    session_id: str
    template_name: Optional[str] = None


class PreviewRequest(BaseModel):
    url: HttpUrl
    elements: List[Dict[str, Any]]
    is_detail_mode: bool = False
    listing_url: Optional[HttpUrl] = None


class ExecuteTemplateRequest(BaseModel):
    template: Dict[str, Any]
    max_items: int = 100
    max_pages: int = 20
    handle_pagination: bool = True
    handle_infinite_scroll: bool = True


# ==================== Endpoints ====================

@router.post("/recording/start")
async def start_recording(request: StartRecordingRequest):
    """Start a new recording session."""
    try:
        session_id = request.session_id or str(uuid.uuid4())
        
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context()
            page = await context.new_page()
            
            await setup_page_optimization(page)
            await apply_page_stealth(page)
            
            recorder = NavigationRecorderV5(page, str(request.url))
            await recorder.start_recording()
            
            active_sessions[session_id] = {
                "recorder": recorder,
                "browser": browser,
                "context": context,
                "page": page,
                "start_url": str(request.url),
                "created_at": datetime.now().isoformat()
            }
            
            return {
                "success": True,
                "session_id": session_id,
                "url": str(request.url)
            }
    except Exception as e:
        logger.error(f"Failed to start recording: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/recording/click")
async def record_click(request: Dict[str, Any]):
    """Record a click action."""
    try:
        session_id = request.get("session_id")
        selector = request.get("selector")
        
        if session_id not in active_sessions:
            raise HTTPException(status_code=404, detail="Session not found")
        
        session = active_sessions[session_id]
        recorder = session["recorder"]
        page = session["page"]
        
        # Find element and record click
        element = await page.query_selector(selector)
        await recorder.record_click(selector, element)
        
        # Perform the click
        if element:
            await element.click()
            await asyncio.sleep(0.5)
            
            # Check if URL changed
            new_url = page.url
            if new_url != recorder.current_url:
                await recorder.record_url_change(new_url)
        
        return {
            "success": True,
            "current_depth": recorder.current_depth,
            "current_url": page.url
        }
    except Exception as e:
        logger.error(f"Failed to record click: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/recording/add-field")
async def add_extraction_field(request: AddFieldRequest):
    """Add a field to extract at current depth."""
    try:
        if request.session_id not in active_sessions:
            raise HTTPException(status_code=404, detail="Session not found")
        
        session = active_sessions[request.session_id]
        recorder = session["recorder"]
        
        await recorder.add_extraction_field(
            request.field_name,
            request.selector,
            request.attribute
        )
        
        return {
            "success": True,
            "field_name": request.field_name,
            "depth_level": recorder.current_depth
        }
    except Exception as e:
        logger.error(f"Failed to add field: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/recording/build-template")
async def build_template(request: BuildTemplateRequest):
    """Build template from recording session."""
    try:
        if request.session_id not in active_sessions:
            raise HTTPException(status_code=404, detail="Session not found")
        
        session = active_sessions[request.session_id]
        recorder = session["recorder"]
        
        await recorder.stop_recording()
        template = recorder.build_template(request.template_name)
        
        # Clean up session
        await session["context"].close()
        await session["browser"].close()
        del active_sessions[request.session_id]
        
        return {
            "success": True,
            "template": template.to_dict()
        }
    except Exception as e:
        logger.error(f"Failed to build template: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/preview")
async def preview_elements(request: PreviewRequest):
    """Preview selected elements."""
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context()
            page = await context.new_page()
            
            try:
                await setup_page_optimization(page)
                await apply_page_stealth(page)
                
                result = await PreviewServiceV2.preview_elements(
                    page,
                    str(request.url),
                    request.elements,
                    request.is_detail_mode,
                    str(request.listing_url) if request.listing_url else None
                )
                
                return result
            finally:
                await context.close()
                await browser.close()
    except Exception as e:
        logger.error(f"Preview failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/execute")
async def execute_template(request: ExecuteTemplateRequest, background_tasks: BackgroundTasks):
    """Execute a navigation template."""
    try:
        job_id = str(uuid.uuid4())
        
        scraping_jobs[job_id] = {
            "job_id": job_id,
            "status": "pending",
            "progress": 0,
            "total_items": 0,
            "created_at": datetime.now().isoformat(),
            "result": None,
            "error": None
        }
        
        background_tasks.add_task(
            _run_scraping_job,
            job_id,
            request.template,
            request.max_items,
            request.max_pages,
            request.handle_pagination,
            request.handle_infinite_scroll
        )
        
        return {
            "success": True,
            "job_id": job_id
        }
    except Exception as e:
        logger.error(f"Failed to start execution: {e}")
        raise HTTPException(status_code=500, detail=str(e))


async def _run_scraping_job(
    job_id: str,
    template: Dict[str, Any],
    max_items: int,
    max_pages: int,
    handle_pagination: bool,
    handle_infinite_scroll: bool
):
    """Background task for scraping execution."""
    try:
        scraping_jobs[job_id]["status"] = "running"
        
        def progress_callback(data: Dict[str, Any]):
            scraping_jobs[job_id]["progress"] = data.get("percentage", 0)
            scraping_jobs[job_id]["total_items"] = data.get("current", 0)
        
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context()
            page = await context.new_page()
            
            try:
                await setup_page_optimization(page)
                await apply_page_stealth(page)
                
                engine = TemplateReplayEngineV5(page, template, progress_callback)
                result = await engine.execute(
                    max_items=max_items,
                    max_pages=max_pages,
                    handle_pagination=handle_pagination,
                    handle_infinite_scroll=handle_infinite_scroll
                )
                
                scraping_jobs[job_id]["status"] = "completed" if result.get("success") else "failed"
                scraping_jobs[job_id]["progress"] = 100
                scraping_jobs[job_id]["result"] = result
            finally:
                await context.close()
                await browser.close()
    except Exception as e:
        logger.error(f"Scraping job {job_id} failed: {e}")
        scraping_jobs[job_id]["status"] = "failed"
        scraping_jobs[job_id]["error"] = str(e)


@router.get("/jobs/{job_id}")
async def get_job_status(job_id: str):
    """Get job status and results."""
    if job_id not in scraping_jobs:
        raise HTTPException(status_code=404, detail="Job not found")
    
    job = scraping_jobs[job_id]
    
    response = {
        "job_id": job_id,
        "status": job["status"],
        "progress": job["progress"],
        "total_items": job["total_items"],
        "created_at": job["created_at"]
    }
    
    if job["status"] == "completed" and job["result"]:
        response["data"] = job["result"].get("data", [])
        response["total_items"] = job["result"].get("total_items", 0)
    
    if job.get("error"):
        response["error"] = job["error"]
    
    return response


@router.post("/detect-patterns")
async def detect_patterns(request: Dict[str, Any]):
    """Detect list patterns on a page."""
    try:
        url = request.get("url")
        
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context()
            page = await context.new_page()
            
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(1)
                
                patterns = await PreviewServiceV2.detect_list_patterns(page)
                
                return {
                    "success": True,
                    "patterns": patterns
                }
            finally:
                await context.close()
                await browser.close()
    except Exception as e:
        logger.error(f"Pattern detection failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/sessions/{session_id}")
async def cleanup_session(session_id: str):
    """Clean up a recording session."""
    if session_id in active_sessions:
        session = active_sessions[session_id]
        await session["context"].close()
        await session["browser"].close()
        del active_sessions[session_id]
        return {"success": True}
    raise HTTPException(status_code=404, detail="Session not found")
