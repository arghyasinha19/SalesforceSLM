import asyncio
import json
import logging
import os
import sys
import argparse
import re
from typing import Any, Dict, List, Optional, Set
from playwright.async_api import async_playwright

# Import helper functions from extract.py
from backend.extractors.extract import load_env, normalize_url, get_access_token

# Configure logging to stderr so stdout remains clean JSON only
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stderr
)
logger = logging.getLogger("salesforce_selectors")

_verification_attempted = False
async def handle_identity_verification(page) -> bool:
    global _verification_attempted
    """Detects and handles Salesforce identity/email verification page if present."""
    curr_url = page.url
    content = ""
    try:
        content = await page.content()
    except Exception:
        pass
    
    # Check if page indicates email/SMS verification is requested
    is_verification_page = (
        "verification" in curr_url.lower() 
        or "verification" in content.lower() 
        or "identity/verification" in curr_url 
        or await page.locator("input#emc").count() > 0
    )
    
    if is_verification_page:
        if _verification_attempted:
            raise Exception("Verification code was incorrect or expired. Aborting to prevent infinite loop.")
        _verification_attempted = True
        logger.info("Salesforce Identity/Email Verification page detected!")
        # Print clearly to stdout/stderr so the runner/user sees it
        sys.stderr.write("\n============================================================\n")
        sys.stderr.write(">>> [INPUT REQUIRED] Salesforce has sent a verification code to your email.\n")
        sys.stderr.write("Please check your email and enter the code here: ")
        sys.stderr.flush()
        
        # Read from environment, or poll for a file / stdin
        code = os.environ.get("SF_VERIFICATION_CODE")
        if not code:
            try:
                # If running interactively, just prompt
                sys.stderr.write("Please check your email and enter the 6-digit code: ")
                sys.stderr.flush()
                loop = asyncio.get_running_loop()
                code = await loop.run_in_executor(None, sys.stdin.readline)
            except Exception:
                pass
                
        code = code.strip() if code else ""
        
        if not code:
            logger.error("No verification code provided.")
            return False
            
        logger.info(f"Submitting verification code: {code}")
        await page.fill("input#emc", code)
        
        # Find and click Verify/Save button
        verify_btn = page.locator("input#save, input[type='submit'], button[type='submit'], input[value='Verify']")
        await verify_btn.first.click()
        
        # Wait a bit for processing/redirection
        await page.wait_for_timeout(3000)
        return True
        
    return False

async def login_with_credentials(page, instance_url: str, username: str, password: str) -> bool:
    """Logs in using username and password via the Salesforce UI login page."""
    logger.info(f"Attempting UI login for user: {username} at {instance_url}...")
    try:
        # Navigate to domain login URL
        await page.goto(instance_url)
        # Wait for username input to become visible
        await page.wait_for_selector("input#username, input[name='username']", timeout=15000)
        await page.fill("input#username, input[name='username']", username)
        await page.fill("input#password, input[name='pw']", password)
        await page.click("input#Login, input[type='submit']")
        
        # Wait for either /lightning URL or intermediate prompt (like register phone)
        for _ in range(60):
            await asyncio.sleep(0.5)
            curr_url = page.url
            if "/lightning" in curr_url:
                logger.info("UI login successful (reached lightning experience).")
                return True
                
            # Check for intermediate verification page
            if "verification" in curr_url.lower() or "identity/verification" in curr_url or await page.locator("input#emc").count() > 0:
                await handle_identity_verification(page)
                continue
                
            # Check for intermediate prompts / challenge screens
            if "remind" in (await page.content()).lower() or "register" in curr_url or "challenge" in curr_url:
                try:
                    remind_btn = page.locator("a").filter(has_text="Remind me later")
                    if await remind_btn.count() > 0:
                        logger.info("Clicking 'Remind me later' link...")
                        await remind_btn.first.click()
                        await page.wait_for_timeout(1000)
                    else:
                        cancel_link = page.locator("a[href*='cancel']")
                        if await cancel_link.count() > 0:
                            logger.info("Clicking cancel redirect link...")
                            await cancel_link.first.click()
                            await page.wait_for_timeout(1000)
                except Exception as ex:
                    logger.warning(f"Error trying to bypass intermediate screen: {ex}")
                    
        # Final check
        if "/lightning" in page.url:
            logger.info("UI login successful.")
            return True
    except Exception as e:
        logger.error(f"UI login failed with exception: {e}")
        
    return False

