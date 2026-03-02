"""
Domain Profiles Configuration
================================
Per-domain throttling, concurrency, and behavior rules.
Anti-bot profiles for known aggressive sites.
"""

from typing import Dict, Any, Optional, Tuple
from urllib.parse import urlparse


# ── Domain profile registry ──────────────────────────────────────────────────

DOMAIN_PROFILES: Dict[str, Dict[str, Any]] = {
    "justdial.com": {
        "workers": 5,
        "delay": (0.5, 1.5),           # Reduced from (2.0, 4.0)
        "detail_delay": (0.3, 1.0),    # Reduced from (1.0, 2.5)
        "scroll_steps": 3,             # Reduced from 4
        "scroll_wait": 0.4,            # Reduced from 0.6
        "nav_timeout": 60000,
        "nav_retries": 3,
        "use_wheel_scroll": True,
        "human_delay": True,
        "block_images": False,
        "close_popups": True,
    },
    "99acres.com": {
        "workers": 4,
        "delay": (1.5, 3.0),
        "detail_delay": (1.0, 2.0),
        "scroll_steps": 6,
        "scroll_wait": 1.0,
        "nav_timeout": 40000,
        "nav_retries": 3,
        "use_wheel_scroll": False,
        "human_delay": True,
        "block_images": True,
        "close_popups": True,
    },
    "magicbricks.com": {
        "workers": 4,
        "delay": (1.2, 2.5),
        "detail_delay": (0.8, 1.5),
        "scroll_steps": 5,
        "scroll_wait": 0.8,
        "nav_timeout": 35000,
        "nav_retries": 2,
        "use_wheel_scroll": False,
        "human_delay": True,
        "block_images": True,
        "close_popups": True,
    },
    "amazon.in": {
        "workers": 3,
        "delay": (1.5, 3.0),
        "detail_delay": (1.0, 2.0),
        "scroll_steps": 4,
        "scroll_wait": 0.5,
        "nav_timeout": 40000,
        "nav_retries": 3,
        "use_wheel_scroll": False,
        "human_delay": True,
        "block_images": True,
        "close_popups": True,
    },
    "amazon.com": {
        "workers": 3,
        "delay": (1.5, 3.0),
        "detail_delay": (1.0, 2.0),
        "scroll_steps": 4,
        "scroll_wait": 0.5,
        "nav_timeout": 40000,
        "nav_retries": 3,
        "use_wheel_scroll": False,
        "human_delay": True,
        "block_images": True,
        "close_popups": True,
    },
    "linkedin.com": {
        "workers": 2,
        "delay": (3.0, 6.0),
        "detail_delay": (2.0, 4.0),
        "scroll_steps": 6,
        "scroll_wait": 1.0,
        "nav_timeout": 45000,
        "nav_retries": 2,
        "use_wheel_scroll": True,
        "human_delay": True,
        "block_images": False,
        "close_popups": True,
    },
    "flipkart.com": {
        "workers": 5,
        "delay": (0.8, 2.0),
        "detail_delay": (0.5, 1.5),
        "scroll_steps": 5,
        "scroll_wait": 0.8,
        "nav_timeout": 35000,
        "nav_retries": 2,
        "use_wheel_scroll": False,
        "human_delay": False,
        "block_images": True,
        "close_popups": True,
    },
    # Default fallback (applied when no domain matches)
    "_default": {
        "workers": 8,
        "delay": (0.3, 0.8),
        "detail_delay": (0.2, 0.5),
        "scroll_steps": 3,
        "scroll_wait": 0.3,
        "nav_timeout": 25000,
        "nav_retries": 2,
        "use_wheel_scroll": False,
        "human_delay": False,
        "block_images": True,
        "close_popups": True,
    },
}


# ── Public API ────────────────────────────────────────────────────────────────

def get_domain_profile(url: str) -> Dict[str, Any]:
    """
    Return the domain profile for a given URL.
    Falls back to _default if no profile matches.
    """
    try:
        hostname = urlparse(url).hostname or ""
        # Strip www. prefix
        if hostname.startswith("www."):
            hostname = hostname[4:]

        # Exact match first
        if hostname in DOMAIN_PROFILES:
            return DOMAIN_PROFILES[hostname]

        # Suffix match (e.g. "sub.justdial.com" → "justdial.com")
        for domain, profile in DOMAIN_PROFILES.items():
            if domain == "_default":
                continue
            if hostname.endswith(f".{domain}") or hostname == domain:
                return profile

    except Exception:
        pass

    return DOMAIN_PROFILES["_default"]


def get_workers(url: str) -> int:
    return get_domain_profile(url)["workers"]


def get_page_delay(url: str) -> Tuple[float, float]:
    return tuple(get_domain_profile(url)["delay"])


def get_detail_delay(url: str) -> Tuple[float, float]:
    return tuple(get_domain_profile(url)["detail_delay"])


def get_scroll_steps(url: str) -> int:
    return get_domain_profile(url)["scroll_steps"]


def get_scroll_wait(url: str) -> float:
    return get_domain_profile(url)["scroll_wait"]


def get_nav_timeout(url: str) -> int:
    return get_domain_profile(url)["nav_timeout"]


def get_nav_retries(url: str) -> int:
    return get_domain_profile(url)["nav_retries"]


def uses_wheel_scroll(url: str) -> bool:
    return get_domain_profile(url)["use_wheel_scroll"]


def uses_human_delay(url: str) -> bool:
    return get_domain_profile(url)["human_delay"]
