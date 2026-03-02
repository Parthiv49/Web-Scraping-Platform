"""
Unified Phone Number Extractor
==============================
Consolidates all phone extraction logic into one robust module.
Handles:
- JustDial's "Show Number" / "Contact Information" modal
- tel: links (both visible and hidden behind clicks)
- WhatsApp URL phone extraction (wa.me, web.whatsapp.com)
- CSS font-face obfuscation (JustDial-specific)
- Multi-number extraction from modals
- Clipboard-based phone copying
- Listing-page per-container extraction (avoids cross-contamination)
"""

import re
import asyncio
import logging
from typing import Optional, List, Dict, Any
from playwright.async_api import Page, ElementHandle

logger = logging.getLogger(__name__)

# ── Phone Number Patterns ─────────────────────────────────────────────────────

# Indian phone: +91/0 prefix optional, starts with 6-9, 10 digits
INDIAN_PHONE_RE = re.compile(
    r'(?:(?:\+|0{0,2})91[\s\-]?)?[6789]\d{9}'
)

# General phone: 7-15 digits with separators
GENERAL_PHONE_RE = re.compile(
    r'(?:\+?\d{1,3}[\s\-]?)?\(?\d{1,5}\)?[\s\-]?\d{3,5}[\s\-]?\d{4,10}'
)

# JustDial virtual/tracking numbers to blacklist
JD_BLACKLIST = {
    '08904249574', '08511370946', '08123564506', '08888888888',
    '09999999999', '08999999999',
}

# Suspicious patterns
SUSPICIOUS_PATTERNS = re.compile(
    r'XX22|BZDET|PXX22|M7F8|NCT-', re.IGNORECASE
)

PLACEHOLDER_KEYWORDS = (
    "show number", "click here", "call now", "view details",
    "enquire", "loading", "verified", "contact", "send enquiry",
    "whatsapp", "get best", "free listing", "advertise",
)


def is_valid_phone(val: str) -> bool:
    """Check if a value looks like a real phone number (not junk/placeholder)."""
    if not val or not isinstance(val, str):
        return False

    low = val.lower().strip()

    # Check for placeholder text
    if any(p in low for p in PLACEHOLDER_KEYWORDS):
        return False

    # Handle comma-separated multi-numbers
    if "," in val:
        parts = [p.strip() for p in val.split(",")]
        return any(is_valid_phone(p) for p in parts)

    # Strip non-digit characters for length check
    digits = re.sub(r'\D', '', val)
    if not digits or len(digits) < 7 or len(digits) > 15:
        return False

    # Check blacklist
    if digits in JD_BLACKLIST or any(digits.endswith(b) for b in JD_BLACKLIST):
        return False

    # Check suspicious patterns
    if SUSPICIOUS_PATTERNS.search(val.upper()):
        return False

    # Toll-free / vanity
    if digits.startswith('1800') or digits.startswith('0800'):
        return False

    # Repeating digits (very low entropy)
    if len(digits) >= 10 and len(set(digits)) <= 2:
        return False

    # Blocks of 5+ repeated digits
    if re.search(r'(\d)\1{4,}', digits):
        return False

    # Timestamp-like IDs
    if digits.startswith(('1', '2')) and len(digits) > 12:
        return False

    return True


def extract_phones_from_text(text: str) -> List[str]:
    """Extract all valid phone numbers from a text string."""
    if not text:
        return []

    phones = []
    # Try Indian pattern first
    for match in INDIAN_PHONE_RE.finditer(text):
        num = match.group(0).strip()
        if is_valid_phone(num):
            phones.append(num)

    # Fall back to general pattern if no Indian phones found
    if not phones:
        for match in GENERAL_PHONE_RE.finditer(text):
            num = match.group(0).strip()
            if is_valid_phone(num):
                phones.append(num)

    # Deduplicate by digit-only form
    seen = set()
    unique = []
    for p in phones:
        key = re.sub(r'\D', '', p)
        if key not in seen:
            seen.add(key)
            unique.append(p)

    return unique


