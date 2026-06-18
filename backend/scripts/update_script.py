import ast
import re

with open("selector_extractor.py", "r", encoding="utf-8") as f:
    code = f.read()

# 1. Update login_to_salesforce
login_func_old = """async def login_to_salesforce(page, base_url: str, instance_url: str, access_token: str, consumer_key: str, consumer_secret: str, username: Optional[str] = None, password: Optional[str] = None, headed: bool = False) -> str:
    \"\"\"Attempts login using frontdoor. If token is invalid/expired, falls back to credentials or token regeneration.\"\"\"
    frontdoor_url = f"{instance_url}/secur/frontdoor.jsp?sid={access_token}"
    logger.info("Attempting frontdoor login with current access_token...")
    await page.goto(frontdoor_url)
    
    # Wait for redirect and check URL
    success = False
    for _ in range(30):
        await asyncio.sleep(0.5)
        current_url = page.url
        if "/lightning" in current_url:
            success = True
            break
        if "login.salesforce.com" in current_url or "login" in current_url or "?un=" in current_url:
            logger.warning("Detected redirect to login page. Current token may be expired.")
            break
            
    if success:
        logger.info("Frontdoor login successful.")
        return access_token
        
    # Fallback 1: UI login using username and password if available
    if username and password:
        login_ok = await login_with_credentials(page, instance_url, username, password)
        if login_ok:
            # Extract current sid cookie if present to return
            cookies = await page.context.cookies()
            sid_cookie = next((c for c in cookies if c["name"] == "sid"), None)
            if sid_cookie:
                return sid_cookie["value"]
            return access_token"""

login_func_new = """async def login_to_salesforce(page, base_url: str, instance_url: str, access_token: str, consumer_key: str, consumer_secret: str, username: Optional[str] = None, password: Optional[str] = None, headed: bool = False) -> str:
    \"\"\"Attempts login using username/password. If not available, tries frontdoor or token regeneration.\"\"\"
    
    # Prioritize UI login using username and password if available
    if username and password:
        login_ok = await login_with_credentials(page, instance_url, username, password)
        if login_ok:
            # Extract current sid cookie if present to return
            cookies = await page.context.cookies()
            sid_cookie = next((c for c in cookies if c["name"] == "sid"), None)
            if sid_cookie:
                return sid_cookie["value"]
            return access_token
            
    frontdoor_url = f"{instance_url}/secur/frontdoor.jsp?sid={access_token}"
    logger.info("Attempting frontdoor login with current access_token...")
    await page.goto(frontdoor_url)
    
    # Wait for redirect and check URL
    success = False
    for _ in range(30):
        await asyncio.sleep(0.5)
        current_url = page.url
        if "/lightning" in current_url:
            success = True
            break
        if "login.salesforce.com" in current_url or "login" in current_url or "?un=" in current_url:
            logger.warning("Detected redirect to login page. Current token may be expired.")
            break
            
    if success:
        logger.info("Frontdoor login successful.")
        return access_token"""

code = code.replace(login_func_old, login_func_new)

# 2. Update run_extraction to handle multiple objects