async def login_to_salesforce(page, base_url: str, instance_url: str, access_token: str, consumer_key: str, consumer_secret: str, username: Optional[str] = None, password: Optional[str] = None, headed: bool = False) -> str:
    """Attempts login using username/password. If not available, tries frontdoor or token regeneration."""
    
    # 1. Prioritize direct cookie injection with current access_token
    if access_token:
        logger.info("Injecting access_token directly as 'sid' cookie...")
        domain = instance_url.split("//")[-1]
        await page.context.add_cookies([{
            "name": "sid",
            "value": access_token,
            "domain": domain,
            "path": "/",
            "secure": True
        }])
        
        # Test the cookie by going to a lightning page directly
        test_url = f"{instance_url}/lightning/page/home"
        await page.goto(test_url)
        
        # Wait for redirect and check URL
        success = False
        for _ in range(30):
            await asyncio.sleep(0.5)
            current_url = page.url
            if "login.salesforce.com" in current_url or "login" in current_url or "?un=" in current_url:
                logger.warning("Detected redirect to login page. Current token may be expired or lack 'web' scope.")
                break
            
            if "/lightning" in current_url:
                success = True
                break
                
        if success:
            logger.info("Token cookie login successful.")
            return access_token

    # 2. Try UI login using username and password if token failed or missing
    if username and password:
        login_ok = await login_with_credentials(page, instance_url, username, password)
        if login_ok:
            # Extract current sid cookie if present to return
            cookies = await page.context.cookies()
            sid_cookie = next((c for c in cookies if c["name"] == "sid"), None)
            if sid_cookie:
                return sid_cookie["value"]
            return access_token

            
    # Fallback 2: Regenerate access token via Client Credentials Flow
    if consumer_key and consumer_secret and base_url:
        logger.info("Regenerating access token via Client Credentials Flow...")
        import httpx
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            try:
                # Normalize base url to avoid double slash
                normalized_base = normalize_url(base_url)
                new_token, new_instance = await get_access_token(
                    client, normalized_base, consumer_key, consumer_secret
                )
                # Retry frontdoor login
                frontdoor_url = f"{new_instance}/secur/frontdoor.jsp?sid={new_token}"
                logger.info("Attempting frontdoor login with NEW access_token...")
                await page.goto(frontdoor_url)
                for _ in range(30):
                    await asyncio.sleep(0.5)
                    if "/lightning" in page.url:
                        logger.info("Frontdoor login with new token successful.")
                        return new_token
            except Exception as e:
                logger.error(f"Failed to regenerate token: {e}")
                
    # Fallback 3: Headed manual login
    if headed:
        logger.info("============================================================")
        logger.info("MANUAL LOGIN REQUIRED:")
        logger.info("Please log in to Salesforce in the opened browser window...")
        logger.info("The script will resume automatically once you are logged in.")
        logger.info("============================================================")
        for _ in range(600):
            await asyncio.sleep(0.5)
            if "/lightning" in page.url:
                logger.info("Manual login detected! Resuming extraction...")
                # Extract and return the sid cookie if present
                cookies = await page.context.cookies()
                sid_cookie = next((c for c in cookies if c["name"] == "sid"), None)
                if sid_cookie:
                    return sid_cookie["value"]
                return access_token
                
    raise Exception("Salesforce login failed. All authentication methods (frontdoor, username/password, client credentials) were unsuccessful.")