async def dismiss_popups(page: Page) -> None:
    """Close common popups, modals, cookie banners, and JustDial overlays."""
    try:
        # Press Escape first — this closes most modals reliably
        try:
            await page.keyboard.press("Escape")
            await asyncio.sleep(0.15)
        except Exception:
            pass

        await page.evaluate(r"""() => {
            const closeSelectors = [
                // JustDial Contact Information modal — the X button
                // (must come first so it's clicked before generic selectors)
                'svg[data-testid="CloseIcon"]',
                'button:has(svg)', // X icon buttons
                '[class*="contact"] [class*="close"]',
                '[class*="contact"] button',
                // JustDial specific
                '.jd-overlay-close', '.close-pop', '#close_pop',
                'span.jdicon-close', '.jd-modal .close',
                '[class*="modal"i] [class*="close"i]',
                '[class*="overlay"i] [class*="close"i]',
                // Generic
                '.modal .close', '.modal-close', '[data-dismiss="modal"]',
                '.popup-close', '.overlay-close',
                'button[aria-label="Close"]', 'button[aria-label="close"]',
                'button.close', '.ReactModal__Overlay button',
            ];
            for (const sel of closeSelectors) {
                try {
                    // Click ALL matching close buttons, not just the first
                    const els = document.querySelectorAll(sel);
                    for (const el of els) {
                        if (el.offsetHeight > 0 || el.offsetWidth > 0) {
                            el.click();
                        }
                    }
                } catch(e) {}
            }
            // Also try removing blocking overlays and visible modals
            for (const el of document.querySelectorAll(
                '.modal-backdrop, .overlay, .popup-overlay, ' +
                '[class*="modal"i][style*="display: block"], ' +
                '[role="dialog"]'
            )) {
                try {
                    // Try clicking its close button first
                    const closeBtn = el.querySelector('[class*="close"], button[aria-label], svg');
                    if (closeBtn) closeBtn.click();
                    // Then hide it
                    el.style.display = 'none';
                } catch(e) {}
            }
        }""")
        await asyncio.sleep(0.2)
    except Exception:
        pass


async def extract_phone_from_container(
    page: Page,
    container: ElementHandle,
    click_reveal: bool = True,
) -> Optional[str]:
    """
    Extract phone number from a listing container element.
    This is the primary function for listing-page scraping.
    
    Strategy:
    1. Check for visible tel: links inside the container
    2. Check data attributes (data-phone, data-tel, etc.)
    3. Click "Show Number" button inside the container
    4. Wait for and read the Contact Information modal
    5. Close the modal and return
    """
    if not container:
        return None

    # ── 0. Dismiss any STALE modal from a previous container extraction ──
    # This prevents cross-contamination: leftover modals from container N
    # being read as if they belong to container N+1.
    if click_reveal:
        await dismiss_popups(page)

    # ── 1. Check visible tel: links inside container ──
    try:
        tel_links = await container.query_selector_all('a[href^="tel:"]')
        for tel in tel_links:
            href = await tel.get_attribute("href")
            if href:
                num = href.replace("tel:", "").strip().split("?")[0]
                if is_valid_phone(num):
                    logger.info(f"📱 Phone from tel: link: {num}")
                    return num
    except Exception:
        pass

    # ── 2. Check data attributes ──
    try:
        for attr in ('data-phone', 'data-tel', 'data-number', 'data-mobile',
                      'data-clipboard-text', 'data-contact'):
            val = await container.evaluate(f"el => el.querySelector('[{attr}]')?.getAttribute('{attr}')")
            if val and is_valid_phone(val):
                logger.info(f"📱 Phone from data-attr '{attr}': {val}")
                return val
    except Exception:
        pass

    # ── 3. Check for phone number already visible in text ──
    try:
        phone_text = await container.evaluate(r"""(el) => {
            const phoneSelectors = [
                'span.callcontent', '.callNowAnchor', '[class*="phone"]',
                '[class*="mobile"]', '[class*="contact-num"]', '.tel',
                '.phn', 'span.cont_fl_addr', '.contact-info span'
            ];
            for (const sel of phoneSelectors) {
                const found = el.querySelector(sel);
                if (found) {
                    const t = found.innerText?.trim();
                    if (t && /[6789]\d{9}/.test(t.replace(/\D/g, ''))) return t;
                    const h = found.getAttribute('href');
                    if (h && h.startsWith('tel:')) return h.replace('tel:', '');
                }
            }
            return null;
        }""")
        if phone_text and is_valid_phone(phone_text):
            logger.info(f"📱 Phone from visible text: {phone_text}")
            return phone_text
    except Exception:
        pass

    if not click_reveal:
        return None

    # ── 4. Click "Show Number" button ──
    try:
        show_btn = None
        btn_selectors = [
            'span.callcontent', 'a.callNowAnchor',
            '[class*="callnow"]', '[class*="show_number"]', '[class*="showNumber"]',
            '[class*="show-number"]', 'button:has-text("Show Number")',
            'a:has-text("Show Number")', 'span:has-text("Show Number")',
            'button:has-text("Show")', 'a:has-text("Show")',
        ]
        for sel in btn_selectors:
            try:
                btn = await container.query_selector(sel)
                if btn and await btn.is_visible():
                    p_text = await btn.evaluate("e => e.parentElement?.innerText?.toLowerCase() || ''")
                    if 'free listing' in p_text or 'advertise' in p_text:
                        continue
                    show_btn = btn
                    break
            except Exception:
                continue

        if not show_btn:
            return None

        # Try to get tel: href before clicking
        try:
            tel_href = (await show_btn.get_attribute("href") or "").strip()
            if tel_href.startswith("tel:"):
                num = tel_href.replace("tel:", "").strip().split("?")[0]
                if is_valid_phone(num):
                    logger.info(f"📱 Phone from button href: {num}")
                    return num
        except Exception:
            pass

        # Click to reveal
        try:
            await show_btn.scroll_into_view_if_needed()
            await show_btn.hover()
            await asyncio.sleep(0.1)
            await show_btn.click(timeout=3000)
            logger.info(f"🖱️ Clicked Show Number button in container")
            await asyncio.sleep(0.8)
        except Exception as e:
            logger.debug(f"Show Number click failed: {e}")
            return None

        # ── 5a. Quick check: did a tel: link appear in the container? ──
        try:
            quick_phone = await container.evaluate(r"""(el) => {
                // Check for newly revealed tel: links
                const tels = el.querySelectorAll('a[href^="tel:"]');
                for (const a of tels) {
                    const n = a.href.replace('tel:', '').split('?')[0].trim();
                    if (n && /[6789]\d{9}/.test(n.replace(/\D/g, ''))) return n;
                }
                // Check for inline text reveal (digits replacing placeholder)
                const spans = el.querySelectorAll('span.callcontent, .callNowAnchor, [class*="phone"]');
                for (const s of spans) {
                    const t = (s.innerText || '').trim();
                    if (/[6789]\d{9}/.test(t.replace(/\D/g, ''))) return t;
                }
                return null;
            }""")
            if quick_phone and is_valid_phone(quick_phone):
                logger.info(f"📱 Phone from quick post-click check: {quick_phone}")
                await dismiss_popups(page)
                return quick_phone
        except Exception:
            pass

        # ── 5b. Wait for modal (shorter timeout, container-scoped to avoid cross-contamination) ──
        phone = await _wait_for_phone_modal(page, timeout_seconds=4, for_container=True)
        if phone:
            await dismiss_popups(page)
            return phone

    except Exception as e:
        logger.debug(f"Container phone extraction failed: {e}")

    await dismiss_popups(page)
    return None


