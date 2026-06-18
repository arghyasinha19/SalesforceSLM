import asyncio
import json
import logging
import os
import re
import sys
import argparse
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple
from collections import defaultdict

import httpx

# Configure logging to stderr so stdout remains clean JSON only
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stderr
)
logger = logging.getLogger("salesforce_extractor")

UI_TYPE_MAPPING = {
    "string": "input",
    "textarea": "textarea",
    "picklist": "dropdown",
    "multipicklist": "multi-select",
    "boolean": "checkbox",
    "date": "datepicker",
    "datetime": "datetimepicker",
    "reference": "lookup",
    "currency": "input",
    "percent": "input"
}

def map_to_ui_type(sf_type: str) -> str:
    """Maps Salesforce API field types to UI-level types."""
    return UI_TYPE_MAPPING.get(sf_type.lower(), "input")

def clean_identifier(name: str) -> str:
    """Cleans a record type name to make it a graph-friendly identifier."""
    # Replace sequences of non-alphanumeric/non-underscore characters with a single underscore.
    # This avoids multiple underscores from consecutive spaces/dashes while preserving Salesforce double underscores.
    cleaned = re.sub(r'[^a-zA-Z0-9_]+', '_', name)
    return cleaned.strip('_')

def load_env(env_path: str = ".env") -> Dict[str, str]:
    """Loads configuration variables from a .env file."""
    env_vars = {}
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    key, val = line.split("=", 1)
                    # Strip quotes if present
                    val = val.strip().strip("'\"")
                    env_vars[key.strip()] = val
    return env_vars

def normalize_url(url: str) -> str:
    """Normalizes the Salesforce base URL (ensuring HTTPS and stripping trailing slash)."""
    url = url.strip()
    if url.startswith("http://"):
        url = "https://" + url[7:]
    elif not url.startswith("https://"):
        url = "https://" + url
    url = url.rstrip("/")
    return url

async def request_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    max_retries: int = 3,
    backoff_factor: float = 1.5,
    **kwargs
) -> httpx.Response:
    """Helper to perform HTTP requests with retries on server errors or network anomalies."""
    last_exc = None
    for attempt in range(1, max_retries + 1):
        try:
            response = await client.request(method, url, **kwargs)
            # If server error (5xx), raise to trigger retry
            if response.status_code >= 500:
                response.raise_for_status()
            return response
        except (httpx.HTTPError, httpx.NetworkError) as e:
            last_exc = e
            if attempt == max_retries:
                logger.error(f"Failed request to {url} after {max_retries} attempts.")
                raise e
            sleep_time = backoff_factor ** attempt
            logger.warning(f"Transient error querying {url}. Retrying in {sleep_time:.2f}s... (Attempt {attempt}/{max_retries})")
            await asyncio.sleep(sleep_time)
    raise last_exc or Exception("Request failed")

async def get_access_token(
    client: httpx.AsyncClient,
    base_url: str,
    client_id: str,
    client_secret: str
) -> Tuple[str, str]:
    """Retrieves an access token using OAuth 2.0 Client Credentials flow."""
    token_url = f"{base_url}/services/oauth2/token"
    data = {
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_secret
    }
    logger.info(f"Authenticating via OAuth 2.0 Client Credentials flow at {token_url}...")
    try:
        response = await request_with_retry(client, "POST", token_url, data=data, follow_redirects=False)
        if response.status_code in (301, 302, 303, 307, 308):
            redirect_url = response.headers.get("Location")
            if redirect_url:
                logger.info(f"Following redirect for authentication POST to: {redirect_url}...")
                response = await request_with_retry(client, "POST", redirect_url, data=data, follow_redirects=False)
                
        if response.status_code != 200:
            err_json = {}
            try:
                err_json = response.json()
            except Exception:
                pass
            if err_json.get("error") == "invalid_grant" and "client credentials user" in err_json.get("error_description", "").lower():
                logger.error(
                    "Authentication failed: 'no client credentials user enabled'.\n"
                    "============================================================\n"
                    "TROUBLESHOOTING:\n"
                    "In your Salesforce Org, you must assign an Execution User for the Client Credentials Flow:\n"
                    "1. Go to Setup -> App Manager.\n"
                    "2. Find your Connected App, click the dropdown, and select 'Manage'.\n"
                    "3. Click 'Edit Policies'.\n"
                    "4. Under 'Client Credentials Flow', set the 'Run As' user to a valid active Salesforce user (e.g. system administrator).\n"
                    "5. Save your changes.\n"
                    "============================================================"
                )
            else:
                logger.error(f"Authentication failed: {response.status_code} - {response.text}")
            response.raise_for_status()
        
        res_json = response.json()
        access_token = res_json.get("access_token")
        instance_url = res_json.get("instance_url") or base_url
        if not access_token:
            raise ValueError("No access_token found in auth response.")
        
        logger.info("Authentication successful.")
        return access_token, normalize_url(instance_url)
    except Exception as e:
        logger.error(f"Failed to authenticate: {e}")
        raise

