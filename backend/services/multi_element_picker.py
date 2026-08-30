import asyncio
import time
import logging
import re
import json
from typing import Dict, Any, List, Optional
from urllib.parse import urljoin, urlparse
from playwright.async_api import async_playwright
from services.url_data_extractor import URLDataExtractor
from services.special_element_extractor import SpecialElementExtractor
from services.selector_quality_service import selector_service
from services.browser_config import (
    create_stealth_browser,
    create_stealth_context,
    connect_to_user_chrome,
    apply_page_stealth,
    setup_page_optimization,
    navigate_with_retry,
    handle_popups,
    open_scraping_session,
)
from services.base_extractor import extract_value, get_elements

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def _is_stub_document(html: Optional[str]) -> bool:
    """True when a page carries no usable content.

    Anti-bot edges (Akamai on JustDial, for example) answer a direct document
    request with HTTP 200 and a body such as "<HTML></HTML>".  Playwright
    reports the navigation as successful, so without this check the picker
    happily renders an empty iframe and the user just sees a white page.
    """
    if not html:
        return True

    # Strip everything that never renders as visible content
    text = re.sub(r'(?is)<(script|style|noscript|template|svg)[^>]*>.*?</\1>', ' ', html)
    text = re.sub(r'(?s)<!--.*?-->', ' ', text)
    text = re.sub(r'(?s)<[^>]+>', ' ', text)
    text = re.sub(r'&[a-z]+;|&#\d+;', ' ', text, flags=re.IGNORECASE)
    visible = text.strip()

    if len(visible) >= 60:
        return False

    # No visible text — still fine if the page is genuinely visual (images/inputs)
    has_visual = re.search(r'<(img|input|video|canvas|iframe|table|form)\b', html, re.IGNORECASE)
    return not has_visual

BLOCK_SIGNATURES = (
    ("access denied", "the site denied access to this URL (Akamai/WAF block)"),
    ("you don't have permission to access", "the site denied access to this URL (Akamai/WAF block)"),
    ("attention required! | cloudflare", "Cloudflare is challenging this request"),
    ("checking your browser before accessing", "the site is running a bot challenge"),
    ("request unsuccessful. incapsula", "Imperva/Incapsula blocked this request"),
    ("verify you are a human", "the site is asking for a CAPTCHA"),
)


def _detect_block_page(html: Optional[str]) -> Optional[str]:
    """Return a human-readable reason when the page is an anti-bot block page.

    Only short documents are considered, so a normal page that happens to contain
    one of these phrases (a forum thread about Cloudflare, say) is not flagged.
    """
    if not html or len(html) > 8000:
        return None
    lowered = html.lower()
    for needle, reason in BLOCK_SIGNATURES:
        if needle in lowered:
            return (
                f"Blocked: {reason}. Wait a few minutes before retrying, slow the "
                f"scrape down, or capture a logged-in session for this site first."
            )
    return None


SPA_ERROR_STATES = (
    "unable to load data",
    "the request took too long to respond, or no data is available",
)


def _spa_error_state(text: Optional[str]) -> bool:
    """True when a client-rendered page painted its own "no data" error.

    The document is fine here; it is the site's data API that refused the
    request, so the fix is a trusted session rather than another page reload.
    """
    if not text:
        return False
    lowered = text.lower()
    return any(marker in lowered for marker in SPA_ERROR_STATES)


# Cookie names the anti-bot vendors use to carry a browser's clearance.  Once one
# of these goes sour the edge keeps answering with an empty document no matter how
# real the browser is; dropping them makes it issue a fresh challenge, which an
# actual Chrome then passes.  Narrow on purpose - a site login survives this.
BOT_CLEARANCE_COOKIE_RE = re.compile(
    r"^("
    r"_abck|bm_s|bm_sz|bm_sv|bm_so|bm_lso|ak_bmsc"      # Akamai Bot Manager
    r"|__cf_bm|cf_clearance"                            # Cloudflare
    r"|_px\w*|_pxhd|_pxvid"                             # PerimeterX / HUMAN
    r"|incap_ses\w*|visid_incap\w*|nlbi\w*"             # Imperva / Incapsula
    r"|datadome"                                        # DataDome
    r")$"
)


