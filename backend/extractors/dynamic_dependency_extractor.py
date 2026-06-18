import asyncio
import json
import logging
import os
import sys
import argparse
from typing import Any, Dict, List, Set

from playwright.async_api import async_playwright

from backend.extractors.extract import load_env
from backend.extractors.selector_extractor import login_to_salesforce, handle_record_type_modal

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stderr
)
logger = logging.getLogger("dynamic_dependencies")

# ---------------------------------------
# ✅ TRIGGER IDENTIFICATION
# ---------------------------------------
def get_candidate_triggers(fields_meta: List[Dict], selectors_map: Dict[str, Dict[str, str]]) -> List[Dict]:
    triggers = []

    for f in fields_meta:
        if not f.get("isUiRelevant", True):
            continue

        fname = f.get("name")
        sel = selectors_map.get(fname)
        if not sel or sel.get("primary") == "could not record":
            continue

        ftype = f.get("type", "").lower()

        if ftype in ["picklist", "multipicklist", "combobox", "boolean", "checkbox", "reference"]:
            triggers.append(f)

    # Prioritize important fields
    def sort_key(f):
        if f.get("dependsOn") or f.get("controllingField"): return 0
        t = f.get("type", "").lower()
        if t in ["picklist", "multipicklist", "combobox"]: return 1
        if t in ["boolean", "checkbox"]: return 2
        if t == "reference": return 3
        return 4

    triggers.sort(key=sort_key)
    return triggers[:5]


# ---------------------------------------
# ✅ VALUE SAMPLING
# ---------------------------------------
def get_sample_values(field_meta: Dict) -> List[Any]:
    ftype = field_meta.get("type", "").lower()

    if ftype in ["picklist", "combobox", "multipicklist"]:
        vals = []

        for v in field_meta.get("picklistValues", []):
            if isinstance(v, dict):
                if v.get("active", True):
                    vals.append(v.get("value"))
            else:
                vals.append(str(v))

        if len(vals) > 100:
            return []

        return vals[:3]

    elif ftype in ["boolean", "checkbox"]:
        return [True, False]

    elif ftype == "reference":
        return ["a"]

    return []


# ---------------------------------------
# ✅ VISIBILITY DETECTION (CRITICAL)
# ---------------------------------------
async def get_visible_fields(page, valid_fields: Set[str]) -> Set[str]:
    script = """
    () => {
        const fields = new Set();

        // Salesforce containers
        document.querySelectorAll('[data-field]').forEach(el => {
            if (el.offsetParent !== null) {
                fields.add(el.getAttribute('data-field'));
            }
        });

        document.querySelectorAll('[data-api-name]').forEach(el => {
            if (el.offsetParent !== null) {
                fields.add(el.getAttribute('data-api-name'));
            }
        });

        document.querySelectorAll('input, textarea, select').forEach(el => {
            if (el.offsetParent !== null) {
                const name = el.getAttribute('name');
                if (name) fields.add(name);
            }
        });

        return Array.from(fields);
    }
    """
    detected = set(await page.evaluate(script))

    return detected.intersection(valid_fields)


# ---------------------------------------
# ✅ LOAD FORM
# ---------------------------------------
async def load_form_page(page, instance_url, object_name, record_type_id, record_type_name):
    if record_type_id and record_type_id != "Master":
        url = f"{instance_url}/lightning/o/{object_name}/new?recordTypeId={record_type_id}"
    else:
        url = f"{instance_url}/lightning/o/{object_name}/new"

    await page.goto(url)

    await handle_record_type_modal(page, record_type_name)

    try:
        await page.wait_for_selector("div.actionBody, div.modal-body", timeout=15000)
        await page.wait_for_timeout(2000)
    except:
        pass