JS_DOM_EXTRACTOR = """
function findFieldElements(fields) {
    const results = [];
    // Scope extraction inside modal if possible, fallback to body
    const dialog = document.querySelector('div[role="dialog"], .modal-container, .panel-content') || document.body;
    
    // Helper to find a label by text
    function findLabelByText(labelText) {
        const labels = Array.from(dialog.querySelectorAll('label, span.slds-form-element__label'));
        const cleanText = labelText.replace(/\\s+/g, ' ').replace(/\\*/g, '').trim().toLowerCase();
        
        // Exact text match (ignoring whitespace and required asterisks)
        for (const label of labels) {
            const text = label.textContent.replace(/\\s+/g, ' ').replace(/\\*/g, '').trim().toLowerCase();
            if (text === cleanText) {
                return label;
            }
        }
        // Substring match
        for (const label of labels) {
            const text = label.textContent.replace(/\\s+/g, ' ').replace(/\\*/g, '').trim().toLowerCase();
            if (text.includes(cleanText) || cleanText.includes(text)) {
                return label;
            }
        }
        return null;
    }
    
    // Helper to find input starting from label
    function findInputFromLabel(label, uiType) {
        if (!label) return null;
        // Check for 'for' attribute
        const forId = label.getAttribute('for');
        if (forId) {
            const el = dialog.querySelector(`#${forId}`);
            if (el) return el;
        }
        
        // Find input, textarea, select, or elements with role combobox inside parent wrapper
        const parent = label.closest('.slds-form-element, lightning-input, lightning-combobox, lightning-textarea, lightning-select');
        if (parent) {
            const el = parent.querySelector('input, textarea, select, [role="combobox"]');
            if (el) return el;
        }
        
        // Traverse following elements in DOM order
        const allElements = Array.from(dialog.querySelectorAll('input, textarea, select, [role="combobox"]'));
        const labelIndex = allElements.findIndex(el => label.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING);
        if (labelIndex !== -1) {
            return allElements[labelIndex];
        }
        return null;
    }
    
    for (const field of fields) {
        const fieldName = field.name;
        const fieldLabel = field.label;
        const uiType = field.uiType;
        
        let matchedElement = null;
        let selectorType = "";
        let primarySelector = "";
        let fallbackSelector = "";
        
        // Strategy 1: Search by name attribute
        let element = dialog.querySelector(`input[name="${fieldName}"], textarea[name="${fieldName}"], select[name="${fieldName}"]`);
        if (element) {
            matchedElement = element;
            selectorType = "name";
            primarySelector = `${element.tagName.toLowerCase()}[name='${fieldName}']`;
        } else {
            // Try wrapper components with name attribute
            const wrapper = dialog.querySelector(`lightning-input[name="${fieldName}"], lightning-combobox[name="${fieldName}"], lightning-textarea[name="${fieldName}"], lightning-select[name="${fieldName}"], lightning-picklist[name="${fieldName}"]`);
            if (wrapper) {
                element = wrapper.querySelector('input, textarea, select, [role="combobox"]');
                if (element) {
                    matchedElement = element;
                    selectorType = "name-wrapper";
                    primarySelector = `${wrapper.tagName.toLowerCase()}[name='${fieldName}'] ${element.tagName.toLowerCase()}`;
                    if (element.getAttribute('role') === 'combobox') {
                        primarySelector = `${wrapper.tagName.toLowerCase()}[name='${fieldName}'] input`;
                    }
                } else {
                    matchedElement = wrapper;
                    selectorType = "name-wrapper-only";
                    primarySelector = `${wrapper.tagName.toLowerCase()}[name='${fieldName}']`;
                }
            }
        }
        
        // Strategy 2: Search by data-field or data-api-name
        if (!matchedElement) {
            element = dialog.querySelector(`[data-field="${fieldName}"], [data-field-name="${fieldName}"], [data-api-name="${fieldName}"]`);
            if (element) {
                matchedElement = element;
                selectorType = "data-attr";
                primarySelector = `[data-api-name='${fieldName}']`;
                const inner = element.querySelector('input, textarea, select');
                if (inner) {
                    primarySelector += ` ${inner.tagName.toLowerCase()}`;
                }
            }
        }
        
        // Strategy 3: Search by aria-label
        if (!matchedElement) {
            element = dialog.querySelector(`[aria-label="${fieldLabel}"], [aria-label*="${fieldLabel}"]`);
            if (element) {
                matchedElement = element;
                selectorType = "aria-label";
                primarySelector = `[aria-label='${fieldLabel}']`;
            }
        }
        
        // Strategy 4: Search by Label element text matching
        const label = findLabelByText(fieldLabel);
        if (label) {
            if (!matchedElement) {
                const el = findInputFromLabel(label, uiType);
                if (el) {
                    matchedElement = el;
                    selectorType = "label-text";
                    let tag = "input";
                    if (el.tagName.toLowerCase() === 'textarea') {
                        tag = "textarea";
                    } else if (el.tagName.toLowerCase() === 'select') {
                        tag = "select";
                    } else if (el.getAttribute('role') === 'combobox') {
                        tag = "*[@role='combobox']";
                    }
                    primarySelector = `//label[normalize-space(.)='${fieldLabel}']/following::${tag}[1]`;
                }
            }
        }
        
        // Generate selectors based on what matched
        if (matchedElement) {
            // Generate fallback selector
            if (selectorType !== "label-text" && label) {
                let tag = "input";
                if (matchedElement.tagName.toLowerCase() === 'textarea') {
                    tag = "textarea";
                } else if (matchedElement.tagName.toLowerCase() === 'select') {
                    tag = "select";
                } else if (matchedElement.getAttribute('role') === 'combobox') {
                    tag = "*[@role='combobox']";
                }
                fallbackSelector = `//label[contains(text(), '${fieldLabel}')]/following::${tag}[1]`;
            } else if (selectorType === "label-text") {
                fallbackSelector = matchedElement.tagName.toLowerCase();
                if (matchedElement.getAttribute('type')) {
                    fallbackSelector += `[type='${matchedElement.getAttribute('type')}']`;
                }
                if (matchedElement.getAttribute('name')) {
                    fallbackSelector += `[name='${matchedElement.getAttribute('name')}']`;
                }
            }
            
            if (!fallbackSelector || fallbackSelector === primarySelector) {
                fallbackSelector = `//label[contains(., '${fieldLabel}')]/following::input[1]`;
            }
            
            results.push({
                field: fieldName,
                label: fieldLabel,
                selectors: {
                    primary: primarySelector,
                    fallback: fallbackSelector
                },
                found: true
            });
        } else {
            results.push({
                field: fieldName,
                label: fieldLabel,
                selectors: {
                    primary: "could not record",
                    fallback: "could not record"
                },
                found: false
            });
        }
    }
    return results;
}
"""

