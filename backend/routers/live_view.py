"""
Live View WebSocket
===================
Carries screencast frames from a real browser page to the element picker and
input events back the other way, so the picker window behaves like a browser
tab instead of a static snapshot.

Protocol (JSON both ways):
  server -> client   {"type": "ready",  "url", "attached", "attach_failed"}
                     {"type": "frame",  "data": <base64 jpeg>, "metadata": {...}}
                     {"type": "url",    "url"}
                     {"type": "hover",  "element": {...}}
                     {"type": "picked", "element": {...}, "url"}
                     {"type": "error",  "message"}
  client -> server   {"type": "mousemove|mousedown|mouseup|click|wheel"}
                     {"type": "key"|"text"}
                     {"type": "navigate|back|forward|reload"}
                     {"type": "hover_info"|"pick"}
"""

import asyncio
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from services.live_browser import LiveBrowserSession

logger = logging.getLogger(__name__)
router = APIRouter()


def _saved_session_for(websocket: WebSocket, url: str):
    """Look up a stored login session for the URL's host, if there is one."""
    import json
    from urllib.parse import urlparse

    try:
        sessions = getattr(websocket.app.state, "saved_sessions", {}) or {}
        if not sessions:
            return None
        hostname = urlparse(url).netloc or ""
        state = sessions.get(hostname)
        if not state:
            for domain, saved in sessions.items():
                if domain in hostname or hostname in domain:
                    state = saved
                    break
        if state:
            return state if isinstance(state, str) else json.dumps(state)
    except Exception as e:
        logger.warning(f"Could not resolve a saved session: {e}")
    return None


@router.websocket("/api/live")
async def live_view(websocket: WebSocket):
    await websocket.accept()

    params = websocket.query_params
    url = params.get("url")
    if not url:
        await websocket.send_json({"type": "error", "message": "url query parameter is required"})
        await websocket.close()
        return

    # A real Chrome is the default; pass use_user_chrome=false to force the
    # bundled browser. The session starts Chrome itself when none is running.
    use_user_chrome = params.get("use_user_chrome", "true").lower() != "false"

    # Saved sessions are resolved here rather than sent by the client: a stored
    # cookie jar is tens of kilobytes and a query string that long gets the
    # WebSocket handshake rejected with 400 before it ever reaches this handler.
    storage_state = _saved_session_for(websocket, url)

    try:
        width = max(320, min(int(params.get("width", 1280)), 2560))
        height = max(240, min(int(params.get("height", 800)), 1600))
    except ValueError:
        width, height = 1280, 800

    session = LiveBrowserSession(
        use_user_chrome=use_user_chrome,
        storage_state=storage_state,
        width=width,
        height=height,
    )

    try:
        info = await session.start(url)
    except Exception as e:
        logger.error(f"Live session failed to start: {e}")
        await websocket.send_json({"type": "error", "message": f"Could not start live browser: {e}"})
        await websocket.close()
        return

    await websocket.send_json({"type": "ready", **info})

    async def pump_frames():
        """Newest frame wins; the client never waits on a stale queue."""
        while True:
            frame = await session.frames.get()
            await websocket.send_json({
                "type": "frame",
                "data": frame["data"],
                "metadata": frame["metadata"],
            })

    async def pump_events():
        while True:
            event = await session.events.get()
            await websocket.send_json(event)

    async def pump_input():
        while True:
            msg = await websocket.receive_json()
            try:
                reply = await session.handle(msg)
            except Exception as e:
                # One bad input event should never tear the session down
                logger.warning(f"Live input '{msg.get('type')}' failed: {e}")
                continue
            if reply:
                await websocket.send_json(reply)

    tasks = [asyncio.create_task(t()) for t in (pump_frames, pump_events, pump_input)]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            exc = task.exception()
            if exc and not isinstance(exc, WebSocketDisconnect):
                logger.warning(f"Live view task ended: {exc}")
    except WebSocketDisconnect:
        pass
    finally:
        for task in tasks:
            task.cancel()
        await session.close()
        logger.info("Live session closed")
