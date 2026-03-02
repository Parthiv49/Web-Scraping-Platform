import re as _re
import asyncio
import logging
from typing import Optional, List, Dict, Any, Union
from urllib.parse import urljoin, urlparse
from playwright.async_api import Page, ElementHandle
from services.clipboard_interceptor import ClipboardInterceptor

logger = logging.getLogger(__name__)

# Shared instance of clipboard interceptor
_clipboard_interceptor = ClipboardInterceptor()

def extract_coords_from_url(url: str) -> Optional[str]:
    """Extract lat,lng from Google Maps or similar URLs."""
    if not url: return None
    import re
    # 1. Handle query=lat,lng
    query_match = re.search(r'query=([-+]?\d+\.\d+),([-+]?\d+\.\d+)', url)
    if query_match:
        return f"{query_match.group(1)},{query_match.group(2)}"
    # 2. Handle @lat,lng
    at_match = re.search(r'@([-+]?\d+\.\d+),([-+]?\d+\.\d+)', url)
    if at_match:
        return f"{at_match.group(1)},{at_match.group(2)}"
    # 3. Handle ll=lat,lng
    ll_match = re.search(r'll=([-+]?\d+\.\d+),([-+]?\d+\.\d+)', url)
    if ll_match:
        return f"{ll_match.group(1)},{ll_match.group(2)}"
    # 4. Handle !3d(!)lat!4d(!)lng (Internal Google Maps format)
    lat_match = re.search(r'!3d([-+]?\d+\.\d+)', url)
    lng_match = re.search(r'!4d([-+]?\d+\.\d+)', url)
    if lat_match and lng_match:
        return f"{lat_match.group(1)},{lng_match.group(2)}"
    # 5. Generic format match
    generic_match = re.search(r'([-+]?\d+\.\d+)[,/]([-+]?\d+\.\d+)', url)
    if generic_match:
        return f"{generic_match.group(1)},{generic_match.group(2)}"
    return None

def extract_whatsapp_from_url(url: str) -> Optional[str]:
    """Extract phone number from WhatsApp (wa.me, web.whatsapp.com, api.whatsapp.com) URLs."""
    if not url: return None
    import re
    from urllib.parse import urlparse, parse_qs
    
    logger.debug(f"WhatsApp: Extracting from URL: {url}")
    
    # 1. Standard format: wa.me/number or whatsapp://send?phone=number or whatsapp:<number>
    if "wa.me/" in url or url.startswith("whatsapp:"):
        match = re.search(r'(?:wa\.me/|whatsapp:)([+]?\d{7,15})', url)
        if match: 
            return match.group(1).replace('+', '')
        
    # 2. Query parameter: ?phone=<number>
    try:
        parsed = urlparse(url)
        params = parse_qs(parsed.query)
        if 'phone' in params:
            val = params['phone'][0].strip().replace('+', '')
            if val.isdigit(): return val
    except Exception:
        pass
        
    # 3. Generic digits in URL after phone= or number=
    # Support 7-15 digits (JustDial often has shorter local numbers or long international ones)
    match = re.search(r'(?:phone|number|tel|to)=([+]?\d{7,15})', url)
    if match: 
        val = match.group(1).replace('+', '')
        if val.isdigit(): return val
    
    # 4. Final attempt: Extract ANY string of 10-15 digits if the URL contains 'whatsapp' or 'wa.me'
    if "whatsapp" in url.lower() or "wa.me" in url.lower():
        match = re.search(r'(\d{10,15})', url)
        if match: return match.group(0)

    return None

def is_xpath_selector(selector: str) -> bool:
    """Helper to determine if a selector is an XPath expression."""
    sel = (selector or "").strip()
    return sel.startswith('//') or sel.startswith('(//') or sel.startswith('xpath=')

async def get_elements(page: Page, selector: str) -> List[ElementHandle]:
    """Robust element selector that works for both CSS and XPath."""
    try:
        if is_xpath_selector(selector):
            return await page.query_selector_all(f"xpath={selector}")
        else:
            return await page.query_selector_all(selector)
    except Exception as e:
        logger.error(f"Error getting elements with selector '{selector}': {e}")
        return []

