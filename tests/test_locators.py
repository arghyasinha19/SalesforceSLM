import asyncio
from playwright.async_api import async_playwright

async def run():
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page()
        import os
        await page.goto(f"file:///{os.path.abspath('debug/debug_html_Account.html')}")
        
        label_text = 'Account Name'
        loc = page.get_by_label(label_text, exact=True)
        print('get_by_label exact=True:', await loc.count())
        
        loc2 = page.get_by_label(label_text, exact=False)
        print('get_by_label exact=False:', await loc2.count())
        
        lbl = page.locator(f"label:has-text('{label_text}'), span.slds-form-element__label:has-text('{label_text}')").first
        print('lbl count:', await lbl.count())
        if await lbl.count() > 0:
            wrapper = lbl.locator("xpath=ancestor::*[contains(@class, 'slds-form-element') or self::lightning-input or self::lightning-combobox or self::lightning-textarea]").first
            print('wrapper count:', await wrapper.count())
            if await wrapper.count() > 0:
                inp = wrapper.locator("input, textarea, button[role='combobox']").first
                print('inp count:', await inp.count())
                if await inp.count() > 0:
                    print('name_attr:', await inp.get_attribute('name'))

        await browser.close()

asyncio.run(run())
