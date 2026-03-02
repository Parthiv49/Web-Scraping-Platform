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
from services.browser_config import create_stealth_browser, create_stealth_context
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

    async def get_context(self, proxy_enabled: bool = True, storage_state: Optional[str] = None) -> BrowserContext:
        """
        Get a fully configured, stealthy browser context.
        Includes PROXY if available!
        Now supports Timezone/Locale/Geolocation matching.
        Also supports pre-defined storage state for session persistence.
        """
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
        """Clean up context."""
        try:
            await context.close()
        except Exception:
            pass
        finally:
            active = max(0, self.active_contexts - 1)
            self.active_contexts = active

    async def cleanup(self):
        """Close all browsers and stop Playwright."""
        logger.info("🛑 Shutting down Browser Manager...")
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
