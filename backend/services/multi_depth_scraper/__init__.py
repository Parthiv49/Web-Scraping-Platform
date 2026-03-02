"""
Universal Multi-Depth Scraping Engine (v7)
==========================================

A deterministic, production-ready scraping engine that converts
user navigation into replayable templates.

v7 adds:
  - NavigationStateTree   : reusable node tree instead of click trail
  - PageTypeDetector      : automatic LIST / DETAIL classification
  - PathGeneralizer       : one click → loop over all items (Golden Rule)
  - RecursiveReplayEngine : depth-first replay of PathTemplate
  - NavigationPathEngine  : unified high-level orchestrator

NO AI. NO DATABASE. Pure Playwright + DOM analysis.
"""

# ── Legacy v6 API (unchanged, bug-fixed) ────────────────────────────────────
from .engine import UniversalScrapingEngine, quick_scrape
from .models import (
    NavigationTemplate,
    RecordedAction,
    ExtractRule,
    PaginationConfig,
    ScrapedRecord,
    ActionType,
    PaginationType,
    CrawlProgress,
)
from .recorder import NavigationRecorder
from .container_detector import ContainerDetector
from .template_builder import TemplateBuilder
from .extractor import ExtractionEngine
from .pagination import PaginationDetector
from .crawler import ReplayCrawler

# ── v7 new modules ───────────────────────────────────────────────────────────
from .navigation_state_tree import NavigationStateTree, NavigationNode, PageType
from .page_type_detector import PageTypeDetector
from .path_generalizer import PathGeneralizer, PathTemplate, PathLevel
from .recursive_replay_engine import RecursiveReplayEngine
from .navigation_path_engine import NavigationPathEngine

__version__ = "7.0.0"

__all__ = [
    # ── v7 high-level orchestrator (recommended) ──
    "NavigationPathEngine",

    # ── v7 new modules ──
    "NavigationStateTree",
    "NavigationNode",
    "PageType",
    "PageTypeDetector",
    "PathGeneralizer",
    "PathTemplate",
    "PathLevel",
    "RecursiveReplayEngine",

    # ── Legacy v6 engine ──
    "UniversalScrapingEngine",
    "quick_scrape",

    # ── Models ──
    "NavigationTemplate",
    "RecordedAction",
    "ExtractRule",
    "PaginationConfig",
    "ScrapedRecord",
    "CrawlProgress",
    "ActionType",
    "PaginationType",

    # ── Core modules (still usable) ──
    "NavigationRecorder",
    "ContainerDetector",
    "TemplateBuilder",
    "ExtractionEngine",
    "PaginationDetector",
    "ReplayCrawler",
]