run_ext_old = """async def run_extraction(
    object_name: str,
    env_path: str,
    output_path: str,
    headed: bool,
    metadata_path: str
) -> int:
    # 1. Load env and metadata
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
        
    # Group metadata entries by object name
    object_entries = [o for o in metadata.get("objects", []) if o["name"].lower() == object_name.lower()]
    if not object_entries:
        logger.error(f"No metadata entries found for object '{object_name}' in {metadata_path}.")
        return 1
        
    # Filter UI relevant fields
    ui_fields = []
    # Identify fields that have controlling fields (dependsOn is not null)
    controlling_fields = set()
    for entry in object_entries:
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
                    
    # Deduplicate UI fields list
    seen = set()
    deduped_ui_fields = []
    for f in ui_fields:
        if f["name"] not in seen:
            seen.add(f["name"])
            deduped_ui_fields.append(f)
            
    if not deduped_ui_fields:
        logger.warning(f"No UI-relevant fields found for object '{object_name}'.")
        
    # Find controlling fields metadata mapping
    controlling_fields_meta = {}
    for entry in object_entries:
        for field in entry.get("fields", []):
            if field["name"] in controlling_fields:
                controlling_fields_meta[field["name"]] = {
                    "name": field["name"],
                    "label": field["label"],
                    "uiType": field["uiType"],
                    "picklistValues": field.get("picklistValues", [])
                }
                
    # 2. Launch Playwright
    async with async_playwright() as p:
        logger.info(f"Launching Playwright Chromium (headed={headed})...")
        browser = await p.chromium.launch(headless=not headed)
        context = await browser.new_context(viewport={"width": 1280, "height": 800})
        page = await context.new_page()
        
        # 3. Authenticate
        try:
            username = env_vars.get("username") or os.environ.get("username")
            password = env_vars.get("password") or os.environ.get("password")
            
            final_token = await login_to_salesforce(
                page, base_salesforce_url, instance_url, access_token, consumer_key, consumer_secret,
                username=username, password=password, headed=headed
            )
            # Update access token in local env context
            access_token = final_token
        except Exception as e:
            logger.warning(f"Live Salesforce login failed: {e}. Falling back to metadata-based selector prediction...")
            await browser.close()
            return await run_predicted_fallback(object_entries, object_name, output_path, deduped_ui_fields)
            
        final_record_types_out = []
        
        # 4. Extract per Record Type
        for entry in object_entries:
            rt_info = entry["recordTypes"][0]
            rt_id = rt_info["id"]
            rt_name = rt_info["name"]
            logger.info(f"Processing Record Type: {rt_name} ({rt_id})")
            
            # Navigate to direct creation page (can also try appending recordTypeId)
            creation_url = f"{instance_url}/lightning/o/{object_name}/new"
            if rt_id and rt_id != "012000000000000AAA":
                creation_url += f"?recordTypeId={rt_id}"
                
            logger.info(f"Navigating to {creation_url}...")
            await page.goto(creation_url)
            await page.wait_for_load_state("domcontentloaded")
            
            # Handle Record Type Selection dialog if it shows up
            rt_selected = await handle_record_type_modal(page, rt_name)
            
            # Wait for creation modal to stabilize
            try:
                await page.wait_for_selector("div[role='dialog'] input, div[role='dialog'] textarea, .modal-container input", timeout=15000)
            except Exception as e:
                logger.error(f"Form modal failed to load for Record Type '{rt_name}': {e}")
                # Try to clean up and continue
                await close_modal(page)
                continue
                
            # Perform initial scan of visible fields
            scanned_fields = await page.evaluate(JS_DOM_EXTRACTOR, deduped_ui_fields)
            
            # Index scanned results by field name
            scanned_by_name = {f["field"]: f for f in scanned_fields}
            
            # Find controlling fields present on the page layout
            active_controllers = []
            for ctrl_name in controlling_fields:
                if ctrl_name in scanned_by_name and scanned_by_name[ctrl_name]["found"]:
                    active_controllers.append(controlling_fields_meta[ctrl_name])
                    
            dynamic_mappings = []
            
            # 5. Handle dynamic visibility dependency testing
            for ctrl in active_controllers:
                ctrl_name = ctrl["name"]
                ctrl_label = ctrl["label"]
                ctrl_selector = scanned_by_name[ctrl_name]["selectors"]["primary"]
                
                # Retrieve picklist values and sample up to 10
                vals = ctrl["picklistValues"]
                if len(vals) > 10:
                    logger.info(f"Controlling field '{ctrl_name}' has {len(vals)} values. Sampling first 10.")
                    vals = vals[:10]
                    
                # Track what dependent fields were already visible before setting values
                initially_visible_dependents = set()
                for f in deduped_ui_fields:
                    if f["dependsOn"] == ctrl_name and f["name"] in scanned_by_name and scanned_by_name[f["name"]]["found"]:
                        initially_visible_dependents.add(f["name"])
                        
                for val in vals:
                    # Interact to set value
                    set_ok = await set_picklist_val(page, ctrl_selector, val)
                    if not set_ok:
                        continue
                        
                    # Re-scan form
                    post_scanned_fields = await page.evaluate(JS_DOM_EXTRACTOR, deduped_ui_fields)
                    post_scanned_by_name = {f["field"]: f for f in post_scanned_fields}
                    
                    # Check if any new dependent fields became visible
                    newly_unlocked = []
                    for f in deduped_ui_fields:
                        if f["dependsOn"] == ctrl_name:
                            f_name = f["name"]
                            # If it is now found, but was not found initially
                            if f_name in post_scanned_by_name and post_scanned_by_name[f_name]["found"]:
                                if f_name not in initially_visible_dependents:
                                    newly_unlocked.append(f_name)
                                    # Update global scanned results so they are included as found selectors
                                    scanned_by_name[f_name] = post_scanned_by_name[f_name]
                                    
                    if newly_unlocked:
                        dynamic_mappings.append({
                            "field": ctrl_name,
                            "value": val,
                            "unlocks": newly_unlocked
                        })
                        
            # Format output selectors list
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
                    # Default fallback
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
            
            # Close the creation modal
            await close_modal(page)
            
        # 6. Save and compile output
        output_data = {
            "object": object_name,
            "recordTypes": final_record_types_out
        }
        
        json_output = json.dumps(output_data, indent=2)
        
        if output_path:
            with open(output_path, "w", encoding="utf-8") as out_file:
                out_file.write(json_output)
            logger.info(f"Successfully wrote selectors model to {output_path}")
        else:
            print(json_output)
            
        await browser.close()
        
    return 0"""

