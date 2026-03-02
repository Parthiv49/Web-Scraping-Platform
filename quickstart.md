# Quick Start Guide

## Prerequisites

- **Python 3.12+** — [python.org/downloads](https://www.python.org/downloads/)
- **uv** — [docs.astral.sh/uv](https://docs.astral.sh/uv/)
- **Node.js 18+** — [nodejs.org](https://nodejs.org/)
- **Google Chrome** (latest)

### Install uv

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

---

## Setup

### 1. Backend

```powershell
cd backend

# Create venv + install all dependencies in one shot
uv sync

# Install Playwright browser
uv run python -m playwright install chromium
```

### 2. Frontend

```powershell
cd frontend
npm install
```

---

## Run

Open **two terminals**:

**Terminal 1 — Backend** (http://localhost:8001)

```powershell
cd backend
uv run python main.py
```

**Terminal 2 — Frontend** (http://localhost:3000)

```powershell
cd frontend
npm start
```

Open **http://localhost:3000** in your browser.

---

## Verify

| Service | URL |
|---|---|
| Frontend | http://localhost:3000 |
| Backend API | http://localhost:8001 |
| Swagger Docs | http://localhost:8001/docs |

---

## Common Commands

```powershell
# Add a new Python dependency
cd backend
uv add <package-name>

# Update all dependencies
uv sync --upgrade

# Run a one-off script
uv run python -c "print('hello')"

# Reinstall Playwright browsers
uv run python -m playwright install --with-deps chromium
```

---

## Troubleshooting

| Problem | Solution |
|---|---|
| `uv: command not found` | Re-run the uv install script above, then restart your terminal |
| `uv sync` fails | Ensure Python 3.12+ is on your PATH: `python --version` |
| Playwright errors | Run `uv run python -m playwright install --with-deps chromium` |
| Port 8001 in use | `Get-Process -Id (Get-NetTCPConnection -LocalPort 8001).OwningProcess \| Stop-Process` |
| Port 3000 in use | `Get-Process -Id (Get-NetTCPConnection -LocalPort 3000).OwningProcess \| Stop-Process` |
