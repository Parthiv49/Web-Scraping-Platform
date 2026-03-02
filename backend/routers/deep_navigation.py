"""
Deep Navigation Router (v4)
============================
API endpoints for unlimited depth navigation and template-based scraping.
Uses SmartReplayCrawler for execution.
"""

import asyncio
import uuid
from typing import Dict, Any, Optional, List
from datetime import datetime
from fastapi import APIRouter, HTTPException, BackgroundTasks
from pydantic import BaseModel, Field, HttpUrl
from playwright.async_api import async_playwright

from services.dom_pattern_detector import DOMPatternDetector
from services.selector_generalizer import SelectorGeneralizer
from services.browser_config import setup_page_optimization, apply_page_stealth

router = APIRouter(prefix="/api/deep-nav", tags=["deep-navigation"])

# Storage
navigation_sessions: Dict[str, Any] = {}
deep_nav_jobs: Dict[str, Dict[str, Any]] = {}


class PatternDetectRequest(BaseModel):
    url: HttpUrl
    selector: Optional[str] = None


class BuildTemplateRequest(BaseModel):
    start_url: HttpUrl
    depth_levels: List[Dict[str, Any]]
    name: Optional[str] = None


class ExecuteTemplateRequest(BaseModel):
    template: Dict[str, Any]
    max_items: Optional[int] = 100
    max_pages: int = 20
    merge_strategy: str = "prefix"
    headless: bool = True


@router.post("/detect-patterns")
async def detect_patterns(request: PatternDetectRequest):
    """Detect list patterns and repeating structures on a page."""
    try:
        detector = DOMPatternDetector()

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context()
            page = await context.new_page()

            try:
                await page.goto(str(request.url), wait_until="domcontentloaded")
                await asyncio.sleep(1)

                patterns = await detector.find_all_list_patterns(page)

                return {
                    "success": True,
                    "patterns": [
                        {
                            "container_selector": p.container_selector,
                            "item_selector": p.item_selector,
                            "item_count": p.item_count,
                            "confidence": p.confidence,
                            "pattern_type": p.pattern_type,
                        }
                        for p in patterns[:5]
                    ],
                }
            finally:
                await context.close()
                await browser.close()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/generalize-selector")
async def generalize_selector_endpoint(request: Dict[str, Any]):
    """Convert a specific selector to a generalized pattern."""
    try:
        url = request.get("url")
        selector = request.get("selector")
        container = request.get("container_selector")

        generalizer = SelectorGeneralizer()

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context()
            page = await context.new_page()

            try:
                await page.goto(url, wait_until="domcontentloaded")
                await asyncio.sleep(1)

                result = await generalizer.generalize_selector(page, selector, container)

                return {
                    "success": True,
                    "original_selector": result.original_selector,
                    "generalized_selector": result.generalized_selector,
                    "item_relative_selector": result.item_relative_selector,
                    "confidence": result.confidence,
                    "is_reliable": result.is_reliable,
                }
            finally:
                await context.close()
                await browser.close()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/build-template")
