"""
Browser Configuration Module
============================
Provides browser setup functions for stealth browsing and optimization.
"""

import asyncio
import logging
import os
from typing import Optional, Dict, Any, List
from playwright.async_api import Browser, BrowserContext, Page, Playwright

logger = logging.getLogger(__name__)


async def create_stealth_browser(playwright: Playwright, headless: bool = True) -> Browser:
    """
    Create a stealth browser instance with anti-detection features.

    Launch priority:
    1. Real installed Chrome (channel="chrome") — has a genuine TLS/HTTP fingerprint
       that anti-bot systems like JustDial whitelist.  Playwright's bundled Chromium
       has a distinctive fingerprint that JustDial detects and drops the TCP connection
       before sending a single byte (causing "commit" timeouts regardless of timeout value).
    2. Bundled Chromium — used when real Chrome is not installed.
    """
    stealth_args = [
        '--disable-blink-features=AutomationControlled',
        '--disable-dev-shm-usage',
        '--no-sandbox',
        '--disable-setuid-sandbox',
        '--disable-features=IsolateOrigins,site-per-process',
        '--disable-features=HttpsUpgrades',
        '--ignore-certificate-errors',
        '--disable-background-networking',
        '--disable-client-side-phishing-detection',
        '--disable-default-apps',
        '--disable-extensions',
        '--disable-sync',
        '--metrics-recording-only',
        '--no-first-run',
        '--safebrowsing-disable-auto-update',
        '--password-store=basic',
        '--use-mock-keychain',
        '--hide-scrollbars',
        '--disable-http2',
    ]

    # Try real Chrome first — genuine TLS fingerprint bypasses anti-bot TCP blocking
    try:
        browser = await playwright.chromium.launch(
            headless=headless,
            channel="chrome",
            args=stealth_args,
        )
        logger.info("🌐 Browser: using real Chrome (channel=chrome) — best anti-bot bypass")
        return browser
    except Exception as e:
        logger.warning(
            f"Real Chrome unavailable ({e}). Falling back to bundled Chromium — "
            f"some anti-bot sites (JustDial) may block connections."
        )

    # Fallback: bundled Playwright Chromium
    browser = await playwright.chromium.launch(
        headless=headless,
        args=stealth_args,
    )
    return browser


DEFAULT_CDP_URL = os.environ.get("CHROME_CDP_URL", "http://127.0.0.1:9222")


async def connect_to_user_chrome(playwright: Playwright, cdp_url: Optional[str] = None) -> Optional[Browser]:
    """Attach to a Chrome the user started themselves, over the DevTools protocol.

    Sites that gate content behind anti-bot scoring (JustDial's listing API, for
    example) serve real data to the user's own browser but a stub to a freshly
    launched automation profile.  Attaching reuses that browser's cookies,
    clearance and login, so the scraper sees exactly what the user sees.

    Start Chrome with:
        chrome.exe --remote-debugging-port=9222 --user-data-dir="<your profile>"

    Returns None when no such Chrome is listening; the caller then falls back to
    the normal stealth browser.
    """
    target = cdp_url or DEFAULT_CDP_URL
    try:
        browser = await playwright.chromium.connect_over_cdp(target, timeout=5000)
        logger.info(f"🔗 Attached to your Chrome over CDP at {target}")
        return browser
    except Exception as e:
        logger.warning(f"Could not attach to Chrome at {target}: {e}")
        return None


def chrome_profile_dir() -> str:
    """Where the scraping browser keeps its profile.

    Deliberately outside the repo: a live Chrome profile churns hundreds of
    cache files, which would otherwise show up as repository changes.
    """
    default_profile = os.path.join(
        os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.cache"),
        "Scraper", "chrome-profile",
    )
    return os.path.abspath(os.environ.get("SCRAPER_CHROME_PROFILE", default_profile))


