"""

========================================================
Uses SmartNavigationRecorder and SmartReplayCrawler for full
depth-based navigation scraping.

Backward-compatible with old EnhancedNavigationRecorder sessions.
"""

import asyncio
import uuid
from typing import Dict, Any, Optional, List
from datetime import datetime
from fastapi import APIRouter, HTTPException, Request, BackgroundTasks
from pydantic import BaseModel

from models.navigation_models import (
    NavigationRecordRequest, FieldsRecordRequest, ListingContainerRequest,
    TemplateGenerateRequest, TemplateReplayRequest, ScrollRecordRequest,
    URLChangeRecordRequest
)

# Import the new smart recorder
from services.smart_navigation_recorder import SmartNavigationRecorder

router = APIRouter(prefix="/api/navigation", tags=["navigation"])

# Storage for active navigation sessions
navigation_sessions: Dict[str, SmartNavigationRecorder] = {}
navigation_jobs: Dict[str, Dict[str, Any]] = {}


def _get_or_create_session(session_id: str) -> SmartNavigationRecorder:
    """Get or create a recorder for a session."""
    if session_id not in navigation_sessions:
        navigation_sessions[session_id] = SmartNavigationRecorder(log_fn=print)
    return navigation_sessions[session_id]


# ============================================================
# Recording Endpoints
# ============================================================

@router.post("/start-recording")
async def start_recording(request: Dict[str, Any], req: Request):
    """Start a new recording session."""
    try:
        session_id = req.headers.get("X-Session-ID", str(uuid.uuid4()))
        url = request.get("url", "")

        recorder = _get_or_create_session(session_id)
        recorder.start(url)

        return {
            "success": True,
            "session_id": session_id,
            "start_url": url,
        }
    except Exception as e:
        print(f"[ERROR] Start recording error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/stop-recording")