async def reveal_phone_on_page(
    page: Page,
    target_el: Optional[ElementHandle] = None,
) -> Optional[str]:
    """
    Reveal phone number on a detail/standalone page.
    Used for detail page scraping where there's a single business entry.
    """
    try:
        await dismiss_popups(page)

        # ── 1. Pre-check: visible tel: links in main content ──
        pre_phones = await page.evaluate(r"""() => {
            const primeSelectors = [
                '.jd_bt_cont .fn', '.cont_fl_addr',
                '.contact-info-address', '.full-address',
                '#vCard h1', '.business-info .name',
                '.contact-info', '.contactinfo',
                '#mainContent', 'main', 'article'
            ];
            const results = [];
            for (const sel of primeSelectors) {
                const el = document.querySelector(sel);
                if (!el) continue;
                const telLinks = el.querySelectorAll('a[href^="tel:"]');
                for (const a of telLinks) {
                    const num = a.href.replace('tel:', '').split('?')[0].trim();
                    if (num && /[6789]\d{9}/.test(num.replace(/\D/g, ''))) results.push(num);
                }
                const regex = /(?:(?:\+|0)?91[\s-]?)?[6789]\d{9}/g;
                const matches = (el.innerText || '').match(regex);
                if (matches) results.push(...matches);
            }
            return [...new Set(results)];
        }""")

        if pre_phones:
            valid = [p for p in pre_phones if is_valid_phone(p)]
            if valid:
                result = ", ".join(valid[:3])
                logger.info(f"📱 Pre-check phone found: {result}")
                return result

        # ── 2. Click target element or find reveal button ──
        clicked = False

        if target_el:
            try:
                txt = (await target_el.inner_text() or "").lower()
                if any(kw in txt for kw in ("show", "call", "number", "phone", "contact")):
                    await target_el.scroll_into_view_if_needed()
                    await target_el.hover()
                    await asyncio.sleep(0.1)
                    await target_el.click(timeout=3000)
                    clicked = True
                    logger.info(f"🖱️ Clicked target element for phone reveal")
                    await asyncio.sleep(1.0)
            except Exception:
                pass

        if not clicked:
            reveal_selectors = [
                'button:has-text("Show Number")', 'a:has-text("Show Number")',
                'span:has-text("Show Number")', '.callnow-btn', '.show-number',
                '.contactbutton', 'a.callnow', 'span.callcontent',
                '[class*="show-number"]', '[class*="show_number"]',
                'button:has-text("Show")', 'button:has-text("Call Now")',
                'button:has-text("Show contact details")',
            ]

            for sel in reveal_selectors:
                try:
                    els = await page.query_selector_all(sel)
                    for el in els:
                        if not await el.is_visible():
                            continue
                        is_noise = await page.evaluate("""(el) => {
                            let curr = el;
                            while (curr) {
                                const cls = (curr.className || '').toString().toLowerCase();
                                const id = (curr.id || '').toString().toLowerCase();
                                if (cls.includes('sidebar') || cls.includes('related') ||
                                    cls.includes('similar') || cls.includes('footer') ||
                                    cls.includes('sponsored') || cls.includes('bestdeal') ||
                                    id.includes('sidebar') || id.includes('related')) return true;
                                curr = curr.parentElement;
                            }
                            return false;
                        }""", el)
                        if is_noise:
                            continue

                        p_text = await el.evaluate("e => e.parentElement?.innerText || ''")
                        if 'Free Listing' in p_text or 'Advertise' in p_text:
                            continue

                        txt = (await el.inner_text() or "").strip()
                        if re.search(r'\d{7,}', re.sub(r'[\s\-().+]', '', txt)):
                            phones = extract_phones_from_text(txt)
                            if phones:
                                return ", ".join(phones[:3])

                        try:
                            await el.hover()
                            await asyncio.sleep(0.1)
                            await el.click(timeout=3000)
                            clicked = True
                            logger.info(f"🖱️ Clicked reveal button: {sel}")
                            await asyncio.sleep(1.0)
                            break
                        except Exception:
                            continue
                except Exception:
                    continue
                if clicked:
                    break

        # ── 3. Wait for modal/popup phone reveal ──
        if clicked:
            phone = await _wait_for_phone_modal(page, timeout_seconds=10)
            if phone:
                await dismiss_popups(page)
                return phone

        # ── 4. Data attribute fallback ──
        try:
            for attr in ('data-phone', 'data-tel', 'data-number', 'data-mobile'):
                val = await page.evaluate(f"""() => {{
                    const el = document.querySelector('[{attr}]');
                    return el ? el.getAttribute('{attr}') : null;
                }}""")
                if val and is_valid_phone(val):
                    logger.info(f"📱 Phone from data attribute: {val}")
                    return val
        except Exception:
            pass

        # ── 5. Page-wide tel: scan ──
        try:
            tel_val = await page.evaluate(r"""() => {
                const results = [];
                const links = document.querySelectorAll('a[href^="tel:"]');
                for (const a of links) {
                    const num = a.href.replace('tel:', '').split('?')[0].trim();
                    if (num && /\d{7,}/.test(num.replace(/\D/g, ''))) results.push(num);
                }
                return results;
            }""")
            if tel_val:
                valid = [p for p in tel_val if is_valid_phone(str(p))]
                if valid:
                    result = ", ".join(valid[:3])
                    logger.info(f"📱 Phone from page-wide tel: scan: {result}")
                    return result
        except Exception:
            pass

    except Exception as e:
        logger.debug(f"reveal_phone_on_page failed: {e}")

    await dismiss_popups(page)
    return None