async def set_picklist_val(page, combobox_selector: str, value: str) -> bool:
    """Clicks a combobox and selects the option matching the value."""
    logger.info(f"Setting picklist {combobox_selector} to value: {value}")
    try:
        # Click the combobox to open the dropdown
        await page.click(combobox_selector)
        # Wait for the dropdown options list to appear
        option_xpath = f"//lightning-base-combobox-item[normalize-space(.)='{value}'] | //*[@role='option'][normalize-space(.)='{value}'] | //span[normalize-space(.)='{value}']"
        await page.wait_for_selector(option_xpath, timeout=3000)
        # Click the matching option
        await page.click(option_xpath)
        # Wait for DOM stabilization
        await page.wait_for_timeout(500)
        return True
    except Exception as e:
        logger.warning(f"Could not select option '{value}': {e}")
        # Close combobox if it stayed open
        try:
            await page.click(combobox_selector)
        except Exception:
            pass
        return False

async def handle_record_type_modal(page, target_rt_name: str) -> bool:
    """Checks for Record Type selection dialog, selects the target type, and clicks Next."""
    # Look for dialog with role="dialog" or container
    dialog_selector = "div[role='dialog'], .modal-container"
    try:
        await page.wait_for_selector(dialog_selector, timeout=5000)
    except Exception:
        logger.info("No Record Type selection modal detected. Proceeding to creation form.")
        return False

    # Check if this is the Record Type selection dialog
    is_rt_dialog = await page.evaluate("""
        () => {
            const dialog = document.querySelector('div[role="dialog"], .modal-container');
            if (dialog) {
                const radios = dialog.querySelectorAll('input[type="radio"]');
                return radios.length > 0;
            }
            return false;
        }
    """)

    if not is_rt_dialog:
        logger.info("Dialog is present but does not appear to be record type selection. Proceeding.")
        return False

    logger.info(f"Record Type Selection dialog detected. Selecting '{target_rt_name}'...")
    # Find option radio or label matching the target Record Type
    selected = await page.evaluate(f"""
        () => {{
            const dialog = document.querySelector('div[role="dialog"], .modal-container');
            const labels = Array.from(dialog.querySelectorAll('label, span.slds-form-element__label'));
            const target = '{target_rt_name}'.toLowerCase();
            for (const label of labels) {{
                if (label.textContent.trim().toLowerCase() === target) {{
                    label.click();
                    return true;
                }}
            }}
            return false;
        }}
    """)

    if not selected:
        logger.warning(f"Could not find label matching Record Type '{target_rt_name}' in dialog.")
        # Try finding label containing substring
        selected = await page.evaluate(f"""
            () => {{
                const dialog = document.querySelector('div[role="dialog"], .modal-container');
                const labels = Array.from(dialog.querySelectorAll('label, span.slds-form-element__label'));
                const target = '{target_rt_name}'.toLowerCase();
                for (const label of labels) {{
                    if (label.textContent.trim().toLowerCase().includes(target)) {{
                        label.click();
                        return true;
                    }}
                }}
                return false;
            }}
        """)

    # Click the "Next" button in the modal footer
    next_clicked = await page.evaluate("""
        () => {
            const dialog = document.querySelector('div[role="dialog"], .modal-container');
            const buttons = Array.from(dialog.querySelectorAll('button'));
            const nextBtn = buttons.find(b => b.textContent.trim().toLowerCase() === 'next' || b.classList.contains('slds-button_brand'));
            if (nextBtn) {
                nextBtn.click();
                return true;
            }
            return false;
        }
    """)
    if next_clicked:
        logger.info("Clicked 'Next' button on Record Type selection modal.")
        # Wait for the creation modal dialog to refresh/load
        await page.wait_for_timeout(2000)
        return True
    else:
        logger.warning("Could not find 'Next' button in Record Type modal.")
        return False