async def extract_value(
    page: Page,
    element: ElementHandle,
    attribute: str,
    field_name: str = "",
) -> str:
    """
    Pure raw value extraction from the selected element only.
    No fallbacks, no cleaning, no smart repairs, no page-wide searches.
    """
    try:
        # Allow None element for certain attributes that can do page-wide searches
        if not element and attribute not in ("coordinates_url", "whatsapp_url", "clipboard", "phone_reveal"):
            return ""

        # 0. Phone Reveal (auto-click "Show Number" + modal extraction)
        #    Handles BOTH cases:
        #    a) Phone already visible as text/tel: link → reads directly (no click)
        #    b) Phone hidden behind "Show Number" dialog → clicks, reads modal
        if attribute == "phone_reveal":
            from services.phone_extractor import extract_phone_from_container, reveal_phone_on_page, is_valid_phone

            # Fast path 1: Try reading visible text from element
            if element:
                try:
                    txt = await element.evaluate("el => el.innerText?.trim() || ''")
                    if txt and is_valid_phone(txt):
                        return txt
                except Exception:
                    pass

                # Fast path 2: Check for tel: href on element or parent <a>
                try:
                    tel = await element.evaluate("""el => {
                        // Check self
                        if (el.tagName === 'A' && el.href?.startsWith('tel:'))
                            return el.href.replace('tel:', '').split('?')[0].trim();
                        // Check parent <a>
                        const a = el.closest('a[href^="tel:"]');
                        if (a) return a.href.replace('tel:', '').split('?')[0].trim();
                        // Check child <a>
                        const child = el.querySelector('a[href^="tel:"]');
                        if (child) return child.href.replace('tel:', '').split('?')[0].trim();
                        return '';
                    }""")
                    if tel and is_valid_phone(tel):
                        return tel
                except Exception:
                    pass

                # Slow path: container-scoped extraction (clicks Show Number if needed)
                val = await extract_phone_from_container(page, element, click_reveal=True)
                if val:
                    return val

            # Fallback to page-wide reveal
            val = await reveal_phone_on_page(page, target_el=element)
            return val or ""

        # 1. Clipboard Interception (from the selected element only)
        if attribute == "clipboard":
            val = await _try_clipboard_extraction(page, element, field_name)
            return val or ""

        # 2. Coordinates (from the selected element's URL only)
        if attribute == "coordinates_url":
            val = await _find_coordinates_url(page, element)
            return val or ""

        # 2b. WhatsApp (from the selected element's URL only)
        if attribute == "whatsapp_url":
            val = await _find_whatsapp_url(page, element)
            # SAFETY: Ensure we only return a numeric string, never button text
            if val and any(c.isdigit() for c in val):
                return val
            return ""

        # 3. Standard Text (Raw)
        if attribute == "text":
            return await _extract_text_smart(element)

        # 4. Standard Attributes
        if attribute == "href":
            val = await element.get_attribute("href")
            return urljoin(page.url, val) if val else ""

        if attribute == "src":
            val = await element.get_attribute("src")
            return urljoin(page.url, val) if val else ""

        # Generic attribute
        val = await element.get_attribute(attribute)
        return (val or "").strip()

    except Exception as e:
        logger.error(f"Error in raw extract_value for {field_name}: {e}")
        return ""

async def _dismiss_popups(page: Page):
    """Close any overlay/popup/modal that may block interaction."""
    try:
        await page.evaluate("""() => {
            // Close JustDial-style modals
            const closeSelectors = [
                '.modal .close', '.modal-close', '[data-dismiss="modal"]',
                '.popup-close', '.overlay-close', 'button[aria-label="Close"]',
                '.jd-popup .close', '.enquiry-modal .close',
                'button.close', '.ReactModal__Overlay button',
            ];
            for (const sel of closeSelectors) {
                const el = document.querySelector(sel);
                if (el) { el.click(); }
            }
            // Remove any blocking overlays
            for (const el of document.querySelectorAll('.modal-backdrop, .overlay, .popup-overlay')) {
                el.remove();
            }
        }""")
        await asyncio.sleep(0.3)
    except Exception:
        pass

