"""
Universal Multi-Depth Scraping Engine
======================================
Main orchestration engine that combines all modules.
"""

import asyncio
import logging
from typing import List, Dict, Any, Optional, Callable
from playwright.async_api import async_playwright, Browser, Page

from .models import (
    NavigationTemplate,
    ExtractRule,
    RecordedAction,
    ScrapedRecord,
    PaginationConfig
)
from .recorder import NavigationRecorder
from .container_detector import ContainerDetector
from .template_builder import TemplateBuilder
from .extractor import ExtractionEngine
from .pagination import PaginationDetector
from .crawler import ReplayCrawler

logger = logging.getLogger(__name__)


class UniversalScrapingEngine:
    """
    Universal Multi-Depth Scraping Engine.
    
    Workflow:
    1. User browses site freely (recording mode)
    2. Engine records all navigation actions
    3. Converts actions into replayable template
    4. Replays template across all items/pages
    5. Extracts and merges data from all depths
    
    Features:
    - No AI required
    - Fully deterministic
    - Handles pagination automatically
    - Multi-depth navigation
    - In-memory templates
    - Production-ready
    """
    
    def __init__(self, headless: bool = True, logger_callback: Optional[Callable] = None):
        self.headless = headless
        self.logger_callback = logger_callback or print
        self.browser: Optional[Browser] = None
        self.recorder: Optional[NavigationRecorder] = None
        self.template_builder = TemplateBuilder()
        self.current_template: Optional[NavigationTemplate] = None
        
    async def initialize(self) -> None:
        """Initialize Playwright browser"""
        self.log("🔧 Initializing browser...")
        
        playwright = await async_playwright().start()
        self.browser = await playwright.chromium.launch(headless=self.headless)
        
        self.log("✅ Browser ready")
    
    async def close(self) -> None:
        """Close browser"""
        if self.browser:
            await self.browser.close()
            self.log("Browser closed")
    
    async def start_recording_session(self, start_url: str) -> Page:
        """
        Start a recording session.
        
        User can browse freely. All navigation will be recorded.
        
        Args:
            start_url: URL to start from
            
        Returns:
            Playwright Page for user interaction
        """
        if not self.browser:
            await self.initialize()
        
        self.log("🎬 Starting recording session...")
        
        # Create new page
        page = await self.browser.new_page()
        
        # Initialize recorder
        self.recorder = NavigationRecorder(page, self.logger_callback)
        await self.recorder.start_recording()
        
        # Navigate to start URL
        self.log(f"📍 Navigating to {start_url}")
        await page.goto(start_url, wait_until="domcontentloaded")
        
        self.log("✅ Recording started - browse the site freely")
        self.log("   Call record_click() when you click elements")
        self.log("   Call stop_recording() when done")
        
        return page
    
    async def record_click(self, selector: str) -> None:
        """
        Record a click during recording session.
        
        Args:
            selector: Selector of clicked element
        """
        if not self.recorder or not self.recorder.is_recording:
            raise ValueError("No active recording session")
        
        # Get element
        element = await self.recorder.page.query_selector(selector)
        
        # Record click
        await self.recorder.record_click(selector, element)
    
    async def record_pagination(self, selector: str, pagination_type: str = "next") -> None:
        """
        Record a pagination action.
        
        Args:
            selector: Selector of pagination element
            pagination_type: Type ('next', 'load_more', 'infinite_scroll')
        """
        if not self.recorder or not self.recorder.is_recording:
            raise ValueError("No active recording session")
        
        await self.recorder.record_pagination(selector, pagination_type)
    
    async def stop_recording(self) -> List[RecordedAction]:
        """
        Stop recording session.
        
        Returns:
            List of recorded actions
        """
        if not self.recorder:
            raise ValueError("No active recording session")
        
        actions = await self.recorder.stop_recording()
        self.log(f"⏹️  Recording stopped: {len(actions)} actions captured")
        
        return actions
    
    def add_extraction_field(
        self,
        field_name: str,
        selector: str,
        depth: int = 0,
        attribute: str = "text",
        is_list: bool = False
    ) -> None:
        """
        Add a field to extract.
        
        Args:
            field_name: Name of field
            selector: CSS/XPath selector
            depth: Depth level (0=list, 1=detail, 2=deeper, etc.)
            attribute: Attribute to extract ('text', 'href', 'src', etc.)
            is_list: Extract as list
        """
        if not hasattr(self, '_extract_rules'):
            self._extract_rules = []
        
        rule = ExtractRule(
            field=field_name,
            selector=selector,
            depth=depth,
            attribute=attribute,
            is_list=is_list
        )
        
        self._extract_rules.append(rule)
        self.log(f"➕ Added field: {field_name} (depth={depth})")
    
    def build_template(self, start_url: str) -> NavigationTemplate:
        """
        Build navigation template from recorded session.
        
        Args:
            start_url: Starting URL
            
        Returns:
            NavigationTemplate
        """
        if not self.recorder:
            raise ValueError("No recording session found")
        
        if not hasattr(self, '_extract_rules'):
            self._extract_rules = []
        
        self.log("🔨 Building template...")
        
        # Get recorded actions
        actions = self.recorder.get_actions()
        
        # Build template
        template = self.template_builder.build_template(
            actions,
            self._extract_rules,
            start_url
        )
        
        # Optimize template
        template = self.template_builder.optimize_template(template)
        
        self.current_template = template
        
        self.log("✅ Template built successfully")
        
        return template
    
    async def run_scraper(
        self,
        template: Optional[NavigationTemplate] = None,
        max_items: Optional[int] = None
    ) -> List[ScrapedRecord]:
        """
        Run the scraper with a template.
        
        Args:
            template: NavigationTemplate (uses current if None)
            max_items: Maximum items to scrape
            
        Returns:
            List of ScrapedRecord
        """
        if not self.browser:
            await self.initialize()
        
        template = template or self.current_template
        
        if not template:
            raise ValueError("No template provided or built")
        
        self.log("🚀 Starting scraper...")
        
        # Create crawler
        crawler = ReplayCrawler(self.browser, self.logger_callback)
        
        # Run crawler
        results = await crawler.run(template, max_items)
        
        self.log(f"✅ Scraping complete: {len(results)} records")
        
        return results
    
    async def auto_detect_pagination(self, page: Page) -> PaginationConfig:
        """
        Automatically detect pagination on current page.
        
        Args:
            page: Playwright page
            
        Returns:
            PaginationConfig
        """
        detector = PaginationDetector()
        return await detector.detect_pagination_type(page)
    
    async def find_repeating_containers(self, page: Page) -> List[Dict[str, Any]]:
        """
        Find all repeating containers on page.
        
        Args:
            page: Playwright page
            
        Returns:
            List of container info dicts
        """
        detector = ContainerDetector()
        return await detector.find_all_repeating_containers(page)
    
    def save_template(self, template: NavigationTemplate, filepath: str) -> None:
        """
        Save template to JSON file.
        
        Args:
            template: NavigationTemplate to save
            filepath: Path to save file
        """
        import json
        
        with open(filepath, 'w') as f:
            json.dump(template.to_dict(), f, indent=2)
        
        self.log(f"💾 Template saved to {filepath}")
    
    def load_template(self, filepath: str) -> NavigationTemplate:
        """
        Load template from JSON file.
        
        Args:
            filepath: Path to template file
            
        Returns:
            NavigationTemplate
        """
        import json
        
        with open(filepath, 'r') as f:
            data = json.load(f)
        
        template = NavigationTemplate.from_dict(data)
        self.current_template = template
        
        self.log(f"📂 Template loaded from {filepath}")
        
        return template
    
    def export_results(
        self,
        results: List[ScrapedRecord],
        format: str = "json"
    ) -> Any:
        """
        Export results in specified format.
        
        Args:
            results: List of ScrapedRecord
            format: Export format ('json', 'csv', 'dict')
            
        Returns:
            Exported data
        """
        if format == "json":
            import json
            return json.dumps([r.to_dict() for r in results], indent=2)
        
        elif format == "dict":
            return [r.to_dict() for r in results]
        
        elif format == "csv":
            # Flatten data and convert to CSV
            import csv
            import io
            
            if not results:
                return ""
            
            # Get all keys
            all_keys = set()
            for r in results:
                all_keys.update(r.data.keys())
            
            all_keys = sorted(all_keys)
            
            # Write CSV
            output = io.StringIO()
            writer = csv.DictWriter(output, fieldnames=['url'] + all_keys)
            writer.writeheader()
            
            for r in results:
                row = {'url': r.url}
                row.update(r.data)
                writer.writerow(row)
            
            return output.getvalue()
        
        else:
            raise ValueError(f"Unknown format: {format}")
    
    def log(self, message: str) -> None:
        """Log message"""
        if self.logger_callback:
            self.logger_callback(message)
        logger.info(message)