async def close_modal(page):
    """Attempts to click 'Cancel' to close the modal dialog."""
    logger.info("Closing creation modal...")
    try:
        # Check Cancel button inside dialog
        cancel_btn = page.locator("div[role='dialog'] button, .modal-container button").filter(has_text="Cancel")
        count = await cancel_btn.count()
        if count > 0:
            await cancel_btn.first.click()
            await page.wait_for_timeout(1000)
    except Exception as e:
        logger.warning(f"Could not close modal: {e}")

async def run_predicted_fallback(
    object_entries: List[Dict[str, Any]],
    object_name: str,
    output_path: str,
    deduped_ui_fields: List[Dict[str, Any]]
) -> int:
    """Generates predicted selectors from metadata when live login fails."""
    logger.info("Generating predicted selectors directly from metadata...")
    final_record_types_out = []
    
    for entry in object_entries:
        rt_info = entry["recordTypes"][0]
        rt_id = rt_info["id"]
        rt_name = rt_info["name"]
        
        selectors_list = []
        for f in deduped_ui_fields:
            f_name = f["name"]
            f_label = f["label"]
            selectors_list.append({
                "field": f_name,
                "label": f_label,
                "selectors": {
                    "primary": "could not record",
                    "fallback": "could not record"
                }
            })
            
        final_record_types_out.append({
            "recordTypeId": rt_id,
            "selectors": selectors_list,
            "dynamicMappings": []
        })
        
    output_data = {
        "object": object_name,
        "recordTypes": final_record_types_out
    }
    
    json_output = json.dumps(output_data, indent=2)
    
    if output_path:
        with open(output_path, "w", encoding="utf-8") as out_file:
            out_file.write(json_output)
        logger.info(f"Successfully wrote predicted selectors model to {output_path}")
    else:
        print(json_output)
        
    return 0