async def _find_coordinates_url(page: Page, element: ElementHandle) -> str:
    """
    Extract coordinates from the selected element.
    FAST PATH: Scan the page DOM for Google Maps URLs first (~10ms).
    SLOW PATH: Click element and capture popup/new-tab URL (3-5s fallback).
    """
    import re

    # ── FAST PATH 0: Scoped scan ──
    try:
        maps_data = await page.evaluate(r"""(scopeEl) => {
            const results = [];
            const root = scopeEl || document;
            
            // 1. Check <a> tags
            const links = root.querySelectorAll('a[href]');
            for (const a of links) {
                const h = a.href || a.getAttribute('href') || '';
                const txt = (a.innerText || '').toLowerCase();
                const aria = (a.getAttribute('aria-label') || '').toLowerCase();
                
                if (h.includes('google.com/maps') || h.includes('maps/search') || h.includes('maps/place') || 
                    h.includes('goo.gl/maps') || h.includes('maps.app.goo.gl') || 
                    txt.includes('get directions') || aria.includes('directions') || 
                    a.classList.contains('maps-icon') || a.querySelector('.jdicon-direction')) {
                    results.push(h);
                }
            }
            
            // 2. Check data-attributes and specific classes
            const items = root.querySelectorAll(
                '[data-lat], [data-latitude], [onclick*="maps"], ' +
                '.maps-icon, .jdicon-direction, .direction-btn, ' +
                '[class*="map"], [class*="direction"], [data-item*="map"]'
            );
            for (const el of items) {
                const lat = el.getAttribute('data-lat') || el.getAttribute('data-latitude');
                const lng = el.getAttribute('data-lng') || el.getAttribute('data-longitude');
                if (lat && lng) {
                    results.push(`${lat.trim()},${lng.trim()}`);
                }
                
                const href = el.getAttribute('href') || '';
                if (href.includes('maps')) results.push(href);

                const onclick = el.getAttribute('onclick') || '';
                if (onclick.includes('maps') || onclick.includes('query=')) results.push(onclick);
            }
            
            return results;
        }""", element)
        
        for m_url in (maps_data or []):
            coords = extract_coords_from_url(m_url)
            if coords:
                logger.info(f"Coordinates: FAST scoped scan found: {coords}")
                return coords
    except Exception as e:
        logger.debug(f"Coordinates: scoped scan failed: {e}")

    # ── FAST PATH 0.1: GLOBAL Page scan fallback (if scoped failed) ──
    # Essential for JustDial when the "Directions" button is outside the user's selected element
    try:
        global_maps = await page.evaluate(r"""() => {
            const results = [];
            // Check all buttons and anchors specifically
            const candidates = document.querySelectorAll('a[href*="maps"], [onclick*="maps"], .direction-btn, [data-lat]');
            for (const el of candidates) {
                const h = el.href || el.getAttribute('href') || el.getAttribute('onclick') || '';
                if (h) results.push(h);
                const lat = el.getAttribute('data-lat') || el.getAttribute('data-latitude');
                const lng = el.getAttribute('data-lng') || el.getAttribute('data-longitude');
                if (lat && lng) results.push(`${lat},${lng}`);
            }
            return results;
        }""")
        for m_url in (global_maps or []):
            coords = extract_coords_from_url(m_url)
            if coords:
                logger.info(f"Coordinates: GLOBAL page scan found: {coords}")
                return coords
    except Exception:
        pass

    # ── FAST PATH 1: Direct href/data attributes on the element ──
    if element:
        url = await _find_url_in_element(page, element, "href", "")
        if url:
            coords = extract_coords_from_url(urljoin(page.url, url))
            if coords:
                return coords
    
        # ── FAST PATH 2: Child <a> links inside the element ──
        try:
            child_urls = await element.evaluate("""el => {
                const links = el.querySelectorAll('a[href]');
                return Array.from(links).map(a => a.getAttribute('href') || '').filter(Boolean);
            }""")
            for href in (child_urls or []):
                coords = extract_coords_from_url(urljoin(page.url, href))
                if coords:
                    return coords
        except Exception:
            pass
    
        # ── FAST PATH 3: onclick / data-* attributes on the element ──
        try:
            js_urls = await element.evaluate("""el => {
                const results = [];
                const onclick = el.getAttribute('onclick') || '';
                if (onclick) results.push(onclick);
                for (const attr of el.attributes) {
                    if (attr.name.startsWith('data-') && attr.value) {
                        results.push(attr.value);
                    }
                }
                return results;
            }""")
            for val in (js_urls or []):
                coords = extract_coords_from_url(val)
                if coords:
                    return coords
        except Exception:
            pass
    
        # ── SLOW FALLBACK: Click and capture popup/new-tab URL ──
        try:
            await _dismiss_popups(page)
            await element.scroll_into_view_if_needed()

            try:
                # Intercept the target to avoid loading the whole map page
                async with page.expect_popup(timeout=4000) as popup_info:
                    await element.click(timeout=2000, force=True)
                
                popup_page = await popup_info.value
                popup_url = popup_page.url
                if popup_url == "about:blank":
                    for _ in range(4):
                        await asyncio.sleep(0.4)
                        popup_url = popup_page.url
                        if popup_url != "about:blank":
                            break
                
                logger.info(f"Coordinates: captured popup URL: {popup_url[:100]}")
                await popup_page.close()

                if popup_url and popup_url != "about:blank":
                    coords = extract_coords_from_url(popup_url)
                    if coords:
                        return coords
            except Exception as e:
                logger.debug(f"Coordinates: click/popup failed: {e}")
        except Exception as e:
            logger.debug(f"Coordinates: outer click/popup failed: {e}")
                
    # ── FINAL FALLBACK: Current Page URL ──
    coords = extract_coords_from_url(page.url)
    if coords:
        return coords

    return ""