# Quick API functions for common workflows

async def quick_scrape(
    url: str,
    item_container: str,
    item_selector: str,
    fields: Dict[str, str],
    max_items: Optional[int] = None,
    headless: bool = True
) -> List[Dict[str, Any]]:
    """
    Quick scrape function for simple list pages.
    
    Args:
        url: Page URL
        item_container: Container selector
        item_selector: Item selector
        fields: Dict of field_name -> selector
        max_items: Max items to scrape
        headless: Run headless
        
    Returns:
        List of extracted data dicts
        
    Example:
        results = await quick_scrape(
            "https://example.com/products",
            ".products",
            ".product",
            {
                "title": "h2",
                "price": ".price",
                "link": "a@href"
            }
        )
    """
    engine = UniversalScrapingEngine(headless=headless)
    
    try:
        await engine.initialize()
        
        # Build simple template
        template = NavigationTemplate(
            start_url=url,
            item_container=item_container,
            item_selector=item_selector
        )
        
        # Add extraction rules
        for field_name, selector in fields.items():
            # Parse selector for attribute
            attribute = "text"
            if "@" in selector:
                selector, attribute = selector.split("@")
            
            rule = ExtractRule(
                field=field_name,
                selector=selector,
                depth=0,
                attribute=attribute
            )
            template.extract_rules.append(rule)
        
        # Run scraper
        results = await engine.run_scraper(template, max_items)
        
        # Convert to dicts
        return [r.data for r in results]
        
    finally:
        await engine.close()
