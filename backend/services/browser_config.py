"""
Browser Configuration Module
============================
Provides browser setup functions for stealth browsing and optimization.
"""

import asyncio
import logging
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
    
    # Handle new pages (popups)
    def handle_new_page(new_page):
        asyncio.create_task(new_page.close())
    
    page.context.on("page", handle_new_page)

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