"""
Rendering Detector - Auto-detects how websites render content (SSR/CSR/Hybrid)
"""
import asyncio
import logging
import re
from typing import Dict, Any, List, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Shared singleton Playwright / browser for the detector.
# Same pattern as MultiElementPicker — avoids cold-starting a fresh Chromium
# process on every analysis call, which anti-bot systems (e.g. JustDial)
# detect and block before sending even a single byte ("commit" timeout).
# ---------------------------------------------------------------------------
_detector_playwright = None
_detector_browser = None
_detector_lock = asyncio.Lock()


async def _get_detector_browser():
    """Return (and lazily create) the shared headless browser for analysis."""
    global _detector_playwright, _detector_browser
    async with _detector_lock:
        if _detector_playwright is None:
            from playwright.async_api import async_playwright
            _detector_playwright = await async_playwright().start()
        if _detector_browser is None or not _detector_browser.is_connected():
            from services.browser_config import create_stealth_browser
            _detector_browser = await create_stealth_browser(_detector_playwright, headless=True)
    return _detector_browser


class RenderingDetector:
    """Detects rendering type and content loading patterns"""

    # SSR indicators - content in initial HTML
    SSR_PATTERNS = [
        '<html data-ssr',
        '"initialState"',
        '__NEXT_DATA__',
        '__NUXT__',
        '<template v-for',
        'ng-app',
        'ng-version',
    ]

    # CSR indicators - empty initial HTML, JS renders content
    CSR_PATTERNS = [
        "document.write",
        "react-root",
        "vue-app",
        "__REACT_ROOT__",
        "ember-application",
    ]

    # Anti-bot indicators
    ANTI_BOT_PATTERNS = [
        (r'cloudflare', 'Cloudflare'),
        (r'akamai', 'Akamai'),
        (r'perimeterx', 'PerimeterX'),
        (r'kasaya', 'Kasaya'),
        (r'chromium', 'Chromium Automation'),
        (r'automated', 'Bot Detection'),
    ]

    async def analyze_url(self, url: str, storage_state: Optional[str] = None) -> Dict[str, Any]:
        """Comprehensive URL analysis"""
        try:
            raw_analysis = await self._get_raw_analysis(url, storage_state=storage_state)
            return self._build_result(url, raw_analysis)
        except Exception as e:
            logger.error(f"URL analysis failed: {e}")
            return {
                "url": url,
                "rendering_type": "unknown",
                "error": str(e),
                "analysis": {
                    "raw": {},
                    "rendered": {},
                    "rendering_type": "unknown",
                    "framework": "None detected",
                    "confidence": 0.0
                }
            }

    def analyze_from_html(self, url: str, html: str,
                          headers: Optional[Dict] = None) -> Dict[str, Any]:
        """
        Synchronous analysis from already-fetched HTML.

        Called by main.py when an authenticated page was already loaded by
        multi_picker (which uses the warm shared browser). Avoids spinning up
        a second cold browser just for detection work.
        """
        raw_analysis = {
            "html_full": html,
            "headers": headers or {"Content-Type": "text/html"},
            "status": 200,
        }
        return self._build_result(url, raw_analysis)

    def _build_result(self, url: str, raw_analysis: Dict[str, Any]) -> Dict[str, Any]:
        """Build the analysis result dict from a raw HTML analysis."""
        html = raw_analysis.get("html_full", "")

        rendering_type = self._detect_rendering_from_url(url)
        html_rendering = self._detect_rendering_from_html(html)
        if html_rendering != "unknown":
            rendering_type = html_rendering

        framework = self._detect_framework_from_url(url)
        anti_bot = self._detect_anti_bot(html)

        return {
            "url": url,
            "rendering_type": rendering_type,
            "framework": framework,
            "anti_bot": anti_bot,
            "analysis": {
                "raw": raw_analysis,
                "rendered": {},
                "rendering_type": rendering_type,
                "framework": framework,
                "confidence": 0.8
            }
        }

    async def _get_raw_analysis(self, url: str,
                                storage_state: Optional[str] = None) -> Dict[str, Any]:
        """
        Get raw HTML + headers.

        Strategy:
        1. Fast path: httpx (no storage_state, no anti-bot issue).
        2. Browser path: uses the SHARED singleton browser so we never
           cold-start a new Chromium mid-request.  Cold-starts get their TCP
           connection dropped by JustDial and similar anti-bot systems.
        """
        try:
            if storage_state:
                raise Exception("Storage state provided — must use authenticated browser")

            import httpx
            req_headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/133.0.0.0 Safari/537.36"
                ),
            }
            async with httpx.AsyncClient(timeout=15.0, headers=req_headers,
                                         follow_redirects=True) as client:
                resp = await client.get(url)
                if resp.status_code == 403:
                    logger.warning(f"  httpx got 403 for {url}. Falling back to browser...")
                    raise httpx.HTTPStatusError(
                        "403 Forbidden", request=resp.request, response=resp)
                return {
                    "html_full": resp.text,
                    "headers": dict(resp.headers),
                    "status": resp.status_code
                }

        except Exception as e:
            logger.info(f"  Analysis via httpx failed/bypassed ({e}), using shared browser...")

        # ── Shared persistent browser (never cold-starts) ─────────────────────
        try:
            from services.browser_config import (
                create_stealth_context, apply_page_stealth, navigate_with_retry
            )
            from config.domain_profiles import get_nav_timeout

            nav_timeout = get_nav_timeout(url)
            browser = await _get_detector_browser()
            context = await create_stealth_context(browser, storage_state=storage_state)
            page = await context.new_page()
            await apply_page_stealth(page)

            try:
                await navigate_with_retry(page, url, timeout=nav_timeout)
                await asyncio.sleep(2)
                html = await page.content()
                return {
                    "html_full": html,
                    "headers": {"Content-Type": "text/html"},
                    "status": 200
                }
            finally:
                await context.close()

        except Exception as e2:
            logger.error(f"  Browser analysis failed: {e2}")
            return {"html_full": "", "headers": {}, "status": 0, "error": str(e2)}

    # ── Detection helpers ─────────────────────────────────────────────────────

    def _detect_rendering_from_html(self, html: str) -> str:
        if not html:
            return "unknown"
        html_lower = html.lower()
        for pattern in self.SSR_PATTERNS:
            if pattern.lower() in html_lower:
                return "SSR"
        for pattern in self.CSR_PATTERNS:
            if pattern in html_lower:
                return "CSR"
        if '__NEXT_DATA__' in html or 'next.js' in html_lower:
            return "SSR"
        if 'vue' in html_lower and ('v-for' in html_lower or 'v-if' in html_lower):
            return "SSR"
        return "unknown"

    def _detect_rendering_from_url(self, url: str) -> str:
        lower_url = url.lower()
        if any(i in lower_url for i in ['#/search', '#/detail', '#!']):
            return "SPA (Hash-based routing)"
        if any(i in lower_url for i in ['.html', '.htm', '/amp/', '/static/']):
            return "Static/SSR"
        return "Dynamic (likely CSR)"

    def _detect_framework_from_url(self, url: str) -> Optional[str]:
        lower_url = url.lower()
        hints = [
            ('/shopify', 'Shopify'),
            ('/wordpress', 'WordPress'),
            ('/wp-content', 'WordPress'),
            ('/sites/shopify', 'Shopify'),
            ('/cdn', 'CDN'),
            ('api.', 'API endpoint'),
        ]
        for pattern, framework in hints:
            if pattern in lower_url:
                return framework
        return None

    def _detect_anti_bot(self, html: str) -> Dict[str, Any]:
        detected = []
        for pattern, name in self.ANTI_BOT_PATTERNS:
            if re.search(pattern, html, re.IGNORECASE):
                detected.append(name)
        return {"detected": detected, "has_protection": len(detected) > 0}