"""
Live Browser Sessions
=====================
Streams a real Playwright page to the UI and forwards the user's input back to
it, so the element picker behaves like an ordinary browser tab: links, search
boxes, forms, dropdowns, infinite scroll and SPA routing all work because the
page really is live - the UI is only showing frames of it.

This replaces the old approach of snapshotting HTML into an iframe, where every
click had to be intercepted and re-fetched server-side and anything driven by
the site's own JavaScript (search, in-app navigation, XHR) simply died.
"""

import asyncio
import base64
import logging
from typing import Any, Dict, Optional

from playwright.async_api import async_playwright

from services.browser_config import (
    create_stealth_browser,
    create_stealth_context,
    apply_page_stealth,
    get_scraping_browser,
)

logger = logging.getLogger(__name__)


# Runs inside the page. Mirrors the selector strategy the iframe picker used, so
# fields selected in live mode stay compatible with the rest of the pipeline.
PICKER_JS = r"""
(() => {
  if (window.__scraperPicker) return true;

  function isStableClass(c) {
    if (!c || c.length < 2) return false;
    if (/[0-9]{5,}/.test(c)) return false;
    if (/[a-f0-9]{8,}/i.test(c)) return false;
    if (/^(jsx|css|sc|emotion|gen)-/i.test(c)) return false;
    return true;
  }
  function isSemanticClass(c) {
    return /price|title|name|rating|brand|result|product|item|card|offer|deal|desc|review|address|phone|contact|heading|star|location|category/i.test(c);
  }

  function getXPath(el) {
    if (!el || el.nodeType !== 1) return '';
    const tag = el.tagName.toLowerCase();

    if (el.id && isStableClass(el.id) && el.id.length > 2) {
      return '//*[@id="' + el.id + '"]';
    }

    const stableAttrs = ['data-testid', 'data-test', 'data-component-type', 'itemprop', 'data-id'];
    for (const attr of stableAttrs) {
      const val = el.getAttribute(attr);
      if (val && val.length < 60 && !/[0-9]{8,}/.test(val)) {
        return '//' + tag + '[@' + attr + '="' + val + '"]';
      }
    }

    if (el.className && typeof el.className === 'string') {
      const stable = el.className.split(' ').filter(isStableClass);
      const semantic = stable.find(isSemanticClass);
      if (semantic) return '//' + tag + '[contains(@class,"' + semantic + '")]';
      if (stable.length >= 2) {
        return '//' + tag + '[contains(@class,"' + stable[0] + '") and contains(@class,"' + stable[1] + '")]';
      }
      if (stable.length === 1) return '//' + tag + '[contains(@class,"' + stable[0] + '")]';
    }

    let ancestor = el.parentElement, d = 0;
    while (ancestor && d < 8 && ancestor.tagName !== 'HTML') {
      if (ancestor.id && isStableClass(ancestor.id)) {
        const path = [];
        let cur = el;
        while (cur && cur !== ancestor) {
          const t = cur.tagName.toLowerCase();
          let idx = 1, sib = cur.previousElementSibling;
          while (sib) { if (sib.tagName.toLowerCase() === t) idx++; sib = sib.previousElementSibling; }
          path.unshift(t + '[' + idx + ']');
          cur = cur.parentElement;
        }
        return '//*[@id="' + ancestor.id + '"]/' + path.join('/');
      }
      ancestor = ancestor.parentElement; d++;
    }

    const parent = el.parentElement;
    if (parent && parent.className && typeof parent.className === 'string') {
      const pStable = parent.className.split(' ').filter(isStableClass);
      if (pStable.length > 0) {
        let idx = 1, sib = el.previousElementSibling;
        while (sib) { if (sib.tagName.toLowerCase() === tag) idx++; sib = sib.previousElementSibling; }
        return '//' + parent.tagName.toLowerCase() + '[contains(@class,"' + pStable[0] + '")]//' + tag + '[' + idx + ']';
      }
    }

    let fidx = 1, fsib = el.previousElementSibling;
    while (fsib) { if (fsib.tagName.toLowerCase() === tag) fidx++; fsib = fsib.previousElementSibling; }
    return '//' + tag + '[' + fidx + ']';
  }

  function containerSelector(el) {
    let cur = el.parentElement, d = 0;
    while (cur && cur !== document.body && d < 6) {
      const tag = cur.tagName.toLowerCase();
      const cls = (cur.className && typeof cur.className === 'string')
        ? cur.className.split(' ').filter(c => c && c.length > 2 && !/^(jsx-|css-|sc-)/i.test(c))[0]
        : null;
      if (cls) return tag + '.' + cls;
      cur = cur.parentElement; d++;
    }
    return null;
  }

  // The value the clicked element itself carries, per attribute the tag modal
  // offers. The preview must show these, not the first match of the generalised
  // selector: on a list of 20 cards those are different elements, and showing
  // card 1's text for a click on card 5 is what makes the picker look broken.
  function ownValues(el) {
    const text = (el.textContent || '').replace(/\s+/g, ' ').trim();
    return {
      text: text,
      href: el.getAttribute('href') || '',
      src: el.getAttribute('src') || el.getAttribute('data-src') || '',
      value: el.value != null ? String(el.value) : '',
      html: (el.innerHTML || '').trim().substring(0, 300)
    };
  }

  // Where the clicked element sits among everything its selector matches. A
  // count above 1 means the selector is a per-row pattern; an index above 0
  // means naive "first match" extraction would return somebody else's value.
  function matchInfo(el, xpath) {
    try {
      const snap = document.evaluate(xpath, document, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
      for (let i = 0; i < snap.snapshotLength; i++) {
        if (snap.snapshotItem(i) === el) return { match_count: snap.snapshotLength, match_index: i };
      }
      return { match_count: snap.snapshotLength, match_index: -1 };
    } catch (e) {
      return { match_count: 0, match_index: -1 };
    }
  }

  function describe(el) {
    if (!el || el.nodeType !== 1) return null;
    const rect = el.getBoundingClientRect();
    const classes = (el.className && typeof el.className === 'string')
      ? el.className.split(' ').filter(Boolean) : [];
    const dataAttrs = {};
    for (const attr of Array.from(el.attributes || [])) {
      if (attr.name.startsWith('data-')) dataAttrs[attr.name] = attr.value;
    }
    const selector = getXPath(el) || '//' + el.tagName.toLowerCase() + '[1]';
    const values = ownValues(el);
    const match = matchInfo(el, selector);
    return {
      tag: el.tagName.toLowerCase(),
      id: el.id || '',
      classes: classes,
      data_attributes: dataAttrs,
      text_preview: values.text.substring(0, 100),
      href: values.href,
      values: values,
      match_count: match.match_count,
      match_index: match.match_index,
      selector: selector,
      container_selector: containerSelector(el),
      position: { top: rect.top, left: rect.left, width: rect.width, height: rect.height }
    };
  }

  window.__scraperPicker = {
    at(x, y) { return describe(document.elementFromPoint(x, y)); },
    // Walks up from the point so the user can widen the selection to the card
    // that holds the value, not just the innermost text node.
    parentOf(x, y, levels) {
      let el = document.elementFromPoint(x, y);
      for (let i = 0; i < (levels || 0) && el && el.parentElement; i++) el = el.parentElement;
      return describe(el);
    }
  };
  return true;
})()
"""