async def build_template(request: BuildTemplateRequest):
    """Build a deep navigation template from depth level configs."""
    try:
        from services.smart_navigation_recorder import NavigationTemplate, DepthPageInfo, LoopTemplate

        start_url = str(request.start_url)

        template = NavigationTemplate(
            name=request.name or f"Deep Nav {datetime.now().strftime('%Y-%m-%d %H:%M')}",
            start_url=start_url,
        )

        for level_config in request.depth_levels:
            level = level_config.get("level", 0)
            page_type = level_config.get("page_type", "detail")
            fields = level_config.get("fields", [])
            item_container = level_config.get("item_container", "")
            nav_action = level_config.get("navigation_action")

            dp = DepthPageInfo(
                url=start_url if level == 0 else "",
                depth_level=level,
                page_type=page_type,
                fields=fields,
                listing_container=item_container,
                item_count=level_config.get("estimated_items", 0),
            )
            template.depth_pages.append(dp)

            if level == 0:
                template.root_page = dp
                if item_container:
                    template.loop_template = LoopTemplate(
                        container_selector=item_container,
                        item_selector=item_container,
                        click_selector=nav_action.get("selector", "") if nav_action else "",
                        estimated_items=level_config.get("estimated_items", 0),
                    )
                    template.total_items_estimated = level_config.get("estimated_items", 0)

            # Store extraction rules by depth
            if fields:
                depth_key = str(level)
                template.extraction_by_depth[depth_key] = fields

        return {
            "success": True,
            "template": template.to_dict(),
            "depth_count": len(request.depth_levels),
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/execute")
async def execute_template(request: ExecuteTemplateRequest, background_tasks: BackgroundTasks):
    """Execute a deep navigation template."""
    try:
        job_id = str(uuid.uuid4())

        deep_nav_jobs[job_id] = {
            "job_id": job_id,
            "template": request.template,
            "status": "pending",
            "created_at": datetime.now().isoformat(),
            "progress": 0,
            "total_items": 0,
            "result": None,
        }

        background_tasks.add_task(
            run_deep_nav_job,
            job_id,
            request.template,
            request.max_items,
            request.max_pages,
            request.headless,
        )

        return {
            "success": True,
            "job_id": job_id,
            "status": "pending",
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


async def run_deep_nav_job(
    job_id: str,
    template_data: Dict,
    max_items: Optional[int],
    max_pages: int,
    headless: bool,
):
    """Background task for deep navigation using SmartReplayCrawler."""
    try:
        from services.smart_replay_crawler import SmartReplayCrawler

        deep_nav_jobs[job_id]["status"] = "running"

        def on_progress(data: Dict[str, Any]):
            deep_nav_jobs[job_id]["progress"] = data.get("percentage", 0)
            deep_nav_jobs[job_id]["total_items"] = data.get("current", 0)

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=headless)
            context = await browser.new_context()
            page = await context.new_page()

            try:
                await setup_page_optimization(page)
                await apply_page_stealth(page)

                crawler = SmartReplayCrawler(
                    page,
                    template_data,
                    log_fn=print,
                    progress_cb=on_progress,
                )
                result = await crawler.run(
                    max_items=max_items,
                    max_pages=max_pages,
                    handle_pagination=True,
                    handle_infinite_scroll=True,
                )

                deep_nav_jobs[job_id]["status"] = "completed" if result.get("success") else "failed"
                deep_nav_jobs[job_id]["progress"] = 100
                deep_nav_jobs[job_id]["result"] = result
            finally:
                await context.close()
                await browser.close()
    except Exception as e:
        deep_nav_jobs[job_id]["status"] = "failed"
        deep_nav_jobs[job_id]["error"] = str(e)
        import traceback
        traceback.print_exc()


@router.get("/jobs/{job_id}/status")
async def get_job_status(job_id: str):
    """Get job status."""
    if job_id not in deep_nav_jobs:
        raise HTTPException(status_code=404, detail="Job not found")

    job = deep_nav_jobs[job_id]
    return {
        "job_id": job_id,
        "status": job["status"],
        "progress": job["progress"],
        "total_items": job["total_items"],
    }


@router.get("/jobs/{job_id}/results")
async def get_job_results(job_id: str):
    """Get job results."""
    if job_id not in deep_nav_jobs:
        raise HTTPException(status_code=404, detail="Job not found")

    job = deep_nav_jobs[job_id]
    result = job.get("result", {})

    return {
        "job_id": job_id,
        "status": job["status"],
        "data": result.get("data", []),
        "total_items": result.get("total_items", 0),
    }


@router.post("/quick-execute")
async def quick_execute(request: Dict[str, Any]):
    """Quick execution for simple deep navigation."""
    try:
        from services.smart_replay_crawler import SmartReplayCrawler

        template_data = request

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context()
            page = await context.new_page()

            try:
                await setup_page_optimization(page)
                await apply_page_stealth(page)

                crawler = SmartReplayCrawler(page, template_data, log_fn=print)
                result = await crawler.run(
                    max_items=request.get("max_items", 10),
                    max_pages=request.get("max_pages", 5),
                )
                return result
            finally:
                await context.close()
                await browser.close()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))