async def stop_recording(req: Request):
    """Stop the current recording session."""
    try:
        session_id = req.headers.get("X-Session-ID", "default")
        recorder = navigation_sessions.get(session_id)
        if recorder:
            recorder.stop()
        return {
            "success": True,
            "session_id": session_id,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/record-click")
async def record_navigation_click(request: NavigationRecordRequest, req: Request):
    """
    Record a navigation click during the selection phase.
    Frontend calls this whenever user clicks to navigate.
    """
    try:
        session_id = req.headers.get("X-Session-ID", "default")
        recorder = _get_or_create_session(session_id)

        # Auto-start if not already
        if not recorder.is_recording:
            recorder.start(request.from_url)

        action = await recorder.record_click(
            from_url=request.from_url,
            to_url=request.to_url,
            selector=request.click_selector,
            element_text=request.element_text or "",
        )

        # FIX: If the frontend sent a ground-truth container_selector (detected at click time),
        # use it directly — this eliminates auto-detection guessing from 800+ elements.
        if request.container_selector:
            is_specific = ("." in request.container_selector or "#" in request.container_selector
                           or "[" in request.container_selector or "//" in request.container_selector)
            if is_specific:
                action.is_list_item_click = True
                action.list_container_selector = request.container_selector
                recorder._detected_list_containers[request.from_url] = {
                    "container_selector": request.container_selector,
                    "item_count": 0,
                }
                print(f"✅ Ground-truth container from click: '{request.container_selector}'")

        # FIX BUG 1: If this click navigates to a new/deeper URL, inject container
        # data that was detected when load-page-for-selection ran on the from_url.
        # This is a secondary injection (record-url-change is primary).
        from_url = request.from_url
        to_url = request.to_url or ""
        if to_url and to_url != from_url:
            try:
                multi_picker_ref = req.app.state.multi_picker if hasattr(req.app.state, "multi_picker") else None
                if multi_picker_ref:
                    containers = multi_picker_ref.get_detected_containers(from_url)
                    if containers and not any(a.is_list_item_click for a in recorder._actions):
                        NON_VISUAL = {
                            'script', 'style', 'head', 'meta', 'link', 'noscript',
                            'template', 'html', 'svg', 'defs', 'br', 'hr', 'iframe',
                        }
                        visual = [
                            c for c in containers
                            if c.get("item", "").split(".")[0].lower() not in NON_VISUAL
                            and c.get("withLinks", 0) > 0
                        ]
                        if visual:
                            best = visual[0]
                            container_sel = best.get("item", best.get("container", ""))
                            if container_sel:
                                action.is_list_item_click = True
                                action.list_container_selector = container_sel
                                recorder._detected_list_containers[from_url] = {
                                    "container_selector": container_sel,
                                    "item_count": best.get("count", 0),
                                }
                                print(f"✅ BUG1 FIX (click): Injected item selector '{container_sel[:60]}'")
            except Exception:
                pass  # Non-critical; record-url-change handles the primary injection

        return {
            "success": True,
            "session_id": session_id,
            "action": action.to_dict(),
            "total_actions": len(recorder._actions),
            "navigation_depth": recorder._current_depth,
        }

    except Exception as e:
        print(f"[ERROR] Record navigation click error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/record-scroll")
async def record_scroll(request: ScrollRecordRequest, req: Request):
    """Record a scroll action."""
    try:
        session_id = req.headers.get("X-Session-ID", "default")
        recorder = _get_or_create_session(session_id)

        if not recorder.is_recording:
            recorder.start(request.url)

        action = recorder.record_scroll(
            url=request.url,
            scroll_x=request.scroll_x,
            scroll_y=request.scroll_y,
        )

        return {
            "success": True,
            "session_id": session_id,
            "action": action.to_dict() if action else None,
        }

    except Exception as e:
        print(f"[ERROR] Record scroll error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/record-url-change")
async def record_url_change(request: URLChangeRecordRequest, req: Request):
    """Record a URL change (navigation, redirect, route change)."""
    try:
        session_id = req.headers.get("X-Session-ID", "default")
        recorder = _get_or_create_session(session_id)

        if not recorder.is_recording:
            recorder.start(request.from_url)

        action = recorder.record_url_change(
            from_url=request.from_url,
            to_url=request.to_url,
            change_type=request.change_type,
        )

        # FIX BUG 1: Container detection runs in multi_element_picker (which has the
        # live Playwright page) but NOT in this router (which is HTTP-only).
        # When the user navigates from list→detail, we retroactively inject the
        # container data detected when load-page-for-selection loaded the list page.
        from_url = request.from_url
        to_url = request.to_url or ""
        # Only apply when navigating deeper (list → detail), not when going back
        is_deeper_nav = (
            to_url and
            from_url != to_url and
            len(to_url) > len(from_url)
        )
        if is_deeper_nav:
            try:
                # Access multi_picker from app state (set in main.py startup)
                multi_picker = req.app.state.multi_picker if hasattr(req.app.state, "multi_picker") else None
                if multi_picker:
                    containers = multi_picker.get_detected_containers(from_url)
                    if containers:
                        # NON-VISUAL TAGS: Never valid item containers
                        NON_VISUAL = {
                            'script', 'style', 'head', 'meta', 'link', 'noscript',
                            'template', 'html', 'svg', 'defs', 'symbol', 'br', 'hr',
                            'iframe', 'canvas', 'audio', 'video', 'base', 'param',
                        }
                        # Filter to only visual containers with navigable links
                        visual_containers = [
                            c for c in containers
                            if c.get("item", "").split(".")[0].lower() not in NON_VISUAL
                            and c.get("container", "").split(".")[0].lstrip("#").lower() not in NON_VISUAL
                            and c.get("withLinks", 0) > 0  # must have items with hrefs
                        ]
                        # Fall back to all non-visual containers if none have links
                        if not visual_containers:
                            visual_containers = [
                                c for c in containers
                                if c.get("item", "").split(".")[0].lower() not in NON_VISUAL
                                and c.get("container", "").split(".")[0].lstrip("#").lower() not in NON_VISUAL
                            ]

                        if visual_containers:
                            # Best = highest score (already sorted by container_detector)
                            best = visual_containers[0]
                            container_sel = best.get("item", best.get("container", ""))

                            # Reject bare-tag selectors — they are useless for item detection
                            # e.g. 'div', 'li', 'p' with no class will match hundreds of wrong elements
                            is_specific = "." in container_sel or "#" in container_sel or "[" in container_sel or "//" in container_sel
                            if not is_specific:
                                print(f"[WARN] Skipping bare-tag container '{container_sel}' — URL-structure matching will handle item detection")
                                container_sel = ""

                            item_count = best.get("count", 0)

                            if container_sel:
                                recorder.record_listing_container(
                                    url=from_url,
                                    container_selector=container_sel,
                                    item_selector=container_sel,
                                    item_count=item_count,
                                )
                                # Mark the most recent click action as a list-item click
                                for recorded_action in reversed(recorder._actions):
                                    if recorded_action.action_type == "click" and recorded_action.from_url == from_url:
                                        recorded_action.is_list_item_click = True
                                        recorded_action.list_container_selector = container_sel
                                        break
                                print(f"✅ BUG1 FIX: Injected item selector '{container_sel[:60]}' ({item_count} items, {best.get('withLinks',0)} with links)")
                            else:
                                # Still mark as list-item click so loop_template is built
                                # URL-structure matching in preview will find the right links
                                for recorded_action in reversed(recorder._actions):
                                    if recorded_action.action_type == "click" and recorded_action.from_url == from_url:
                                        recorded_action.is_list_item_click = True
                                        break
            except Exception as inject_err:
                print(f"[WARN] Container injection failed (non-critical): {inject_err}")

        return {
            "success": True,
            "session_id": session_id,
            "action": action.to_dict(),
        }

    except Exception as e:
        print(f"[ERROR] Record URL change error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/record-fields")
async def record_navigation_fields(request: FieldsRecordRequest, req: Request):
    """
    Record field selections on a page.
    Frontend calls this when user selects data fields on any page.
    
    CRITICAL FIX: Each field stores the depth at which it was selected.
    This ensures proper extraction during replay:
    - depth=0 fields → extracted from list page items
    - depth=1 fields → extracted from detail pages after navigation
    """
    try:
        session_id = req.headers.get("X-Session-ID", "default")
        recorder = _get_or_create_session(session_id)

        if not recorder.is_recording:
            recorder.start(request.url)
        
        # Get depth from request (new parameter) or default to 0
        depth = getattr(request, 'depth', 0)
        
        # CRITICAL FIX: Add depth metadata to EACH field individually
        # This ensures fields remember WHERE they were selected
        fields_with_depth = []
        for field in request.fields:
            field_copy = field.copy() if isinstance(field, dict) else {"value": field}
            if isinstance(field_copy, dict):
                if 'metadata' not in field_copy:
                    field_copy['metadata'] = {}
                # Store depth at the field level (critical for replay)
                field_copy['metadata']['depth'] = depth
                # Also store at top level for easier access
                field_copy['_depth'] = depth
                field_copy['_page_url'] = request.url
                field_copy['_page_type'] = request.page_type
            fields_with_depth.append(field_copy)

        recorder.record_fields(
            url=request.url,
            fields=fields_with_depth,
            page_type=request.page_type,
            listing_container=request.listing_container or "",
            depth=depth,
        )
        
        # Log depth information for debugging
        print(f"📝 Fields ({len(request.fields)}) at depth {depth}: {request.url[:60]}...")
        for f in fields_with_depth:
            print(f"   └─ {f.get('name', 'unknown')}: depth={f.get('_depth', depth)}")

        return {
            "success": True,
            "session_id": session_id,
            "url": request.url,
            "fields_recorded": len(request.fields),
            "depth": depth,  # Return depth info
            "urls_with_fields": list(recorder._field_selections.keys()),
            # Return field-depth mapping for frontend confirmation
            "field_depths": {f.get('name', f'field_{i}'): f.get('_depth', depth) 
                            for i, f in enumerate(fields_with_depth)},
        }

    except Exception as e:
        print(f"[ERROR] Record navigation fields error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/record-listing")
async def record_navigation_listing(request: ListingContainerRequest, req: Request):
    """
    Record the listing container on a page.
    Frontend calls this when user identifies the container.
    """
    try:
        session_id = req.headers.get("X-Session-ID", "default")
        recorder = _get_or_create_session(session_id)

        if not recorder.is_recording:
            recorder.start(request.url)

        recorder.record_listing_container(
            url=request.url,
            container_selector=request.container_selector,
            item_count=request.item_count,
        )

        return {
            "success": True,
            "session_id": session_id,
            "url": request.url,
            "container_selector": request.container_selector,
            "item_count": request.item_count,
        }

    except Exception as e:
        print(f"[ERROR] Record navigation listing error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================
# Summary & Template
# ============================================================

@router.get("/summary/{session_id}")
async def get_navigation_summary(session_id: str):
    """Get a summary of the recorded navigation for a session."""
    try:
        if session_id not in navigation_sessions:
            return {
                "success": True,
                "session_id": session_id,
                "message": "No navigation recorded for this session",
                "total_actions": 0,
                "pages_visited": [],
                "field_selections_count": 0,
            }

        recorder = navigation_sessions[session_id]
        summary = recorder.get_summary()

        return {
            "success": True,
            "session_id": session_id,
            **summary,
        }

    except Exception as e:
        print(f"[ERROR] Get navigation summary error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/generate-template")
async def generate_navigation_template(request: TemplateGenerateRequest, req: Request):
    """
    Generate a navigation template from recorded actions.
    This template can be replayed to scrape all similar items.
    """
    try:
        session_id = req.headers.get("X-Session-ID", "default")

        if session_id not in navigation_sessions:
            # Try to find any active session (handles header mismatch)
            if navigation_sessions:
                # Use the most recent session
                session_id = list(navigation_sessions.keys())[-1]
                print(f"⚠️ Session not found, using most recent: {session_id}")
            else:
                # No sessions at all - create one and auto-populate with start_url
                print(f"⚠️ No sessions found, creating new recorder for: {request.start_url}")
                recorder = _get_or_create_session(session_id)
                recorder.start(request.start_url)
                # Record a minimal depth page so template generation works
                recorder.record_fields(
                    url=request.start_url,
                    fields=[],
                    page_type="listing",
                )

        recorder = navigation_sessions[session_id]
        
        # Auto-start if not recording (handles edge cases)
        if not recorder.is_recording and request.start_url:
            recorder.start(request.start_url)

        template = recorder.generate_template(
            start_url=request.start_url,
            name=request.name or "",
        )

        return {
            "success": True,
            "template": template.to_dict(),
            "session_id": session_id,
        }

    except HTTPException:
        raise  # Re-raise HTTP exceptions as-is (don't wrap in 500)
    except Exception as e:
        print(f"[ERROR] Generate template error: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================
# Preview & Replay
# ============================================================

@router.post("/preview")
async def preview_navigation_template(request: TemplateReplayRequest, req: Request):
    """Preview template execution on a sample (first 3 items)."""
    try:
        from playwright.async_api import async_playwright
        from services.smart_replay_crawler import SmartReplayCrawler
        from services.browser_config import create_stealth_context
        
        template_data = request.template

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await create_stealth_context(browser, cookies=request.cookies)
            try:
                page = await context.new_page()

                crawler = SmartReplayCrawler(page, template_data, log_fn=print)
                result = await crawler.run(max_items=3, max_pages=1)

                return {
                    "success": True,
                    "preview": result.get("data", []),
                    "sample_size": min(3, result.get("total_items", 0)),
                }
            finally:
                await context.close()
                await browser.close()

    except Exception as e:
        print(f"[ERROR] Preview template error: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/replay")
async def replay_navigation_template(
    request: TemplateReplayRequest,
    background_tasks: BackgroundTasks,
    req: Request,
):
    """Execute navigation template replay as a background job."""
    try:
        job_id = str(uuid.uuid4())
        template_data = request.template

        navigation_jobs[job_id] = {
            "job_id": job_id,
            "template": template_data,
            "status": "pending",
            "created_at": datetime.now().isoformat(),
            "progress": 0,
            "total_items": 0,
            "result": None,
        }

        background_tasks.add_task(
            run_navigation_replay_job,
            job_id,
            template_data,
            request.max_items,
            request.storage_state,
        )

        return {
            "success": True,
            "job_id": job_id,
            "status": "pending",
        }

    except Exception as e:
        print(f"[ERROR] Replay template error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/jobs/{job_id}/status")
async def get_navigation_job_status(job_id: str):
    """Get navigation replay job status."""
    if job_id not in navigation_jobs:
        raise HTTPException(status_code=404, detail="Job not found")

    job = navigation_jobs[job_id]
    return {
        "job_id": job_id,
        "status": job["status"],
        "progress": job.get("progress", 0),
        "total_items": job.get("total_items", 0),
    }


@router.get("/jobs/{job_id}/results")
async def get_navigation_job_results(job_id: str):
    """Get navigation replay job results."""
    if job_id not in navigation_jobs:
        raise HTTPException(status_code=404, detail="Job not found")

    job = navigation_jobs[job_id]
    result = job.get("result", {})

    return {
        "job_id": job_id,
        "status": job["status"],
        "data": result.get("data", []),
        "total_items": result.get("total_items", 0),
    }


# ============================================================
# Background Job Runner
# ============================================================

async def run_navigation_replay_job(
    job_id: str,
    template_data: Dict[str, Any],
    max_items: Optional[int],
    storage_state: Optional[str] = None,
):
    """Background task for navigation replay using SmartReplayCrawler."""
    from services.browser_config import create_stealth_context
    try:
        from playwright.async_api import async_playwright
        from services.smart_replay_crawler import SmartReplayCrawler

        navigation_jobs[job_id]["status"] = "running"

        def on_progress(data: Dict[str, Any]):
            navigation_jobs[job_id]["progress"] = data.get("percentage", 0)
            navigation_jobs[job_id]["total_items"] = data.get("current", 0)

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await create_stealth_context(browser, storage_state=storage_state)
            try:
                page = await context.new_page()

                crawler = SmartReplayCrawler(
                    page,
                    template_data,
                    log_fn=print,
                    progress_cb=on_progress,
                )
                result = await crawler.run(
                    max_items=max_items,
                    max_pages=20,
                    handle_pagination=True,
                    handle_infinite_scroll=True,
                )

                navigation_jobs[job_id]["status"] = "completed" if result.get("success") else "failed"
                navigation_jobs[job_id]["progress"] = 100
                navigation_jobs[job_id]["result"] = result
            finally:
                await context.close()
                await browser.close()

    except Exception as e:
        navigation_jobs[job_id]["status"] = "failed"
        navigation_jobs[job_id]["error"] = str(e)
        print(f"[ERROR] Navigation replay job error: {e}")
        import traceback
        traceback.print_exc()