def get_highest_version(versions_list: List[Dict[str, Any]]) -> Optional[str]:
    """Sorts API version dictionaries and returns the highest version string."""
    if not versions_list:
        return None
    def version_key(v):
        ver_str = v.get("version", "0.0")
        try:
            return [int(x) for x in ver_str.split(".")]
        except ValueError:
            return [0]
    sorted_versions = sorted(versions_list, key=version_key, reverse=True)
    return sorted_versions[0]["version"]

async def get_latest_api_version(client: httpx.AsyncClient, instance_url: str, headers: Dict[str, str]) -> str:
    """Queries Salesforce versions list and returns the highest version (e.g. '60.0')."""
    versions_url = f"{instance_url}/services/data/"
    logger.info(f"Fetching API versions from {versions_url}...")
    try:
        response = await request_with_retry(client, "GET", versions_url, headers=headers)
        response.raise_for_status()
        versions_list = response.json()
        
        highest_version = get_highest_version(versions_list)
        if not highest_version:
            logger.warning("Empty version list returned. Defaulting to v60.0.")
            return "60.0"
            
        logger.info(f"Detected latest API version: v{highest_version}")
        return highest_version
    except Exception as e:
        logger.error(f"Failed to detect API version: {e}. Defaulting to v60.0.")
        return "60.0"

async def get_objects_list(
    client: httpx.AsyncClient,
    instance_url: str,
    api_version: str,
    headers: Dict[str, str],
    object_names_filter: Optional[Set[str]] = None,
    include_custom: bool = True,
    include_non_layoutable: bool = False
) -> List[Dict[str, Any]]:
    """Retrieves all objects and filters them according to options."""
    sobjects_url = f"{instance_url}/services/data/v{api_version}/sobjects"
    logger.info(f"Retrieving sobjects from {sobjects_url}...")
    response = await request_with_retry(client, "GET", sobjects_url, headers=headers)
    response.raise_for_status()
    data = response.json()
    
    sobjects = data.get("sobjects", [])
    filtered_objects = []
    
    for obj in sobjects:
        name = obj.get("name")
        custom = obj.get("custom", False) or name.endswith("__c")
        queryable = obj.get("queryable", False)
        retrieveable = obj.get("retrieveable", False)
        layoutable = obj.get("layoutable", False)
        
        # Mandatory filters
        if not (queryable and retrieveable):
            continue
            
        if not include_non_layoutable and not layoutable:
            continue
            
        if not include_custom and custom:
            continue
            
        if object_names_filter and name not in object_names_filter:
            continue
            
        filtered_objects.append({
            "name": name,
            "label": obj.get("label", name),
            "isCustomObject": custom
        })
        
    logger.info(f"Filtered down to {len(filtered_objects)} objects to extract.")
    return filtered_objects

