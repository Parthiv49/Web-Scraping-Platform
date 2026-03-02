
import asyncio
import hashlib
import json
import logging
import re
from typing import Any, Dict, List, Optional, Set, Tuple, Union
from urllib.parse import urljoin, urlparse
from playwright.async_api import Page, ElementHandle

logger = logging.getLogger(__name__)

# ── Regex Patterns ────────────────────────────────────────────────────────────

# Robust phone regex: supports blocks of digits with optional prefixes and separators
# Matches 10-15 digit strings or grouped numbers
PHONE_RE = re.compile(
    r'(?:\+?\d{1,3}[\s-]?)?\(?\d{1,5}\)?[\s-]?\d{3,5}[\s-]?\d{4,10}'
)

# ── General Selection & Extraction Helpers ────────────────────────────────────

def is_xpath(selector: str) -> bool:
    """Helper to determine if a selector is an XPath expression."""
    if not selector:
        return False
    sel = selector.strip()
    return sel.startswith('//') or sel.startswith('(//') or sel.startswith('xpath=')

async def query_one(
    root: Union[Page, ElementHandle], 
    selector: str, 
    selector_type: str = "css"
) -> Optional[ElementHandle]:
    """Query single element – supports both CSS and XPath."""
    try:
        if is_xpath(selector) or selector_type == "xpath":
            # Strip xpath= prefix if present for Playwright
            clean_sel = selector
            if selector.startswith("xpath="):
                clean_sel = selector[6:]
            return await root.query_selector(f"xpath={clean_sel}")
        else:
            return await root.query_selector(selector)
    except Exception:
        return None

async def query_all(
    root: Union[Page, ElementHandle], 
    selector: str, 
    selector_type: str = "css"
) -> List[ElementHandle]:
    """Query all elements – supports both CSS and XPath."""
    try:
        if is_xpath(selector) or selector_type == "xpath":
            clean_sel = selector
            if selector.startswith("xpath="):
                clean_sel = selector[6:]
            return await root.query_selector_all(f"xpath={clean_sel}")
        else:
            return await root.query_selector_all(selector)
    except Exception:
        return []

async def get_text(
    element: Optional[ElementHandle], 
    attribute: str = "text", 
    page: Optional[Page] = None, 
    field_name: str = ""
) -> Optional[str]:
    """
    Extract text or attribute from element. 
    Delegates to full base_extractor if page is provided for higher accuracy.
    """
    if not element:
        return None
        
    try:
        if page:
            # Use premium extractor if possible
            from services.base_extractor import extract_value
            val = await extract_value(page, element, attribute, field_name)
            return val if val else None

        # Fallback for simple cases
        if attribute == "text":
            val = await element.inner_text()
            return val.strip() if val else None
        else:
            val = await element.get_attribute(attribute)
            return val.strip() if val else None
    except Exception:
        return None

def make_relative(xpath: str) -> str:
    """Convert absolute XPath to relative (prepend .)."""
    if not xpath:
        return ""
    if xpath.startswith("(//"):
        return f"(.//{xpath[3:]}"
    if xpath.startswith("//"):
        return f".//{xpath[2:]}"
    return xpath

async def abs_href(href: str, base_url: str) -> str:
    """Resolve a potentially relative URL to absolute."""
    if not href:
        return ""
    if href.startswith("http"):
        return href
    return urljoin(base_url, href)

# ── Page Content & Interaction ────────────────────────────────────────────────

async def close_popups(page: Page) -> None:
    """Close common popups, modals, and cookie banners."""
    close_selectors = [
        'button[aria-label*="close" i]',
        'button[aria-label*="dismiss" i]',
        '[data-dismiss="modal"]',
        '.modal .close',
        '.popup .close',
        '[class*="close-btn"]',
        '[class*="closeBtn"]',
        '.jd-overlay-close',
        '.close-pop',
        '#close_pop',
        'span.jdicon-close',
        '.modal-close',
        'i[class*="close"]',
        'button:has-text("Accept")',
        'button:has-text("Got it")',
        'button:has-text("OK")',
        'button:has-text("×")',
        'button:has-text("✕")',
        'button:has-text("No thanks")',
        'button:has-text("Not now")',
        'button:has-text("Cancel")',
    ]
    for selector in close_selectors:
        try:
            btn = await page.query_selector(selector)
            if btn and await btn.is_visible():
                await btn.click()
                await asyncio.sleep(0.2)
        except Exception:
            continue

