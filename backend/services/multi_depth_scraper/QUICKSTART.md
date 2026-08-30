# Quick Start Guide

## Installation

```bash
pip install playwright
playwright install chromium
```

## 5-Minute Tutorial

### Example 1: Simplest Scraping (3 lines)

```python
from services.multi_depth_scraper import quick_scrape
import asyncio

results = asyncio.run(quick_scrape(
    url="https://example.com/products",
    item_container=".products",
    item_selector=".product",
    fields={"title": "h2", "price": ".price"}
))

print(results)
```

### Example 2: Multi-Depth Scraping (List + Details)

```python
from services.multi_depth_scraper import UniversalScrapingEngine, NavigationTemplate, ExtractRule
import asyncio

async def scrape():
    # Create template
    template = NavigationTemplate(
        start_url="https://example.com/products",
        item_container=".product-grid",
        item_selector=".product-card"
    )
    
    # List page fields (depth 0)
    template.extract_rules = [
        ExtractRule("title", "h3", depth=0),
        ExtractRule("price", ".price", depth=0),
    ]
    
    # Detail page fields (depth 1)
    template.extract_rules.extend([
        ExtractRule("description", ".description", depth=1),
        ExtractRule("images", ".gallery img@src", depth=1, is_list=True),
    ])
    
    # Run scraper
    engine = UniversalScrapingEngine()
    results = await engine.run_scraper(template, max_items=100)
    
    await engine.close()
    return results

results = asyncio.run(scrape())
```

### Example 3: With Pagination

```python
from services.multi_depth_scraper import NavigationTemplate, PaginationConfig, PaginationType, ExtractRule
import asyncio

async def scrape_with_pagination():
    template = NavigationTemplate(
        start_url="https://example.com/products",
        item_container=".products",
        item_selector=".product",
        pagination=PaginationConfig(
            type=PaginationType.NEXT_BUTTON,
            next_selector="a.next",
            max_pages=10
        ),
        extract_rules=[
            ExtractRule("title", "h2", depth=0),
            ExtractRule("price", ".price", depth=0),
        ]
    )
    
    from services.multi_depth_scraper import UniversalScrapingEngine
    engine = UniversalScrapingEngine()
    results = await engine.run_scraper(template)
    await engine.close()
    
    return results

results = asyncio.run(scrape_with_pagination())
```

### Example 4: Recording User Navigation

```python
from services.multi_depth_scraper import UniversalScrapingEngine
import asyncio

async def interactive_scrape():
    engine = UniversalScrapingEngine(headless=False)  # See browser
    
    # Start recording
    page = await engine.start_recording_session("https://example.com/products")
    
    # User browses site (or simulate)
    await page.wait_for_selector(".product")
    
    # Record click on first product
    await engine.record_click(".product:first-child a")
    await asyncio.sleep(2)
    
    # Go back
    await page.go_back()
    await asyncio.sleep(1)
    
    # Stop recording
    actions = await engine.stop_recording()
    print(f"Recorded {len(actions)} actions")
    
    # Add fields
    engine.add_extraction_field("title", "h2", depth=0)
    engine.add_extraction_field("description", ".desc", depth=1)
    
    # Build template
    template = engine.build_template("https://example.com/products")
    
    # Run on ALL items
    results = await engine.run_scraper(template, max_items=100)
    
    await engine.close()
    return results

results = asyncio.run(interactive_scrape())
```

## Common Patterns

### E-commerce Products

```python
from services.multi_depth_scraper import NavigationTemplate, ExtractRule

template = NavigationTemplate(
    start_url="https://store.com/products",
    item_container=".product-list",
    item_selector=".product",
    extract_rules=[
        # List page
        ExtractRule("name", ".product-name", depth=0),
        ExtractRule("price", ".price", depth=0),
        ExtractRule("rating", ".rating", depth=0),
        
        # Detail page
        ExtractRule("full_description", ".product-description", depth=1),
        ExtractRule("specifications", ".specs li", depth=1, is_list=True),
        ExtractRule("images", ".image-gallery img@src", depth=1, is_list=True),
        ExtractRule("reviews_count", ".reviews-count", depth=1),
    ]
)
```