run_ext_new = """async def process_object(page, entry, instance_url) -> dict:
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
            await page.wait_for_selector("div[role='dialog'] input, div[role='dialog'] textarea, .modal-container input, .modal-body input", timeout=15000)
        except Exception as e:
            logger.error(f"Form modal failed to load for {object_name} Record Type '{rt_name}': {e}")
            await close_modal(page)
            continue
            
        scanned_fields = await page.evaluate(JS_DOM_EXTRACTOR, deduped_ui_fields)
        scanned_by_name = {f["field"]: f for f in scanned_fields}
        
        active_controllers = []
        for ctrl_name in controlling_fields:
            if ctrl_name in scanned_by_name and scanned_by_name[ctrl_name]["found"]:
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
    objects: list,
    env_path: str,
    output_path: str,
    headed: bool,
    metadata_path: str
) -> int:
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
            logger.warning(f"Live Salesforce login failed: {e}. Falling back to metadata-based selector prediction...")
            await browser.close()
            # fallback
            all_out = []
            for entry in object_entries:
                # simple fallback generator
                ui_fields = []
                for field in entry.get("fields", []):
                    if field.get("isUiRelevant") is True:
                        ui_fields.append({"name": field["name"], "label": field["label"]})
                
                deduped = []
                seen = set()
                for f in ui_fields:
                    if f["name"] not in seen:
                        seen.add(f["name"])
                        deduped.append(f)
                        
                rts_out = []
                for rt in entry.get("recordTypes", []):
                    rts_out.append({
                        "recordTypeId": rt["id"],
                        "selectors": [{"field": f["name"], "label": f["label"], "selectors": {"primary": "could not record", "fallback": "could not record"}} for f in deduped],
                        "dynamicMappings": []
                    })
                all_out.append({"object": entry["name"], "recordTypes": rts_out})
                
            if output_path:
                with open(output_path, "w", encoding="utf-8") as out_file:
                    json.dump(all_out if len(all_out)>1 else all_out[0], out_file, indent=2)
            return 0
            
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
        
    return 0"""

code = code.replace(run_ext_old, run_ext_new)

main_old = """def main():
    parser = argparse.ArgumentParser(description="Salesforce Playwright Selector Extraction Layer")
    parser.add_argument("--object", default="Account", help="Target Salesforce object (e.g. Account)")
    parser.add_argument("--env", default=".env", help="Path to .env file")
    parser.add_argument("--output", default="data/selectors_model.json", help="Path to output JSON file")
    parser.add_argument("--headed", action="store_true", help="Run Playwright browser in headed mode")
    parser.add_argument("--metadata", default="data/salesforce_metadata.json", help="Path to input metadata JSON file")
    
    args = parser.parse_args()
    
    try:
        sys.exit(asyncio.run(run_extraction(
            args.object, args.env, args.output, args.headed, args.metadata
        )))
    except KeyboardInterrupt:
        logger.warning("Selector extraction interrupted by user.")
        sys.exit(130)"""

main_new = """def main():
    parser = argparse.ArgumentParser(description="Salesforce Playwright Selector Extraction Layer")
    parser.add_argument("--objects", nargs="+", default=["Account"], help="Target Salesforce objects (e.g. Account Contact) or 'all'")
    parser.add_argument("--env", default=".env", help="Path to .env file")
    parser.add_argument("--output", default="data/selectors_model.json", help="Path to output JSON file")
    parser.add_argument("--headed", action="store_true", help="Run Playwright browser in headed mode")
    parser.add_argument("--metadata", default="data/salesforce_metadata.json", help="Path to input metadata JSON file")
    
    args = parser.parse_args()
    
    try:
        sys.exit(asyncio.run(run_extraction(
            args.objects, args.env, args.output, args.headed, args.metadata
        )))
    except KeyboardInterrupt:
        logger.warning("Selector extraction interrupted by user.")
        sys.exit(130)"""

code = code.replace(main_old, main_new)

with open("selector_extractor.py", "w", encoding="utf-8") as f:
    f.write(code)
print("Updated selector_extractor.py")