async def _find_whatsapp_url(page: Page, element: ElementHandle = None, return_link: bool = False) -> str:
    """
    Extract WhatsApp number (or link) from the selected element.
    Enhanced with onclick/data-attr extraction, parent/child search, and click-to-capture.
    """
    import re as _re
    try:
        # ── FAST PATH 0: onclick / data-phone extraction (JustDial pattern) ──
        # JustDial WhatsApp buttons use onclick='whatsappFunc("919374903851")'
        # or similar patterns — extract the phone directly without popup
        if element:
            try:
                onclick_phone = await element.evaluate(r"""(el) => {
                    // Check element and ancestors for onclick with phone
                    let node = el;
                    for (let i = 0; i < 3 && node; i++) {
                        const onclick = node.getAttribute('onclick') || '';
                        if (onclick) {
                            const m = onclick.match(/phone[=:]\s*['"]?(\d{10,15})/i)
                                || onclick.match(/whatsapp\w*\(['"]?(\d{10,15})/i)
                                || onclick.match(/\(['"]?(91\d{10})['"]?\)/)
                                || (onclick.toLowerCase().includes('whatsapp') && onclick.match(/(\d{10,13})/));
                            if (m) return m[1];
                        }
                        // Check data attributes
                        const dw = node.getAttribute('data-wa') || node.getAttribute('data-phone') || '';
                        if (dw && /\d{10,}/.test(dw)) return dw.replace(/\D/g, '');
                        node = node.parentElement;
                    }
                    return null;
                }""")
                if onclick_phone:
                    logger.info(f"WhatsApp: Phone from onclick/data-attr: {onclick_phone}")
                    return onclick_phone
            except Exception:
                pass

        # ── FAST PATH 1: Direct link search ──
        if element:
            candidates = await element.evaluate(r"""(el) => {
                const results = [];
                const add = (u) => { if (u && u.length > 5) results.push(u); };
                
                // 1. Element itself
                if (el.tagName === 'A') add(el.href);
                for (const attr of el.attributes) {
                    if (attr.name.includes('href') || attr.name.includes('data-url') || attr.name.includes('data-href')) add(attr.value);
                }
                
                // 2. Parents (crucial for clicking icons/spans inside links)
                let p = el.parentElement;
                while (p && p !== document.body) {
                    if (p.tagName === 'A') add(p.href);
                    p = p.parentElement;
                }
                
                // 3. Children (Scan all links and specific WhatsApp patterns)
                const links = el.querySelectorAll('a[href], [onclick*="whatsapp"], [data-url*="whatsapp"]');
                for (const a of links) {
                    const u = a.href || a.getAttribute('data-url') || a.getAttribute('onclick') || '';
                    if (u) add(u);
                }
                
                return results;
            }""")
            
            for url in (candidates or []):
                full_url = urljoin(page.url, url)
                if any(x in full_url.lower() for x in ('wa.me', 'whatsapp.com', 'whatsapp/')):
                    logger.info(f"WhatsApp: Found candidate URL in element: {full_url[:100]}")
                    if return_link: return full_url
                    num = extract_whatsapp_from_url(full_url)
                    if num: return num

        # ── FAST PATH 2: Document scan ──
        doc_urls = await page.evaluate(r"""() => {
            return Array.from(document.querySelectorAll('a[href*="wa.me"], a[href*="whatsapp.com"], a[href*="whatsapp/"]'))
                .map(a => a.href);
        }""")
        for url in (doc_urls or []):
            if return_link: return url
            num = extract_whatsapp_from_url(url)
            if num: return num

        # ── SLOW PATH: Click and Capture ──
        if element:
            try:
                logger.info("WhatsApp: Attempting click-to-capture...")
                await _dismiss_popups(page)
                
                async with page.expect_popup(timeout=5000) as popup_info:
                    try:
                        await element.click(timeout=2000, force=True)
                    except:
                        await page.evaluate("el => (el.closest('a') || el.closest('button') || el).click()", element)
                
                popup_page = await popup_info.value
                popup_url = popup_page.url
                if popup_url == "about:blank":
                    for _ in range(6):
                        await asyncio.sleep(0.4)
                        if popup_page.url != "about:blank":
                            popup_url = popup_page.url
                            break
                
                await popup_page.close()
                if popup_url and popup_url != "about:blank":
                    logger.info(f"WhatsApp: Captured popup URL: {popup_url[:100]}")
                    # VALIDATE: Only accept URLs that are actually WhatsApp
                    if any(x in popup_url.lower() for x in ('wa.me', 'whatsapp.com', 'whatsapp/', 'api.whatsapp')):
                        if return_link: return popup_url
                        num = extract_whatsapp_from_url(popup_url)
                        if num: return num
                    else:
                        logger.debug(f"WhatsApp: Popup URL is NOT WhatsApp, ignoring: {popup_url[:80]}")
            except Exception as e:
                logger.debug(f"WhatsApp: click capture failed: {e}")

    except Exception as e:
        logger.debug(f"WhatsApp search error: {e}")
        
    return ""