# ---------------------------------------
# ✅ FIELD INTERACTION ENGINE
# ---------------------------------------
async def interact_with_field(page, field_meta, selector_info, value):
    ftype = field_meta.get("type", "").lower()
    label = field_meta.get("label")

    primary = selector_info.get("primary")
    fallback = selector_info.get("fallback")

    async def resolve():
        if ftype in ["picklist", "combobox"]:
            loc = page.locator(f"button[aria-label='{label}']").first
            if await loc.count() > 0:
                return loc

        for sel in [primary, fallback]:
            if sel and sel != "could not record":
                loc = page.locator(sel).first
                if await loc.count() > 0:
                    return loc

        return None

    try:
        loc = await resolve()
        if not loc:
            return False

        await loc.scroll_into_view_if_needed()

        # PICKLIST
        if ftype in ["picklist", "combobox"]:
            await loc.click()
            await page.wait_for_timeout(500)

            option = page.locator(f"text='{value}'").first
            if await option.count() == 0:
                return False

            await option.click()
            return True

        # CHECKBOX
        elif ftype in ["checkbox", "boolean"]:
            await loc.click()
            return True

        # LOOKUP
        elif ftype == "reference":
            await loc.fill("a")
            await page.wait_for_timeout(1500)
            suggestion = page.locator("li[role='option'], lightning-base-combobox-item").first
            if await suggestion.count() > 0:
                await suggestion.click()
                return True

    except Exception as e:
        logger.warning(f"Interaction failed: {e}")
        return False

    return False


# ---------------------------------------
# ✅ DYNAMIC EXTRACTION ENGINE
# ---------------------------------------
async def explore_dynamic_dependencies(page, instance_url, object_name, rt_id, rt_name,
                                       trigger_fields, selectors_map):

    dynamic_mappings = {}

    valid_fields = set(selectors_map.keys())

    for tf in trigger_fields:
        tf_name = tf["name"]
        dynamic_mappings[tf_name] = []

        vals = get_sample_values(tf)

        for val in vals:

            # RESET FORM
            await load_form_page(page, instance_url, object_name, rt_id, rt_name)

            before = await get_visible_fields(page, valid_fields)

            success = await interact_with_field(page, tf, selectors_map[tf_name], val)
            if not success:
                continue

            await page.wait_for_timeout(1200)

            after = await get_visible_fields(page, valid_fields)

            unlocks = [f for f in (after - before) if f in valid_fields]
            removes = [f for f in (before - after) if f in valid_fields]

            logger.info(f"[FIELD={tf_name}] VAL={val}")
            logger.info(f"Before={len(before)} After={len(after)}")
            logger.info(f"Unlocks={unlocks}")
            logger.info(f"Removes={removes}")

            if unlocks or removes:
                dynamic_mappings[tf_name].append({
                    "value": str(val),
                    "unlocks": unlocks,
                    "removes": removes
                })

    return [
        {"field": k, "values": v}
        for k, v in dynamic_mappings.items() if v
    ]


# ---------------------------------------
# ✅ MAIN EXECUTION
# ---------------------------------------
async def run_extraction(objects_input, output_file, headed):

    env_vars = load_env(".env")

    instance_url = env_vars.get("instance_url")
    username = env_vars.get("username")
    password = env_vars.get("password")

    base_url = os.environ.get("base_salesforce_url")

    with open("data/salesforce_metadata.json") as f:
        metadata = json.load(f)

    with open(output_file) as f:
        selectors = json.load(f)

    meta_objects = {o["name"]: o for o in metadata["objects"]}

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=not headed)
        context = await browser.new_context()
        page = await context.new_page()

        await login_to_salesforce(
            page=page,
            base_url=base_url,
            instance_url=instance_url,
            access_token=os.environ.get("access_token"),
            consumer_key=os.environ.get("consumer_key"),
            consumer_secret=os.environ.get("consumer_secret"),
            username=username,
            password=password,
            headed=headed
        )

        models = selectors if isinstance(selectors, list) else [selectors]

        for obj_model in models:
            obj_name = obj_model["object"]

            obj_meta = meta_objects[obj_name]
            fields = obj_meta["fields"]

            for rt in obj_model["recordTypes"]:
                rt_id = rt["recordTypeId"]

                selectors_map = {s["field"]: s["selectors"] for s in rt["selectors"]}

                triggers = get_candidate_triggers(fields, selectors_map)

                logger.info(f"Triggers: {len(triggers)}")

                dyn = await explore_dynamic_dependencies(
                    page,
                    instance_url,
                    obj_name,
                    rt_id,
                    "Master",
                    triggers,
                    selectors_map
                )

                rt["dynamicMappings"] = dyn

        with open(output_file, "w") as f:
            json.dump(selectors, f, indent=2)

        await browser.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--objects", required=True)
    parser.add_argument("--output", default="data/selectors_model.json")
    parser.add_argument("--headed", action="store_true")

    args = parser.parse_args()

    asyncio.run(run_extraction(args.objects, args.output, args.headed))


if __name__ == "__main__":
    main()