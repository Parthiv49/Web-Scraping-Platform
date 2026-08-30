# Universal Web Scraping Platform

A visual, point-and-click web scraping platform with a React frontend and FastAPI + Playwright backend. Select elements visually in a live browser, preview extracted data instantly, and scrape at scale with parallel workers.

---

## Features

| Feature | Description |
|---|---|
| **Live Browser Picker** | A real browser page streamed into the UI - click, type, search, log in, then point-and-click to select elements |
| **Live Data Preview** | See extracted data instantly before committing to a full scrape |
| **Phone Auto-Reveal** | Clicks "Show Number" buttons and reads Contact Information modals |
| **WhatsApp Extraction** | Extracts WhatsApp numbers from onclick handlers, popup redirects, and wa.me links |
| **Parallel Scraping** | Up to 10 concurrent workers with per-domain throttling |
| **Auto-Pagination** | Detects and follows Next/Page links automatically |
| **Multi-Depth Scraping** | Listing → Detail page navigation with field-level depth control |
| **Navigation Recording** | Record complex click/scroll/form sequences and replay them at scale |
| **Export Formats** | JSON, CSV, Excel, XML |
| **Domain Profiles** | Per-site config (delays, workers, popup handling) |
| **Anti-Bot Handling** | Real Chrome driven over CDP plus hand-rolled stealth scripts; detects block/CAPTCHA pages |

