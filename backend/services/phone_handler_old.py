
import re
from playwright.async_api import Page

async def get_phone(page: Page, card):
    # 1 visible tel link
    tel = await card.query_selector('a[href^="tel:"]')
    if tel:
        href = await tel.get_attribute("href")
        if href:
            return href.replace("tel:", "").strip()

    # 2 click show number
    btn = await card.query_selector('text="Show Number"')
    if btn:
        try:
            await btn.click()
            await page.wait_for_timeout(1200)
        except:
            pass

    # 3 dialog
    dialog = await page.query_selector('text=Contact Information')
    if dialog:
        html = await page.content()
        m = re.search(r'\b\d{10}\b', html)
        phone = m.group() if m else ""
        close = await page.query_selector('button[aria-label="Close"]')
        if close:
            try:
                await close.click()
            except:
                pass
        return phone

    # 4 fallback
    html = await page.content()
    m = re.search(r'\b\d{10}\b', html)
    if m:
        return m.group()

    return ""
