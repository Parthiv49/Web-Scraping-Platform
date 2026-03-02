
import re
import asyncio

async def extract_phone_from_listing(page, item):
    """Click listing -> click show number -> read popup"""

    try:
        await item.scroll_into_view_if_needed()
        await item.click()
        await page.wait_for_timeout(800)
    except:
        pass

    # click show number
    btn = await page.query_selector('button:has-text("Show"), a:has-text("Show")')
    if btn:
        try:
            await btn.click()
            await page.wait_for_timeout(2000)
        except:
            pass

    # read tel link
    tel = await page.query_selector('a[href^="tel:"]')
    if tel:
        href = await tel.get_attribute("href")
        if href:
            return href.replace("tel:","").strip()

    # regex fallback
    content = await page.content()
    m = re.search(r"\b\d{10}\b", content)
    if m:
        return m.group()

    return ""