async def _extract_text_smart(element: ElementHandle) -> str:
    """Extract raw text without any filtering."""
    try:
        text = await element.evaluate("el => el.innerText || el.textContent || ''")
        return text.strip()
    except: return ""

async def _try_clipboard_extraction(page: Page, element: ElementHandle, field_name: str) -> Optional[str]:
    """Extract data from the selected element via clipboard only. No fallbacks."""
    logger.debug(f"Clipboard extraction for '{field_name}': starting...")

    # Check common data attributes on the element
    for attr in ("data-clipboard-text", "data-copy", "data-copy-text", "data-clipboard-value"):
        val = await element.get_attribute(attr)
        if val:
            logger.info(f"Clipboard: found data in attribute '{attr}': {val[:60]}")
            return val

    # Dismiss any popups that might block the click
    await _dismiss_popups(page)

    # Inject clipboard interceptor BEFORE clicking
    try:
        await page.evaluate("""() => {
            window._interceptedClipboardData = null;
            
            if (!window._clipboardHooked) {
                try {
                    const origWrite = navigator.clipboard.writeText.bind(navigator.clipboard);
                    navigator.clipboard.writeText = async function(text) {
                        window._interceptedClipboardData = text;
                        try { return await origWrite(text); }
                        catch(e) { return Promise.resolve(); }
                    };
                } catch(e) {}
                
                try {
                    const origExec = document.execCommand.bind(document);
                    document.execCommand = function(cmd) {
                        if (cmd === 'copy') {
                            const sel = window.getSelection();
                            if (sel && sel.toString()) {
                                window._interceptedClipboardData = sel.toString();
                            }
                        }
                        return origExec.apply(document, arguments);
                    };
                } catch(e) {}
                
                window._clipboardHooked = true;
            } else {
                // Reset for a fresh capture
                window._interceptedClipboardData = null;
            }
        }""")
    except Exception as e:
        logger.debug(f"Clipboard hook injection failed: {e}")

    # Click the element
    try:
        await element.scroll_into_view_if_needed()
        await element.click(timeout=3000, force=True, delay=50)
    except Exception as click_err:
        logger.debug(f"Clipboard click failed, trying JS fallback: {click_err}")
        try:
            await element.evaluate("el => { el.focus(); el.click(); }")
        except Exception:
            pass

    # Poll for intercepted data
    for _ in range(20):
        await asyncio.sleep(0.15)
        try:
            data = await page.evaluate("window._interceptedClipboardData")
            if data:
                data = data.strip()
                logger.info(f"Clipboard: intercepted data: {data[:80]}")
                # Dismiss any popup that the click may have triggered
                await _dismiss_popups(page)
                return data
        except Exception:
            pass

    logger.info(f"Clipboard: click-to-intercept returned no data for '{field_name}'")

    # Dismiss any popup the click triggered (so it doesn't block subsequent extractions)
    await _dismiss_popups(page)
    return None

async def _find_url_in_element(page: Page, element: ElementHandle, attribute: str, current_val: str) -> Optional[str]:
    """Find a URL in the element's direct attributes only."""
    if attribute in ("href", "src") and current_val: return current_val
    for attr in ("href", "data-href", "data-url", "data-link", "data-original-href"):
        try:
            href = await element.get_attribute(attr)
            if href and href != "#" and not href.startswith("javascript:"): return href
        except Exception:
            pass
    return None