async def hydrate_lazy_content(
    page: Page, 
    fast: bool = False,
    use_wheel: bool = False,
    scroll_steps: int = 4,
    scroll_wait: float = 0.4,
    item_selector: Optional[str] = None,
) -> int:
    """
    Hydrate lazy-loaded content by scrolling.
    Returns number of scroll steps performed.
    """
    try:
        if fast:
            for pos in (500, 1200, 2000):
                await page.evaluate(f"window.scrollTo(0, {pos})")
                await asyncio.sleep(0.1)
            await page.evaluate("window.scrollTo(0, 0)")
            return 3

        # Full hydration
        page_height = await page.evaluate("document.body.scrollHeight")
        total_scroll = min(int(page_height * 0.8), 5000)
        step = 800
        count = 0
        for pos in range(0, total_scroll + step, step):
            await page.evaluate(f"window.scrollTo(0, {pos})")
            await asyncio.sleep(scroll_wait)
            count += 1
            # If item_selector is provided, we can stop if we have enough items
            if item_selector and count > 2:
                items = await page.query_selector_all(item_selector)
                if len(items) > 50:
                    break
        
        await page.evaluate("window.scrollTo(0, 0)")
        return count
    except Exception:
        return 0

# ── Structure Analysis ────────────────────────────────────────────────────────

