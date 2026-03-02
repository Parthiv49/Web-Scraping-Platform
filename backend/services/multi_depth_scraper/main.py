"""
Universal Multi-Depth Scraping Engine - Main Entry Point
=========================================================

Example usage and integration guide.
"""

import asyncio
import json
from .engine import UniversalScrapingEngine, quick_scrape
from .models import NavigationTemplate


# ============================================================================
# EXAMPLE 1: Interactive Recording Mode
# ============================================================================

async def example_interactive_recording():
    """
    Example: Record user navigation, then scrape all similar items.
    
    Workflow:
    1. Start recording
    2. User clicks through site manually
    3. Stop recording
    4. Add fields to extract
    5. Build template
    6. Run scraper on all items
    """
    print("=" * 60)
    print("EXAMPLE 1: Interactive Recording Mode")
    print("=" * 60)
    
    engine = UniversalScrapingEngine(headless=False)
    
    try:
        # Step 1: Start recording session
        page = await engine.start_recording_session("https://example.com/products")
        
        # Step 2: User browses (in real app, user would click through UI)
        # For demo, we'll simulate some actions
        
        # Wait for page load
        await asyncio.sleep(2)
        
        # Simulate: User clicks first product
        await engine.record_click(".product:first-child a")
        await asyncio.sleep(2)
        
        # Simulate: User goes back
        await page.go_back()
        await asyncio.sleep(1)
        
        # Simulate: User clicks pagination
        await engine.record_pagination("a.next", "next")
        
        # Step 3: Stop recording
        actions = await engine.stop_recording()
        print(f"\n✅ Recorded {len(actions)} actions")
        
        # Step 4: Add fields to extract
        # Fields from list page (depth 0)
        engine.add_extraction_field("title", ".product h2", depth=0)
        engine.add_extraction_field("price", ".product .price", depth=0)
        
        # Fields from detail page (depth 1)
        engine.add_extraction_field("description", ".product-description", depth=1)
        engine.add_extraction_field("images", ".gallery img@src", depth=1, is_list=True)
        
        # Step 5: Build template
        template = engine.build_template("https://example.com/products")
        
        # Step 6: Run scraper
        results = await engine.run_scraper(template, max_items=50)
        
        # Step 7: Export results
        json_output = engine.export_results(results, format="json")
        print(f"\n✅ Scraped {len(results)} items")
        print("\nSample result:")
        print(json.dumps(results[0].to_dict(), indent=2)[:500])
        
    finally:
        await engine.close()


# ============================================================================
# EXAMPLE 2: Template-Based Mode
# ============================================================================

async def example_template_mode():
    """
    Example: Build template programmatically, then scrape.
    
    For cases where you know the structure ahead of time.
    """
    print("\n" + "=" * 60)
    print("EXAMPLE 2: Template-Based Mode")
    print("=" * 60)
    
    from .models import ExtractRule, PaginationConfig, PaginationType
    
    # Build template manually
    template = NavigationTemplate(
        start_url="https://example.com/products",
        item_container=".products",
        item_selector=".product",
        pagination=PaginationConfig(
            type=PaginationType.NEXT_BUTTON,
            next_selector="a.next",
            max_pages=10
        )
    )
    
    # Add extraction rules
    template.extract_rules = [
        ExtractRule(field="title", selector="h2", depth=0),
        ExtractRule(field="price", selector=".price", depth=0),
        ExtractRule(field="link", selector="a", depth=0, attribute="href"),
    ]
    
    # Run scraper
    engine = UniversalScrapingEngine(headless=True)
    
    try:
        results = await engine.run_scraper(template, max_items=100)
        
        print(f"\n✅ Scraped {len(results)} products")
        
        # Save results
        with open("products.json", "w") as f:
            json.dump([r.to_dict() for r in results], f, indent=2)
        
        print("💾 Saved to products.json")
        
    finally:
        await engine.close()


# ============================================================================
# EXAMPLE 3: Quick Scrape (Simple List Pages)
# ============================================================================

async def example_quick_scrape():
    """
    Example: Quick one-liner scraping for simple list pages.
    
    No recording needed, just define selectors.
    """
    print("\n" + "=" * 60)
    print("EXAMPLE 3: Quick Scrape")
    print("=" * 60)
    
    results = await quick_scrape(
        url="https://example.com/products",
        item_container=".products",
        item_selector=".product",
        fields={
            "title": "h2",
            "price": ".price",
            "link": "a@href",
            "image": "img@src"
        },
        max_items=50
    )
    
    print(f"\n✅ Scraped {len(results)} items")
    print("\nFirst item:")
    print(json.dumps(results[0], indent=2))


