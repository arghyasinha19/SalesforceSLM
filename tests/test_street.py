import asyncio
from playwright.async_api import async_playwright

async def run():
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page()
        import os
        await page.goto(f"file:///{os.path.abspath('debug/debug_html_Account.html')}")
        
        # Test BillingStreet
        loc = page.locator("*[name='street'] >> nth=0")
        count = await loc.count()
        print('Count for *[name=\"street\"] >> nth=0:', count)
        if count > 0:
            print('Aria-label of nth=0:', await loc.get_attribute('aria-label'))
            
            # Let's see all matches for *[name='street']
            all_loc = page.locator("*[name='street']")
            all_count = await all_loc.count()
            print('Total *[name=\"street\"] elements:', all_count)
            for i in range(all_count):
                el = all_loc.nth(i)
                print(f'Match {i}:', await el.get_attribute('aria-label') or 'No aria-label')
        
        await browser.close()

asyncio.run(run())