async def process_object(page, entry, instance_url) -> dict:
    object_name = entry["name"]
    ui_fields = []
    controlling_fields = set()
    for field in entry.get("fields", []):
        if field.get("isUiRelevant") is True:
            ui_fields.append({
                "name": field["name"],
                "label": field["label"],
                "uiType": field["uiType"],
                "dependsOn": field.get("dependsOn"),
                "picklistValues": field.get("picklistValues", [])
            })
            if field.get("dependsOn"):
                controlling_fields.add(field["dependsOn"])
                
    seen = set()
    deduped_ui_fields = []
    for f in ui_fields:
        if f["name"] not in seen:
            seen.add(f["name"])
            deduped_ui_fields.append(f)
            
    if not deduped_ui_fields:
        logger.warning(f"No UI-relevant fields found for object '{object_name}'.")
        return {"object": object_name, "recordTypes": []}
        
    controlling_fields_meta = {}
    for field in entry.get("fields", []):
        if field["name"] in controlling_fields:
            controlling_fields_meta[field["name"]] = {
                "name": field["name"],
                "label": field["label"],
                "uiType": field["uiType"],
                "picklistValues": field.get("picklistValues", [])
            }
            
    final_record_types_out = []
    
    # Extract per Record Type
    rt_info_list = entry.get("recordTypes", [])
    if not rt_info_list:
        return {"object": object_name, "recordTypes": []}
        
    for rt_info in rt_info_list:
        rt_id = rt_info["id"]
        rt_name = rt_info["name"]
        logger.info(f"Processing Record Type: {rt_name} ({rt_id}) for Object: {object_name}")
        
        creation_url = f"{instance_url}/lightning/o/{object_name}/new"
        if rt_id and rt_id != "012000000000000AAA":
            creation_url += f"?recordTypeId={rt_id}"
            
        logger.info(f"Navigating to {creation_url}...")
        await page.goto(creation_url)
        await page.wait_for_load_state("domcontentloaded")
        
        rt_selected = await handle_record_type_modal(page, rt_name)
        
        try:
            await page.wait_for_selector("div[role='dialog'] input, div[role='dialog'] textarea, .modal-container input, .modal-body input, .actionBody input, .forceRecordLayout input", timeout=15000)
            await page.wait_for_timeout(3000)
            await page.screenshot(path=f"debug_modal_{object_name}.png", full_page=True)
            
            html_content = await page.content()
            with open(f"debug_html_{object_name}.html", "w", encoding="utf-8") as f:
                f.write(html_content)
        except Exception as e:
            logger.error(f"Form modal failed to load for {object_name} Record Type '{rt_name}': {e}")
            await close_modal(page)
            continue
            
        scanned_fields = []
        for ui_field in deduped_ui_fields:
            label_text = ui_field['label']
            field_api = ui_field['name']
            
            field_data = {
                "field": field_api,
                "label": label_text,
                "selectors": {
                    "primary": "could not record",
                    "fallback": "could not record"
                },
                "found": False
            }
            
            target_el = None
            try:
                # 1. Try finding by label directly
                loc = page.get_by_label(label_text, exact=False)
                if await loc.count() > 0:
                    el = loc.first
                    target_el = el
                    name_attr = await el.get_attribute("name")
                    aria_label = await el.get_attribute("aria-label")
                    tag_name = await el.evaluate("e => e.tagName.toLowerCase()")
                    
                    if name_attr and not re.search(r'\d{3,}', name_attr):
                        field_data["selectors"]["primary"] = f"*[name='{name_attr}']"
                    elif aria_label:
                        field_data["selectors"]["primary"] = f"*[aria-label='{aria_label}']"
                    else:
                        field_data["selectors"]["primary"] = f"text='{label_text}' >> xpath=ancestor::*[contains(@class, 'slds-form-element')]//{tag_name}"
                        
                    field_data["selectors"]["fallback"] = f"text='{label_text}' >> xpath=ancestor::*[contains(@class, 'slds-form-element')]//{tag_name}"
                    field_data["found"] = True
                
                # 2. Try structural query if not found
                if not field_data["found"]:
                    # Search for label or span with the text
                    lbl = page.locator(f"label:has-text('{label_text}'), span.slds-form-element__label:has-text('{label_text}')").first
                    if await lbl.count() > 0:
                        # Find the nearest input/textarea/combobox within the same slds-form-element wrapper
                        wrapper = lbl.locator("xpath=ancestor::*[contains(@class, 'slds-form-element') or self::lightning-input or self::lightning-combobox or self::lightning-textarea]").first
                        if await wrapper.count() > 0:
                            input_el = wrapper.locator("input, textarea, button[role='combobox']").first
                            if await input_el.count() > 0:
                                target_el = input_el
                                name_attr = await input_el.get_attribute("name")
                                aria_label = await input_el.get_attribute("aria-label")
                                tag_name = await input_el.evaluate("e => e.tagName.toLowerCase()")
                                
                                if name_attr and not re.search(r'\d{3,}', name_attr):
                                    field_data["selectors"]["primary"] = f"*[name='{name_attr}']"
                                elif aria_label:
                                    field_data["selectors"]["primary"] = f"*[aria-label='{aria_label}']"
                                else:
                                    field_data["selectors"]["primary"] = f"text='{label_text}' >> xpath=ancestor::*[contains(@class, 'slds-form-element')]//{tag_name}"
                                
                                field_data["selectors"]["fallback"] = f"text='{label_text}' >> xpath=ancestor::*[contains(@class, 'slds-form-element')]//{tag_name}"
                                field_data["found"] = True
                
                # Test generated locator
                if field_data["found"]:
                    test_count = await page.locator(field_data["selectors"]["primary"]).count()
                    if test_count == 0:
                        logger.warning(f"Primary selector '{field_data['selectors']['primary']}' for '{label_text}' found 0 elements. Falling back.")
                        fallback_count = await page.locator(field_data["selectors"]["fallback"]).count()
                        if fallback_count > 0:
                            field_data["selectors"]["primary"] = field_data["selectors"]["fallback"]
                            if fallback_count > 1:
                                correct_idx = 0
                                if target_el:
                                    try:
                                        t_handle = await target_el.element_handle()
                                        for i in range(fallback_count):
                                            c_handle = await page.locator(field_data["selectors"]["fallback"]).nth(i).element_handle()
                                            if await page.evaluate("([e1, e2]) => e1 === e2", [t_handle, c_handle]):
                                                correct_idx = i
                                                break
                                    except Exception as ex:
                                        pass
                                field_data["selectors"]["primary"] += f" >> nth={correct_idx}"
                        else:
                            field_data["selectors"]["primary"] = "could not record"
                            field_data["selectors"]["fallback"] = "could not record"
                            field_data["found"] = False
                    elif test_count > 1:
                        logger.warning(f"Primary selector '{field_data['selectors']['primary']}' for '{label_text}' found {test_count} elements. Finding correct index.")
                        correct_idx = 0
                        if target_el:
                            try:
                                t_handle = await target_el.element_handle()
                                for i in range(test_count):
                                    c_handle = await page.locator(field_data["selectors"]["primary"]).nth(i).element_handle()
                                    if await page.evaluate("([e1, e2]) => e1 === e2", [t_handle, c_handle]):
                                        correct_idx = i
                                        break
                            except Exception as ex:
                                pass
                        field_data["selectors"]["primary"] += f" >> nth={correct_idx}"
            except Exception as e:
                logger.warning(f"Error finding selectors for '{label_text}': {e}")
                
            scanned_fields.append(field_data)
            
        scanned_by_name = {f["field"]: f for f in scanned_fields}
        
        active_controllers = []
        for ctrl_name in controlling_fields:
            if ctrl_name in scanned_by_name and scanned_by_name[ctrl_name].get("found", False):
                active_controllers.append(controlling_fields_meta[ctrl_name])
                
        dynamic_mappings = []
        
        for ctrl in active_controllers:
            ctrl_name = ctrl["name"]
            ctrl_label = ctrl["label"]
            ctrl_selector = scanned_by_name[ctrl_name]["selectors"]["primary"]
            
            vals = ctrl["picklistValues"]
            if len(vals) > 10:
                vals = vals[:10]
                
            initially_visible_dependents = set()
            for f in deduped_ui_fields:
                if f["dependsOn"] == ctrl_name and f["name"] in scanned_by_name and scanned_by_name[f["name"]]["found"]:
                    initially_visible_dependents.add(f["name"])
                    
            for val in vals:
                set_ok = await set_picklist_val(page, ctrl_selector, val)
                if not set_ok:
                    continue
                    
                post_scanned_fields = await page.evaluate(JS_DOM_EXTRACTOR, deduped_ui_fields)
                post_scanned_by_name = {f["field"]: f for f in post_scanned_fields}
                
                newly_unlocked = []
                for f in deduped_ui_fields:
                    if f["dependsOn"] == ctrl_name:
                        f_name = f["name"]
                        if f_name in post_scanned_by_name and post_scanned_by_name[f_name]["found"]:
                            if f_name not in initially_visible_dependents:
                                newly_unlocked.append(f_name)
                                scanned_by_name[f_name] = post_scanned_by_name[f_name]
                                
                if newly_unlocked:
                    dynamic_mappings.append({
                        "field": ctrl_name,
                        "value": val,
                        "unlocks": newly_unlocked
                    })
                    
        selectors_list = []
        for f in deduped_ui_fields:
            f_name = f["name"]
            f_label = f["label"]
            if f_name in scanned_by_name:
                selectors_list.append({
                    "field": f_name,
                    "label": f_label,
                    "selectors": scanned_by_name[f_name]["selectors"]
                })
            else:
                selectors_list.append({
                    "field": f_name,
                    "label": f_label,
                    "selectors": {
                        "primary": "could not record",
                        "fallback": "could not record"
                    }
                })
                
        final_record_types_out.append({
            "recordTypeId": rt_id,
            "selectors": selectors_list,
            "dynamicMappings": dynamic_mappings
        })
        
        await close_modal(page)
        
    return {
        "object": object_name,
        "recordTypes": final_record_types_out
    }