def find_chrome() -> Optional[str]:
    if os.environ.get("CHROME_PATH") and os.path.exists(os.environ["CHROME_PATH"]):
        return os.environ["CHROME_PATH"]
    candidates = [
        os.path.join(os.environ.get("PROGRAMFILES", r"C:\Program Files"), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
        "/usr/bin/google-chrome",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ]
    return next((c for c in candidates if c and os.path.exists(c)), None)


def cdp_is_listening(cdp_url: Optional[str] = None) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(f"{cdp_url or DEFAULT_CDP_URL}/json/version", timeout=2):
            return True
    except Exception:
        return False


def _clear_crashed_flag(profile_dir: str) -> None:
    """Tell Chrome the last session ended normally.

    The scraping Chrome gets killed rather than closed - by a crash, a reboot, or
    the app tearing it down - which leaves ``exit_type: Crashed`` in the profile.
    Chrome then starts in restore mode and aborts navigations, so every scrape
    comes back empty with a misleading network error.  Rewriting the flag before
    launch is what a clean shutdown would have done.
    """
    import json

    prefs = os.path.join(profile_dir, "Default", "Preferences")
    if not os.path.exists(prefs):
        return
    try:
        with open(prefs, encoding="utf-8") as fh:
            data = json.load(fh)
        profile = data.setdefault("profile", {})
        if profile.get("exit_type") == "Normal" and profile.get("exited_cleanly") is True:
            return
        profile["exit_type"] = "Normal"
        profile["exited_cleanly"] = True
        with open(prefs, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        logger.info("🩹 Cleared the profile's crash flag so Chrome starts normally")
    except Exception as e:
        logger.warning(f"Could not clear the Chrome crash flag: {e}")


async def launch_scraping_chrome(start_url: str = "about:blank", offscreen: bool = True) -> Dict[str, Any]:
    """Start Chrome as an ordinary process with the DevTools port open.

    This is what makes the scraper look like a normal browser: Chrome is not
    started by Playwright, so it carries none of the automation switches that
    anti-bot systems score against, yet we can still drive it over CDP. It uses
    its own profile, so the user's everyday Chrome is untouched and can stay
    open.

    ``offscreen`` parks the window outside the visible desktop - it still
    renders (so screencasting works) but never steals focus or covers the app.
    """
    import subprocess
    from urllib.parse import urlparse

    if cdp_is_listening():
        return {"success": True, "already_running": True, "cdp_url": DEFAULT_CDP_URL}

    chrome = find_chrome()
    if not chrome:
        return {"success": False, "error": "Chrome was not found. Set CHROME_PATH to its location."}

    port = urlparse(DEFAULT_CDP_URL).port or 9222
    profile_dir = chrome_profile_dir()
    os.makedirs(profile_dir, exist_ok=True)

    _clear_crashed_flag(profile_dir)

    args = [
        chrome,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=Translate",
        # A profile that was killed rather than closed comes back in crash-recovery
        # mode, where every navigation fails with ERR_ABORTED and the scraper looks
        # broken for reasons that have nothing to do with the site.
        "--hide-crash-restore-bubble",
        "--disable-session-crashed-bubble",
        "--disable-infobars",
    ]
    if offscreen:
        args += ["--window-position=-32000,-32000", "--window-size=1600,1000"]
    args.append(start_url)

    try:
        subprocess.Popen(args, close_fds=True)
    except Exception as e:
        return {"success": False, "error": f"Could not start Chrome: {e}"}

    for _ in range(30):
        await asyncio.sleep(0.5)
        if cdp_is_listening():
            logger.info(f"🚀 Started scraping Chrome on port {port} (profile: {profile_dir})")
            return {"success": True, "already_running": False, "cdp_url": DEFAULT_CDP_URL,
                    "profile_dir": profile_dir}

    return {"success": False, "error": f"Chrome started but port {port} never opened."}


async def get_scraping_browser(playwright: Playwright) -> Optional[Browser]:
    """Attach to the scraping Chrome, starting it first if it is not running."""
    browser = await connect_to_user_chrome(playwright)
    if browser:
        return browser
    result = await launch_scraping_chrome()
    if not result.get("success"):
        logger.warning(f"Auto-start of Chrome failed: {result.get('error')}")
        return None
    return await connect_to_user_chrome(playwright)


class ScrapingSession:
    """A browser context to scrape in, plus the knowledge of what we may close.

    Anti-bot edges serve real content only to a browser profile they already
    trust.  JustDial's Akamai, for example, answers a freshly created context
    with an empty stub document (HTTP 200, "<HTML></HTML>") - and that is true
    even for a new context inside the attached Chrome, because the clearance
    lives in the default profile's cookies.  So when a scraping Chrome is
    available we borrow its default context and close only the tabs we opened;
    the context and the browser belong to the user.
    """

    def __init__(self, browser: Browser, context: BrowserContext,
                 owns_browser: bool, owns_context: bool, attached: bool,
                 owns_connection: bool = False):
        self.browser = browser
        self.context = context
        self.owns_browser = owns_browser
        self.owns_context = owns_context
        self.attached = attached
        # We opened the CDP connection, so we should hand it back.  Closing an
        # attached browser only drops our own connection: Chrome keeps running
        # and other connections' tabs (the live view's, say) are untouched.
        self.owns_connection = owns_connection
        self._pages: List[Page] = []

    async def new_page(self) -> Page:
        """Open a tab, stealth-patched only when it is our own browser.

        The user's Chrome already looks human; patching it would make it look
        less like the browser the site has decided to trust.
        """
        page = await self.context.new_page()
        if not self.attached:
            await apply_page_stealth(page)
        self._pages.append(page)
        return page

    async def close_pages(self) -> None:
        """Close only the tabs we opened - used when we borrowed the context."""
        for page in self._pages:
            try:
                if not page.is_closed():
                    await page.close()
            except Exception:
                pass
        self._pages.clear()

    async def close(self) -> None:
        await self.close_pages()
        if self.owns_context:
            try:
                await self.context.close()
            except Exception:
                pass
        if self.owns_browser or self.owns_connection:
            try:
                await self.browser.close()
            except Exception:
                pass


async def open_scraping_session(
    playwright: Playwright,
    storage_state: Optional[str] = None,
    headless: bool = True,
    prefer_user_chrome: bool = True,
) -> ScrapingSession:
    """Get the best context available for loading real pages.

    Prefers the scraping Chrome's default context (starting Chrome if needed),
    because that is the only one anti-bot sites render for.  Falls back to a
    freshly launched stealth browser when no Chrome can be attached.
    """
    if prefer_user_chrome:
        try:
            browser = await get_scraping_browser(playwright)
        except Exception as e:
            logger.warning(f"Could not reach the scraping Chrome ({e}), using the built-in browser")
            browser = None
        if browser and browser.contexts:
            logger.info("🔗 Scraping in the attached Chrome's own profile (best anti-bot bypass)")
            return ScrapingSession(browser, browser.contexts[0],
                                   owns_browser=False, owns_context=False, attached=True,
                                   owns_connection=True)
        if browser:
            logger.warning("Attached Chrome has no default context, using the built-in browser")

    browser = await create_stealth_browser(playwright, headless=headless)
    context = await create_stealth_context(browser, storage_state=storage_state)
    return ScrapingSession(browser, context,
                           owns_browser=True, owns_context=True, attached=False)


async def create_stealth_context(
    browser: Browser,
    proxy: Optional[Dict[str, Any]] = None,
    timezone: Optional[str] = None,
    locale: Optional[str] = None,
    geolocation: Optional[Dict[str, float]] = None,
    storage_state: Optional[str] = None
) -> BrowserContext:
    """
    Create a stealth browser context with anti-detection features.
    
    Args:
        browser: Browser instance
        proxy: Optional proxy configuration
        timezone: Optional timezone
        locale: Optional locale
        geolocation: Optional geolocation
        storage_state: Path to a storage state file or JSON string
        
    Returns:
        BrowserContext instance
    """
    # Modern User-Agents
    # High-reputation Windows User Agent for consistency
    user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
    
    # Modern standard viewport
    viewport = {"width": 1366, "height": 768}
    
    context_args = {
        "user_agent": user_agent,
        "viewport": viewport,
        "locale": locale or "en-IN",
        "timezone_id": timezone or "Asia/Kolkata",
        "permissions": ["geolocation", "notifications"],
        "geolocation": geolocation or {"latitude": 19.0760, "longitude": 72.8777},
        "extra_http_headers": {
            "Accept-Language": "en-IN,en-US;q=0.9,en;q=0.8",
            "Upgrade-Insecure-Requests": "1"
        },
        "device_scale_factor": 1,
        "is_mobile": False,
        "has_touch": False,
        "java_script_enabled": True
    }
    
    if proxy:
        context_args["proxy"] = proxy
    if storage_state:
        # If it's a string that looks like JSON, parse it
        if isinstance(storage_state, str) and (storage_state.strip().startswith('{') or storage_state.strip().startswith('[')):
            try:
                import json
                storage_state = json.loads(storage_state)
            except:
                pass
        context_args["storage_state"] = storage_state
    
    context = await browser.new_context(**context_args)
    
    # Add battle-tested stealth scripts
    await context.add_init_script("""
        (function() {
            const originalToString = Function.prototype.toString;
            const mockMap = new Map();

            const makeNative = (fn, name) => {
                mockMap.set(fn, `function ${name}() { [native code] }`);
                return fn;
            };

            const mockGetter = (obj, prop, value, nativeName) => {
                const getter = makeNative(() => value, `get ${nativeName || prop}`);
                Object.defineProperty(obj, prop, {
                    get: getter,
                    configurable: true
                });
            };

            // 1. Primary Identity
            mockGetter(navigator, 'webdriver', false);
            mockGetter(navigator, 'platform', 'Win32');
            mockGetter(navigator, 'vendor', 'Google Inc.');
            mockGetter(navigator, 'languages', ['en-IN', 'en-US', 'en']);
            mockGetter(navigator, 'hardwareConcurrency', 8);
            mockGetter(navigator, 'deviceMemory', 8);

            // 2. Plugins Mock (High Fidelity)
            const pluginData = [
                { name: 'Chrome PDF Viewer', filename: 'internal-pdf-viewer', description: 'Portable Document Format' },
                { name: 'Chrome PDF Plugin', filename: 'internal-pdf-viewer', description: 'Portable Document Format' }
            ];
            const plugins = pluginData.map(p => {
                const plugin = Object.create(Plugin.prototype);
                Object.assign(plugin, p);
                return plugin;
            });
            plugins.item = makeNative((i) => plugins[i], 'item');
            plugins.namedItem = makeNative((n) => plugins.find(x => x.name === n), 'namedItem');
            plugins.refresh = makeNative(() => {}, 'refresh');
            plugins.__proto__ = PluginArray.prototype;
            
            Object.defineProperty(navigator, 'plugins', {
                get: makeNative(() => plugins, 'get plugins'),
                configurable: true
            });

            // 3. WebGL Fidelity
            const getParameterBase = WebGLRenderingContext.prototype.getParameter;
            WebGLRenderingContext.prototype.getParameter = makeNative(function(parameter) {
                if (parameter === 37445) return 'Google Inc. (Intel)';
                if (parameter === 37446) return 'ANGLE (Intel, Intel(R) UHD Graphics 620 Direct3D11 vs_5_0 ps_5_0)';
                return getParameterBase.apply(this, arguments);
            }, 'getParameter');

            // 4. Global Function Mimicry
            Function.prototype.toString = function() {
                if (mockMap.has(this)) return mockMap.get(this);
                return originalToString.apply(this, arguments);
            };

            // 5. Chrome Object
            window.chrome = {
                runtime: {},
                app: {},
                csi: makeNative(() => {}, 'csi'),
                loadTimes: makeNative(() => {}, 'loadTimes')
            };

            // 6. Interaction Traps
            window.console.debug = makeNative(() => {}, 'debug');
        })();
    """)
    
    return context


async def apply_page_stealth(page: Page) -> None:
    """
    Apply high-fidelity stealth measures to a page.
    """
    await page.add_init_script("""
        (function() {
            const originalToString = Function.prototype.toString;
            const mockMap = new Map();

            const makeNative = (fn, name) => {
                mockMap.set(fn, `function ${name}() { [native code] }`);
                return fn;
            };

            const mockGetter = (obj, prop, value, nativeName) => {
                const getter = makeNative(() => value, `get ${nativeName || prop}`);
                Object.defineProperty(obj, prop, {
                    get: getter,
                    configurable: true
                });
            };

            mockGetter(navigator, 'webdriver', false);
            mockGetter(navigator, 'platform', 'Win32');
            mockGetter(navigator, 'vendor', 'Google Inc.');
            mockGetter(navigator, 'languages', ['en-IN', 'en-US', 'en']);
            mockGetter(navigator, 'hardwareConcurrency', 8);
            mockGetter(navigator, 'deviceMemory', 8);

            const pluginData = [
                { name: 'Chrome PDF Viewer', filename: 'internal-pdf-viewer', description: 'Portable Document Format' },
                { name: 'Chrome PDF Plugin', filename: 'internal-pdf-viewer', description: 'Portable Document Format' }
            ];
            const plugins = pluginData.map(p => {
                const plugin = Object.create(Plugin.prototype);
                Object.assign(plugin, p);
                return plugin;
            });
            plugins.item = makeNative((i) => plugins[i], 'item');
            plugins.namedItem = makeNative((n) => plugins.find(x => x.name === n), 'namedItem');
            plugins.refresh = makeNative(() => {}, 'refresh');
            plugins.__proto__ = PluginArray.prototype;
            
            Object.defineProperty(navigator, 'plugins', {
                get: makeNative(() => plugins, 'get plugins'),
                configurable: true
            });

            Function.prototype.toString = function() {
                if (mockMap.has(this)) return mockMap.get(this);
                return originalToString.apply(this, arguments);
            };

            window.chrome = {
                runtime: {},
                app: {},
                csi: makeNative(() => {}, 'csi'),
                loadTimes: makeNative(() => {}, 'loadTimes')
            };
        })();
    """)


async def setup_page_optimization(
    page: Page,
    block_images: bool = True,
    block_fonts: bool = True,
    block_stylesheets: bool = False,
    block_media: bool = True
) -> None:
    """
    Setup page resource blocking for faster loading.
    
    Args:
        page: Playwright Page instance
        block_images: Block images
        block_fonts: Block fonts
        block_stylesheets: Block stylesheets
        block_media: Block media (audio/video)
    """
    async def handle_route(route):
        resource_type = route.request.resource_type
        
        if block_images and resource_type == "image":
            await route.abort()
        elif block_fonts and resource_type == "font":
            await route.abort()
        elif block_stylesheets and resource_type == "stylesheet":
            await route.abort()
        elif block_media and resource_type in ["media", "websocket"]:
            await route.abort()
        else:
            await route.continue_()
    
    await page.route("**/*", handle_route)


async def navigate_with_retry(
    page: Page,
    url: str,
    wait_until: str = "commit",
    timeout: int = 25000,
    max_retries: int = 3,
    **kwargs  # Accept extra keyword args without breaking
) -> None:
    """
    Navigate to URL with robust retry logic and human-like behavior.
    """
    import random

    # For JustDial (and similar anti-bot sites) force 'commit' wait strategy so we
    # return as soon as the server responds — do NOT override the caller-supplied
    # timeout though; domain_profiles.py already sets it to 60 000 ms which is what
    # we need.  The old code was clobbering the timeout with 25 000 ms, causing
    # consistent timeouts even though the profile asked for 60 s.
    is_justdial = "justdial.com" in url.lower()
    if is_justdial:
        wait_until = "commit"
        # Only bump the timeout up — never down.  If the caller already passed a
        # larger value (e.g. 60 000 from domain_profiles) we keep it.
        timeout = max(timeout, 60000)

    # Human-like pre-navigation jitter (shorter for already-authenticated sessions)
    pre_delay = random.uniform(0.3, 1.2)
    await asyncio.sleep(pre_delay)

    # Escalating timeout strategy across retries:
    # attempt 0 → caller-supplied timeout
    # attempt 1 → max(caller, 60 000)
    # attempt 2 → max(caller, 90 000)
    timeout_strategies = [timeout, max(timeout, 60000), max(timeout, 90000)]
    # wait_until stays fixed as 'commit' for justdial; for other sites keep the
    # caller value on first attempt then fall back to 'commit' which is most lenient.
    wait_strategies = [wait_until, "commit", "commit"]

    for attempt in range(max_retries):
        current_wait = wait_strategies[min(attempt, len(wait_strategies) - 1)]
        current_timeout = timeout_strategies[min(attempt, len(timeout_strategies) - 1)]

        try:
            logger.info(f"  - Navigating to {url[:60]}... (Attempt {attempt+1}, wait={current_wait}, timeout={current_timeout}ms)")

            # Add a Referer on retries to look more organic
            if attempt > 0 and is_justdial:
                try:
                    await page.set_extra_http_headers({"Referer": "https://www.google.com/search?q=justdial+india"})
                except Exception:
                    pass

            await page.goto(url, wait_until=current_wait, timeout=current_timeout)

            # Human-like interaction after navigation
            try:
                await page.mouse.move(random.randint(100, 800), random.randint(100, 800))
                # Give JS-heavy sites a moment to stabilise after the commit signal
                if current_wait == "commit":
                    await asyncio.sleep(2)
            except Exception:
                pass

            # Best-effort wait for network to settle (non-fatal)
            try:
                await page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass

            return  # SUCCESS

        except Exception as e:
            error_str = str(e).lower()

            if attempt == max_retries - 1:
                logger.error(f"  ❌ All navigation attempts failed for {url}: {e}")
                raise

            logger.warning(f"Navigation attempt {attempt + 1} failed: {e}, retrying...")

            # Shorter backoff — the main fix is the timeout, not waiting forever
            backoff = 2 + attempt * 3
            if "forbidden" in error_str or "403" in error_str:
                logger.warning("  ⚠️ 403 Forbidden detected. Cooling down...")
                backoff = 6 + attempt * 4

            await asyncio.sleep(backoff)


async def handle_popups(page: Page) -> None:
    """
    Handle popups and dialogs automatically.
    
    Args:
        page: Playwright Page instance
    """
    page.on("dialog", lambda dialog: dialog.accept())

    # Close popups this page opens.  This must be page-scoped: the context-level
    # "page" event fires for every tab opened anywhere in the context, so when
    # workers share a context - as they do when scraping runs in the trusted
    # profile - one worker's handler would close every other worker's page as
    # soon as it was created.
    page.on("popup", lambda popup: asyncio.create_task(popup.close()))

async def close_overlays(page: Page) -> None:
    """
    Search for and click common overlay close buttons (deals, login prompts, city pickers).
    """
    selectors = [
        'button[aria-label*="close" i]', 'button[aria-label*="dismiss" i]',
        '[data-dismiss="modal"]', '.modal .close', '.popup .close',
        '[class*="close-btn"]', 'button:has-text("Accept")',
        'button:has-text("Got it")', 'button:has-text("OK")',
        'button:has-text("No thanks")', 'button:has-text("Not now")',
        '.jd-overlay-close', '[class*="modal-close"]',
        '.modal-header .close', '.modal-footer button'
    ]
    for sel in selectors:
        try:
            el = await page.query_selector(sel)
            if el and await el.is_visible():
                await el.click(timeout=1000)
                await asyncio.sleep(0.3)
        except Exception:
            continue