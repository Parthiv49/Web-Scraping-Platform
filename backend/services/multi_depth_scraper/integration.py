"""
Integration Adapter
===================
Adapts the universal scraping engine to work with existing codebase.

This module provides backward compatibility and seamless integration.
"""

import asyncio
import logging
from typing import List, Dict, Any, Optional
from playwright.async_api import Page, Browser

# Import from existing codebase
import sys
sys.path.append('/tmp/backend')

from models.scraping_models import ScrapingConfig, FieldConfig
from services.browser_manager import BrowserManager

# Import from new scraper (relative imports)
from .engine import UniversalScrapingEngine
from .models import NavigationTemplate, ExtractRule, PaginationConfig, PaginationType

logger = logging.getLogger(__name__)


class MultiDepthAdapter:
    """
    Adapter to integrate multi-depth scraping into existing platform.
    
    Features:
    - Converts existing configs to new templates
    - Preserves backward compatibility
    - Adds multi_depth_mode flag
    - Works with existing browser manager
    """
    
    def __init__(self, browser_manager: Optional[BrowserManager] = None):
        self.browser_manager = browser_manager
        self.engine: Optional[UniversalScrapingEngine] = None
    
    async def initialize_multi_depth_engine(
        self,
        browser: Browser,
        headless: bool = True
    ) -> UniversalScrapingEngine:
        """
        Initialize the multi-depth engine with existing browser.
        
        Args:
            browser: Existing Playwright browser
            headless: Headless mode
            
        Returns:
            UniversalScrapingEngine instance
        """
        self.engine = UniversalScrapingEngine(headless=headless)
        self.engine.browser = browser  # Use existing browser
        
        return self.engine
    
    def convert_config_to_template(
        self,
        config: ScrapingConfig
    ) -> NavigationTemplate:
        """
        Convert existing ScrapingConfig to NavigationTemplate.
        
        Args:
            config: Existing ScrapingConfig
            
        Returns:
            NavigationTemplate
        """
        # Convert fields to extract rules
        extract_rules = []
        
        for field in config.fields:
            rule = ExtractRule(
                field=field.name,
                selector=field.selector,
                depth=0,  # Default to depth 0 for backward compat
                attribute=field.attribute if field.attribute != "text" else "text",
                is_list=field.is_list
            )
            extract_rules.append(rule)
        
        # Convert pagination settings
        pagination = None
        
        if config.handle_pagination:
            if config.pagination_strategy == "infinite":
                pagination = PaginationConfig(
                    type=PaginationType.INFINITE_SCROLL,
                    scroll_threshold=0.8
                )
            elif config.pagination_strategy == "next_button":
                pagination = PaginationConfig(
                    type=PaginationType.NEXT_BUTTON
                )
            else:
                # Auto-detect
                pagination = PaginationConfig(
                    type=PaginationType.NEXT_BUTTON
                )
        
        # Extract container info if available
        item_container = None
        item_selector = None
        
        if config.main_pattern:
            item_container = config.main_pattern.get("container")
            item_selector = config.main_pattern.get("link")
        
        # Create template
        template = NavigationTemplate(
            start_url=str(config.url),
            item_container=item_container,
            item_selector=item_selector,
            extract_rules=extract_rules,
            pagination=pagination,
            max_depth=1  # Default to 1 level
        )
        
        return template
    
    def convert_template_to_config(
        self,
        template: NavigationTemplate
    ) -> ScrapingConfig:
        """
        Convert NavigationTemplate back to ScrapingConfig.
        
        For backward compatibility.
        
        Args:
            template: NavigationTemplate
            
        Returns:
            ScrapingConfig
        """
        # Convert extract rules to fields
        fields = []
        
        for rule in template.extract_rules:
            if rule.depth == 0:  # Only include depth 0 for old config
                field = FieldConfig(
                    name=rule.field,
                    selector=rule.selector,
                    attribute=rule.attribute,
                    is_list=rule.is_list
                )
                fields.append(field)
        
        # Convert pagination
        handle_pagination = template.pagination is not None
        pagination_strategy = "auto"
        
        if template.pagination:
            if template.pagination.type == PaginationType.INFINITE_SCROLL:
                pagination_strategy = "infinite"
            elif template.pagination.type == PaginationType.NEXT_BUTTON:
                pagination_strategy = "next_button"
        
        # Build main_pattern
        main_pattern = None
        if template.item_container:
            main_pattern = {
                "container": template.item_container,
                "link": template.item_selector or "a"
            }
        
        # Create config
        config = ScrapingConfig(
            url=template.start_url,
            fields=fields,
            handle_pagination=handle_pagination,
            pagination_strategy=pagination_strategy,
            main_pattern=main_pattern
        )
        
        return config
    
    async def scrape_multi_depth(
        self,
        config: ScrapingConfig,
        browser: Browser,
        max_items: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """
        Run multi-depth scraping using existing config format.
        
        Args:
            config: Existing ScrapingConfig
            browser: Playwright browser
            max_items: Max items to scrape
            
        Returns:
            List of scraped data dicts
        """
        # Initialize engine
        if not self.engine:
            await self.initialize_multi_depth_engine(browser)
        
        # Convert config to template
        template = self.convert_config_to_template(config)
        
        logger.info("🔄 Running multi-depth scrape...")
        
        # Run scraper
        results = await self.engine.run_scraper(template, max_items)
        
        # Convert to dicts
        return [r.to_dict() for r in results]
    
    async def hybrid_scrape(
        self,
        config: ScrapingConfig,
        browser: Browser,
        multi_depth_mode: bool = False,
        max_items: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """
        Hybrid scraping that supports both old and new modes.
        
        Args:
            config: ScrapingConfig
            browser: Playwright browser
            multi_depth_mode: Enable multi-depth features
            max_items: Max items
            
        Returns:
            List of scraped data
        """
        if multi_depth_mode:
            # Use new multi-depth engine
            return await self.scrape_multi_depth(config, browser, max_items)
        else:
            # Use existing scraping logic
            # (would call existing scraper here)
            logger.info("Using legacy scraping mode")
            return []


# ============================================================================
# Helper Functions for Integration
# ============================================================================

def add_multi_depth_fields(
    config: ScrapingConfig,
    depth: int,
    fields: List[FieldConfig]
) -> None:
    """
    Add fields for deeper depth levels.
    
    Extends existing config with multi-depth support.
    
    Args:
        config: Existing ScrapingConfig
        depth: Depth level (1, 2, etc.)
        fields: Fields to add at this depth
    """
    # Add metadata to fields to track depth
    for field in fields:
        if not hasattr(field, 'tag') or field.tag is None:
            from models.scraping_models import ElementTag
            field.tag = ElementTag(
                tag_name=f"depth_{depth}_{field.name}",
                tag_color="#ff6b6b" if depth == 1 else "#4ecdc4"
            )
    
    config.fields.extend(fields)


def enable_multi_depth_mode(config: ScrapingConfig) -> ScrapingConfig:
    """
    Enable multi-depth mode on existing config.
    
    Args:
        config: ScrapingConfig to modify
        
    Returns:
        Modified config with multi-depth enabled
    """
    # Add flag for multi-depth
    if not hasattr(config, 'multi_depth_enabled'):
        config.multi_depth_enabled = True
    
    return config


# ============================================================================
# FastAPI Integration Example
# ============================================================================

async def integrate_with_existing_api(
    scraping_config: ScrapingConfig,
    browser: Browser
) -> Dict[str, Any]:
    """
    Example integration with existing FastAPI endpoints.
    
    Can be called from existing scraping endpoints.
    
    Args:
        scraping_config: User's scraping config
        browser: Browser instance
        
    Returns:
        Results dict
    """
    adapter = MultiDepthAdapter()
    
    # Check if multi-depth mode is enabled
    multi_depth = getattr(scraping_config, 'multi_depth_enabled', False)
    
    # Run appropriate scraper
    results = await adapter.hybrid_scrape(
        scraping_config,
        browser,
        multi_depth_mode=multi_depth,
        max_items=scraping_config.max_items
    )
    
    return {
        "status": "success",
        "mode": "multi_depth" if multi_depth else "legacy",
        "results": results,
        "total": len(results)
    }