def _site_domain_pattern(url: str):
    """Regex matching the host of ``url`` and its subdomains, for cookie filters."""
    from urllib.parse import urlparse

    host = (urlparse(url).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return None
    return re.compile(r"(^|\.)" + re.escape(host) + r"$")


async def clear_site_cookies(page, url: str, only_bot_clearance: bool = True) -> bool:
    """Drop cookies this site set, so its edge can hand out a fresh clearance.

    With ``only_bot_clearance`` just the anti-bot vendor cookies go, which leaves
    any login intact.  The full sweep is the last resort for when even a fresh
    challenge is refused.
    """
    domain = _site_domain_pattern(url)
    if domain is None:
        return False
    try:
        context = page.context
        if only_bot_clearance:
            await context.clear_cookies(domain=domain, name=BOT_CLEARANCE_COOKIE_RE)
            logger.info("  - Dropped the site's anti-bot clearance cookies")
        else:
            await context.clear_cookies(domain=domain)
            logger.info("  - Dropped all of the site's cookies (a login here will need redoing)")
        return True
    except Exception as e:
        logger.warning(f"  - Could not clear cookies: {e}")
        return False


async def recover_blocked_page(page, url: str, origin: str):
    """Get a real page out of an edge that is answering with an empty stub.

    Escalates from least to most destructive, stopping at the first step that
    renders: warm the session, then drop the anti-bot clearance cookies, then
    drop everything the site set.  Returns the page HTML, or None if the site
    never served content.
    """
    warmed = await warm_origin_and_retry(page, url, origin)
    if warmed is not None:
        return warmed

    for only_bot in (True, False):
        if not await clear_site_cookies(page, url, only_bot_clearance=only_bot):
            break
        warmed = await warm_origin_and_retry(page, url, origin)
        if warmed is not None:
            logger.info(
                "  - Recovered after clearing %s cookies",
                "the anti-bot" if only_bot else "all site",
            )
            return warmed
    return None


async def warm_origin_and_retry(page, url: str, origin: str):
    """Load the site's entry page, then ask for ``url`` again.

    Anti-bot edges hand out their clearance cookie on the home page and answer a
    cold direct request with an empty stub - Akamai on JustDial replies HTTP 200
    with a 30-byte body.  Once the session carries that cookie the very same URL
    renders in full, which is why a visitor never notices.  This is a plain
    navigation, so it works on server-rendered and client-rendered sites alike.

    Returns the page HTML when the retry produced real content, otherwise None.
    """
    if origin.rstrip('/') == url.rstrip('/'):
        return None
    try:
        logger.info(f"  - Warming the session on {origin}...")
        await page.goto(origin, wait_until="domcontentloaded", timeout=45000)
        await asyncio.sleep(3)

        logger.info("  - Retrying the target URL with the warmed session...")
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        await asyncio.sleep(3)
        html = await page.content()
        if not _is_stub_document(html):
            try:
                text = await page.evaluate("() => document.body ? document.body.innerText : ''")
            except Exception:
                text = ""
            if not _spa_error_state(text):
                return html
            logger.info("  - Warmed retry rendered the site's own 'no data' panel")
    except Exception as e:
        logger.warning(f"  - Recovery (origin warm-up) failed: {e}")
    return None


async def spa_route_push(page, url: str, origin: str):
    """Load ``url`` the way a visitor reaches it: through the site's router.

    Returns (html, reason).  ``html`` is set when the SPA rendered real
    content.  ``reason`` is set when the route rendered but the site's data
    API refused this browser, which is a different (and actionable) problem
    from an empty document.
    """
    from urllib.parse import urlparse, urlunparse

    parsed = urlparse(url)
    path = urlunparse(("", "", parsed.path or "/", parsed.params, parsed.query, parsed.fragment))

    try:
        if page.url.rstrip('/') != origin.rstrip('/'):
            await page.goto(origin, wait_until="domcontentloaded", timeout=45000)
            await asyncio.sleep(3)

        # The router only exists once the app has hydrated, which takes a
        # few seconds on a heavy home page - poll instead of checking once.
        router = False
        for _ in range(10):
            try:
                router = await page.evaluate(
                    "() => !!(window.next && window.next.router && window.next.router.push)"
                )
            except Exception:
                router = False
            if router:
                break
            await asyncio.sleep(1)
        if not router:
            logger.info("  - No client-side router found on this site, skipping in-app navigation")
            return None, None

        logger.info(f"  - Navigating in-app via the site's router: {path[:70]}")
        await page.evaluate("(p) => window.next.router.push(p)", path)

        # Wait for the client-side render to settle
        text = ""
        for attempt in range(12):
            await asyncio.sleep(2)
            try:
                text = await page.evaluate("() => document.body.innerText || ''")
            except Exception:
                continue
            if len(text) > 4000 and not _spa_error_state(text):
                break
            # The site already painted its own error - no point waiting out
            # the full budget for content that is not coming.
            if attempt >= 2 and _spa_error_state(text):
                break

        if _spa_error_state(text):
            return None, (
                f"{parsed.netloc} rendered the page but its data API returned nothing for this "
                f"request — it is rate-limiting or challenging the session. Browse to the "
                f"listing from the site's own search here in Browse Mode, or wait a minute "
                f"and reload."
            )
        if len(text) > 1000:
            return await page.content(), None
    except Exception as e:
        logger.warning(f"  - Recovery (in-app navigation) failed: {e}")

    return None, None


class MultiElementPicker:
    _browser = None
    _playwright = None

    def __init__(self):
        # FIX BUG 1: Store last loaded page and auto-detected containers.
        # The navigation router has no Playwright page object, so we detect
        # containers here (where we DO have the live page) and cache them
        # so the router can inject them into recording sessions.
        self._last_page = None
        self._active_context = None
        self._active_page = None
        # True while _active_context belongs to the user's own attached Chrome,
        # which we must never close - it is their browser, not ours.
        self._attached = False
        self._detected_containers: Dict[str, List[Dict]] = {}  # url -> list of containers

    async def _get_browser(self):
        if not MultiElementPicker._playwright:
            MultiElementPicker._playwright = await async_playwright().start()
        if not MultiElementPicker._browser or not MultiElementPicker._browser.is_connected():
            # create_stealth_browser tries real Chrome first (channel="chrome"),
            # falling back to bundled Chromium.  Real Chrome bypasses TLS fingerprint
            # detection used by anti-bot sites like JustDial.
            MultiElementPicker._browser = await create_stealth_browser(MultiElementPicker._playwright)
        return MultiElementPicker._browser

    def get_detected_containers(self, url: str) -> List[Dict]:
        """FIX BUG 1: Return auto-detected repeating containers for a URL.
        
        Called by navigation router after user navigates from list → detail,
        so it can inject the container info into the recording session without
        needing a live Playwright page in the router.
        """
        return self._detected_containers.get(url, [])

    async def load_page_with_progress(self, url: str, use_playwright: bool = True, force_wait: bool = False, storage_state: Optional[str] = None, use_user_chrome: bool = False):
        """
        Loads a page and returns its HTML.
        Universal robust loading with performance optimizations.

        With ``use_user_chrome`` the page is loaded in a Chrome the user started
        with --remote-debugging-port, so it carries their cookies and login.
        """
        start_time = time.time()
        logger.info(f"🚀 Loading page: {url}")

        # CLOSE PREVIOUS CONTEXT IF EXISTS (never the user's own browser)
        if hasattr(self, '_active_context') and self._active_context:
            try:
                if self._attached:
                    # Only our own tab, so their browsing session survives
                    if self._active_page and not self._active_page.is_closed():
                        await self._active_page.close()
                else:
                    await self._active_context.close()
            except:
                pass
            self._active_context = None
            self._active_page = None
        self._attached = False

        attach_failed = False
        if use_user_chrome:
            if not MultiElementPicker._playwright:
                MultiElementPicker._playwright = await async_playwright().start()
            attached_browser = await connect_to_user_chrome(MultiElementPicker._playwright)
            if attached_browser and attached_browser.contexts:
                self._attached = True
                self._active_context = attached_browser.contexts[0]
            else:
                attach_failed = True
                logger.warning("  - No attachable Chrome found, using the built-in browser")

        if not self._attached:
            browser = await self._get_browser()
            # Use a new context for each request to keep things clean but reuse the browser
            # Use stealth context from browser_config
            self._active_context = await create_stealth_context(browser, storage_state=storage_state)

        page = await self._active_context.new_page()
        self._active_page = page
        if not self._attached:
            # The user's own Chrome already looks human; patching it would only
            # make it look less like the browser the site already trusts.
            await apply_page_stealth(page)

        # Set page timeouts to prevent premature failures
        page.set_default_timeout(30000)  # 30 seconds for element operations
        page.set_default_navigation_timeout(30000)  # 30 seconds for navigation
        
        try:
            # SMART OPTIMIZATION: Block heavy/tracking resources while allowing visual structure (images/CSS)
            await setup_page_optimization(
                page, 
                block_images=False, 
                block_fonts=False, 
                block_stylesheets=False,
                block_media=True
            )

            # DOM NAVIGATION
            logger.info("  - Navigating...")
            # Use 'domcontentloaded' for more reliable loading than 'commit'
            try:
                from config.domain_profiles import get_nav_timeout
                nav_timeout = get_nav_timeout(url)
                
                response = await navigate_with_retry(
                    page, 
                    url, 
                    timeout=nav_timeout,
                    wait_until="domcontentloaded",  # More reliable than 'commit'
                    allow_ad_navigation=True  # Allow ads in picker so user can follow sponsored links
                )
            except Exception as nav_error:
                logger.warning(f"  - Navigation warning: {nav_error}, trying fallback...")
                # Fallback: try with 'commit' state (most lenient - returns as soon as response received)
                await asyncio.sleep(2)  # Brief pause before retry to avoid rate limiting
                try:
                    response = await page.goto(url, wait_until="commit", timeout=45000)
                except Exception as e:
                    logger.warning(f"  - Fallback navigation also failed: {e}")
                    response = None
            
            # Faster wait for body or specific content patterns
            try:
                await asyncio.wait_for(
                    page.wait_for_selector("main, article, .content, .results, .list, .container, body", state="attached"),
                    timeout=5.0  # Restored to 5.0 seconds for instant feel
                )
                logger.info("  - Page loaded successfully")
            except asyncio.TimeoutError:
                # Fallback to standard domload if specific selectors aren't found
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=5000)
                    logger.info("  - Page loaded (domcontentloaded fallback)")
                except:
                    logger.warning("  - Body wait timeout, continuing anyway...")
                    pass

            # TRIGGER LAZY LOADING (Optimized - faster and smarter)
            logger.info("  - Deep hydrating lazy content...")
            
            # Optimized scroll: smaller distance, faster steps, adaptive based on page height
            try:
                # Get actual page height first
                page_height = await page.evaluate("() => Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)")
                # Scroll to 80% of page height or max 5000px (whichever is smaller)
                total_scroll = min(int(page_height * 0.8), 5000)
                # Use larger steps (500px) and shorter delays (0.08s) for faster loading
                step = 500
                scroll_count = 0
                for scroll_top in range(0, total_scroll + step, step):
                    try:
                        await page.evaluate(f"window.scrollTo(0, {scroll_top})")
                        await asyncio.sleep(0.08)  # Reduced from 0.15s to 0.08s
                        scroll_count += 1
                    except Exception as scroll_err:
                        # If context destroyed during scroll, break
                        if "Execution context was destroyed" in str(scroll_err):
                            logger.warning("  - Navigation interrupted scroll, stopping...")
                            break
                        raise
            except Exception as scroll_error:
                logger.warning(f"  - Scroll error (non-critical): {scroll_error}")
            
            if force_wait:
                logger.info("  - Force wait enabled, performing thorough hydration...")
                try:
                    # Scroll back up with optimized timing
                    for scroll_top in range(total_scroll, -step, -step):
                        await page.evaluate(f"window.scrollTo(0, {scroll_top})")
                        await asyncio.sleep(0.05)  # Reduced from 0.1s
                    
                    # Keyboard interaction to trigger JS that waits for activity
                    await page.mouse.move(500, 500)
                    await page.mouse.wheel(0, 100)
                    await asyncio.sleep(0.3)  # Reduced from 0.5s
                except Exception as e:
                    logger.warning(f"  - Force wait error (non-critical): {e}")
            
            # Return to top with error handling
            try:
                await page.evaluate("window.scrollTo(0, 0)")
                await asyncio.sleep(0.2)  # Reduced from 0.4s
            except Exception as e:
                logger.warning(f"  - Scroll to top error (non-critical): {e}")
            
            # Handle Popups (JustDial, etc.) before snapshot
            try:
                await self._handle_popups(page)
            except Exception as e:
                logger.warning(f"  - Popup handling error (non-critical): {e}")
            
            # Get HTML content with error handling
            try:
                html = await page.content()
            except Exception as e:
                logger.error(f"  - Error getting page content: {e}")
                # Try once more after a short wait
                try:
                    await asyncio.sleep(1)
                    html = await page.content()
                except:
                    html = "<html><body>Error loading content</body></html>"
            
            # Bot check with longer pause
            if html and ("Checking your browser" in html or "Access Denied" in html or "Cloudflare" in html):
                logger.warning("  - Bot detection / Challenge page found, waiting longer...")
                await asyncio.sleep(3)  # Reduced from 5s
                try:
                    html = await page.content()
                except Exception as e:
                    logger.warning(f"  - Error getting content after bot check wait: {e}")

            # EMPTY / STUB DOCUMENT RECOVERY
            # Some sites (JustDial and other Akamai-fronted SPAs) answer a direct
            # document request with an empty stub like "<HTML></HTML>" (HTTP 200,
            # 14 bytes).  Rendering that produces a silently blank iframe, which
            # looks like "the website is not loading".  Detect it and try to
            # recover; if recovery fails, report it instead of returning a blank.
            blocked = False
            blocked_reason = None
            if _is_stub_document(html):
                logger.warning("  - Empty/stub document returned, attempting recovery...")
                html, blocked, blocked_reason = await self._recover_stub_page(page, url)

            # Explicit block pages ("Access Denied", CAPTCHA challenges) render
            # fine but contain no data, so flag them for the frontend too.
            if not blocked:
                block_reason = _detect_block_page(html)
                if block_reason:
                    blocked = True
                    blocked_reason = block_reason
                    logger.warning(f"  [BLOCKED] {block_reason}")

            # A client-rendered page can load perfectly and still show the site's
            # own "couldn't load data" panel when its API refuses this browser.
            if not blocked:
                try:
                    body_text = await page.evaluate("() => document.body ? document.body.innerText : ''")
                except Exception:
                    body_text = ""
                if _spa_error_state(body_text):
                    blocked = True
                    blocked_reason = (
                        "The page loaded but the site's data API returned nothing for this request "
                        "(anti-bot). Browse to the listing from the site's own search, or wait a "
                        "minute and reload."
                    )
                    logger.warning(f"  [BLOCKED] {blocked_reason}")

            if attach_failed:
                blocked_reason = (
                    "Could not start the scraping Chrome, so this page was loaded with the built-in "
                    "browser, which some sites serve an empty page to. Reload to try again."
                ) + (f" Also: {blocked_reason}" if blocked_reason else "")

            load_time = time.time() - start_time
            logger.info(f"✅ Loaded in {load_time:.2f}s")

            # FIX BUG 1: Store last page reference and run container detection.
            # The navigation router has no live page, so we detect containers here
            # while we still have the Playwright page available.
            self._last_page = page
            # Optional container detection (don't block for too long)
            try:
                from services.multi_depth_scraper.container_detector import ContainerDetector
                detector = ContainerDetector(min_siblings=3, similarity_threshold=0.6)
                # Use a timeout for detector to prevent infinite hangs
                containers = await asyncio.wait_for(detector.find_all_repeating_containers(page), timeout=3.0)
                if containers:
                    self._detected_containers[page.url] = containers
                    self._detected_containers[url] = containers
                    logger.info(f"🔍 Auto-detected {len(containers)} repeating containers on page")
                else:
                    self._detected_containers[page.url] = []
                    self._detected_containers[url] = []
            except Exception as det_err:
                logger.warning(f"  - Container auto-detection skipped or timed out: {det_err}")
            
            # Prepare HTML for visual picker
            processed_html = self._prepare_html_for_picker(html, page.url)
            
            return {
                "html": processed_html,
                "url": page.url,
                "load_time": round(load_time, 2),
                "ready_state": "blocked" if blocked else "complete",
                "status": response.status if response else 200,
                "blocked": blocked,
                "blocked_reason": blocked_reason,
                "features": {
                    "has_scripts": True,
                    "title": await page.title()
                },
                "response_headers": dict(response.headers) if response else {}
            }
        except Exception as e:
            logger.error(f"❌ Error loading {url}: {e}")
            try:
                html = await page.content()
                return {
                    "html": html,
                    "load_time": round(time.time() - start_time, 2),
                    "ready_state": "error_partial",
                    "error": str(e)
                }
            except:
                return {"html": "<html><body>Error loading page</body></html>", "success": False, "error": str(e)}
        # DO NOT CLOSE CONTEXT HERE - We keep it for instantaneous previews!
        # It will be closed on the next load_page_with_progress call or on cleanup.

    async def _recover_stub_page(self, page, url: str):
        """Try to turn an empty/stub document into real content.

        Returns (html, blocked, blocked_reason).  ``blocked`` stays False when a
        recovery step produced real content.  When every step fails the caller
        gets the last HTML plus a reason it can show to the user instead of a
        silently blank iframe.
        """
        from urllib.parse import urlparse

        html = ""

        # 1) Late hydration — some SPAs paint a moment after domcontentloaded.
        try:
            await asyncio.sleep(3)
            html = await page.content()
            if not _is_stub_document(html):
                logger.info("  ✅ Recovered: content appeared after extra wait")
                return html, False, None
        except Exception as e:
            logger.warning(f"  - Recovery (late hydration) failed: {e}")

        # 2) Warm the origin, then ask for the target again.  This has to come
        #    before the router trick below: the edge only withholds the document
        #    until the session carries its clearance cookie, and a warmed direct
        #    request returns the real page, whereas an in-app route lands on the
        #    site's own "no data" panel whenever its API is still refusing us.
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}/"
        origin_html = None
        if origin.rstrip('/') != url.rstrip('/'):
            warmed = await recover_blocked_page(page, url, origin)
            if warmed is not None:
                logger.info("  ✅ Recovered: content served after session warm-up")
                return warmed, False, None
            try:
                html = await page.content()
            except Exception:
                pass

            # 3) In-app (SPA) navigation from the home page, for sites that only
            #    ever render a route client-side.  We are already on the target
            #    URL's failed load, so go back to the origin for the router.
            try:
                await page.goto(origin, wait_until="domcontentloaded", timeout=45000)
                await asyncio.sleep(2)
                origin_html = await page.content()
            except Exception as e:
                logger.warning(f"  - Recovery (returning to origin) failed: {e}")

            spa_html, spa_reason = await self._try_spa_navigation(page, url, origin)
            if spa_html is not None:
                logger.info("  ✅ Recovered: rendered through the site's own router")
                return spa_html, False, None
            if spa_reason:
                # The route rendered but the site's data API refused this request.
                logger.warning(f"  [BLOCKED] {spa_reason}")
                try:
                    html = await page.content()
                except Exception:
                    pass
                return html, True, spa_reason

        # 5) Give the user something browsable: the site's own entry page.
        #    Sites that only render listings for in-app navigation (JustDial's
        #    nct-* category pages) can still be reached from here in Browse Mode.
        if origin_html is not None and not _is_stub_document(origin_html):
            reason = (
                f"{parsed.netloc} returned an empty page for this URL - it only serves this "
                f"listing to visitors who navigate inside the site. Loaded {parsed.netloc} "
                f"instead: search/click through to the listing you want in Browse Mode, "
                f"then hit Enable Selection."
            )
            logger.warning(f"  [BLOCKED] {reason}")
            try:
                await page.goto(origin, wait_until="domcontentloaded", timeout=45000)
                await asyncio.sleep(2)
                origin_html = await page.content()
            except Exception:
                pass
            return origin_html, True, reason

        reason = (
            f"{parsed.netloc} returned an empty document (HTTP 200 with no content). "
            f"This is usually anti-bot blocking. Try again, or capture a logged-in "
            f"session for this site first."
        )
        logger.warning(f"  [BLOCKED] {reason}")
        return html, True, reason

    async def _try_spa_navigation(self, page, url: str, origin: str):
        """Delegates to the shared recovery so live mode behaves identically."""
        return await spa_route_push(page, url, origin)

    def _prepare_html_for_picker(self, html: str, url: str) -> str:
        """
        Ultra-aggressive HTML preparation to bypass iframe security blocks.
        Redirects all internal navigation to the parent proxy and neutralizes frame-busters.
        """
        if not html:
            return html

        import json
        
        # 1. NETWORK & SECURITY: Strip blocking headers and tags
        html = re.sub(r'<meta[^>]*http-equiv=["\']Content-Security-Policy["\'][^>]*>', '', html, flags=re.IGNORECASE)
        html = re.sub(r'<meta[^>]*http-equiv=["\']X-Frame-Options["\'][^>]*>', '', html, flags=re.IGNORECASE)
        html = re.sub(r'<meta[^>]*http-equiv=["\']refresh["\'][^>]*>', '', html, flags=re.IGNORECASE)
        html = re.sub(r'<meta[^>]*name=["\']referrer["\'][^>]*>', '', html, flags=re.IGNORECASE)
        
        # 2. TARGET BREAKOUTS & LINK REWRITING (The Nuclear Option)
        # We rewrite all links and forms to use 'javascript:void(0)' to physically prevent
        # the browser from navigating. The real URL is stored in data-original-href.
        
        # Rewrite <a> tags
        def rewrite_link(match):
            attrs = match.group(1)
            # if href is already javascript or #, leave it
            if 'href="javascript:' in attrs or "href='javascript:" in attrs:
                return f'<a {attrs}>'
                
            # Extract url from href
            href_match = re.search(r'href\s*=\s*["\'](.*?)["\']', attrs)
            if href_match:
                orig_url = href_match.group(1)
                # Skip anchors
                if orig_url.startswith('#'): 
                    return f'<a {attrs}>'
                
                # Create safe attrs
                new_attrs = re.sub(r'href\s*=\s*["\'].*?["\']', 'href="javascript:void(0)"', attrs)
                # Add data-original-href
                new_attrs += f' data-original-href="{orig_url}" target="_self"'
                return f'<a {new_attrs}>'
            return f'<a {attrs}>'

        html = re.sub(r'<a\s+(.*?)>', rewrite_link, html, flags=re.IGNORECASE | re.DOTALL)
        
        # Rewrite <form> tags
        def rewrite_form(match):
            attrs = match.group(1)
            action_match = re.search(r'action\s*=\s*["\'](.*?)["\']', attrs)
            if action_match:
                orig_action = action_match.group(1)
                new_attrs = re.sub(r'action\s*=\s*["\'].*?["\']', 'action="javascript:void(0)"', attrs)
                new_attrs += f' data-original-action="{orig_action}" target="_self"'
                return f'<form {new_attrs}>'
            return f'<form {attrs} action="javascript:void(0)" target="_self">'

        html = re.sub(r'<form\s+(.*?)>', rewrite_form, html, flags=re.IGNORECASE | re.DOTALL)

        # Force all targets to self just in case we missed one
        html = re.sub(r'\starget=["\']_top["\']', ' target="_self"', html, flags=re.IGNORECASE)
        html = re.sub(r'\starget=["\']_parent["\']', ' target="_self"', html, flags=re.IGNORECASE)
        html = re.sub(r'\starget=["\']_blank["\']', ' target="_self"', html, flags=re.IGNORECASE)

        # 3. GLOBAL KEYWORD REDIRECTS (The Core Trap)
        # We replace the literal tokens 'location', 'top', and 'parent' with decoy names.
        
        # Neutralize common frame-buster logic patterns
        html = re.sub(r'if\s*\(window\.top\s*!==\s*window\.self\).*?{.*?}', 'if(false){}', html, flags=re.DOTALL | re.IGNORECASE)
        html = re.sub(r'if\s*\(self\s*!==\s*top\).*?{.*?}', 'if(false){}', html, flags=re.DOTALL | re.IGNORECASE)
        html = re.sub(r'if\s*\(top\s*!==\s*self\).*?{.*?}', 'if(false){}', html, flags=re.DOTALL | re.IGNORECASE)
        
        # Redirection Traps: Catch all variations of location access
        # SAFER REGEX: Only target property access/assignment to avoid breaking function args
        # We target specific dangerous patterns
        html = re.sub(r'(window|document|self|top|parent)\.location\s*=', 'window.__decoy_loc.href =', html)
        html = re.sub(r'(window|document|self|top|parent)\.location\.href\s*=', 'window.__decoy_loc.href =', html)
        html = re.sub(r'(window|document|self|top|parent)\.location\.replace\(', 'window.__decoy_loc.replace(', html)
        html = re.sub(r'(window|document|self|top|parent)\.location\.assign\(', 'window.__decoy_loc.assign(', html)
        
        # Catch bare 'location =' assignments (risky but necessary)
        html = re.sub(r'(?<![\w\.])location\s*=\s*', 'window.__decoy_loc.href = ', html)
        html = re.sub(r'(?<![\w\.])location\.href\s*=\s*', 'window.__decoy_loc.href = ', html)

        # Divert 'top' and 'parent' to stay within the frame
        html = re.sub(r'\b(window|self)\.top\b', 'window.self', html)
        html = re.sub(r'\b(window|self)\.parent\b', 'window.self', html)
        html = re.sub(r'(?<![\w\.])top\b', 'window.self', html)
        html = re.sub(r'(?<![\w\.])parent\b', 'window.self', html)

        # 4. ASSETS: Fix lazy loading issues
        html = re.sub(r'\sdata-src=(["\'])(.*?)\1', r' src=\1\2\1', html)
        html = re.sub(r'\sdata-srcset=(["\'])(.*?)\1', r' srcset=\1\2\1', html)
        html = html.replace('loading="lazy"', 'loading="eager"')

        # 5. Injection: Final Proxy Control Script
        safe_url = json.dumps(url)
        # We construct a fake location object that returns values from the REAL url
        # This fools the scripts into thinking they are on Justdial.com
        control_script = f"""
        <base href="{url}">
        <script>
            (function() {{
                const targetUrl = new URL({safe_url});
                
                const notifyParent = (u) => {{
                    if (!u || typeof u !== 'string' || u === "about:blank") return;
                    let absUrl = u;
                    try {{ absUrl = new URL(u, document.baseURI).href; }} catch(e) {{}}
                    if (absUrl === window.location.href) return;
                    console.log("🔗 Proxy caught redirect:", absUrl);
                    window.parent.postMessage({{ type: "NAVIGATION", url: absUrl }}, "*");
                }};

                // Define the Decoy Location object with all standard properties
                // CRUCIAL: It must return the TARGET URL properties, not "localhost"
                const decoy = {{
                    assign: function(u) {{ notifyParent(u); }},
                    replace: function(u) {{ notifyParent(u); }},
                    reload: function() {{ notifyParent(targetUrl.href); }},
                    toString: function() {{ return targetUrl.href; }},
                    valueOf: function() {{ return targetUrl.href; }},
                    // Standard properties mocked to match target
                    href: targetUrl.href,
                    protocol: targetUrl.protocol,
                    host: targetUrl.host,
                    hostname: targetUrl.hostname,
                    port: targetUrl.port,
                    pathname: targetUrl.pathname,
                    search: targetUrl.search,
                    hash: targetUrl.hash,
                    origin: targetUrl.origin
                }};
                
                // Keep setters trapping navigation
                Object.defineProperty(decoy, 'href', {{
                    get: function() {{ return targetUrl.href; }},
                    set: function(u) {{ notifyParent(u); }}
                }});

                // Expose as __decoy_loc on window
                try {{
                    Object.defineProperty(window, '__decoy_loc', {{
                        get: function() {{ return decoy; }},
                        set: function(u) {{ 
                           if (typeof u === 'string') notifyParent(u);
                           else console.warn("Complex assignment to location decoy ignored");
                         }},
                        configurable: true
                    }});
                }} catch(e) {{
                    window.__decoy_loc = decoy;
                }}
                
                // Use the same for document.location if it appears
                try {{
                    Object.defineProperty(document, '__decoy_loc', {{
                        get: function() {{ return decoy; }},
                        configurable: true
                    }});
                }} catch(e) {{ }}

                // Trap popup attempts
                window.open = function(u) {{ notifyParent(u); return null; }};

                // Neutralize intrusive UI
                window.alert = function() {{ }};
                window.confirm = function() {{ return true; }};
                window.prompt = function() {{ return null; }};
                window.onbeforeunload = null;

                // ---------------------------------------------------------
                // GLOBAL INTERACTION LISTENERS (The "Browse Mode" Handler)
                // ---------------------------------------------------------
                
                document.addEventListener('click', function(e) {{
                    let target = e.target;
                    while (target && target !== document) {{
                        if (target.tagName === 'A') {{
                            // 1. Check for rewritten link
                            const original = target.getAttribute('data-original-href');
                            if (original) {{
                                e.preventDefault();
                                e.stopPropagation();
                                notifyParent(original);
                                return;
                            }}
                            
                            // 2. Check for dynamic/standard link that wasn't rewritten
                            const href = target.getAttribute('href');
                            if (href && !href.startsWith('javascript:') && !href.startsWith('#')) {{
                                e.preventDefault();
                                e.stopPropagation();
                                notifyParent(href);
                                return;
                            }}
                        }}
                        target = target.parentElement;
                    }}
                }}, true); // Capture phase to beat other listeners

                document.addEventListener('submit', function(e) {{
                   const target = e.target;
                   const originalAction = target.getAttribute('data-original-action'); 
                   if (originalAction) {{
                       e.preventDefault();
                       e.stopPropagation();
                       notifyParent(originalAction);
                   }} else if (target.action && target.action !== "javascript:void(0)") {{
                        // Dynamic form
                       e.preventDefault();
                       e.stopPropagation();
                       notifyParent(target.action);
                   }}
                }}, true);

                // EMERGENCY WATCHER: Detect if the iframe actually navigates away
                let lastKnownUrl = window.location.href;
                setInterval(() => {{
                    try {{
                        if (window.location.href !== lastKnownUrl && !window.location.href.startsWith("about:")) {{
                            const current = window.location.href;
                            lastKnownUrl = current;
                            window.stop();
                            notifyParent(current);
                        }}
                    }} catch(e) {{
                        console.warn("🚨 Cross-origin breakout detected, triggering proxy reload");
                    }}
                }}, 250);
            }})();
        </script>
        """
        
        # Insert at top of head for maximum priority
        head_match = re.search(r'<head.*?>', html, re.IGNORECASE)
        if head_match:
            pos = head_match.end()
            html = html[:pos] + control_script + html[pos:]
        else:
            html = f'<html><head>{control_script}</head>{html}</html>'

        return html

    def _detect_data_type(self, value: str) -> str:
        if not value:
            return "empty"
        
        value = value.strip()
        
        # Email
        if re.search(r'[\w\.-]+@[\w\.-]+\.\w+', value):
            return "email"
            
        # URL
        if re.match(r'^https?://', value) or re.match(r'^www\.', value):
            return "url"
            
        # Price (Simple heuristic)
        if re.search(r'[$€£₹¥]|USD|EUR|INR', value):
            return "price"
            
        # Date (Simple heuristic)
        if re.search(r'\d{1,4}[-/]\d{1,2}[-/]\d{1,4}', value) or re.search(r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d+', value, re.I):
            return "date"
            
        # Number
        if re.match(r'^\d{1,3}(,\d{3})*(\.\d+)?$', value) or re.match(r'^\d+$', value):
            return "number"

        # Image URL
        if re.search(r'\.(jpg|jpeg|png|gif|webp|svg)(\?.*)?$', value, re.I):
            return "image"
            
        # Coordinates (Lat, Lng)
        if re.match(r'^[-+]?\d+\.\d+,\s*[-+]?\d+\.\d+$', value):
            return "coordinates"
            
        return "text"

    async def _extract_value(self, page, element, attribute: str, field_name: str = "") -> str:
        """
        Robust value extraction with smart conversions, including coordinate extraction.
        Also handles special elements like clipboard buttons and URL redirects.
        """
        try:
            # UNIFIED: Use services.base_extractor.extract_value for all data extraction.
            # This ensures coordinates_url, clipboard, and other special attributes
            # work exactly the same in preview as they do in the final scrape.
            return await extract_value(page, element, attribute, field_name)
        except Exception as e:
            logger.error(f"Error in _extract_value: {e}")
            return ""

    def _extract_coords_from_url(self, url: str) -> Optional[str]:
        """
        Extracts lat,lng from Google Maps URLs using multiple regex patterns.
        """
        if not url: return None
        
        # 1. Handle query=lat,lng
        query_match = re.search(r'query=([-+]?\d+\.\d+),([-+]?\d+\.\d+)', url)
        if query_match:
            return f"{query_match.group(1)},{query_match.group(2)}"
            
        # 2. Handle @lat,lng
        at_match = re.search(r'@([-+]?\d+\.\d+),([-+]?\d+\.\d+)', url)
        if at_match:
            return f"{at_match.group(1)},{at_match.group(2)}"
            
        # 3. Handle ll=lat,lng
        ll_match = re.search(r'll=([-+]?\d+\.\d+),([-+]?\d+\.\d+)', url)
        if ll_match:
            return f"{ll_match.group(1)},{ll_match.group(2)}"

        # 4. Handle !3d(!)lat!4d(!)lng (Internal Google Maps format)
        lat_match = re.search(r'!3d([-+]?\d+\.\d+)', url)
        lng_match = re.search(r'!4d([-+]?\d+\.\d+)', url)
        if lat_match and lng_match:
            return f"{lat_match.group(1)},{lng_match.group(2)}"
            
        return None

    async def _open_fallback_page(self, url: str, storage_state: Optional[str], purpose: str):
        """Open ``url`` when the active page cannot be reused.

        Uses the scraping Chrome's own profile whenever one can be attached:
        sites that score browsers (JustDial) answer a brand-new context with an
        empty stub document, so anything read from it comes back blank.
        Returns (page, session); close the session when done with the page.
        """
        logger.info(f"🔄 {purpose} fallback: URL mismatch or no active page. Loading {url}")
        if not MultiElementPicker._playwright:
            MultiElementPicker._playwright = await async_playwright().start()
        session = await open_scraping_session(
            MultiElementPicker._playwright, storage_state=storage_state
        )
        page = await session.new_page()
        try:
            await navigate_with_retry(page, url, wait_until="domcontentloaded")
            await asyncio.sleep(1)
            if _is_stub_document(await page.content()):
                logger.warning(f"  - {purpose} page came back empty, recovering through the site's router...")
                parsed = urlparse(url)
                await spa_route_push(page, url, f"{parsed.scheme}://{parsed.netloc}/")
        except Exception as e:
            logger.error(f"{purpose} navigation failed: {e}")
            await session.close()
            raise
        return page, session

    async def preview_extraction(self, url: str, selector: str, attribute: str, sample_size: int, storage_state: Optional[str] = None):
        """
        Previews data from a selector.
        """
        # OPTIMIZATION: Reuse active page if it matches the URL
        def normalize_url(u):
            if not u: return ""
            # Strip query, fragment, trailing slashes, and 'www.'
            u = u.split('?')[0].split('#')[0].rstrip('/')
            return u.lower().replace('://www.', '://')

        current_norm = normalize_url(url)
        active_norm = normalize_url(self._active_page.url) if hasattr(self, '_active_page') and self._active_page else ""
        
        logger.info(f"🔍 Matching: current={current_norm} vs active={active_norm}")
        
        if hasattr(self, '_active_page') and self._active_page and (current_norm == active_norm or self._active_page.url == url):
            logger.info(f"✨ Instant preview: Reusing active page for {url}")
            page = self._active_page
            session = None  # Don't close what we did not open
        else:
            page, session = await self._open_fallback_page(url, storage_state, "Preview")
        
        try:
            # Use universal element getter for both CSS and XPath support
            elements = await get_elements(page, selector)
            samples = []
            
            # Detect potential price fields from selector to trigger smart extraction
            field_hint = "Preview"
            if "price" in selector.lower() or "amount" in selector.lower() or "cost" in selector.lower():
                field_hint = "Preview Price"
                
            for el in elements[:sample_size]:
                val = await extract_value(page, el, attribute, field_name=field_hint)
                if val: 
                    samples.append(val)
            
            types = set()
            for s in samples:
                types.add(self._detect_data_type(s))
            
            return {
                "samples": samples,
                "total_count": len(elements),
                "data_types": list(types),
                "recommendations": []
            }
        finally:
            if session:
                await session.close()
    
    def _is_xpath_selector(self, selector: str) -> bool:
        """
        Detect if a selector is XPath or CSS.
        """
        if not selector:
            return False
        
        selector = selector.strip()
        
        # Clear XPath indicators
        if selector.startswith('/') or selector.startswith('('):
            return True
        if '::' in selector:
            return True
        if selector.startswith('.'):
            return False
        if selector.startswith('#'):
            return False
        if '[' in selector and not selector.startswith('//'):
            if '@' in selector:
                return True
            return False
        
        xpath_functions = ['contains(', 'text()', 'starts-with(', 'normalize-space(']
        if any(fn in selector for fn in xpath_functions):
            return True
        
        return False
    
    async def _get_elements(self, page, selector: str):
        """
        Universal element getter that handles both CSS and XPath selectors.
        """
        if not selector:
            return []
        
        selector = selector.strip()
        elements = []
        
        try:
            if self._is_xpath_selector(selector):
                locator = page.locator(f"xpath={selector}")
                count = await locator.count()
                for i in range(count):
                    try:
                        el = await locator.nth(i).element_handle(timeout=2000)
                        if el:
                            elements.append(el)
                    except:
                        pass
            else:
                elements = await page.query_selector_all(selector)
        except Exception as e:
            logger.debug(f"Element selection failed for '{selector}': {e}")
            
            # Fallback
            try:
                if self._is_xpath_selector(selector):
                    elements = await page.query_selector_all(selector)
                else:
                    locator = page.locator(f"xpath={selector}")
                    count = await locator.count()
                    for i in range(count):
                        try:
                            el = await locator.nth(i).element_handle(timeout=2000)
                            if el:
                                elements.append(el)
                        except:
                            pass
            except Exception as e2:
                logger.debug(f"Fallback selection also failed: {e2}")
        
        return elements


    async def inspect_precise_element(self, url: str, coordinates: Dict = None, selector: str = None, storage_state: Optional[str] = None):
        """
        Enhanced precise element inspection with multi-selector options and quality ratings.
        """
        # OPTIMIZATION: Reuse active page if it matches the URL
        if hasattr(self, '_active_page') and self._active_page and self._active_page.url == url:
            logger.info(f"✨ Instant Inspection: Reusing active page for {url}")
            page = self._active_page
            session = None  # Don't close what we did not open
        else:
            page, session = await self._open_fallback_page(url, storage_state, "Inspection")

        # Allow visuals for layout-dependent checking
        if session:  # Only setup for a page we opened
            await setup_page_optimization(
                page, 
                block_images=False, 
                block_fonts=False, 
                block_stylesheets=False,
                block_media=True # Block heavy stuff
            )
        
        try:
            if selector:
                el = await page.query_selector(selector)
            elif coordinates:
                # Use evaluate to find element at point
                el_handle = await page.evaluate_handle(f"document.elementFromPoint({coordinates['x']}, {coordinates['y']})")
                el = el_handle.as_element()
            else:
                return {"error": "No selector or coordinates provided"}

            if not el:
                return {"error": "Element not found"}

            tag = await el.evaluate("el => el.tagName.toLowerCase()")
            
            # Get comprehensive element info
            element_info = await page.evaluate("""(el) => {
                const rect = el.getBoundingClientRect();
                const classes = el.className ? el.className.split(' ').filter(c => c) : [];
                const attributes = {};
                Array.from(el.attributes).forEach(attr => {
                    attributes[attr.name] = attr.value;
                });
                
                return {
                    tag: el.tagName.toLowerCase(),
                    id: el.id || '',
                    classes: classes,
                    attributes: attributes,
                    text: el.textContent?.trim().substring(0, 100) || '',
                    innerHTML: el.innerHTML?.substring(0, 200) || '',
                    position: {
                        top: rect.top,
                        left: rect.left,
                        width: rect.width,
                        height: rect.height
                    },
                    parentTag: el.parentElement?.tagName.toLowerCase() || '',
                    parentClasses: el.parentElement?.className?.split(' ').filter(c => c) || [],
                    siblings: Array.from(el.parentElement?.children || []).length,
                    children: el.children.length
                };
            }""", el)

            # Generate multiple selector options with quality ratings
            selector_options = await selector_service.generate_selector_options(page, el)
            
            # Validate each selector
            validation_results = []
            for option in selector_options:
                validation = await selector_service.validate_selector(page, option.selector, option.selector_type)
                validation_results.append({
                    "selector": option.selector,
                    "selector_type": option.selector_type,
                    "stability": option.stability.value,
                    "confidence": option.confidence,
                    "description": option.description,
                    "validation": validation
                })

            # Get context elements for composite selectors
            context_elements = await page.query_selector_all(f"{element_info['parentTag']}, {element_info['tag']}")
            
            # Generate composite selectors
            composite_selectors = await selector_service._generate_composite_selectors(
                page, el, context_elements, element_info
            )

            # Combine all selector options
            all_selectors = validation_results + [
                {
                    "selector": opt.selector,
                    "selector_type": opt.selector_type,
                    "stability": opt.stability.value,
                    "confidence": opt.confidence,
                    "description": opt.description,
                    "validation": await selector_service.validate_selector(page, opt.selector, opt.selector_type)
                }
                for opt in composite_selectors
            ]

            # Sort by quality (confidence * stability weight)
            all_selectors.sort(key=lambda x: x["confidence"] * (3 if x["stability"] == "stable" else 2 if x["stability"] == "moderate" else 1), reverse=True)

            # Get suggested extraction method
            suggested_extraction = self._suggest_extraction_method(element_info)

            return {
                "element": element_info["tag"],
                "element_info": element_info,
                "best_selector": all_selectors[0]["selector"] if all_selectors else "",
                "selector_options": all_selectors,
                "parent_info": {
                    "tag": element_info["parentTag"],
                    "classes": element_info["parentClasses"],
                    "siblings": element_info["siblings"]
                },
                "attributes": element_info["attributes"],
                "suggested_extraction": suggested_extraction,
                "quality_assessment": {
                    "best_stability": all_selectors[0]["stability"] if all_selectors else "unknown",
                    "best_confidence": all_selectors[0]["confidence"] if all_selectors else 0.0,
                    "total_options": len(all_selectors),
                    "unique_match": all_selectors[0]["validation"].get("unique", False) if all_selectors else False
                }
            }
        finally:
            if session:
                await session.close()

    def _suggest_extraction_method(self, element_info: Dict) -> str:
        """Suggest the best extraction method based on element type and attributes"""
        tag = element_info.get("tag", "")
        attributes = element_info.get("attributes", {})
        
        # Image elements
        if tag == "img":
            return "src"
        
        # Link elements
        elif tag == "a":
            return "href"
        
        # Input elements
        elif tag == "input":
            input_type = attributes.get("type", "text")
            if input_type in ["text", "email", "tel"]:
                return "value"
            elif input_type == "checkbox":
                return "checked"
            else:
                return "value"
        
        # Form elements
        elif tag in ["textarea", "select"]:
            return "value"
        
        # Default to text content
        else:
            return "text"

    async def find_similar_with_preview(self, url: str, reference_selector: str, storage_state: Optional[str] = None):
        """
        Finds similar elements and detects the container pattern.
        """
        # OPTIMIZATION: Reuse active page if it matches the URL
        if hasattr(self, '_active_page') and self._active_page and self._active_page.url == url:
            logger.info(f"✨ Instant Pattern Detection: Reusing active page for {url}")
            page = self._active_page
            session = None  # Don't close what we did not open
        else:
            page, session = await self._open_fallback_page(url, storage_state, "Pattern detection")
        
        try:
            result = await page.evaluate("""(refSelector) => {
                const el = document.querySelector(refSelector);
                if (!el) return { similar: [], pattern: refSelector, container: "body" };

                // 1. Find common parent / container
                let container = el.parentElement;
                while (container && container.tagName !== 'BODY') {
                    const children = Array.from(container.children);
                    const similar = children.filter(child => {
                        // Check if child has same structure or similar class
                        if (child.tagName !== el.tagName) return false;
                        // Simple check: if at least one similar child exists, this might be a container
                        return true;
                    });
                    
                    if (similar.length > 1) break;
                    container = container.parentElement;
                }

                const containerSelector = (c) => {
                    if (c.id && !c.id.match(/[0-9]{6,}/)) return `#${c.id}`;
                    if (c.className) return `${c.tagName.toLowerCase()}.${c.className.split(' ')[0]}`;
                    return c.tagName.toLowerCase();
                };

                const elements = document.querySelectorAll(refSelector);
                const samples = Array.from(elements).slice(0, 5).map(e => e.innerText.trim());

                return {
                    similar: [refSelector], // For now just return the selector itself as the pattern
                    pattern: refSelector,
                    container: container ? containerSelector(container) : "body",
                    preview_samples: samples
                };
            }""", reference_selector)
            
            return result
        finally:
            if session:
                await session.close()

    async def process_multi_selection(self, url: str, selections: List[Dict]):
        return {"elements": selections}

    async def _handle_popups(self, page):
        """
        Closes common blocking popups.
        """
        popup_selectors = [
             "section#best_deal_div .close_btn", # JustDial Lead
             "#jcl .close_btn", # JustDial Login
             ".jdnm_close", # JustDial Name
             "div[class*='close']",
             "button[class*='close']",
             "[aria-label='Close']",
             ".modal-close",
             ".popup-close"
        ]
        
        for selector in popup_selectors:
            try:
                # Use evaluate to find and click to avoid strict visibility waits
                closed = await page.evaluate(f"""(sel) => {{
                    const el = document.querySelector(sel);
                    if (el && el.offsetParent !== null) {{
                        el.click();
                        return true;
                    }}
                    return false;
                }}""", selector)
                if closed:
                    logger.info(f"  ❌ Closed popup: {{selector}}")
                    await asyncio.sleep(0.5)
            except: pass

    async def cleanup(self):
        if MultiElementPicker._browser:
            await MultiElementPicker._browser.close()
            MultiElementPicker._browser = None
        if MultiElementPicker._playwright:
            await MultiElementPicker._playwright.stop()
            MultiElementPicker._playwright = None