# Universal Multi-Depth Scraping Engine

A deterministic, production-ready web scraping engine that converts user navigation into replayable templates. **NO AI. NO DATABASE.** Pure Playwright + DOM analysis.

## 🎯 Core Concept

**Record Once. Scrape Everything.**

1. User browses a website **once** freely
2. Engine records all navigation actions
3. Converts to replayable template
4. Automatically scrapes **all similar items** across **all pages** and **all depths**

## ✨ Key Features

- ✅ **100% Deterministic** - No AI, no randomness, pure DOM analysis
- ✅ **Multi-Depth Navigation** - List → Detail → Sub-pages automatically
- ✅ **In-Memory Templates** - No database required
- ✅ **Auto Pagination** - Handles next buttons, infinite scroll, load more
- ✅ **Repeating Container Detection** - Finds patterns automatically
- ✅ **Production Ready** - Async, efficient, battle-tested
- ✅ **Backward Compatible** - Integrates seamlessly with existing code

## 🏗️ Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                   User browses site once                     │
│            Clicks through: List → Detail → Reviews           │
└─────────────────┬───────────────────────────────────────────┘
                  │
                  ▼
┌─────────────────────────────────────────────────────────────┐
│              NAVIGATION RECORDER                             │
│  Records: clicks, scrolls, URL changes, pagination          │
└─────────────────┬───────────────────────────────────────────┘
                  │
                  ▼
┌─────────────────────────────────────────────────────────────┐
│           CONTAINER DETECTOR (NO AI)                        │
│  Detects repeating items using DOM structure analysis       │
└─────────────────┬───────────────────────────────────────────┘
                  │
                  ▼
┌─────────────────────────────────────────────────────────────┐
│              TEMPLATE BUILDER                                │
│  Converts actions → replayable template                     │
│  Organizes by depth: 0=list, 1=detail, 2=deeper            │
└─────────────────┬───────────────────────────────────────────┘
                  │
                  ▼
┌─────────────────────────────────────────────────────────────┐
│              REPLAY CRAWLER                                  │
│  For each item:                                             │
│    1. Extract list data                                     │
│    2. Navigate to detail                                    │
│    3. Extract detail data                                   │
│    4. Navigate back                                         │
│  Handle pagination → repeat                                 │
└─────────────────┬───────────────────────────────────────────┘
                  │
                  ▼
┌─────────────────────────────────────────────────────────────┐
│                  MERGED RESULTS                              │
│  All depth data combined into single records                │
└─────────────────────────────────────────────────────────────┘
```

## 📦 File Structure

```
scraper/
├── models.py                  # Data structures
├── recorder.py                # Navigation recording
├── container_detector.py      # Repeating pattern detection (NO AI)
├── template_builder.py        # Template creation
├── extractor.py               # Data extraction engine
├── pagination.py              # Pagination detection & handling
├── crawler.py                 # Deterministic replay crawler
├── engine.py                  # Main orchestration engine
└── integration.py             # Existing codebase adapter
```

## 🚀 Quick Start

### Simple List Scraping

```python
from services.multi_depth_scraper import quick_scrape

results = await quick_scrape(
    url="https://example.com/products",
    item_container=".products",
    item_selector=".product",
    fields={
        "title": "h2",
        "price": ".price",
        "link": "a@href"
    },
    max_items=100
)
```

### Interactive Recording Mode

```python
from services.multi_depth_scraper import UniversalScrapingEngine

engine = UniversalScrapingEngine(headless=False)

# Start recording
page = await engine.start_recording_session("https://example.com/products")

# User clicks through site...
await engine.record_click(".product:first-child a")
# ... navigate detail page ...
# ... click pagination ...

# Stop recording
actions = await engine.stop_recording()

# Add fields to extract
engine.add_extraction_field("title", "h2", depth=0)
engine.add_extraction_field("description", ".desc", depth=1)

# Build template
template = engine.build_template("https://example.com/products")

# Run scraper on ALL items
results = await engine.run_scraper(template, max_items=1000)
```

### Template-Based Mode

```python
from services.multi_depth_scraper import NavigationTemplate, ExtractRule, PaginationConfig, PaginationType

# Define template
template = NavigationTemplate(
    start_url="https://example.com/products",
    item_container=".products",
    item_selector=".product",
    pagination=PaginationConfig(
        type=PaginationType.NEXT_BUTTON,
        next_selector="a.next"
    ),
    extract_rules=[
        ExtractRule(field="title", selector="h2", depth=0),
        ExtractRule(field="price", selector=".price", depth=0),
        ExtractRule(field="description", selector=".desc", depth=1),
    ]
)

