"""
Crawl Engine - Multi-page intelligent crawling
==============================================
Handles multi-page scraping with depth control and pattern detection.
"""

import asyncio
import logging
from typing import List, Dict, Any, Optional, Callable, Set
from urllib.parse import urlparse, urljoin
from playwright.async_api import Page

from services.parallel_scraper import ParallelScraperEngine
from services.browser_config import create_stealth_browser, create_stealth_context, apply_page_stealth, setup_page_optimization, navigate_with_retry

logger = logging.getLogger(__name__)


class CrawlEngine:
    """
    Multi-page crawl engine for intelligent website scraping.
    """
    
    def __init__(self):
        self.parallel_scraper = ParallelScraperEngine(max_concurrent_pages=5, max_retries=3)
        self._visited_urls: Set[str] = set()
    
    async def start_crawl(
        self,
        start_urls: List[str],
        extraction_rules: Dict[str, List[Dict[str, Any]]],
        max_depth: int = 3,
        max_pages: int = 50,
        domain_lock: bool = True,
        concurrency: int = 5,
        lazy_load_strategy: str = "auto",
        progress_callback: Optional[Callable[[int, int], None]] = None,
        detail_url_pattern: Optional[str] = None,
        main_pattern: Optional[Dict[str, str]] = None,
        start_type: str = "listing",
        storage_state: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Start a multi-page crawl.
        
        Args:
            start_urls: List of starting URLs
            extraction_rules: Dict mapping page types to field configurations
            max_depth: Maximum crawl depth
            max_pages: Maximum pages to process
            domain_lock: Lock to same domain
            concurrency: Number of concurrent workers
            lazy_load_strategy: Strategy for lazy loading
            progress_callback: Callback(current, total)
            detail_url_pattern: Pattern for detail URLs (if detail mode)
            main_pattern: Main pattern dict with container and link selectors
            start_type: Type of start page ("listing" or "detail")
            
        Returns:
            Dictionary with scraped data and metadata
        """
        try:
            # Use parallel scraper for listing pages
            listing_fields = extraction_rules.get("listing", [])
            detail_fields = extraction_rules.get("detail", [])
            
            # Combine fields for single-page scraping
            all_fields = listing_fields + detail_fields
            
            # Use parallel scraper engine
            result = await self.parallel_scraper.scrape_website(
                start_url=start_urls[0],
                fields=all_fields,
                max_items=max_pages * 20,  # Estimate items per page
                max_pages=max_pages,
                auto_pagination=True,
                progress_callback=lambda current, total, items: progress_callback(current, total) if progress_callback else None,
                config={
                    "is_detail_mode": start_type == "detail",
                    "lazy_load_strategy": lazy_load_strategy,
                    "main_pattern": main_pattern,
                    "detail_url_pattern": detail_url_pattern
                },
                storage_state=storage_state
            )
            
            # Format result
            return {
                "success": True,
                "data": result.get("data", []),
                "unique_items": len(result.get("data", [])),
                "pages_processed": result.get("pages_processed", 0),
                "execution_time": result.get("execution_time", 0),
                "strategy": "parallel_scraper"
            }
            
        except Exception as e:
            logger.error(f"Error in crawl engine: {e}")
            return {
                "success": False,
                "error": str(e),
                "data": [],
                "unique_items": 0
            }
