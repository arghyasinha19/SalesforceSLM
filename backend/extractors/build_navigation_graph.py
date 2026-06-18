import argparse
import json
import logging
import sys
import hashlib
from typing import List, Dict, Set, Any
from collections import deque

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("nav_graph_builder")

def get_state_id(object_name: str, visible_fields: Set[str], is_default: bool = False) -> str:
    if is_default:
        return f"{object_name}_Default"
    
    # Create a deterministic hash of the sorted visible fields
    sorted_fields = sorted(list(visible_fields))
    fields_str = ",".join(sorted_fields)
    hash_str = hashlib.md5(fields_str.encode("utf-8")).hexdigest()[:8]
    return f"{object_name}_State_{hash_str}"

def build_graph_for_record_type(
    object_name: str,
    rt_id: str,
    rt_name: str,
    fields_meta: Dict[str, Dict],
    dynamic_mappings: List[Dict],
    selectors_map: Dict[str, str],
    max_depth: int,
    max_states: int
) -> Dict:
    
    # 1. Base State Evaluation
    initial_visible = set()
    for fname, fmeta in fields_meta.items():
        if not fmeta.get("isSystemField", False):
            visible_in = fmeta.get("visibleIn", [])
            is_visible = fmeta.get("visible", False)
            vis_source = fmeta.get("visibilitySource", "")
            
            # Use visibleIn mapping if available, otherwise fallback to global visible flag
            if vis_source == "fallback" and is_visible:
                initial_visible.add(fname)
            elif rt_id in visible_in:
                initial_visible.add(fname)
                
    # Organize dynamic mappings by field for easy lookup
    dyn_map_by_field = {}
    for mapping in dynamic_mappings:
        field = mapping.get("field")
        values = mapping.get("values", [])
        dyn_map_by_field[field] = values

    # BFS Queues
    initial_state_id = get_state_id(object_name, initial_visible, is_default=True)
    
    queue = deque()
    queue.append({
        "visible_fields": initial_visible,
        "state_id": initial_state_id,
        "depth": 0
    })
    
    visited = {}
    visited[tuple(sorted(initial_visible))] = initial_state_id
    
    states_output = []
    transitions_output = []
    
    while queue and len(visited) <= max_states:
        current = queue.popleft()
        curr_visible = current["visible_fields"]
        curr_state_id = current["state_id"]
        curr_depth = current["depth"]
        
        # Build State Object
        req_fields = [f for f in curr_visible if fields_meta.get(f, {}).get("required", False)]
        edit_fields = [f for f in curr_visible if fields_meta.get(f, {}).get("isEditable", False)]
        
        states_output.append({
            "stateId": curr_state_id,
            "visibleFields": sorted(list(curr_visible)),
            "requiredFields": sorted(req_fields),
            "editableFields": sorted(edit_fields)
        })
        
        if curr_depth >= max_depth:
            continue
            
        # Explore Transitions
        for field in curr_visible:
            if field in dyn_map_by_field:
                for val_mapping in dyn_map_by_field[field]:
                    val = val_mapping.get("value")
                    unlocks = set(val_mapping.get("unlocks", []))
                    removes = set(val_mapping.get("removes", []))
                    
                    # Apply changes to compute new state
                    new_visible = set(curr_visible)
                    new_visible.update(unlocks)
                    new_visible.difference_update(removes)
                    
                    new_key = tuple(sorted(new_visible))
                    
                    if new_key not in visited:
                        if len(visited) >= max_states:
                            continue # Enforce max states limit globally
                            
                        new_state_id = get_state_id(object_name, new_visible, is_default=False)
                        visited[new_key] = new_state_id
                        queue.append({
                            "visible_fields": new_visible,
                            "state_id": new_state_id,
                            "depth": curr_depth + 1
                        })
                    else:
                        new_state_id = visited[new_key]
                        
                    # Add transition edge
                    selector = selectors_map.get(field, "could not record")
                    transitions_output.append({
                        "from": curr_state_id,
                        "action": {
                            "field": field,
                            "value": val
                        },
                        "to": new_state_id,
                        "selector": selector
                    })
                    
    return {
        "object": object_name if rt_name == "Master" else f"{object_name} ({rt_name})",
        "recordTypeId": rt_id,
        "graph": {
            "states": states_output,
            "transitions": transitions_output
        }
    }

