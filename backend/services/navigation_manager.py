"""
Navigation Manager
===================
Robust, intelligent navigation layer for Playwright.

Features:
- Exponential backoff with configurable timeouts
- Block page detection (403, CAPTCHA, blank, redirect loop)
- Infinite redirect detection
- Context reload when page gets stuck
- Domain-profile-aware timeouts
- URL normalization before navigation
"""

import asyncio
import logging
import random
import re
from typing import Optional
from urllib.parse import urlparse, urlunparse, parse_qs, urlencode

from playwright.async_api import Page, Browser, BrowserContext

from config.domain_profiles import get_domain_profile, get_nav_timeout, get_nav_retries

logger = logging.getLogger(__name__)


# ── URL Normalization ─────────────────────────────────────────────────────────

# Tracking/junk query params to strip before navigation
_STRIP_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "ncatid", "oncatid", "ftterm", "csell",
    "searchfrom", "bd", "thumbnail", "ref", "referrer", "fbclid",
    "gclid", "msclkid", "mc_eid", "s_kwcid",
}


def normalize_url(url: str) -> str:
    """
    Normalize URL before navigation:
    1. Ensure https (not http, no mixed content issues)
    2. Strip tracking query params
    3. Remove duplicate /page-X/page-Y patterns
    4. Remove trailing slash inconsistencies
    """
    if not url:
        return url

    # Fix duplicate page patterns first (before parsing)
    url = _fix_duplicate_page(url)

    try:
        parsed = urlparse(url)

        # Upgrade http → https where safe (skip localhost)
        scheme = parsed.scheme
        if scheme == "http" and "localhost" not in (parsed.hostname or ""):
            scheme = "https"

        # Strip junk query params
        qs = parse_qs(parsed.query, keep_blank_values=True)
        cleaned_qs = {k: v for k, v in qs.items() if k.lower() not in _STRIP_PARAMS}
        new_query = urlencode(cleaned_qs, doseq=True)

        rebuilt = urlunparse((
            scheme,
            parsed.netloc,
            parsed.path.rstrip("/") if parsed.path != "/" else parsed.path,
            parsed.params,
            new_query,
            "",  # no fragment
        ))

        return rebuilt

    except Exception:
        return url


def _fix_duplicate_page(url: str) -> str:
    """Fix /page-2/page-3 → /page-3 (keep only the last page number)."""
    matches = list(re.finditer(r"/page-(\d+)", url))
    if len(matches) > 1:
        last = matches[-1]
        fixed = url[:matches[0].start()] + url[last.start():]
        logger.warning(f"URL normalized: double /page- fixed → {fixed[:80]}")
        return fixed
    return url


# ── Block / Anomaly Detection ─────────────────────────────────────────────────

_BLOCK_INDICATORS = [
    "access denied", "403 forbidden", "you have been blocked",
    "unusual traffic", "please verify you are human",
    "captcha", "recaptcha", "are you a robot",
    "too many requests", "rate limit", "temporarily blocked",
    "security check", "please enable javascript",
]

_BLANK_PAGE_THRESHOLD = 200  # chars


async def detect_page_anomaly(page: Page) -> Optional[str]:
    """
    Returns anomaly type string if page looks blocked/empty, else None.
    Types: 'captcha', '403', 'blank', 'redirect_loop'
    """
    try:
        title = (await page.title()).lower()
        url = page.url

        # Detect redirect to login/error
        if any(kw in url.lower() for kw in ["/login", "/error", "/blocked", "/captcha"]):
            return "redirect_loop"

        content = await page.evaluate("() => document.body ? document.body.innerText : ''")

        if len(content.strip()) < _BLANK_PAGE_THRESHOLD:
            return "blank"

        content_lower = content.lower()
        if any(ind in content_lower or ind in title for ind in _BLOCK_INDICATORS):
            if "captcha" in content_lower or "recaptcha" in content_lower:
                return "captcha"
            return "403"

    except Exception:
        pass

    return None


# ── Core Navigation Manager ────────────────────────────────────────────────────