> **Scope:** this is a working platform, not a turnkey "scrape anything" tool.
> Read [Known limitations](#known-limitations) before pointing it at an
> arbitrary site.

---

## Prerequisites

| Tool | Version | Install |
|---|---|---|
| **Python** | 3.12+ | [python.org](https://www.python.org/downloads/) |
| **uv** | latest | `powershell -c "irm https://astral.sh/uv/install.ps1 \| iex"` |
| **Node.js** | 18+ | [nodejs.org](https://nodejs.org/) |
| **Chrome** | latest | [google.com/chrome](https://www.google.com/chrome/) |

**Windows only.** Chrome discovery, the profile path and the asyncio event-loop
policy are all Windows-specific. See [Known limitations](#known-limitations).

---

## Quick Start

See [quickstart.md](quickstart.md) for the condensed version.

### 1. Backend

```powershell
cd backend

# Create venv + install dependencies
uv sync

# Install the Playwright browser
uv run python -m playwright install chromium

# Start the server
uv run python main.py
```

The API starts at **http://localhost:8001** (Swagger docs at `/docs`).

### 2. Frontend

```powershell
cd frontend

npm install
npm start
```

Opens **http://localhost:3000** in your browser.

---

## Usage

### Step-by-step workflow

1. **Enter URL** — Paste the target listing page URL
2. **Pick Elements** — Click elements in the live browser preview to select Name, Phone, WhatsApp, etc.
3. **Choose Attributes** — Select extraction type per field:
   - `text` — Visible text content
   - `href` — Link URL
   - `src` — Image / media source URL
   - `phone_reveal` — Auto-clicks "Show Number" and reads the modal/popup
   - `whatsapp_url` — Extracts WhatsApp number from buttons, onclick handlers, or popup redirects
   - `coordinates_url` — Extracts lat/lng from Google Maps links
   - `clipboard` — Captures values the page writes to the clipboard
4. **Preview** — Verify extracted data in the live preview table
5. **Configure Scrape** — Set max pages, pagination mode, export format
6. **Scrape** — Launch parallel extraction and watch results stream in real-time
7. **Export** — Download as JSON, CSV, Excel, or XML

### Live browser mode

The element picker runs a **real browser page** and streams it to the UI, rather
than showing a snapshot of the HTML. Every click, keystroke and scroll in the
picker is forwarded to that page, so the site behaves exactly as it does in an
ordinary tab:

- links, menus and buttons navigate
- search boxes, filters, logins and any other form work
- SPA/client-side routing, infinite scroll and lazy content load normally
- pop-up tabs are folded back into the same view

Toggle **Live browser (full site functionality)** in the picker toolbar (on by
default). Untick it to fall back to the older HTML-snapshot preview.

While browsing, the toolbar shows the current URL, back/forward/reload and a
depth chip once you have navigated onto a detail page — fields picked there are
recorded as depth-1 fields for multi-depth scraping.

Click **Enable Selection** to pick: hovering highlights the element under the
cursor and shows what it is, clicking opens the tag dialog. The **Widen
selection** slider walks up the DOM, so you can grab the whole result card
instead of just the text node inside it.

### API

91 routes across 6 routers. Highlights:

| Method | Endpoint | Description |
|---|---|---|
| `WS` | `/api/live` | Live browser stream: frames out, input events in |
| `POST` | `/api/analyze-url` | Detect rendering type, pagination and lazy-loading |
| `POST` | `/api/scrape` | Start a scraping job |
| `POST` | `/api/fast-scrape` | Single-pass scrape without job tracking |
| `GET` | `/api/jobs/{id}/status` | Check job progress |
| `GET` | `/api/jobs/{id}/results` | Get extracted data |
| `GET` | `/api/jobs/{id}/stream` | SSE live data stream |
| `POST` | `/api/preview-multi-element` | Preview multi-field extraction |
| `POST` | `/api/attach/launch-chrome` | Open a debuggable Chrome for attach mode |
| `POST` | `/api/auth/launch-login` | Open a browser to log into a site |
| `POST` | `/api/auth/capture-session` | Persist cookies/storage for later scrapes |

Router prefixes: `/api/navigation` (13), `/api/multi-depth` (14), `/api/v2` (9),
`/api/deep-nav` (7), `/api/workflow` (3).

Full API docs: **http://localhost:8001/docs**

---

## Project Structure

```
├── quickstart.md                 # Condensed setup guide
├── backend/
│   ├── main.py                   # FastAPI application & routes
│   ├── pyproject.toml            # Python dependencies (uv)
│   ├── config/
│   │   └── domain_profiles.py    # Per-site scraping config
│   ├── routers/                  # navigation, multi-depth, deep-nav, workflow, live view
│   ├── models/                   # Pydantic request/response models
│   └── services/
│       ├── parallel_scraper.py          # Multi-worker scraping engine
│       ├── multi_depth_engine.py        # Listing → detail orchestration
│       ├── phone_extractor.py           # Phone extraction (Show Number, modals)
│       ├── base_extractor.py            # Core value extraction (text, href, phone_reveal, ...)
│       ├── browser_manager.py           # Playwright browser pool
│       ├── browser_config.py            # Stealth, navigation, popup handling, Chrome attach
│       ├── live_browser.py              # Live page streaming + input forwarding
│       ├── rendering_detector.py        # SSR/CSR detection (raw vs rendered DOM)
│       ├── enhanced_multi_depth_preview.py  # Live preview with container detection
│       ├── selector_repair.py           # Heuristic repair of broken selectors
│       ├── export_manager.py            # JSON/CSV/Excel/XML export
│       ├── scraping_utils.py            # Shared utilities
│       ├── multi_depth_scraper/         # Self-contained v7 template engine
│       └── ...                          # Navigation recording, pagination, selectors
├── frontend/
│   ├── package.json
│   └── src/
│       ├── App.jsx               # Main 6-step wizard UI
│       └── components/
│           ├── VisualElementPicker.jsx   # Point-and-click element selector
│           ├── LiveBrowser.jsx           # Streamed browser view (frames out, input in)
│           ├── MultiDepthWizard.jsx      # Multi-depth scrape configuration
│           ├── ScrapingProgress.jsx      # Real-time progress & results
│           ├── DataPreview.jsx           # Data preview table
│           ├── NavigationTemplateManager.jsx  # Saved navigation templates
│           ├── DebugPanel.jsx            # Request/selector debugging
│           └── ExportOptions.jsx         # Export format selection
```

---

## Configuration

### Environment Variables

All optional — the platform runs with no configuration.

| Variable | Purpose |
|---|---|
| `CHROME_CDP_URL` | Attach to a Chrome elsewhere (default `http://127.0.0.1:9222`) |
| `SCRAPER_CHROME_PROFILE` | Where the scraping profile lives |
| `CHROME_PATH` | Chrome executable, if it is installed somewhere unusual |

There are **no API keys to set.** The platform performs no LLM calls; all
detection is deterministic DOM analysis.

### Domain Profiles

Edit [`backend/config/domain_profiles.py`](backend/config/domain_profiles.py) to
add per-site settings. Lookup is by hostname with `www.` stripped, falling back
to a suffix match and then to `_default`:

```python
"example.com": {
    "workers": 4,             # concurrent detail-page workers
    "delay": (1.5, 3.0),      # random delay between listing requests (seconds)
    "detail_delay": (1.0, 2.0),   # random delay between detail pages
    "scroll_steps": 6,        # lazy-load scroll passes
    "scroll_wait": 1.0,       # seconds to wait after each scroll
    "nav_timeout": 40000,     # navigation timeout (ms)
    "nav_retries": 3,
    "use_wheel_scroll": False,  # real wheel events instead of scrollTo
    "human_delay": True,        # jittered, human-like pacing
    "block_images": True,       # skip image loads for speed
    "close_popups": True,
},
```

The `_default` profile is deliberately fast (8 workers, 0.3–0.8s delay). **Lower
it before pointing the scraper at an unfamiliar site** — see
[Known limitations](#known-limitations).

### The scraping browser

There is nothing to set up. The first time the picker opens a page, the backend
starts Chrome itself as an ordinary process with the DevTools port open, on its
own profile, and drives it over CDP.

That detail matters: because Chrome is *not* launched by Playwright, it carries
none of the automation switches anti-bot systems score against, so sites that
stonewall a scripted browser serve it normally. The window is parked off-screen,
so it never steals focus or covers the app, and your everyday Chrome is
untouched — no need to close it.

The picker's status pill reads **live · Chrome** when this browser is in use and
**live** when it has fallen back to the bundled stealth browser (which happens
only if Chrome cannot be found or started).

If a site needs a login, browse to it in the picker and log in there; the
profile persists at `%LOCALAPPDATA%\Scraper\chrome-profile`, so later scrapes
reuse the session.

To attach to a Chrome you started yourself instead, launch it with
`--remote-debugging-port=9222` (closing all other Chrome windows first) before
opening the picker — the backend will use it rather than starting its own.

---

## Known limitations

Honest scope notes. The platform works well on server-rendered and
moderately dynamic listing/detail sites; these are the areas where it does not.

| Area | Status |
|---|---|
| **Tests** | None. There is no test suite, no CI. Changes to selector generation are unverified. |
| **Anti-bot** | Detects Cloudflare / Akamai / DataDome / PerimeterX block pages and reports them, but cannot solve challenges or CAPTCHAs. A hard block is a hard stop. |
| **Proxies** | [`proxy_manager.py`](backend/services/proxy_manager.py) is only wired into `browser_manager`. The parallel scraper path does not rotate proxies. |
| **Shadow DOM** | Not traversed. Content inside web components is invisible to the picker. |
| **Iframes** | Only partially handled (clipboard interception resolves a target frame; the picker does not). |
| **PDFs / documents** | Classified by URL only, never parsed. |
| **XHR/API capture** | Not implemented. Extraction is DOM-only, so JSON-backed SPAs are scraped the hard way. |
| **Persistence** | Jobs, previews and rate-limit counters live in process memory. A restart loses all jobs, and the backend cannot run with more than one worker. |
| **Error visibility** | Many failure paths are caught broadly; a failed extraction can surface as an empty column rather than an error. |
| **robots.txt** | Not fetched or honoured. Crawl delays and disallow rules are your responsibility. |
| **Platform** | Windows only (Chrome paths, `%LOCALAPPDATA%` profile, `WindowsProactorEventLoopPolicy`). |
| **Site-specific logic** | Some tuning for particular directory sites is hardcoded in the scraping services rather than living in `domain_profiles.py`. |

---

## Troubleshooting

| Issue | Fix |
|---|---|
| `uv: command not found` | Re-run the uv install script, then restart your terminal |
| `playwright install` fails | Run `uv run python -m playwright install --with-deps chromium` |
| Port 8001 already in use | `Get-Process -Id (Get-NetTCPConnection -LocalPort 8001).OwningProcess \| Stop-Process` |
| Port 3000 already in use | Kill the process or set `PORT=3001` before `npm start` |
| Phone numbers show "—" | Ensure you're using the `phone_reveal` attribute type, not `text` |
| WhatsApp all "—" | Sites using onclick-based redirects are handled automatically; check the field is set to `whatsapp_url` |
| Anti-bot detection | Make sure Chrome is installed; the platform prefers real Chrome over the bundled browser |
| Picker shows a blank page | The site returned an empty document. The picker retries through the site's own router and then falls back to its home page, explaining why in a banner |
| "Access Denied" / HTTP 403 | That IP is rate-limited. Wait a few minutes, lower `workers` in `domain_profiles.py`, and avoid re-running the same URL in a tight loop |

---

## License

Private project. All rights reserved.