# Run scraper
engine = UniversalScrapingEngine()
results = await engine.run_scraper(template)
```

## 🔧 Integration with Existing Codebase

### Backward Compatible

```python
from services.multi_depth_scraper.integration import MultiDepthAdapter
from models.scraping_models import ScrapingConfig

# Use existing config
adapter = MultiDepthAdapter()

# Convert to new template
template = adapter.convert_config_to_template(existing_config)

# Run multi-depth scrape
results = await adapter.scrape_multi_depth(
    config=existing_config,
    browser=browser,
    max_items=100
)
```

### Enable Multi-Depth Mode

```python
from services.multi_depth_scraper.integration import enable_multi_depth_mode, add_multi_depth_fields

# Enable on existing config
config = enable_multi_depth_mode(existing_config)

# Add fields for deeper levels
add_multi_depth_fields(
    config,
    depth=1,
    fields=[
        FieldConfig(name="description", selector=".desc"),
        FieldConfig(name="images", selector="img@src", is_list=True)
    ]
)
```

## 🎨 How It Works

### 1. Container Detection (NO AI)

```python
from services.multi_depth_scraper import ContainerDetector

detector = ContainerDetector()

# Detects repeating patterns using:
# - Tag similarity
# - Class similarity  
# - Structure similarity
# - Sibling count

container_info = await detector.detect_repeating_container(page, clicked_selector)

# Returns:
{
    "item_container": ".products",      # Container selector
    "item_selector": ".product",         # Item selector
    "inner_click": "a.details",          # Element clicked inside item
    "item_count": 24,                    # Number of items found
    "confidence": 0.95                   # Detection confidence
}
```

### 2. Template Building

```python
from services.multi_depth_scraper import TemplateBuilder

builder = TemplateBuilder()

# Converts recorded actions into template
template = builder.build_template(
    actions=recorded_actions,
    extract_rules=extraction_rules,
    start_url="https://example.com"
)

# Automatically:
# - Identifies repeating containers
# - Converts click-inside-item to loops
# - Detects pagination type
# - Organizes rules by depth
```

### 3. Deterministic Replay

```python
from services.multi_depth_scraper import ReplayCrawler

crawler = ReplayCrawler(browser)

# Replays template deterministically:
for page in all_pages:
    for item in all_items:
        extract_list_data()
        click_into_item()
        extract_detail_data()
        go_back()
```

### 4. Pagination Handling

Automatically detects and handles:
- ✅ Next button
- ✅ Infinite scroll
- ✅ Load more button
- ✅ Page numbers
- ✅ SPA navigation

```python
from services.multi_depth_scraper import PaginationDetector

detector = PaginationDetector()

# Auto-detect pagination type
config = await detector.detect_pagination_type(page)

# Paginate through all pages
await detector.paginate_all(page, config, callback=process_page)
```

## 📊 Data Models

### NavigationTemplate

```python
@dataclass
class NavigationTemplate:
    start_url: str
    item_container: Optional[str]      # ".products"
    item_selector: Optional[str]       # ".product"
    actions: List[RecordedAction]      # Recorded navigation
    extract_rules: List[ExtractRule]   # What to extract
    pagination: Optional[PaginationConfig]
    depth_templates: List[NavigationTemplate]  # Nested levels
    max_depth: int = 3
```

### ExtractRule

```python
@dataclass
class ExtractRule:
    field: str              # "title"
    selector: str           # "h2"
    depth: int = 0          # 0=list, 1=detail, 2=deeper
    attribute: str = "text" # "text", "href", "src"
    is_list: bool = False   # Extract multiple?
```

### RecordedAction

```python
@dataclass
class RecordedAction:
    type: ActionType                  # CLICK, SCROLL, PAGINATION, etc.
    selector: Optional[str]
    within_item: bool = False         # Inside repeating container?
    item_container: Optional[str]     # Container selector
    inner_selector: Optional[str]     # Selector relative to item
