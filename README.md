# Universal Web Scraping Platform

A visual, point-and-click web scraping platform with a React frontend and FastAPI + Playwright backend. Select elements visually in a live browser, preview extracted data instantly, and scrape at scale with parallel workers.

---

## Features

| Feature | Description |
|---|---|
| **Visual Element Picker** | Point-and-click element selection inside a real browser |
| **Live Data Preview** | See extracted data instantly before committing to a full scrape |
| **Phone Auto-Reveal** | Clicks "Show Number" buttons and reads Contact Information modals (JustDial, etc.) |
| **WhatsApp Extraction** | Extracts WhatsApp numbers from onclick handlers, popup redirects, and wa.me links |
| **Parallel Scraping** | Up to 10 concurrent workers with smart rate-limiting per domain |
| **Auto-Pagination** | Detects and follows Next/Page links automatically |
| **Multi-Depth Scraping** | Listing → Detail page navigation with field-level depth control |
| **Navigation Recording** | Record complex click/scroll/form sequences and replay them at scale |
| **Export Formats** | JSON, CSV, Excel |
| **Domain Profiles** | Per-site config (delays, workers, popup handling) for sites like JustDial |
| **Anti-Bot Bypass** | Stealth Playwright with real Chrome channel, cookie persistence |

---

## Prerequisites

| Tool | Version | Install |
|---|---|---|
| **Python** | 3.12+ | [python.org](https://www.python.org/downloads/) |
| **uv** | latest | `powershell -c "irm https://astral.sh/uv/install.ps1 \| iex"` |
| **Node.js** | 18+ | [nodejs.org](https://nodejs.org/) |
| **Chrome** | latest | [google.com/chrome](https://www.google.com/chrome/) |

---

## Quick Start

### One-command setup (Windows PowerShell)

```powershell
.\quickstart.ps1
```

This installs all dependencies, sets up Playwright, and launches both backend and frontend.

### Manual setup

#### 1. Backend

```powershell
cd backend

# Create virtual environment and install dependencies
uv venv
uv sync

# Install Playwright Chromium
.\.venv\Scripts\python.exe -m playwright install chromium

# Start the server
uv run python main.py
```

The API starts at **http://localhost:8001** (Swagger docs at `/docs`).

#### 2. Frontend

```powershell
cd frontend

npm install
npm start
```

Opens **http://localhost:3000** in your browser.

---

## Usage

### Step-by-step workflow

1. **Enter URL** — Paste the target website URL (e.g., a JustDial listing page)
2. **Pick Elements** — Click elements in the live browser preview to select Name, Phone, WhatsApp, etc.
3. **Choose Attributes** — Select extraction type per field:
   - `text` — Visible text content
   - `href` — Link URL
   - `phone_reveal` — Auto-clicks "Show Number" and reads the modal/popup
   - `whatsapp_url` — Extracts WhatsApp number from buttons, onclick handlers, or popup redirects
   - `coordinates_url` — Extracts lat/lng from Google Maps links
4. **Preview** — Verify extracted data in the live preview table
5. **Configure Scrape** — Set max pages, pagination mode, export format
6. **Scrape** — Launch parallel extraction and watch results stream in real-time
7. **Export** — Download as JSON, CSV, or Excel

### API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/api/scrape` | Start a scraping job |
| `GET` | `/api/jobs/{id}/status` | Check job progress |
| `GET` | `/api/jobs/{id}/results` | Get extracted data |
| `GET` | `/api/jobs/{id}/stream` | SSE live data stream |
| `POST` | `/api/preview-element-data` | Preview single element extraction |
| `POST` | `/api/preview-multi-element` | Preview multi-field extraction |
| `POST` | `/api/navigation/record-fields` | Record field selections |

Full API docs: **http://localhost:8001/docs**

---

## Project Structure

```
├── quickstart.ps1                # One-command setup & launch
├── backend/
│   ├── main.py                   # FastAPI application & routes
│   ├── pyproject.toml            # Python dependencies (uv)
│   ├── config/
│   │   └── domain_profiles.py    # Per-site scraping config
│   └── services/
│       ├── parallel_scraper.py          # Multi-worker scraping engine
│       ├── phone_extractor.py           # Unified phone extraction (Show Number, modals)
│       ├── base_extractor.py            # Core value extraction (text, href, phone_reveal, etc.)
│       ├── browser_manager.py           # Playwright browser pool
│       ├── browser_config.py            # Stealth, navigation, popup handling
│       ├── enhanced_multi_depth_preview.py  # Live preview with container detection
│       ├── export_manager.py            # JSON/CSV/Excel export
│       ├── scraping_utils.py            # Shared utilities
│       └── ...                          # Navigation recording, pagination, selectors
├── frontend/
│   ├── package.json
│   └── src/
│       ├── App.jsx               # Main 6-step wizard UI
│       └── components/
│           ├── VisualElementPicker.jsx   # Point-and-click element selector
│           ├── MultiDepthWizard.jsx      # Multi-depth scrape configuration
│           ├── ScrapingProgress.jsx      # Real-time progress & results
│           ├── DataPreview.jsx           # Data preview table
│           └── ExportOptions.jsx         # Export format selection
```

---

## Configuration

### Environment Variables

Create `backend/.env` (optional):

```env
# AI features (optional)
OPENAI_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...

# Server
HOST=127.0.0.1
PORT=8001
```

### Domain Profiles

Edit `backend/config/domain_profiles.py` to add per-site settings:

```python
"justdial.com": {
    "workers": 5,
    "delay_min": 0.5,
    "delay_max": 1.5,
    "close_popups": True,
    "nav_timeout": 60000,
    "wait_until": "commit",
}
```

---

## Troubleshooting

| Issue | Fix |
|---|---|
| `playwright install` fails | Run `.\.venv\Scripts\python.exe -m playwright install --with-deps chromium` |
| Port 8001 already in use | Kill the process: `Get-Process -Id (Get-NetTCPConnection -LocalPort 8001).OwningProcess \| Stop-Process` |
| Port 3000 already in use | Kill the process or set `PORT=3001` before `npm start` |
| Phone numbers show "—" | Ensure you're using `phone_reveal` attribute type, not `text` |
| WhatsApp all "—" | JustDial uses onclick-based redirects; the extractor handles this automatically |
| Anti-bot detection | Make sure Chrome is installed; the platform uses real Chrome channel |

---

## License

Private project. All rights reserved.