async def run_extraction(
    objects: Optional[Any] = None,
    env_path: str = ".env",
    output_path: str = "data/selectors_model.json",
    headed: bool = False,
    metadata_path: str = "data/salesforce_metadata.json",
    object_name: Optional[str] = None
) -> int:
    if object_name:
        objects = [object_name]
    elif isinstance(objects, str):
        objects = [objects]
    elif not objects:
        objects = ["Account"]

    env_vars = load_env(env_path)
    
    access_token = env_vars.get("access_token") or os.environ.get("access_token")
    instance_url = env_vars.get("instance_url") or os.environ.get("instance_url")
    consumer_key = env_vars.get("consumer_key") or os.environ.get("consumer_key")
    consumer_secret = env_vars.get("consumer_secret") or os.environ.get("consumer_secret")
    base_salesforce_url = env_vars.get("base_salesforce_url") or os.environ.get("base_salesforce_url")
    
    if not (access_token and instance_url) and not (consumer_key and consumer_secret and base_salesforce_url):
        logger.error("Missing credentials in environment or .env file.")
        return 1
        
    instance_url = normalize_url(instance_url or base_salesforce_url)
    
    if not os.path.exists(metadata_path):
        logger.error(f"Metadata file '{metadata_path}' does not exist.")
        return 1
        
    with open(metadata_path, "r", encoding="utf-8") as f:
        metadata = json.load(f)
        
    # Group metadata entries
    if "all" in [o.lower() for o in objects]:
        object_entries = metadata.get("objects", [])
    else:
        object_entries = [o for o in metadata.get("objects", []) if o["name"].lower() in [obj.lower() for obj in objects]]
        
    if not object_entries:
        logger.error(f"No metadata entries found for objects {objects} in {metadata_path}.")
        return 1
        
    async with async_playwright() as p:
        logger.info(f"Launching Playwright Chromium (headed={headed})...")
        browser = await p.chromium.launch(headless=not headed)
        context = await browser.new_context(viewport={"width": 1280, "height": 800})
        page = await context.new_page()
        
        try:
            username = env_vars.get("username") or os.environ.get("username")
            password = env_vars.get("password") or os.environ.get("password")
            
            final_token = await login_to_salesforce(
                page, base_salesforce_url, instance_url, access_token, consumer_key, consumer_secret,
                username=username, password=password, headed=headed
            )
            access_token = final_token
        except Exception as e:
            logger.error(f"Live Salesforce login failed: {e}")
            await browser.close()
            raise e
            
        all_results = []
        for entry in object_entries:
            result = await process_object(page, entry, instance_url)
            all_results.append(result)
            
        final_output = all_results if len(all_results) > 1 else all_results[0]
        
        if output_path:
            with open(output_path, "w", encoding="utf-8") as out_file:
                json.dump(final_output, out_file, indent=2)
            logger.info(f"Successfully wrote selectors model to {output_path}")
        else:
            print(json.dumps(final_output, indent=2))
            
        await browser.close()
        
    return 0

def main():
    parser = argparse.ArgumentParser(description="Salesforce Playwright Selector Extraction Layer")
    parser.add_argument("--objects", nargs="+", default=["Account"], help="Target Salesforce objects (e.g. Account Contact) or 'all'")
    parser.add_argument("--env", default=".env", help="Path to .env file")
    parser.add_argument("--output", default="data/selectors_model.json", help="Path to output JSON file")
    parser.add_argument("--metadata", default="data/salesforce_metadata.json", help="Path to input metadata JSON file")
    
    args = parser.parse_args()
    
    try:
        sys.exit(asyncio.run(run_extraction(
            args.objects, args.env, args.output, args.headed, args.metadata
        )))
    except KeyboardInterrupt:
        logger.warning("Selector extraction interrupted by user.")
        sys.exit(130)

if __name__ == "__main__":
    main()
