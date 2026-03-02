"""
Clipboard Interceptor - Extract data from copy buttons and clipboard operations
"""
import asyncio
import logging
from typing import Optional, Dict, Any
from playwright.async_api import Page, ElementHandle

logger = logging.getLogger(__name__)


class ClipboardInterceptor:
    """
    Intercept clipboard operations and extract data from copy buttons.
    Handles various patterns used by websites for copy functionality.
    """
    
    # Copy button patterns
    COPY_BUTTON_SELECTORS = [
        '[class*="copy"]',
        '[class*="clipboard"]',
        '[aria-label*="copy"]',
        '[aria-label*="Copy"]',
        '[data-copy]',
        '[data-clipboard]',
        '[onclick*="copy"]',
        'button:has-text("Copy")',
        '.copy-btn',
        '.copy-button',
    ]
    
    # Data attribute patterns for clipboard data
    CLIPBOARD_DATA_ATTRS = [
        'data-clipboard-text',
        'data-copy',
        'data-copy-text',
        'data-copy-value',
        'data-clipboard-value',
        'data-value',
        'data-content',
    ]
    
    def __init__(self):
        self._clipboard_data: Optional[str] = None
        self._intercepted = False
    
    async def extract_clipboard_data(
        self, 
        page: Page, 
        element: ElementHandle,
        field_name: str = ""
    ) -> Optional[str]:
        """
        Attempt to extract clipboard/copy data from an element.
        
        Strategies:
        1. Check data attributes
        2. Find parent elements with data attributes
        3. Find sibling copy buttons
        4. Evaluate JavaScript to intercept clipboard via real click
        """
        self._clipboard_data = None
        self._intercepted = False
        
        # Strategy 1 & 2: Trace up the DOM for data attributes
        # Handles cases where a child element (like an icon or text) was selected instead of the button itself
        try:
            # Get attributes from element and its parents (up to 5 levels)
            trace_data = await element.evaluate(f"""(el) => {{
                const attrs = {self.CLIPBOARD_DATA_ATTRS};
                let curr = el;
                for (let i = 0; i < 5 && curr; i++) {{
                    for (const a of attrs) {{
                        const v = curr.getAttribute(a);
                        if (v && v.trim()) return v;
                    }}
                    curr = curr.parentElement;
                }}
                return null;
            }}""")
            
            if trace_data:
                logger.debug(f"Found clipboard data in element or ancestor: {trace_data[:50]}...")
                self._clipboard_data = trace_data
                self._intercepted = True
                return trace_data
        except Exception as e:
            logger.debug(f"Attribute trace failed: {e}")
        
        # Strategy 3: Find sibling copy buttons
        sibling_data = await self._find_sibling_copy_data(page, element)
        if sibling_data:
            self._clipboard_data = sibling_data
            self._intercepted = True
            return sibling_data
        
        # Strategy 4: Intercept clipboard write (Real Click Interaction)
        # Many sites (like JustDial) only copy on click
        logger.debug(f"🔍 Strategy 4: Click-to-intercept clipboard for {field_name}")
        intercepted_data = await self._click_and_intercept(page, element)
        if intercepted_data:
            self._clipboard_data = intercepted_data
            self._intercepted = True
            return intercepted_data
        
        return None

    async def _click_and_intercept(self, page: Page, element: ElementHandle) -> Optional[str]:
        """
        Intersects the clipboard API, clicks the element, and waits for data.
        """
        try:
            # 0. Identify the target frame (crucial for iframes)
            frame = None
            try:
                frame = await element.owner_frame()
            except: pass
            frame = frame or page.main_frame

            # 1. Inject interceptor into the target frame
            await frame.evaluate("""() => {
                window._interceptedClipboardData = null;
                
                // Strategy A: Hook navigator.clipboard API
                if (!window._clipboardHooked) {
                    try {
                        const originalWriteText = navigator.clipboard.writeText;
                        navigator.clipboard.writeText = async function(text) {
                            console.log("📋 Intercepted via navigator.clipboard.writeText:", text);
                            window._interceptedClipboardData = text;
                            try { return await originalWriteText.apply(this, arguments); } 
                            catch(e) { return Promise.resolve(); }
                        };

                        if (navigator.clipboard.write) {
                            const originalWrite = navigator.clipboard.write;
                            navigator.clipboard.write = async function(data) {
                                console.log("📋 Intercepted via navigator.clipboard.write");
                                try {
                                    for (const item of data) {
                                        if (item.types.includes('text/plain')) {
                                            const blob = await item.getType('text/plain');
                                            const text = await blob.text();
                                            window._interceptedClipboardData = text;
                                        }
                                    }
                                } catch(e) {}
                                try { return await originalWrite.apply(this, arguments); }
                                catch(e) { return Promise.resolve(); }
                            };
                        }
                    } catch(e) { console.warn("Clipboard API hook failed:", e); }
                    window._clipboardHooked = true;
                }
                
                // Strategy B: Hook document.execCommand
                if (!window._execCommandHooked) {
                    try {
                        const originalExec = document.execCommand;
                        document.execCommand = function(commandId, showUI, value) {
                            if (commandId === 'copy') {
                                const text = window.getSelection().toString();
                                if (text) {
                                    console.log("📋 Intercepted via selection:", text);
                                    window._interceptedClipboardData = text;
                                } else {
                                    const activeEl = document.activeElement;
                                    if (activeEl && (activeEl.tagName === 'INPUT' || activeEl.tagName === 'TEXTAREA')) {
                                        console.log("📋 Intercepted via active input:", activeEl.value);
                                        window._interceptedClipboardData = activeEl.value;
                                    }
                                }
                            }
                            return originalExec.apply(this, arguments);
                        };
                    } catch(e) {}
                    window._execCommandHooked = true;
                }

                // Strategy C: Hook DataTransfer.setData (triggered by manual 'copy' events)
                if (!window._dataTransferHooked) {
                    try {
                        const originalSetData = DataTransfer.prototype.setData;
                        DataTransfer.prototype.setData = function(format, data) {
                            if (format === 'text/plain' || format === 'Text') {
                                console.log("📋 Intercepted via DataTransfer.setData:", data);
                                window._interceptedClipboardData = data;
                            }
                            return originalSetData.apply(this, arguments);
                        };
                    } catch(e) {}
                    window._dataTransferHooked = true;
                }
            }""")

            # 2. Click the element with high robustness
            try:
                # Scroll into view and focus first (triggers mousedown/focus handlers)
                await element.scroll_into_view_if_needed()
                await element.focus()
                
                # Perform a real trusted click with a small delay (more human-like)
                # force=True bypasses hit-test if there's a transparent overlay, 
                # but still emits a trusted event that triggers clipboard APIs.
                await element.click(timeout=3000, force=True, delay=50)
            except Exception as click_err:
                logger.debug(f"Trusted click failed, using evaluate fallback: {click_err}")
                try:
                    await element.evaluate("el => { el.focus(); el.click(); }")
                except: pass

            # 3. Poll for data (up to 1.5 seconds to allow for network/hydration)
            for _ in range(15):
                data = await frame.evaluate("window._interceptedClipboardData")
                if data:
                    # Clean up data if it's JustDial's "Java Estates..." block
                    return data.strip()
                await asyncio.sleep(0.1)

            return None
        except Exception as e:
            logger.debug(f"Click-to-intercept failed: {e}")
            return None
    
    async def _find_sibling_copy_data(
        self, 
        page: Page, 
        element: ElementHandle
    ) -> Optional[str]:
        """Find copy data from sibling elements"""
        try:
            # Find nearby copy buttons
            copy_buttons = await page.query_selector_all(
                ','.join(self.COPY_BUTTON_SELECTORS[:5])
            )
            
            for btn in copy_buttons[:5]:
                # Check data attributes on button
                for attr in self.CLIPBOARD_DATA_ATTRS:
                    try:
                        value = await btn.get_attribute(attr)
                        if value and len(value) > 2:
                            return value
                    except Exception:
                        continue
                
                # Check for onclick with clipboard
                try:
                    onclick = await btn.get_attribute('onclick')
                    if onclick and 'clipboard' in onclick.lower():
                        # Try to extract the data from onclick
                        import re
                        patterns = [
                            r"clipboard\.writeText\(['\"]([^'\"]+)['\"]\)",
                            r"copyToClipboard\(['\"]([^'\"]+)['\"]\)",
                            r"copy\(['\"]([^'\"]+)['\"]\)",
                        ]
                        for pattern in patterns:
                            match = re.search(pattern, onclick, re.IGNORECASE)
                            if match:
                                return match.group(1)
                except Exception:
                    continue
        
        except Exception as e:
            logger.debug(f"Sibling copy search failed: {e}")
        
        return None
    
    async def _intercept_clipboard_write(self, page: Page) -> bool:
        """Intercept clipboard.writeText calls (Legacy)"""
        try:
            # Add an interceptor script
            await page.add_init_script("""
                () => {
                    const originalWriteText = navigator.clipboard.writeText;
                    navigator.clipboard.writeText = function(text) {
                        window._interceptedClipboardData = text;
                        return originalWriteText.apply(this, arguments);
                    };
                }
            """)
            
            return False  # Requires user action to trigger
            
        except Exception as e:
            logger.debug(f"Clipboard interception failed: {e}")
            return False
    
    def get_intercepted_data(self) -> Optional[str]:
        """Get the last intercepted clipboard data"""
        return self._clipboard_data
    
    def was_intercepted(self) -> bool:
        """Check if data was intercepted"""
        return self._intercepted
    
    async def extract_from_html(self, html: str) -> Optional[str]:
        """
        Extract clipboard data from HTML content.
        Useful for finding data attributes in page source.
        """
        import re
        
        for attr in self.CLIPBOARD_DATA_ATTRS:
            pattern = rf'{attr}="([^"]*)"'
            match = re.search(pattern, html)
            if match:
                value = match.group(1)
                if value and len(value) > 1:
                    return value
            
            # Single quotes
            pattern = rf"{attr}='([^']*)'"
            match = re.search(pattern, html)
            if match:
                value = match.group(1)
                if value and len(value) > 1:
                    return value
        
        return None
    
    async def find_copyable_elements(self, page: Page) -> list:
        """
        Find all elements that appear to have copy functionality.
        Returns list of element info dicts.
        """
        elements = []
        
        try:
            # Find elements with copy-related attributes
            for attr in self.CLIPBOARD_DATA_ATTRS:
                selector = f'[{attr}]'
                found = await page.query_selector_all(selector)
                
                for el in found:
                    value = await el.get_attribute(attr)
                    elements.append({
                        'selector': selector,
                        'attribute': attr,
                        'value': value,
                        'tag': await el.evaluate_handle('el => el.tagName')
                    })
        
        except Exception as e:
            logger.debug(f"Find copyable elements failed: {e}")
        
        return elements