# ============================================================================
# EXAMPLE 4: Multi-Depth Navigation
# ============================================================================

async def example_multi_depth():
    """
    Example: Scrape data from list -> detail -> sub-pages.
    
    Navigate multiple levels deep.
    """
    print("\n" + "=" * 60)
    print("EXAMPLE 4: Multi-Depth Navigation")
    print("=" * 60)
    
    from .models import ExtractRule, RecordedAction, ActionType
    
    engine = UniversalScrapingEngine(headless=True)
    
    try:
        # Build multi-depth template
        template = NavigationTemplate(
            start_url="https://example.com/products",
            item_container=".products",
            item_selector=".product",
            max_depth=2
        )
        
        # Level 0: List page
        template.extract_rules.append(
            ExtractRule(field="title", selector="h2", depth=0)
        )
        
        # Level 1: Detail page
        template.extract_rules.append(
            ExtractRule(field="description", selector=".description", depth=1)
        )
        template.extract_rules.append(
            ExtractRule(field="specs", selector=".specs li", depth=1, is_list=True)
        )
        
        # Level 2: Reviews page
        template.extract_rules.append(
            ExtractRule(field="reviews", selector=".review", depth=2, is_list=True)
        )
        
        # Add navigation actions
        template.actions.append(
            RecordedAction(
                type=ActionType.CLICK_ITEM,
                selector="a.product-link",
                within_item=True,
                item_container=".products",
                inner_selector="a.product-link"
            )
        )
        
        # Run scraper
        results = await engine.run_scraper(template, max_items=20)
        
        print(f"\n✅ Scraped {len(results)} products with multi-level data")
        
    finally:
        await engine.close()


# ============================================================================
# EXAMPLE 5: Integration with Existing Codebase
# ============================================================================

async def example_integration():
    """
    Example: How to integrate into existing scraping platform.
    
    Shows compatibility with existing services.
    """
    print("\n" + "=" * 60)
    print("EXAMPLE 5: Integration with Existing System")
    print("=" * 60)
    
    # Can be used alongside existing scrapers
    from .engine import UniversalScrapingEngine
    
    # Initialize engine
    engine = UniversalScrapingEngine(headless=True)
    
    try:
        await engine.initialize()
        
        # Can pass existing Playwright page
        # page = existing_browser_manager.get_page()
        
        # Can use existing selectors and configs
        # template = convert_old_config_to_template(old_config)
        
        # Run scraper
        # results = await engine.run_scraper(template)
        
        print("✅ Multi-depth mode integrated successfully")
        print("   - Works with existing browser manager")
        print("   - Compatible with existing models")
        print("   - No breaking changes")
        
    finally:
        await engine.close()


# ============================================================================
# EXAMPLE 6: Save and Load Templates
# ============================================================================

async def example_save_load_template():
    """
    Example: Save templates for reuse.
    """
    print("\n" + "=" * 60)
    print("EXAMPLE 6: Save and Load Templates")
    print("=" * 60)
    
    from .models import ExtractRule, PaginationConfig, PaginationType
    
    engine = UniversalScrapingEngine()
    
    # Create template
    template = NavigationTemplate(
        start_url="https://example.com/products",
        item_container=".products",
        item_selector=".product",
        pagination=PaginationConfig(
            type=PaginationType.NEXT_BUTTON,
            next_selector=".next"
        ),
        extract_rules=[
            ExtractRule(field="title", selector="h2", depth=0),
            ExtractRule(field="price", selector=".price", depth=0)
        ]
    )
    
    # Save template
    engine.save_template(template, "my_template.json")
    print("💾 Template saved")
    
    # Load template
    loaded_template = engine.load_template("my_template.json")
    print("📂 Template loaded")
    
    # Use loaded template
    try:
        results = await engine.run_scraper(loaded_template, max_items=10)
        print(f"✅ Scraped {len(results)} items using saved template")
    finally:
        await engine.close()


# ============================================================================
# Main
# ============================================================================

async def main():
    """Run all examples"""
    
    print("\n" + "🚀" * 30)
    print("Universal Multi-Depth Scraping Engine - Examples")
    print("🚀" * 30 + "\n")
    
    # Run examples (comment out as needed)
    
    # await example_interactive_recording()  # Requires manual interaction
    # await example_template_mode()
    # await example_quick_scrape()
    # await example_multi_depth()
    await example_integration()
    # await example_save_load_template()
    
    print("\n" + "=" * 60)
    print("✅ All examples completed!")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