async def _wait_for_phone_modal(page: Page, timeout_seconds: int = 10, for_container: bool = False) -> Optional[str]:
    """
    Wait for a phone number to appear in a modal/dialog/popup.
    Handles JustDial's "Contact Information" modal specifically.
    
    Args:
        for_container: When True, only check for actual modal dialogs (Priority 1).
                       Skips page-wide content scan to avoid cross-contamination
                       between listing cards on listing pages.
    """
    iterations = int(timeout_seconds / 0.5)
    skip_main = for_container  # Pass to JS to conditionally skip page-wide scan

    for attempt in range(iterations):
        try:
            content = await page.evaluate(r"""(skipMainContent) => {
                // ── Priority 1: Contact Information / Phone Modal ──
                const dialogSelectors = [
                    '.contact-info-modal', '[class*="contactinfo" i]',
                    '[class*="enquirymodal" i]', '.modal[style*="display: block"]',
                    '.modal.show', '.popup:not([style*="display: none"])',
                    '[role="dialog"]', '[class*="modal"i]:not(.modal-backdrop)',
                    '.jd-modal', '.contact-details-modal',
                    '.business-contact-modal'
                ];

                for (const sel of dialogSelectors) {
                    try {
                        const dialogs = document.querySelectorAll(sel);
                        for (const cont of dialogs) {
                            if (!cont.offsetHeight || !cont.offsetWidth) continue;
                            const t = (cont.innerText || '').trim();
                            if (!t || t.toLowerCase().includes('loading')) continue;

                            // Gather phone matches from modal text
                            const regex = /(?:(?:\+|0)?91[\s-]?)?[6789]\d{9}|(?:0\d{2,4})[\s-]?\d{6,8}/g;
                            const matches = t.match(regex);
                            if (!matches || matches.length === 0) continue;

                            // If the modal has input fields (e.g. Send Enquiry form),
                            // exclude any phone number that appears inside an input
                            // (that's the USER's phone, not the business's)
                            const hasInputs = cont.querySelector('input[type="text"], input[type="tel"], textarea');
                            let filteredPhones = [...new Set(matches)];
                            if (hasInputs) {
                                const inputValues = new Set();
                                for (const inp of cont.querySelectorAll('input, textarea')) {
                                    const v = (inp.value || '').replace(/\D/g, '');
                                    if (v.length >= 7) inputValues.add(v);
                                }
                                if (inputValues.size > 0) {
                                    filteredPhones = filteredPhones.filter(p => {
                                        const digits = p.replace(/\D/g, '');
                                        // Keep the phone if it doesn't match any input value
                                        for (const iv of inputValues) {
                                            if (digits === iv || digits.endsWith(iv) || iv.endsWith(digits)) return false;
                                        }
                                        return true;
                                    });
                                }
                            }

                            if (filteredPhones.length > 0) {
                                return JSON.stringify({source: 'modal', phones: filteredPhones});
                            }
                        }
                    } catch(e) {}
                }

                // ── Priority 2: Main content area phone spans ──
                // SKIP when called from container-scoped extraction to avoid
                // cross-contamination (reading phones from OTHER listings on the page)
                if (!skipMainContent) {
                    const mainSelectors = [
                        '.cont_fl_addr', '.jd_bt_cont', '#vCard',
                        '.contactinfo', '.business-info', '.contact-info',
                        '#mainContent'
                    ];
                    for (const sel of mainSelectors) {
                        const el = document.querySelector(sel);
                        if (el) {
                            const regex = /(?:(?:\+|0)?91[\s-]?)?[6789]\d{9}/g;
                            const matches = el.innerText?.match(regex);
                            if (matches && matches.length > 0) {
                                return JSON.stringify({source: 'main_content', phones: [...new Set(matches)]});
                            }
                        }
                    }
                }

                // ── Priority 3: Visible phone-like tel: links ──
                // When container-scoped, skip page-wide tel: scan too
                if (!skipMainContent) {
                    const telLinks = document.querySelectorAll('a[href^="tel:"]');
                    const telPhones = [];
                    for (const a of telLinks) {
                        if (!a.offsetHeight && !a.offsetWidth) continue;
                        const num = a.href.replace('tel:', '').split('?')[0].trim();
                        if (num && /[6789]\d{9}/.test(num.replace(/\D/g, ''))) telPhones.push(num);
                    }
                    if (telPhones.length > 0) {
                        return JSON.stringify({source: 'tel_links', phones: [...new Set(telPhones)]});
                    }
                }

                return null;
            }""", skip_main)

            if content:
                import json as _json
                try:
                    data = _json.loads(content)
                    phones_raw = data.get("phones", [])
                    valid_phones = []
                    seen_digits = set()
                    for p in phones_raw:
                        clean = re.sub(r'\D', '', p.strip())
                        if clean not in seen_digits and is_valid_phone(p.strip()):
                            seen_digits.add(clean)
                            valid_phones.append(p.strip())

                    if valid_phones:
                        result = ", ".join(valid_phones[:5])
                        logger.info(f"📱 Modal phone ({data.get('source', '?')}): {result}")
                        return result
                except Exception:
                    phones = extract_phones_from_text(str(content))
                    if phones:
                        return ", ".join(phones[:5])

        except Exception:
            pass

        await asyncio.sleep(0.5)

    return None


# ── Legacy compatibility wrappers ──

async def extract_phone_from_listing(page: Page, item: ElementHandle) -> str:
    """Legacy wrapper for extract_phone_from_container."""
    result = await extract_phone_from_container(page, item, click_reveal=True)
    return result or ""


async def get_phone(page: Page, card: ElementHandle) -> str:
    """Legacy wrapper for extract_phone_from_container."""
    result = await extract_phone_from_container(page, card, click_reveal=True)
    return result or ""
