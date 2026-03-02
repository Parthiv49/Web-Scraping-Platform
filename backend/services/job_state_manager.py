"""
Job State Persistence Manager
================================
Persists scraping job progress to disk so jobs can resume
after crash or timeout.

State is saved to: job_state/{job_id}.json
Loaded on startup + during scraping for resume support.
"""

import json
import logging
import os
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger(__name__)

# State directory — relative to backend root
_STATE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "job_state")


def _ensure_dir() -> None:
    os.makedirs(_STATE_DIR, exist_ok=True)


def _state_path(job_id: str) -> str:
    return os.path.join(_STATE_DIR, f"{job_id}.json")


# ── Job State Model ───────────────────────────────────────────────────────────

@dataclass
class JobState:
    job_id: str
    url: str
    fields: List[Dict]
    max_items: int
    max_pages: int

    # Runtime progress (updated as scraping proceeds)
    current_page: int = 1
    items_scraped: int = 0
    visited_urls: List[str] = field(default_factory=list)
    data: List[Dict] = field(default_factory=list)

    # Pagination config (locked after first page)
    pagination_config: Optional[Dict] = None

    # Container config (locked after first detection)
    container_selector: Optional[str] = None
    link_selector: Optional[str] = None

    # Status
    status: str = "running"   # running | completed | failed | stopped
    started_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    error: Optional[str] = None

    def to_dict(self) -> Dict:
        d = asdict(self)
        d["visited_urls"] = list(self.visited_urls)
        return d

    @staticmethod
    def from_dict(d: Dict) -> "JobState":
        js = JobState(
            job_id=d["job_id"],
            url=d["url"],
            fields=d.get("fields", []),
            max_items=d.get("max_items", 0),
            max_pages=d.get("max_pages", 20),
        )
        js.current_page = d.get("current_page", 1)
        js.items_scraped = d.get("items_scraped", 0)
        js.visited_urls = d.get("visited_urls", [])
        js.data = d.get("data", [])
        js.pagination_config = d.get("pagination_config")
        js.container_selector = d.get("container_selector")
        js.link_selector = d.get("link_selector")
        js.status = d.get("status", "running")
        js.started_at = d.get("started_at", time.time())
        js.updated_at = d.get("updated_at", time.time())
        js.error = d.get("error")
        return js


# ── Public API ────────────────────────────────────────────────────────────────

class JobStateManager:
    """
    Thread-safe (asyncio-safe) manager for persisting scraping job state.
    """

    def save(self, state: JobState) -> None:
        """Persist job state to disk (synchronous, fast)."""
        _ensure_dir()
        state.updated_at = time.time()
        path = _state_path(state.job_id)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(state.to_dict(), f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning(f"Failed to save job state {state.job_id}: {e}")

    def load(self, job_id: str) -> Optional[JobState]:
        """Load job state from disk. Returns None if not found."""
        path = _state_path(job_id)
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
            return JobState.from_dict(d)
        except Exception as e:
            logger.warning(f"Failed to load job state {job_id}: {e}")
            return None

    def exists(self, job_id: str) -> bool:
        return os.path.exists(_state_path(job_id))

    def delete(self, job_id: str) -> None:
        path = _state_path(job_id)
        if os.path.exists(path):
            try:
                os.remove(path)
            except Exception:
                pass

    def update_progress(
        self,
        state: JobState,
        *,
        current_page: Optional[int] = None,
        new_items: Optional[List[Dict]] = None,
        visited_url: Optional[str] = None,
        status: Optional[str] = None,
        error: Optional[str] = None,
        pagination_config: Optional[Dict] = None,
        container_selector: Optional[str] = None,
        link_selector: Optional[str] = None,
    ) -> None:
        """Update state fields and persist immediately."""
        if current_page is not None:
            state.current_page = current_page
        if new_items:
            state.data.extend(new_items)
            state.items_scraped = len(state.data)
        if visited_url:
            if visited_url not in state.visited_urls:
                state.visited_urls.append(visited_url)
        if status:
            state.status = status
        if error:
            state.error = error
        if pagination_config and not state.pagination_config:
            state.pagination_config = pagination_config
        if container_selector and not state.container_selector:
            state.container_selector = container_selector
        if link_selector and not state.link_selector:
            state.link_selector = link_selector
        self.save(state)

    def list_resumable(self) -> List[str]:
        """Return job IDs that can be resumed (status=failed or running)."""
        _ensure_dir()
        resumable = []
        for fname in os.listdir(_STATE_DIR):
            if fname.endswith(".json"):
                job_id = fname[:-5]
                state = self.load(job_id)
                if state and state.status in ("running", "failed"):
                    resumable.append(job_id)
        return resumable

    def cleanup_old(self, max_age_hours: int = 24) -> None:
        """Delete state files older than max_age_hours."""
        _ensure_dir()
        cutoff = time.time() - max_age_hours * 3600
        for fname in os.listdir(_STATE_DIR):
            if fname.endswith(".json"):
                path = os.path.join(_STATE_DIR, fname)
                if os.path.getmtime(path) < cutoff:
                    try:
                        os.remove(path)
                    except Exception:
                        pass


# Singleton
job_state_manager = JobStateManager()