class LiveBrowserSession:
    """One live page, streamed as JPEG frames, driven by forwarded input."""

    _playwright = None
    _browser = None

    def __init__(self, use_user_chrome: bool = True, storage_state: Optional[str] = None,
                 width: int = 1280, height: int = 800):
        self.use_user_chrome = use_user_chrome
        self.storage_state = storage_state
        self.width = width
        self.height = height

        self.page = None
        self.context = None
        self.cdp = None
        self.attached = False
        self.frames: asyncio.Queue = asyncio.Queue(maxsize=2)
        self.events: asyncio.Queue = asyncio.Queue(maxsize=64)
        self._closed = False

    # ---------------------------------------------------------------- startup

    async def start(self, url: str) -> Dict[str, Any]:
        if not LiveBrowserSession._playwright:
            LiveBrowserSession._playwright = await async_playwright().start()
        pw = LiveBrowserSession._playwright

        # A real Chrome is the default: it is started as a normal process (not by
        # Playwright), so sites see an ordinary browser. If that is impossible we
        # quietly fall back to the bundled stealth browser rather than failing.
        attach_failed = False
        if self.use_user_chrome:
            browser = await get_scraping_browser(pw)
            if browser and browser.contexts:
                self.context = browser.contexts[0]
                self.attached = True
            else:
                attach_failed = True

        if not self.attached:
            if not LiveBrowserSession._browser or not LiveBrowserSession._browser.is_connected():
                LiveBrowserSession._browser = await create_stealth_browser(pw)
            self.context = await create_stealth_context(
                LiveBrowserSession._browser, storage_state=self.storage_state
            )

        self.page = await self.context.new_page()
        if not self.attached:
            await apply_page_stealth(self.page)
            try:
                await self.page.set_viewport_size({"width": self.width, "height": self.height})
            except Exception:
                pass

        # Re-inject the picker helper after every navigation
        await self.page.add_init_script(PICKER_JS)

        self.page.on("framenavigated", self._on_frame_navigated)
        self.page.on("popup", lambda popup: asyncio.create_task(self._absorb_popup(popup)))

        try:
            await self.page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except Exception as e:
            logger.warning(f"Live session initial navigation issue: {e}")

        await self._recover_if_stub(url)
        await self._ensure_picker()
        await self._start_screencast()
        return {"attached": self.attached, "attach_failed": attach_failed, "url": self.page.url}

    async def _recover_if_stub(self, url: str):
        """Some sites answer a cold direct hit with an empty stub. Reuse the
        picker's recovery so live mode lands on the page a visitor would see."""
        from urllib.parse import urlparse
        from services.multi_element_picker import (
            _is_stub_document, spa_route_push, recover_blocked_page,
        )

        try:
            html = await self.page.content()
        except Exception:
            return
        if not _is_stub_document(html):
            return

        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}/"

        # First just warm the session on the home page and ask again. That is all
        # an edge like Akamai wants, and it returns the real page - going straight
        # to the router instead lands on the site's own "no data" panel.
        logger.info("Live session got an empty document, warming the session and retrying...")
        if await recover_blocked_page(self.page, url, origin) is not None:
            logger.info("Live session recovered the page after warming the session")
            await self._ensure_picker()
            return

        logger.info("Still empty - trying the site's own router...")
        try:
            await self.page.goto(origin, wait_until="domcontentloaded", timeout=45000)
            await asyncio.sleep(2)
        except Exception:
            pass
        recovered, reason = await spa_route_push(self.page, url, origin)
        if recovered is not None:
            await self._ensure_picker()
            return
        if reason:
            self._push_event({"type": "notice", "message": reason})
        else:
            # Nothing rendered - leave the user on the home page, which is at
            # least browsable, and say why.
            try:
                await self.page.goto(origin, wait_until="domcontentloaded", timeout=45000)
            except Exception:
                pass
            self._push_event({
                "type": "notice",
                "message": (f"{parsed.netloc} served an empty page for that URL. Loaded the home page "
                            f"instead — browse to what you want, it is a real browser."),
            })

    async def _absorb_popup(self, popup):
        """Sites that open target=_blank tabs should stay inside the one view."""
        try:
            await popup.wait_for_load_state("domcontentloaded", timeout=10000)
            target = popup.url
            await popup.close()
            if target and target != "about:blank":
                await self.page.goto(target, wait_until="domcontentloaded", timeout=45000)
        except Exception as e:
            logger.warning(f"Popup absorb failed: {e}")

    def _on_frame_navigated(self, frame):
        try:
            if frame == self.page.main_frame:
                self._push_event({"type": "url", "url": frame.url})
        except Exception:
            pass

    def _push_event(self, message: Dict[str, Any]):
        try:
            self.events.put_nowait(message)
        except asyncio.QueueFull:
            pass

    async def _ensure_picker(self):
        try:
            await self.page.evaluate(PICKER_JS)
        except Exception:
            pass

    # ------------------------------------------------------------- screencast

    async def _start_screencast(self):
        # Chrome only paints (and therefore only screencasts) the visible tab, so
        # a session attached to a real browser produces no frames at all until our
        # tab is the active one.
        try:
            await self.page.bring_to_front()
        except Exception as e:
            logger.warning(f"Could not focus the live tab: {e}")

        if self.page.is_closed():
            raise RuntimeError("The live page was closed before streaming started")

        self.cdp = await self.context.new_cdp_session(self.page)
        await self._apply_viewport()

        def on_frame(params):
            data = params.get("data")
            sid = params.get("sessionId")
            meta = params.get("metadata", {})
            if data:
                # Keep only the newest frame; stale frames are worse than dropped ones
                if self.frames.full():
                    try:
                        self.frames.get_nowait()
                    except Exception:
                        pass
                try:
                    self.frames.put_nowait({"data": data, "metadata": meta})
                except asyncio.QueueFull:
                    pass
            if sid is not None:
                asyncio.create_task(self._ack(sid))

        self.cdp.on("Page.screencastFrame", on_frame)
        await self.cdp.send("Page.startScreencast", {
            "format": "jpeg",
            "quality": 65,
            "maxWidth": self.width,
            "maxHeight": self.height,
            "everyNthFrame": 1,
        })

    async def _apply_viewport(self):
        """Render the page at exactly the size of the view showing it.

        Without this the frames keep the browser window's own aspect ratio and
        the UI has to letterbox them, leaving dead bars down both sides - and
        the site lays itself out for the wrong width.
        """
        if not self.cdp:
            return
        try:
            await self.cdp.send("Emulation.setDeviceMetricsOverride", {
                "width": int(self.width),
                "height": int(self.height),
                "deviceScaleFactor": 1,
                "mobile": False,
                "screenWidth": int(self.width),
                "screenHeight": int(self.height),
            })
        except Exception as e:
            logger.warning(f"Could not size the live viewport: {e}")

    async def resize(self, width: int, height: int):
        width = max(320, min(int(width), 2560))
        height = max(240, min(int(height), 1600))
        if abs(width - self.width) < 8 and abs(height - self.height) < 8:
            return
        self.width, self.height = width, height
        await self._apply_viewport()
        try:
            await self.cdp.send("Page.startScreencast", {
                "format": "jpeg", "quality": 65,
                "maxWidth": self.width, "maxHeight": self.height, "everyNthFrame": 1,
            })
        except Exception as e:
            logger.warning(f"Could not restart the screencast after resize: {e}")

    async def _ack(self, session_id):
        try:
            await self.cdp.send("Page.screencastFrameAck", {"sessionId": session_id})
        except Exception:
            pass

    async def refresh_frame(self):
        """Nudge the page so a fresh frame is produced after an idle period."""
        try:
            await self.cdp.send("Page.startScreencast", {
                "format": "jpeg", "quality": 65,
                "maxWidth": self.width, "maxHeight": self.height, "everyNthFrame": 1,
            })
        except Exception:
            pass

    # ------------------------------------------------------------------ input

    async def handle(self, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Apply one client message to the live page."""
        kind = msg.get("type")

        if kind == "mousemove":
            await self.page.mouse.move(msg["x"], msg["y"])
        elif kind == "mousedown":
            await self.page.mouse.move(msg["x"], msg["y"])
            await self.page.mouse.down(button=msg.get("button", "left"))
        elif kind == "mouseup":
            await self.page.mouse.up(button=msg.get("button", "left"))
        elif kind == "click":
            await self.page.mouse.click(msg["x"], msg["y"], button=msg.get("button", "left"),
                                        click_count=msg.get("clickCount", 1))
        elif kind == "wheel":
            await self.page.mouse.move(msg.get("x", self.width / 2), msg.get("y", self.height / 2))
            await self.page.mouse.wheel(msg.get("deltaX", 0), msg.get("deltaY", 0))
        elif kind == "key":
            key = msg.get("key")
            if key:
                await self.page.keyboard.press(key)
        elif kind == "text":
            await self.page.keyboard.insert_text(msg.get("text", ""))
        elif kind == "resize":
            await self.resize(msg.get("width", self.width), msg.get("height", self.height))
        elif kind == "navigate":
            await self.page.goto(msg["url"], wait_until="domcontentloaded", timeout=60000)
        elif kind == "back":
            await self.page.go_back(wait_until="domcontentloaded", timeout=45000)
        elif kind == "forward":
            await self.page.go_forward(wait_until="domcontentloaded", timeout=45000)
        elif kind == "reload":
            await self.page.reload(wait_until="domcontentloaded", timeout=60000)
        elif kind == "hover_info":
            await self._ensure_picker()
            info = await self.page.evaluate(
                "([x, y, up]) => window.__scraperPicker.parentOf(x, y, up)",
                [msg["x"], msg["y"], msg.get("up", 0)],
            )
            return {"type": "hover", "element": info}
        elif kind == "pick":
            await self._ensure_picker()
            info = await self.page.evaluate(
                "([x, y, up]) => window.__scraperPicker.parentOf(x, y, up)",
                [msg["x"], msg["y"], msg.get("up", 0)],
            )
            return {"type": "picked", "element": info, "url": self.page.url}

        return None

    # ---------------------------------------------------------------- cleanup

    async def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            if self.cdp:
                await self.cdp.send("Page.stopScreencast")
                # Leave the real browser as we found it
                await self.cdp.send("Emulation.clearDeviceMetricsOverride")
        except Exception:
            pass
        try:
            if self.page and not self.page.is_closed():
                await self.page.close()
        except Exception:
            pass
        # An attached context belongs to the user's own Chrome - leave it alone.
        if not self.attached and self.context:
            try:
                await self.context.close()
            except Exception:
                pass