def main():
    parser = argparse.ArgumentParser(description="Build UI Navigation Graph from Salesforce metadata.")
    parser.add_argument("--metadata", default="data/salesforce_metadata.json", help="Path to Salesforce metadata JSON.")
    parser.add_argument("--selectors", default="data/selectors_model.json", help="Path to Selectors model JSON.")
    parser.add_argument("--output", default="data/navigation_graph.json", help="Path to output JSON graph.")
    parser.add_argument("--max-depth", type=int, default=3, help="Maximum depth for BFS state exploration.")
    parser.add_argument("--max-states", type=int, default=50, help="Maximum number of states to explore per graph.")
    args = parser.parse_args()
    
    try:
        with open(args.metadata, "r", encoding="utf-8") as f:
            metadata = json.load(f)
    except Exception as e:
        logger.error(f"Failed to read metadata file: {e}")
        return 1
        
    try:
        with open(args.selectors, "r", encoding="utf-8") as f:
            selectors = json.load(f)
    except Exception as e:
        logger.error(f"Failed to read selectors file: {e}")
        return 1
        
    # Process metadata into easier lookup structures
    meta_objects = {}
    for obj in metadata.get("objects", []):
        name = obj.get("name")
        fields = {}
        for field in obj.get("fields", []):
            fields[field["name"]] = field
        meta_objects[name] = {
            "fields": fields,
            "recordTypes": obj.get("recordTypes", [])
        }
        
    if isinstance(selectors, dict) and "object" in selectors:
        selectors_list = [selectors]
    elif isinstance(selectors, list):
        selectors_list = selectors
    else:
        logger.error("Invalid format for selectors JSON.")
        return 1
        
    final_graphs = []
    
    for sel_obj in selectors_list:
        obj_name = sel_obj.get("object")
        if obj_name not in meta_objects:
            logger.warning(f"Object {obj_name} from selectors not found in metadata. Skipping.")
            continue
            
        obj_meta = meta_objects[obj_name]
        fields_meta = obj_meta["fields"]
        
        for rt in sel_obj.get("recordTypes", []):
            rt_id = rt.get("recordTypeId")
            # Find rt_name from metadata
            rt_name = "Master"
            for m_rt in obj_meta["recordTypes"]:
                if m_rt.get("id") == rt_id:
                    rt_name = m_rt.get("name", "Master")
                    break
                    
            dynamic_mappings = rt.get("dynamicMappings", [])
            
            # Map selectors for transitions
            selectors_map = {}
            for s in rt.get("selectors", []):
                fname = s.get("field")
                primary = s.get("selectors", {}).get("primary", "could not record")
                if primary == "could not record":
                    primary = s.get("selectors", {}).get("fallback", "could not record")
                selectors_map[fname] = primary
                
            logger.info(f"Building graph for {obj_name} ({rt_name})...")
            
            graph = build_graph_for_record_type(
                object_name=obj_name,
                rt_id=rt_id,
                rt_name=rt_name,
                fields_meta=fields_meta,
                dynamic_mappings=dynamic_mappings,
                selectors_map=selectors_map,
                max_depth=args.max_depth,
                max_states=args.max_states
            )
            final_graphs.append(graph)
            
    try:
        with open(args.output, "w", encoding="utf-8") as f:
            if len(final_graphs) == 1:
                json.dump(final_graphs[0], f, indent=2)
            else:
                json.dump(final_graphs, f, indent=2)
        logger.info(f"Successfully generated Navigation Graph with {len(final_graphs)} object/record type graphs at {args.output}")
    except Exception as e:
        logger.error(f"Failed to write output graph: {e}")
        return 1
        
    return 0

if __name__ == "__main__":
    sys.exit(main())
