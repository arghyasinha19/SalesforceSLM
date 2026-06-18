import os
import json
import argparse
from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel, Field
from typing import List, Optional

# Load environment variables
load_dotenv()
api_key = os.getenv("open_api_key")
if not api_key:
    raise ValueError("Missing 'open_api_key' in .env file")

client = OpenAI(api_key=api_key)

# Define Pydantic schema for structured output
class DynamicValue(BaseModel):
    value: str = Field(description="The value selected in the trigger field.")
    unlocks: List[str] = Field(default_factory=list, description="List of field API names that appear when this value is selected.")
    removes: List[str] = Field(default_factory=list, description="List of field API names that disappear when this value is selected.")
    modifies: List[str] = Field(default_factory=list, description="List of field API names that are modified (e.g., enabled/disabled or values changed) when this value is selected.")

class DynamicMapping(BaseModel):
    field: str = Field(description="The API name of the trigger field.")
    values: List[DynamicValue] = Field(description="The mappings for each value of the trigger field.")

class DynamicMappingsResponse(BaseModel):
    dynamicMappings: List[DynamicMapping]

def extract_metadata(metadata_file, target_object):
    with open(metadata_file, "r", encoding="utf-8") as f:
        data = json.load(f)
        
    for obj in data.get("objects", []):
        if obj.get("name") == target_object:
            simplified_fields = []
            for fld in obj.get("fields", []):
                if not fld.get("isUiRelevant", True):
                    continue
                # Keep only what the LLM needs
                simp = {
                    "name": fld.get("name"),
                    "label": fld.get("label"),
                    "type": fld.get("type"),
                }
                if fld.get("dependsOn"):
                    simp["dependsOn"] = fld.get("dependsOn")
                if fld.get("controllingField"):
                    simp["controllingField"] = fld.get("controllingField")
                
                # If picklist, get values
                if fld.get("type") in ["picklist", "multipicklist", "combobox"]:
                    vals = fld.get("picklistValues", [])
                    if vals:
                        if isinstance(vals[0], dict):
                            simp["picklistValues"] = [v["value"] for v in vals if v.get("active", True)]
                        else:
                            simp["picklistValues"] = vals
                    
                simplified_fields.append(simp)
            return simplified_fields
    return None

def main():
    parser = argparse.ArgumentParser(description="Extract dynamic dependencies using LLM")
    parser.add_argument("--object", default="Account", help="Salesforce object name")
    parser.add_argument("--metadata", default="data/salesforce_metadata.json", help="Path to metadata JSON")
    parser.add_argument("--selectors", default="data/selectors_model.json", help="Path to selectors model JSON")
    args = parser.parse_args()
    
    print(f"Loading metadata for {args.object}...")
    fields = extract_metadata(args.metadata, args.object)
    
    if not fields:
        print(f"Object {args.object} not found in metadata.")
        return
        
    print(f"Found {len(fields)} UI relevant fields.")
    
    # Construct the prompt
    prompt = f"""
You are an expert Salesforce UI dependency mapper.
I am providing you with the metadata for the '{args.object}' object.
Your task is to identify trigger fields (like picklists or booleans) and determine how their values affect other dependent fields in the UI.

In Salesforce, dependent fields appear or become enabled based on the value of a controlling field. 
Pay close attention to 'dependsOn' and 'controllingField' properties.
Standard dependencies (like Country unlocking State) should also be mapped.

Fields Metadata:
{json.dumps(fields, indent=2)}

CRITICAL INSTRUCTIONS:
1. Output the dynamic mappings EXACTLY matching the provided schema. 
2. Only include fields that act as triggers and have dependent behavior.
3. You MUST provide an EXHAUSTIVE list of values for each trigger field. DO NOT use wildcards like '*' or general placeholders. If a picklist has 10 values, list all 10 individually. If it is a boolean, list 'true' and 'false'.
4. For EACH value, explicitly list all the fields it 'unlocks', 'removes', or 'modifies'. If a value unlocks a field, put the dependent field's API name in 'unlocks'.
"""
    
    print("Sending request to GPT-4o...")
    completion = client.beta.chat.completions.parse(
        model="gpt-4o",
        messages=[
            {"role": "system", "content": "You are a Salesforce expert parsing metadata into a dynamic dependency graph."},
            {"role": "user", "content": prompt}
        ],
        response_format=DynamicMappingsResponse,
        temperature=0.0
    )
    
    result = completion.choices[0].message.parsed
    print("LLM Inference complete. Updating selectors model...")
    
    # Load and update selectors_model.json
    with open(args.selectors, "r", encoding="utf-8") as f:
        model = json.load(f)
        
    # Find the object and update dynamicMappings
    updated = False
    if isinstance(model, list): # Array of objects
        for obj in model:
            if obj.get("object") == args.object:
                for rt in obj.get("recordTypes", []):
                    rt["dynamicMappings"] = [m.model_dump() for m in result.dynamicMappings]
                    updated = True
    elif isinstance(model, dict): # Single object
        if model.get("object") == args.object:
            for rt in model.get("recordTypes", []):
                rt["dynamicMappings"] = [m.model_dump() for m in result.dynamicMappings]
                updated = True
                
    if updated:
        with open(args.selectors, "w", encoding="utf-8") as f:
            json.dump(model, f, indent=2)
        print(f"Successfully updated {args.selectors} with dynamic mappings!")
    else:
        print("Failed to find the object in selectors_model.json to update.")

if __name__ == "__main__":
    main()