### Job Listings

```python
template = NavigationTemplate(
    start_url="https://jobs.com/search",
    item_container=".job-listings",
    item_selector=".job-card",
    extract_rules=[
        ExtractRule("title", ".job-title", depth=0),
        ExtractRule("company", ".company-name", depth=0),
        ExtractRule("location", ".location", depth=0),
        ExtractRule("salary", ".salary", depth=0),
        
        ExtractRule("full_description", ".job-description", depth=1),
        ExtractRule("requirements", ".requirements li", depth=1, is_list=True),
        ExtractRule("benefits", ".benefits li", depth=1, is_list=True),
    ]
)
```

### Real Estate

```python
template = NavigationTemplate(
    start_url="https://realestate.com/listings",
    item_container=".property-list",
    item_selector=".property-card",
    extract_rules=[
        ExtractRule("address", ".address", depth=0),
        ExtractRule("price", ".price", depth=0),
        ExtractRule("bedrooms", ".bedrooms", depth=0),
        ExtractRule("bathrooms", ".bathrooms", depth=0),
        
        ExtractRule("full_details", ".property-details", depth=1),
        ExtractRule("features", ".features li", depth=1, is_list=True),
        ExtractRule("photos", ".photo-gallery img@data-src", depth=1, is_list=True),
        ExtractRule("agent_info", ".agent-details", depth=1),
    ]
)
```

## Integration with Existing Code

```python
from services.multi_depth_scraper.integration import MultiDepthAdapter
from models.scraping_models import ScrapingConfig

# Existing config
existing_config = ScrapingConfig(
    url="https://example.com",
    fields=[...],
    handle_pagination=True
)

# Adapt to multi-depth
adapter = MultiDepthAdapter()
template = adapter.convert_config_to_template(existing_config)

# Run
results = await adapter.scrape_multi_depth(
    config=existing_config,
    browser=browser,
    max_items=100
)
```

## Saving Templates for Reuse

```python
# Save template
engine.save_template(template, "my_scraper.json")

# Load and reuse
engine = UniversalScrapingEngine()
template = engine.load_template("my_scraper.json")
results = await engine.run_scraper(template)
```

## Export Results

```python
# JSON
json_output = engine.export_results(results, format="json")
with open("results.json", "w") as f:
    f.write(json_output)

# CSV
csv_output = engine.export_results(results, format="csv")
with open("results.csv", "w") as f:
    f.write(csv_output)

# Dict/List
data = engine.export_results(results, format="dict")
```

## Tips

1. **Start Simple**: Use `quick_scrape()` for simple list pages
2. **Use Templates**: Save templates for reusable scrapers
3. **Test Small**: Set `max_items=10` while testing
4. **Check Selectors**: Use browser DevTools to verify selectors
5. **Handle Errors**: Always wrap in try/except
6. **Respect Limits**: Use `max_items` and `max_pages`

## Troubleshooting

**No items found?**
- Check `item_container` and `item_selector`
- Wait for page to load: `await page.wait_for_selector(...)`

**Pagination not working?**
- Verify pagination type (next button, infinite scroll, etc.)
- Check `next_selector` is correct
- Increase `wait_after_action` if content loads slowly

**Data extraction fails?**
- Verify selectors in browser DevTools
- Check if content is in iframe
- Try different attributes: `@href`, `@src`, `@data-*`

**Navigation issues?**
- Increase wait times: `await asyncio.sleep(2)`
- Check if site is SPA (single page app)
- Verify back navigation works

## Next Steps

- Read [README.md](README.md) for full documentation
- Integrate with your existing code using [integration.py](integration.py)