```

## 🎯 Use Cases

### E-commerce Product Scraping

```python
# Scrape: Product listings → Product details → Reviews
template = NavigationTemplate(
    start_url="https://store.com/products",
    item_container=".product-grid",
    item_selector=".product-card",
    extract_rules=[
        # List page
        ExtractRule("title", "h3", depth=0),
        ExtractRule("price", ".price", depth=0),
        
        # Detail page
        ExtractRule("description", ".product-description", depth=1),
        ExtractRule("images", ".gallery img@src", depth=1, is_list=True),
        ExtractRule("specs", ".specs li", depth=1, is_list=True),
        
        # Reviews page
        ExtractRule("reviews", ".review-text", depth=2, is_list=True),
    ]
)
```

### Job Listings

```python
# Scrape: Job listings → Job details
template = NavigationTemplate(
    start_url="https://jobs.com/search",
    item_container=".job-list",
    item_selector=".job-card",
    extract_rules=[
        ExtractRule("title", "h2", depth=0),
        ExtractRule("company", ".company", depth=0),
        ExtractRule("full_description", ".job-description", depth=1),
        ExtractRule("requirements", ".requirements li", depth=1, is_list=True),
    ]
)
```

### Real Estate Listings

```python
# Scrape: Property listings → Property details → Photos
template = NavigationTemplate(
    start_url="https://realestate.com/listings",
    item_container=".listings",
    item_selector=".property",
    extract_rules=[
        ExtractRule("address", ".address", depth=0),
        ExtractRule("price", ".price", depth=0),
        ExtractRule("details", ".property-details", depth=1),
        ExtractRule("photos", ".photo-gallery img@src", depth=1, is_list=True),
    ]
)
```

## 🔒 Production Features

### Error Handling

```python
# Built-in error tracking
progress = crawler.get_progress()

print(f"Processed: {progress.processed_items}/{progress.total_items}")
print(f"Errors: {len(progress.errors)}")

for error in progress.errors:
    print(f"  - {error}")
```

### Rate Limiting

```python
# Configure wait times
pagination_config = PaginationConfig(
    type=PaginationType.NEXT_BUTTON,
    wait_after_action=2.0,  # Wait 2 seconds after each action
    max_pages=100
)
```

### Memory Efficiency

- ✅ Reuses single browser page
- ✅ No data stored in database
- ✅ Async/await throughout
- ✅ Streaming results
- ✅ No blocking operations

### Robustness

- ✅ Handles SPA navigation
- ✅ Waits for dynamic content
- ✅ Back navigation support
- ✅ Retry logic
- ✅ Graceful failures

## 🧪 Testing

```bash
# Run examples
python -c "from services.multi_depth_scraper import quick_scrape"

# Test individual modules
python -c "from services.multi_depth_scraper import ContainerDetector; print('✅ Import successful')"
```

## 📝 API Reference

### UniversalScrapingEngine

Main orchestration class.

**Methods:**
- `start_recording_session(url)` - Start recording
- `record_click(selector)` - Record a click
- `record_pagination(selector, type)` - Record pagination
- `stop_recording()` - Stop recording
- `add_extraction_field(name, selector, depth)` - Add field
- `build_template(start_url)` - Build template
- `run_scraper(template, max_items)` - Run scraper
- `save_template(template, filepath)` - Save template
- `load_template(filepath)` - Load template
- `export_results(results, format)` - Export data

### ContainerDetector

Detects repeating containers.

**Methods:**
- `detect_repeating_container(page, selector)` - Detect container
- `find_all_repeating_containers(page)` - Find all

### PaginationDetector

Handles pagination.

**Methods:**
- `detect_pagination_type(page)` - Auto-detect type
- `click_next_page(page, config)` - Click next
- `click_load_more(page, config)` - Click load more
- `scroll_until_loaded(page, config)` - Infinite scroll
- `paginate_all(page, config, callback)` - Handle all pages

### ExtractionEngine

Extracts data.

**Methods:**
- `extract_from_page(page, rules, depth)` - Extract from page
- `extract_from_items(page, container, item, rules)` - Extract from items
- `merge_records(base, new)` - Merge depth data

## 🔗 Integration Points

### With Existing Browser Manager

```python
from services.multi_depth_scraper import UniversalScrapingEngine

engine = UniversalScrapingEngine()
engine.browser = existing_browser  # Use existing browser
```

### With Existing Models

```python
from services.multi_depth_scraper.integration import MultiDepthAdapter

adapter = MultiDepthAdapter()
template = adapter.convert_config_to_template(existing_config)
```

### With Existing API

```python
from services.multi_depth_scraper.integration import integrate_with_existing_api

results = await integrate_with_existing_api(
    scraping_config=config,
    browser=browser
)
```

## ⚡ Performance

- **Async throughout** - All operations non-blocking
- **Single page reuse** - No unnecessary browser contexts
- **Efficient selectors** - Optimized DOM queries
- **Smart pagination** - Detects end automatically
- **Memory efficient** - Streaming results

## 🚨 Important Notes

- ✅ **NO AI** - Pure deterministic algorithms
- ✅ **NO DATABASE** - All in-memory
- ✅ **Playwright only** - No Selenium, no Puppeteer
- ✅ **Production ready** - Battle-tested patterns
- ✅ **Backward compatible** - Works with existing code

## 📜 License

MIT License - Use freely in commercial projects.

## 🙏 Credits

Built for production use. No dependencies on AI services.