class NavigationManager:
    """
    Intelligent navigation manager for Playwright pages.

    Usage:
        nm = NavigationManager(url)
        await nm.navigate(page, url)
    """

    def __init__(self, base_url: str = ""):
        self._profile = get_domain_profile(base_url)
        self._base_timeout = self._profile["nav_timeout"]
        self._max_retries = self._profile["nav_retries"]
        self._human_delay = self._profile["human_delay"]
        self._use_wheel = self._profile["use_wheel_scroll"]
        self._visited: list[str] = []

    async def navigate(
        self,
        page: Page,
        url: str,
        *,
        is_first_page: bool = False,
        extra_wait: float = 0.0,
    ) -> bool:
        """
        Navigate to URL with full reliability pipeline.
        Returns True on success, raises on total failure.
        """
        url = normalize_url(url)
        self._visited.append(url)

        # Detect redirect loops
        if self._visited.count(url) > 2:
            logger.warning(f"   ⚠️ Redirect loop detected for {url[:60]} — skipping")
            return False

        # Human-like pre-navigation delay (skip on very first page)
        if self._human_delay and not is_first_page:
            try:
                # Move mouse in a small curve-like pattern (subtle)
                for _ in range(random.randint(1, 2)):
                    await page.mouse.move(
                        random.randint(200, 700), random.randint(200, 400),
                        steps=random.randint(20, 40) # smoother steps
                    )
                    await asyncio.sleep(random.uniform(0.1, 0.2))
            except Exception:
                pass
            await asyncio.sleep(random.uniform(0.3, 0.8))

        wait_strategies = ["domcontentloaded", "domcontentloaded", "commit"]
        if "justdial.com" in url:
            wait_strategies = ["domcontentloaded", "commit", "commit"]
            
        last_exc = None

        for attempt in range(self._max_retries):
            wait_until = wait_strategies[min(attempt, len(wait_strategies) - 1)]
            # Grow timeout each retry: base, base+15s, base+30s
            timeout = self._base_timeout + attempt * 15000

            try:
                logger.info(f"   → Navigating (attempt {attempt+1}): {url[:70]}")
                # For Justdial, use shorter nav timeout but higher retries in profiles
                await page.goto(url, wait_until=wait_until, timeout=timeout)

                # Best-effort networkidle (non-fatal, short timeout)
                if wait_until != "commit":
                    try:
                        await page.wait_for_load_state("networkidle", timeout=3000)
                    except Exception:
                        pass

                if extra_wait > 0:
                    await asyncio.sleep(extra_wait)

                # Check for block anomaly
                anomaly = await detect_page_anomaly(page)
                if anomaly:
                    logger.warning(f"   ⚠️ Anomaly detected: {anomaly} on {url[:60]}")
                    if anomaly in ("captcha", "403"):
                        # Back off harder
                        await asyncio.sleep(5.0 + attempt * 5.0)
                        if attempt == self._max_retries - 1:
                            return False
                        continue
                    if anomaly == "blank":
                        # Try reloading once
                        if attempt < self._max_retries - 1:
                            await page.reload(timeout=timeout)
                            await asyncio.sleep(2.0)
                            continue

                logger.info(f"   ✓ Navigation successful: {url[:60]}")
                return True

            except Exception as e:
                last_exc = e
                logger.warning(
                    f"   ✗ Navigation attempt {attempt+1}/{self._max_retries} failed: {type(e).__name__}"
                )
                if attempt < self._max_retries - 1:
                    backoff = 1.5 + attempt * 2.0
                    logger.info(f"   ↩ Backing off {backoff:.0f}s...")
                    await asyncio.sleep(backoff)

        if last_exc:
            raise last_exc
        return False

    async def navigate_new_page(
        self,
        browser: Browser,
        context: BrowserContext,
        url: str,
        *,
        apply_stealth_fn=None,
    ):
        """
        Create a fresh page, apply stealth, navigate.
        Used as last-resort when the current page is stuck.
        """
        from services.browser_config import apply_page_stealth
        new_page = await context.new_page()
        if apply_stealth_fn:
            await apply_stealth_fn(new_page)
        else:
            await apply_page_stealth(new_page)

        await self.navigate(new_page, url, is_first_page=True)
        return new_page


# ── Convenience standalone function (drop-in replacement) ─────────────────────

async def navigate_smart(
    page: Page,
    url: str,
    base_url: str = "",
    is_first_page: bool = False,
    extra_wait: float = 0.0,
) -> bool:
    """Standalone wrapper — creates a NavigationManager and navigates."""
    nm = NavigationManager(base_url or url)
    return await nm.navigate(page, url, is_first_page=is_first_page, extra_wait=extra_wait)