def parse_describe_fields(fields_raw: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Parses standard describe response field elements."""
    parsed_fields = []
    for f in fields_raw:
        name = f.get("name")
        label = f.get("label")
        sf_type = f.get("type", "")
        length = f.get("length")
        nillable = f.get("nillable", True)
        createable = f.get("createable", False)
        updateable = f.get("updateable", False)
        custom = f.get("custom", False)
        calculated = f.get("calculated", False)
        default_val = f.get("defaultValue")
        
        # Picklist values
        picklist_raw = f.get("picklistValues", [])
        picklist_values = []
        if isinstance(picklist_raw, list):
            for p in picklist_raw:
                if p.get("active") is not False:
                    picklist_values.append(p.get("value"))
                    
        # ReferenceTo relationships
        ref_raw = f.get("referenceTo", [])
        reference_to = ref_raw if isinstance(ref_raw, list) else []
        
        # Dependent fields check
        dependent = f.get("dependentPicklist", False)
        controller_name = f.get("controllerName")
        depends_on = controller_name if (dependent or controller_name) else None
        
        parsed_fields.append({
            "name": name,
            "label": label,
            "type": sf_type,
            "uiType": map_to_ui_type(sf_type),
            "isCustom": custom or name.endswith("__c"),
            "required": not nillable,
            "createable": createable,
            "updateable": updateable,
            "picklistValues": picklist_values,
            "referenceTo": reference_to,
            "calculated": calculated,
            "defaultValue": default_val,
            "dependsOn": depends_on
        })
    return parsed_fields

def parse_layout_json(layout_json: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Parses layout section rows and fields from the UI API layouts endpoint response."""
    layout_sections = []
    sections = layout_json.get("sections", [])
    if not isinstance(sections, list):
        return []
        
    for sec in sections:
        heading = sec.get("heading", "")
        fields_in_section = []
        for row in sec.get("layoutRows", []):
            for item in row.get("layoutItems", []):
                for comp in item.get("layoutComponents", []):
                    if comp.get("componentType") == "Field" and comp.get("apiName"):
                        fields_in_section.append(comp["apiName"])
        layout_sections.append({
            "section": heading,
            "fields": fields_in_section
        })
    return layout_sections

async def extract_object_metadata(
    client: httpx.AsyncClient,
    instance_url: str,
    api_version: str,
    headers: Dict[str, str],
    obj_info: Dict[str, Any],
    semaphore: asyncio.Semaphore,
    errors_list: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Extracts describe, record types, and layout details for an object."""
    object_name = obj_info["name"]
    object_label = obj_info["label"]
    is_custom = obj_info["isCustomObject"]
    
    async with semaphore:
        logger.info(f"Extracting metadata for object: {object_name}...")
        
        # Step 1: Describe endpoint (database metadata)
        describe_url = f"{instance_url}/services/data/v{api_version}/sobjects/{object_name}/describe"
        try:
            describe_resp = await request_with_retry(client, "GET", describe_url, headers=headers)
            describe_resp.raise_for_status()
            describe_data = describe_resp.json()
        except Exception as e:
            err_msg = f"Failed to fetch describe metadata: {e}"
            logger.error(f"[{object_name}] {err_msg}")
            errors_list.append({
                "object": object_name,
                "stage": "describe",
                "reason": err_msg
            })
            return []
            
        raw_fields = describe_data.get("fields", [])
        parsed_fields = parse_describe_fields(raw_fields)
        
        # Step 2: Record Types & UI API Object Info
        object_info_url = f"{instance_url}/services/data/v{api_version}/ui-api/object-info/{object_name}"
        logger.info(f"[{object_name}] Querying UI API object-info...")
        
        ui_api_success = False
        record_types = []
        
        try:
            object_info_resp = await client.get(object_info_url, headers=headers)
            if object_info_resp.status_code in (400, 403, 404):
                # Permanent failure or unsupported by UI API
                logger.warning(f"[{object_name}] UI API unsupported (status {object_info_resp.status_code}). Falling back to describe.")
                errors_list.append({
                    "object": object_name,
                    "stage": "layout",
                    "reason": f"UI API unsupported (status {object_info_resp.status_code})"
                })
            else:
                object_info_resp.raise_for_status()
                object_info_data = object_info_resp.json()
                
                # Extract available record types
                record_types_raw = object_info_data.get("recordTypeInfos", {})
                for rt_id, rt_info in record_types_raw.items():
                    if rt_info.get("available") is True:
                        record_types.append({
                            "id": rt_id,
                            "name": rt_info.get("name"),
                            "default": rt_info.get("defaultRecordTypeMapping", False)
                        })
                ui_api_success = True
        except Exception as e:
            # Catch transient error or other errors as unsupported fallback
            logger.warning(f"[{object_name}] UI API request failed: {e}. Falling back to describe.")
            errors_list.append({
                "object": object_name,
                "stage": "layout",
                "reason": f"UI API request failed: {e}"
            })
            
        # Fallback to single Master record type if UI API failed or yielded no active record types
        if not record_types:
            record_types = [{
                "id": "012000000000000AAA",
                "name": "Master",
                "default": True,
                "is_fallback": True
            }]
            
        object_entries = []
        
        # Step 3: Fetch Layouts per Record Type
        for rt in record_types:
            rt_id = rt["id"]
            rt_name = rt["name"]
            is_default = rt["default"]
            
            layout_sections = []
            fields_in_layout = set()
            layout_success = False
            
            if ui_api_success and not rt.get("is_fallback"):
                layout_url = f"{instance_url}/services/data/v{api_version}/ui-api/layout/{object_name}?recordTypeId={rt_id}"
                logger.info(f"[{object_name}] Querying UI API layout for RecordType: {rt_name} ({rt_id})...")
                try:
                    layout_resp = await client.get(layout_url, headers=headers)
                    if layout_resp.status_code in (400, 403, 404):
                        logger.warning(f"[{object_name}] Layout UI API unsupported for RecordType {rt_name}. Falling back.")
                        errors_list.append({
                            "object": object_name,
                            "stage": f"layout_{rt_id}",
                            "reason": f"Layout UI API unsupported (status {layout_resp.status_code})"
                        })
                    else:
                        layout_resp.raise_for_status()
                        layout_data = layout_resp.json()
                        layout_sections = parse_layout_json(layout_data)
                        
                        # Collect all fields listed in the layout
                        for sec in layout_sections:
                            for f_name in sec.get("fields", []):
                                fields_in_layout.add(f_name)
                        layout_success = True
                except Exception as e:
                    logger.warning(f"[{object_name}] Layout request failed for RecordType {rt_name}: {e}. Falling back.")
                    errors_list.append({
                        "object": object_name,
                        "stage": f"layout_{rt_id}",
                        "reason": f"Layout API failed: {e}"
                    })
            
            # Map visibility per field
            object_fields = []
            for field in parsed_fields:
                field_copy = field.copy()
                if layout_success:
                    field_copy["visible"] = field["name"] in fields_in_layout
                    field_copy["visibilitySource"] = "layout"
                else:
                    # Fallback visibility rules
                    field_copy["visible"] = True
                    field_copy["visibilitySource"] = "fallback"
                object_fields.append(field_copy)
                
            state_id = f"{object_name}_{clean_identifier(rt_name)}_Default"
            
            # Deduplicate layout sections field contents to only match describe fields
            final_layout = []
            describe_field_names = {f["name"] for f in parsed_fields}
            for sec in layout_sections:
                matched_fields = [f for f in sec["fields"] if f in describe_field_names]
                # Deduplicate within section while preserving order
                seen = set()
                deduped_fields = []
                for mf in matched_fields:
                    if mf not in seen:
                        seen.add(mf)
                        deduped_fields.append(mf)
                final_layout.append({
                    "recordTypeId": rt_id,
                    "section": sec["section"],
                    "fields": deduped_fields
                })
                
            object_entries.append({
                "name": object_name,
                "label": object_label,
                "isCustomObject": is_custom,
                "recordTypes": [rt],
                "fields": object_fields,
                "layout": final_layout,
                "actions": ["view", "edit", "create"],
                "stateId": state_id
            })
            
        return object_entries

def enrich_metadata(output_data: Dict[str, Any]) -> None:
    """Enriches the extracted Salesforce metadata with UI-aware, selector-ready, and navigation-graph attributes."""
    objects = output_data.get("objects", [])
    errors = output_data.get("errors", [])
    
    # Group object entries by name to aggregate layout visibility across record types
    objects_by_name = defaultdict(list)
    for obj in objects:
        objects_by_name[obj["name"]].append(obj)
        
    for object_name, entries in objects_by_name.items():
        # Map of field names to the set of recordTypeIds where it is visible in a layout
        field_to_visible_rts = defaultdict(set)
        any_layout_success = False
        
        # Phase 1: Sanitize layouts, resolve field casing, deduplicate, and record errors
        for entry in entries:
            describe_fields = entry.get("fields", [])
            describe_field_map = {f["name"].lower(): f["name"] for f in describe_fields}
            
            record_types = entry.get("recordTypes", [])
            rt_id = record_types[0]["id"] if record_types else "012000000000000AAA"
            
            cleaned_layout = []
            for sec in entry.get("layout", []):
                section_heading = sec.get("section", "")
                fields_in_sec = sec.get("fields", [])
                cleaned_fields_in_sec = []
                
                for f_name in fields_in_sec:
                    f_name_lower = f_name.lower()
                    if f_name_lower in describe_field_map:
                        normalized_name = describe_field_map[f_name_lower]
                        cleaned_fields_in_sec.append(normalized_name)
                        field_to_visible_rts[normalized_name].add(rt_id)
                        any_layout_success = True
                    else:
                        errors.append({
                            "object": object_name,
                            "issue": "Field in layout not found in describe",
                            "field": f_name
                        })
                
                # Deduplicate layout fields within section while preserving order
                seen_fields = set()
                deduped_fields = []
                for f in cleaned_fields_in_sec:
                    if f not in seen_fields:
                        seen_fields.add(f)
                        deduped_fields.append(f)
                        
                cleaned_layout.append({
                    "recordTypeId": rt_id,
                    "section": section_heading,
                    "fields": deduped_fields
                })
            
            entry["layout"] = cleaned_layout
            
        # Phase 2: Enrich fields and update visibility across all entries of this object name
        for entry in entries:
            # Re-generate clean stateId & actions
            record_types = entry.get("recordTypes", [])
            rt_name = record_types[0]["name"] if record_types else "Master"
            entry["stateId"] = f"{object_name}_{clean_identifier(rt_name)}_Default"
            entry["actions"] = ["view", "edit", "create"]
            
            for field in entry.get("fields", []):
                name = field["name"]
                createable = field.get("createable", False)
                updateable = field.get("updateable", False)
                
                is_system = (not createable) and (not updateable)
                field["isSystemField"] = is_system
                field["isEditable"] = createable or updateable
                field["isDisplayOnly"] = is_system
                
                # visibleIn
                visible_rts = sorted(list(field_to_visible_rts.get(name, set())))
                field["visibleIn"] = visible_rts
                
                # visible & visibilitySource
                if any_layout_success:
                    field["visible"] = name in field_to_visible_rts
                    field["visibilitySource"] = "layout"
                else:
                    field["visible"] = True
                    field["visibilitySource"] = "fallback"
                    
                # category
                name_lower = name.lower()
                if name_lower in ("createddate", "lastmodifieddate", "createdbyid", "lastmodifiedbyid"):
                    field["category"] = "audit"
                elif is_system:
                    field["category"] = "system"
                else:
                    field["category"] = "business"
                    
                # isUiRelevant
                field["isUiRelevant"] = not is_system

async def main_async() -> int:
    parser = argparse.ArgumentParser(description="Salesforce Metadata Extraction Layer")
    parser.add_argument("--api-version", help="Explicit Salesforce API version (e.g. 60.0)")
    parser.add_argument("--objects", help="Comma-separated list of objects to whitelist")
    parser.add_argument("--exclude-custom", action="store_true", help="Exclude custom objects")
    parser.add_argument("--include-non-layoutable", action="store_true", help="Include non-layoutable objects")
    parser.add_argument("--env", default=".env", help="Path to custom .env file")
    parser.add_argument("--output", help="Path to output JSON file (stdout if empty)")
    args = parser.parse_args()
    
    # Load env credentials
    env_vars = load_env(args.env)
    
    access_token = env_vars.get("access_token") or os.environ.get("access_token")
    instance_url = env_vars.get("instance_url") or os.environ.get("instance_url")
    
    consumer_key = env_vars.get("consumer_key") or os.environ.get("consumer_key")
    consumer_secret = env_vars.get("consumer_secret") or os.environ.get("consumer_secret")
    base_salesforce_url = env_vars.get("base_salesforce_url") or os.environ.get("base_salesforce_url")
    
    final_access_token = ""
    final_instance_url = ""
    
    if access_token and instance_url:
        logger.info("Using provided access_token and instance_url directly.")
        final_access_token = access_token
        final_instance_url = normalize_url(instance_url)
    elif consumer_key and consumer_secret and base_salesforce_url:
        normalized_base_url = normalize_url(base_salesforce_url)
        # Request access token on the fly
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            try:
                final_access_token, final_instance_url = await get_access_token(
                    client, normalized_base_url, consumer_key, consumer_secret
                )
            except Exception as e:
                logger.error(f"Failed to authenticate: {e}")
                return 1
    else:
        logger.error(
            "Error: Missing required credentials. Provide EITHER:\n"
            "  - access_token AND instance_url (direct session consumption)\n"
            "OR:\n"
            "  - consumer_key, consumer_secret, AND base_salesforce_url (on-the-fly token generation)"
        )
        return 1
        
    # Process object names whitelist
    object_names_filter = None
    if args.objects:
        object_names_filter = {name.strip() for name in args.objects.split(",") if name.strip()}
        
    include_custom = not args.exclude_custom
    include_non_layoutable = args.include_non_layoutable
    
    # Initialize httpx async client
    async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
        headers = {
            "Authorization": f"Bearer {final_access_token}",
            "Content-Type": "application/json"
        }
        
        # Step 2: Determine latest API version
        api_version = args.api_version
        if not api_version:
            api_version = await get_latest_api_version(client, instance_url, headers)
            
        # Step 3: Get all target objects
        try:
            target_objects = await get_objects_list(
                client,
                instance_url,
                api_version,
                headers,
                object_names_filter,
                include_custom,
                include_non_layoutable
            )
        except Exception as e:
            logger.error(f"Failed to query sobjects list: {e}")
            return 1
            
        # Step 4: Extract metadata concurrently with a semaphore
        semaphore = asyncio.Semaphore(10)  # Max 10 concurrent requests
        errors = []
        
        tasks = [
            extract_object_metadata(
                client, instance_url, api_version, headers, obj, semaphore, errors
            )
            for obj in target_objects
        ]
        
        results = await asyncio.gather(*tasks)
        
        # Flatten the list of lists
        extracted_objects = []
        for res in results:
            extracted_objects.extend(res)
            
        # Compile final response
        output_data = {
            "metadataVersion": f"v{api_version}",
            "extractedAt": datetime.utcnow().isoformat() + "Z",
            "objects": extracted_objects,
            "errors": errors
        }
        
        # Enrich metadata using the unified pipeline
        enrich_metadata(output_data)
        
        # Output results
        json_output = json.dumps(output_data, indent=2, sort_keys=True)
        
        if args.output:
            try:
                with open(args.output, "w", encoding="utf-8") as out_file:
                    out_file.write(json_output)
                logger.info(f"Successfully wrote metadata model to {args.output}")
            except Exception as e:
                logger.error(f"Failed to write output to file {args.output}: {e}")
                return 1
        else:
            print(json_output)
            
    return 0

def main():
    try:
        sys.exit(asyncio.run(main_async()))
    except KeyboardInterrupt:
        logger.warning("Extraction interrupted by user.")
        sys.exit(130)

if __name__ == "__main__":
    main()