async def find_links_by_structure(
    page: Page, 
    example_url: str, 
    max_items: int = 100
) -> List[str]:
    """Find links whose URL structure matches the example URL.
    Strictly matches path depth, ID pattern, and excludes categorical 'nct-' links
    unless the example itself is one.
    """
    try:
        parsed = urlparse(example_url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        path_parts = [p for p in parsed.path.split("/") if p]
        if not path_parts:
            return []
            
        seg_depth = len(path_parts)
        last_seg = path_parts[-1]
        
        import re as _re
        has_long_digits = bool(_re.search(r"\d{8,}", last_seg))
        is_nct_example = "nct-" in last_seg.lower()
        id_prefix = last_seg[:6] if len(last_seg) > 6 else ""
        
        links = await page.evaluate(r"""([origin, depth, hasDigits, isNct, prefix]) => {
            const results = [];
            const seen = new Set();
            
            function getParts(href) {
                try {
                    const u = new URL(href, origin);
                    return u.pathname.split('/').filter(p => p);
                } catch(e) { return []; }
            }

            for (const a of document.querySelectorAll('a[href]')) {
                const href = a.getAttribute('href');
                if (!href || href.startsWith('#') || href.startsWith('javascript:')) continue;
                
                const parts = getParts(href);
                if (parts.length !== depth) continue;
                
                const seg = parts[parts.length - 1].toLowerCase();
                
                // NCT Exclusion
                if (!isNct && seg.includes('nct-')) continue;
                
                // Long digit check
                if (hasDigits && !/\d{8,}/.test(seg)) continue;
                
                // Prefix pattern check
                if (prefix && prefix.length > 3) {
                    const exPat = prefix.split('').map(c => /[0-9]/.test(c) ? 'D' : /[A-Z]/.test(c) ? 'U' : /[a-z]/.test(c) ? 'L' : c).join('');
                    const sgPat = seg.substring(0, prefix.length).split('').map(c => /[0-9]/.test(c) ? 'D' : /[A-Z]/.test(c) ? 'U' : /[a-z]/.test(c) ? 'L' : c).join('');
                    if (exPat !== sgPat) continue;
                }

                try {
                    const url = new URL(href, origin);
                    const norm = url.pathname.replace(/\/$/, '');
                    if (!seen.has(norm)) {
                        seen.add(norm);
                        results.push(url.href);
                    }
                } catch(e) {}
            }
            return results;
        }""", [origin, seg_depth, has_long_digits, is_nct_example, id_prefix])
        
        return links[:max_items]
    except Exception:
        return []

async def validate_links_by_structure(links: List[str], example_url: str) -> List[str]:
    """Simple validator for links against example structure."""
    if not links or not example_url:
        return links
    try:
        ex_parts = [p for p in urlparse(example_url).path.split("/") if p]
        ex_depth = len(ex_parts)
        
        valid = []
        for l in links:
            l_parts = [p for p in urlparse(l).path.split("/") if p]
            if len(l_parts) == ex_depth:
                valid.append(l)
        return valid
    except Exception:
        return links

async def auto_detect_container(page: Page) -> Dict[str, Any]:
    # Enhanced logic: favor elements that contain <a> tags and have significant text
    try:
        result = await page.evaluate(r"""() => {
            const groups = {};
            const MIN = 3;
            // Scan potential container tags
            const candidates = document.querySelectorAll('div, section, article, li');
            
            for (const el of candidates) {
                const parent = el.parentElement;
                if (!parent) continue;
                
                const className = el.className || '';
                const sel = el.tagName.toLowerCase() + (className ? '.' + className.split(/\s+/).filter(Boolean).join('.') : '');
                
                if (!groups[sel]) {
                    groups[sel] = { 
                        els: [], 
                        linkCount: 0, 
                        textLen: 0, 
                        depth: 0 
                    };
                    // Track depth (simple parent count)
                    let d = 0, p = el;
                    while (p = p.parentElement) d++;
                    groups[sel].depth = d;
                }
                
                groups[sel].els.push(el);
                if (el.querySelector('a[href]')) groups[sel].linkCount++;
                groups[sel].textLen += (el.innerText || '').length;
            }
            
            let best = null;
            let maxScore = -1;
            
            for (const [sel, data] of Object.entries(groups)) {
                const count = data.els.length;
                if (count < MIN) continue;
                
                // Score based on frequency, presence of links, and text density
                // We want containers that are likely repeating list items
                const linkRatio = data.linkCount / count;
                const avgText = data.textLen / count;
                
                // HEURISTIC: Favor elements with links and moderate text
                let score = count;
                if (linkRatio > 0.5) score *= 2; 
                if (avgText > 20) score *= 1.5;
                if (avgText > 500) score *= 0.5; // Avoid huge page sections
                
                if (score > maxScore) {
                    maxScore = score;
                    best = { container: sel, count: count };
                }
            }
            return best;
        }""")
        return result or {}
    except Exception:
        return {}

async def reveal_phone(page: Page, url: str = "", target_el: Optional[ElementHandle] = None) -> Optional[str]:
    """
    Phone reveal – delegates to the unified phone_extractor module.
    Kept here for backward compatibility with existing imports.
    """
    from services.phone_extractor import reveal_phone_on_page
    return await reveal_phone_on_page(page, target_el=target_el)


async def _dismiss_jd_popups(page: Page):
    """Dismiss JustDial popups – delegates to unified phone_extractor."""
    from services.phone_extractor import dismiss_popups
    await dismiss_popups(page)


def item_hash(data: Dict) -> str:
    """Generate stable hash for a record."""
    if not data:
        return ""
    # Filter out internal fields
    clean = {k: v for k, v in data.items() if not k.startswith("_")}
    s = json.dumps(clean, sort_keys=True)
    return hashlib.sha1(s.encode()).hexdigest()

# ── Data Normalization & Ordering ─────────────────────────────────────────────


def order_fields_in_result(data: Dict, field_order: List[str]) -> Dict:
    """Reorder dict keys according to field_order."""
    ordered = {}
    # 1. Follow the requested order
    for name in field_order:
        if name in data:
            ordered[name] = data[name]
            
    # 2. Append anything else
    for k, v in data.items():
        if k not in ordered:
            ordered[k] = v
            
    return ordered

def order_all_results(results: List[Dict], field_order: List[str]) -> List[Dict]:
    """Reorder fields for all results."""
    return [order_fields_in_result(r, field_order) for r in results]

def is_name_field_name(name: str) -> bool:
    """Heuristic for identifying a name field."""
    low = name.lower()
    return any(k in low for k in ("name", "title", "business", "company"))

def is_suspicious_name_value(val: str) -> bool:
    """Detect junk values in name fields (IDs, obfuscation tokens, placeholders)."""
    if not val or not isinstance(val, str):
        return True
    v = val.strip()
    if len(v) < 2:
        return True
    
    # CASE 1: Pure numbers or phone patterns
    if v.isdigit():
        return True
    if PHONE_RE.match(v):
        return True
        
    # CASE 2: Justdial-specific obfuscation IDs (e.g. 022Pxx22...)
    # These often contain 'Xx22' (Justdial's token signature)
    up = v.upper()
    if 'XX22' in up or 'BZDET' in up:
        return True
        
    # CASE 3: Common Justdial city code prefixes for IDs
    if re.search(r'^0(?:22|79|11|80|44|33)P[a-zA-Z]{2}', v):
        return True
    
    # CASE 4: Justdial long digit/uppercase blocks
    if re.search(r'[A-Z0-9]{15,}', v) or re.search(r'\d{10,}', v):
        return True
        
    # CASE 5: Long numeric-heavy strings (likely IDs)
    nums = sum(c.isdigit() for c in v)
    if len(v) > 15 and nums > (len(v) * 0.4):
        return True
        
    # CASE 5: Placeholder text
    low = v.lower()
    placeholders = (
        "click here", "show number", "loading", "sponsored", "advertisement", 
        "view details", "justdial", "verified", "jd verified", "user reviews",
        "send enquiry", "best deals", "nct", "categories", "trending"
    )
    if low in placeholders or any(p in low for p in ("justdial", "verified", "nct-")):
        return True
        
    # CASE 6: Location-heavy names (e.g. "Business Name Near Landmark City")
    # These aren't "junk" but we want to trigger healing to get the clean name.
    if len(v) > 30 and any(k.lower() in v.lower() for k in (" Near ", " Opp ", " Opposite ", " Beside ", " Behind ", " Next to ", " Nr ", " Bhd ")):
        return True

    # CASE 7: NCT-style ID strings
    if re.search(r'nct-\d+', low):
        return True


    return False

def is_suspicious_phone_value(val: str) -> bool:
    """Detect junk phone values (timestamps, IDs, too long, too short)."""
    if not val or not isinstance(val, str):
        return True
    
    # CASE 0: Common placeholder text
    low = val.lower().strip()
    placeholders = ("show number", "click here", "call now", "view details", "enquire", "loading", "verified", "contact")
    if any(p in low for p in placeholders):
        return True

    # CASE 1: Multi-number handling
    if "," in val:
        parts = [p.strip() for p in val.split(",")]
        # If all parts are valid, return False (not suspicious)
        # If any part is extremely suspicious, the whole might be flagged, but let's be lenient
        valid_parts = [p for p in parts if not is_suspicious_phone_value(p)]
        return len(valid_parts) == 0

    v = re.sub(r'[\s\-().+]', '', val)
    if not v or not any(c.isdigit() for c in v):
        return True
    
    # CASE 2: Length check (India standard 10-12, global 7-15)
    if not (7 <= len(v) <= 15):
        return True
    
    # CASE 2: JD internal codes and static marketing numbers
    up = val.upper()
    # 08904249574, 08511370946, 08123564506 are confirmed static JD virtual numbers leaked from ad units
    blacklist = (
        'XX22', 'BZDET', 'PXX22', 'M7F8', 'NCT-', 
        '08904249574', '08511370946', '08123564506', '08888888888'
    )
    if any(k in up for k in blacklist):
        return True
    
    # CASE 3: JD City-wide lead numbers (repeating 8s or generic 800-like patterns)
    v = re.sub(r'\D', '', val)
    if len(v) >= 10:
        if '88888' in v or '99999' in v:
            return True
        if v.startswith('1800') or v.startswith('0800'):
            return True

    # CASE 4: Length check (India standard 10-12, global 7-15)
    if not (7 <= len(v) <= 15):
        return True

    # CASE 5: Timestamp-like IDs (e.g. 140116185952)
    if v.startswith(('1', '2')) and len(v) > 12:
        return True
    
    # CASE 6: Repeat digits (e.g. 9999999999)
    if len(v) >= 10 and len(set(v)) <= 2: # Very low entropy (e.g. 9998999999)
        return True
        
    return False

def normalize_record_fields(data: Dict, field_order: List[str]) -> None:
    """In-place normalization of record fields."""
    for name in field_order:
        if name not in data:
            data[name] = None
        elif isinstance(data[name], str):
            data[name] = data[name].strip() or None

# ── Concurrency ───────────────────────────────────────────────────────────────

class AdaptiveConcurrencyPool:
    """
    Worker pool that can dynamically resize based on success/failure rates.
    """
    def __init__(self, initial_concurrency: int):
        self.concurrency = initial_concurrency
        self.semaphore = asyncio.Semaphore(initial_concurrency)
        self._lock = asyncio.Lock()
        self.success_count = 0
        self.failure_count = 0
        
    async def acquire(self):
        """Acquire a worker from the pool."""
        await self.semaphore.acquire()

    def release(self):
        """Release a worker back to the pool."""
        self.semaphore.release()

    def record(self, success: bool):
        """Record success or failure to adapt concurrency later."""
        if success:
            self.success_count += 1
        else:
            self.failure_count += 1
            
    @property
    def current(self) -> int:
        """Current concurrency limit."""
        return self.concurrency

    async def resize(self, new_size: int):
        """Safely resize the pool."""
        async with self._lock:
            if new_size == self.concurrency:
                return
            diff = new_size - self.concurrency
            if diff > 0:
                # Increasing: release more
                for _ in range(diff):
                    self.semaphore.release()
            else:
                # Decreasing: acquire (not easily reversible without state)
                pass
            self.concurrency = new_size

    async def __aenter__(self):
        await self.acquire()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        self.release()

# ── Domain-Specific Helpers ───────────────────────────────────────────────────

def get_address_selectors(url: str = "") -> List[str]:
    """Common address selectors, potentially tuned by domain."""
    base = [
        ".address", "#address", "[itemprop='address']", ".location",
        ".contact-info", ".addr", "address", ".adr"
    ]
    if "justdial.com" in url:
        base.extend([
            ".jd_address", "#fulladdress", "span.mre", 
            ".adr_address", ".cont_fl_addr", ".lng_add"
        ])
    return base
