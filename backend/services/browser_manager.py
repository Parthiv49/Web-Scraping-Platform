"""
Browser Manager - Core of Advanced Scraping
===========================================
- 🚀 Browser Pooling: Reuses browser instances to avoid startup overhead.
- 🛡️ Context Management: Rotates user agents, fingerprints, and proxies.
- ♻️ Lifecycle Hooks: Clean shutdown and resource release.
"""

import asyncio
import logging
from typing import Dict, List, Optional, Tuple

from playwright.async_api import async_playwright, Browser, BrowserContext, Playwright, Page
from services.browser_config import (
    create_stealth_browser, create_stealth_context, open_scraping_session, ScrapingSession,
)
from services.proxy_manager import get_proxy_manager

logger = logging.getLogger(__name__)

class BrowserManager:
    def __init__(self, max_browsers: int = 2):
        self.playwright = None
        self.browsers: Dict[str, Browser] = {}
        self.max_browsers = max_browsers
        self.lock = asyncio.Lock()
        self.active_contexts: int = 0
        self.shutdown_event = asyncio.Event()
        # The scraping Chrome's own profile, borrowed for as long as this manager
        # lives.  Anti-bot edges serve real pages only to a profile they already
        # trust, and a context we create ourselves - even inside that Chrome - gets
        # an empty stub, so scrapes have to run in the default context.
        self._attached: Optional[ScrapingSession] = None
        self._attach_lock = asyncio.Lock()
        # Every context object we handed out as borrowed.  Workers run concurrently
        # and a borrowed context is shared, so closing one would take every other
        # worker's pages down with it - this set makes "did we create it?" reliable
        # even if the attached session is later replaced.
        self._borrowed_ids: set = set()
        # A borrowed context is shared by every worker, so its cookies only need
        # setting once - doing it per request means ten concurrent add_cookies
        # storms against the same context.
        self._storage_applied = False
        self._keepalive: Optional[Page] = None

    async def initialize(self):
        """Initialize Playwright and Browser pool."""
        if not self.playwright:
            self.playwright = await async_playwright().start()
            logger.info("🎭 Playwright started.")

    async def get_browser(self, channel: str = "chrome") -> Browser:
        """Get or create a browser instance."""
        async with self.lock:
            if channel in self.browsers:
                try:
                    # Simple health check
                    if self.browsers[channel].is_connected():
                        return self.browsers[channel]
                except Exception:
                    pass
                try:
                    await self.browsers[channel].close()
                except:
                    pass
                del self.browsers[channel]

            # Create new browser
            browser = await create_stealth_browser(self.playwright)
            self.browsers[channel] = browser
            logger.info(f"🕸️  Launched new browser instance ({channel})")
            return browser

    async def _borrow_attached_context(self) -> Optional[BrowserContext]:
        """The attached Chrome's default context, or None when unavailable."""
        # Serialised: ten workers asking at once must share one connection, not
        # open ten and race over which one the manager remembers.
        async with self._attach_lock:
            if self._attached and self._attached.browser.is_connected():
                return self._attached.context
            self._attached = None
            self._storage_applied = False
            try:
                session = await open_scraping_session(self.playwright, prefer_user_chrome=True)
            except Exception as e:
                logger.warning(f"Could not borrow the scraping Chrome: {e}")
                return None
            if not session.attached:
                await session.close()
                return None

            # Hold one blank tab open for as long as we borrow this context.
            # Chrome shuts the window down when its last tab closes, so a worker
            # closing the page it just finished with would otherwise take the
            # whole browser with it - and every later navigation fails with
            # "Target page, context or browser has been closed".  Opening it here
            # doubles as a health check on a Chrome that has gone unresponsive.
            try:
                self._keepalive = await session.context.new_page()
            except Exception as e:
                logger.error(
                    f"The scraping Chrome is connected but refusing new tabs ({e}). "
                    f"Close it (or its offscreen window) and it will be restarted on the "
                    f"next run; falling back to the built-in browser for now."
                )
                await session.close()
                return None

            self._attached = session
            self._borrowed_ids.add(id(session.context))
            return session.context

    @staticmethod
    async def _inject_storage_state(context: BrowserContext, storage_state) -> None:
        """Add a captured session's cookies to a context we are borrowing.

        Anti-bot clearance cookies are skipped: they are tied to the live browsing
        session, and replaying a stale one is how a working profile starts getting
        empty stub pages back.
        """
        import json as _json
        from services.multi_element_picker import BOT_CLEARANCE_COOKIE_RE

        try:
            state = storage_state
            if isinstance(state, str):
                state = _json.loads(state) if state.strip().startswith(("{", "[")) else _json.load(open(state, encoding="utf-8"))
            cookies = [c for c in (state or {}).get("cookies", [])
                       if not BOT_CLEARANCE_COOKIE_RE.match(c.get("name", ""))]
            if cookies:
                await context.add_cookies(cookies)
                logger.info(f"💾 Injected {len(cookies)} session cookies into the scraping profile")
        except Exception as e:
            logger.warning(f"Could not apply the captured session to the shared profile: {e}")

    def is_borrowed(self, context: BrowserContext) -> bool:
        """True for the user's own context, which we must not close or restyle."""
        return id(context) in self._borrowed_ids

    async def get_context(self, proxy_enabled: bool = True, storage_state: Optional[str] = None) -> BrowserContext:
        """
        Get a fully configured, stealthy browser context.
        Includes PROXY if available!
        Now supports Timezone/Locale/Geolocation matching.
        Also supports pre-defined storage state for session persistence.
        """
        # A proxy can only be attached to a context we create ourselves, so that
        # keeps the old path.  A captured session does not: its cookies can be
        # injected into the borrowed profile, which is worth far more than a
        # private context an anti-bot edge refuses to serve.
        pm = get_proxy_manager()
        has_proxy = False
        if proxy_enabled:
            try:
                has_proxy = bool((await pm.get_proxy_context()).get("proxy"))
            except Exception:
                has_proxy = False
        if not has_proxy:
            borrowed = await self._borrow_attached_context()
            if borrowed is not None:
                if storage_state and not self._storage_applied:
                    self._storage_applied = True
                    await self._inject_storage_state(borrowed, storage_state)
                self.active_contexts += 1
                return borrowed

        browser = await self.get_browser()
        
        ctx_config = {}
        if proxy_enabled:
            pm = get_proxy_manager()
            # Get full config: proxy + timezone + locale
            full_config = await pm.get_proxy_context()
            
            if full_config.get("proxy"):
                logger.info(f"🛡️  Using Proxy: {full_config['proxy'].get('server')} ({full_config.get('timezone')})")
                ctx_config = full_config
            else:
                 logger.debug("⚠️  Proxy enabled but no proxy returned.")

        if storage_state:
            ctx_config["storage_state"] = storage_state
            logger.info(f"💾 Context initialized with storage state.")

        # Pass unpacked config to create_stealth_context
        context = await create_stealth_context(browser, **ctx_config)
        
        self.active_contexts += 1
        return context

    async def release_context(self, context: BrowserContext):
        """Clean up context - except the user's own, which outlives this job."""
        try:
            if not self.is_borrowed(context):
                await context.close()
        except Exception:
            pass
        finally:
            active = max(0, self.active_contexts - 1)
            self.active_contexts = active

    async def cleanup(self):
        """Close all browsers and stop Playwright."""
        logger.info("🛑 Shutting down Browser Manager...")
        if self._keepalive:
            try:
                if not self._keepalive.is_closed():
                    await self._keepalive.close()
            except Exception:
                pass
            self._keepalive = None
        if self._attached:
            # Only drops our CDP connection; the user's Chrome keeps running.
            await self._attached.close()
            self._attached = None
        self._borrowed_ids.clear()
        for b in self.browsers.values():
            try:
                await b.close()
            except:
                pass
        if self.playwright:
            await self.playwright.stop()
        self.browsers.clear()
        self.playwright = None

# Global Instance
_browser_manager = BrowserManager()

async def get_browser_manager() -> BrowserManager:
    await _browser_manager.initialize()
    return _browser_manager
