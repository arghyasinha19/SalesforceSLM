from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from sse_starlette.sse import EventSourceResponse
from pydantic import BaseModel
import asyncio
import json
import sys
import os
import shutil
import hashlib

# Add parent directory to sys.path to allow imports
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.api.langgraph_test_generator import build_graph, get_llm, safe_llm_call
from langchain_core.messages import HumanMessage

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

graph = build_graph()

class GenerateRequest(BaseModel):
    test_case: str

class FeedbackRequest(BaseModel):
    test_case: str
    original_output: str
    edited_output: str

class FeatureGenerateRequest(BaseModel):
    test_case: str
    detailed_steps: str

class FeatureSaveRequest(BaseModel):
    test_case: str
    feature_content: str

class FeatureResponse(BaseModel):
    feature_file: str

@app.post("/api/feedback")
async def save_feedback(req: FeedbackRequest):
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    knowledge_path = os.path.join(base_dir, "data", "learned_knowledge.json")
    
    try:
        with open(knowledge_path, "r", encoding="utf-8") as f:
            knowledge = json.load(f)
    except FileNotFoundError:
        knowledge = []
    
    # Upsert: update existing entry if same test_case exists, otherwise append
    new_entry = {
        "test_case": req.test_case,
        "original_output": req.original_output,
        "approved_flow": req.edited_output
    }
    
    existing_idx = next(
        (i for i, entry in enumerate(knowledge) if entry.get("test_case", "").strip().lower() == req.test_case.strip().lower()),
        None
    )
    
    if existing_idx is not None:
        knowledge[existing_idx] = new_entry
    else:
        knowledge.append(new_entry)
    
    with open(knowledge_path, "w", encoding="utf-8") as f:
        json.dump(knowledge, f, indent=2)
        
    return {"status": "success", "message": "Feedback saved"}

@app.get("/api/test-cases")
async def get_test_cases():
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    knowledge_path = os.path.join(base_dir, "data", "learned_knowledge.json")
    try:
        with open(knowledge_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return []

from urllib.parse import unquote

@app.delete("/api/test-cases/{test_case_name:path}")
async def delete_test_case(test_case_name: str):
    case_name = unquote(test_case_name)
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    knowledge_path = os.path.join(base_dir, "data", "learned_knowledge.json")
    
    try:
        with open(knowledge_path, "r", encoding="utf-8") as f:
            knowledge = json.load(f)
    except FileNotFoundError:
        knowledge = []
        
    initial_length = len(knowledge)
    knowledge = [entry for entry in knowledge if entry.get("test_case", "").strip().lower() != case_name.strip().lower()]
    
    if len(knowledge) < initial_length:
        with open(knowledge_path, "w", encoding="utf-8") as f:
            json.dump(knowledge, f, indent=2)
        return {"status": "success", "message": "Test case deleted"}
    
    raise HTTPException(status_code=404, detail="Test case not found")

@app.post("/api/generate-feature")
async def generate_feature(req: FeatureGenerateRequest):
    llm = get_llm().with_structured_output(FeatureResponse)
    
    prompt = f"""
    Convert the following detailed UI test steps into a standard BDD Gherkin Feature File format.
    Return ONLY valid Gherkin text.
    Use 'Feature:', 'Scenario:', 'Given', 'When', 'Then', and 'And'.
    
    Test Case Name: {req.test_case}
    
    Detailed Steps:
    {req.detailed_steps}
    """
    try:
        response = safe_llm_call(llm, [HumanMessage(content=prompt)])
        return {"status": "success", "feature_file": response.feature_file}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/save-feature")
async def save_feature(req: FeatureSaveRequest):
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    features_dir = os.path.join(base_dir, "features")
    os.makedirs(features_dir, exist_ok=True)
    
    # Create safe filename using hash or test case name
    safe_name = "".join(x if x.isalnum() else "_" for x in req.test_case.lower())
    safe_name = safe_name[:50].strip("_")
    if not safe_name: safe_name = "feature"
    filename = f"{safe_name}_{hashlib.md5(req.test_case.encode('utf-8')).hexdigest()[:6]}.feature"
    
    file_path = os.path.join(features_dir, filename)
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(req.feature_content)
        
    # Update learned_knowledge.json
    knowledge_path = os.path.join(base_dir, "data", "learned_knowledge.json")
    try:
        with open(knowledge_path, "r", encoding="utf-8") as f:
            knowledge = json.load(f)
    except FileNotFoundError:
        knowledge = []
        
    for entry in knowledge:
        if entry.get("test_case", "").strip().lower() == req.test_case.strip().lower():
            entry["feature_file_path"] = filename
            break
            
    with open(knowledge_path, "w", encoding="utf-8") as f:
        json.dump(knowledge, f, indent=2)
        
    return {"status": "success", "message": "Feature file saved", "filename": filename}

@app.get("/api/features/{filename:path}")
async def get_feature(filename: str):
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    file_path = os.path.join(base_dir, "features", filename)
    
    if os.path.exists(file_path):
        with open(file_path, "r", encoding="utf-8") as f:
            return {"status": "success", "content": f.read()}
    raise HTTPException(status_code=404, detail="Feature file not found")

@app.post("/api/test-data")
async def upload_test_data(test_case: str = Form(...), file: UploadFile = File(...)):
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    data_dir = os.path.join(base_dir, "data")
    os.makedirs(data_dir, exist_ok=True)
    
    # Create safe filename using hash of test case
    safe_name = hashlib.md5(test_case.encode('utf-8')).hexdigest()
    ext = os.path.splitext(file.filename)[1]
    filename = f"test_data_{safe_name}{ext}"
    file_path = os.path.join(data_dir, filename)
    
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
        
    # Update mapping
    knowledge_path = os.path.join(data_dir, "learned_knowledge.json")
    try:
        with open(knowledge_path, "r", encoding="utf-8") as f:
            knowledge = json.load(f)
    except FileNotFoundError:
        knowledge = []
        
    existing_idx = next(
        (i for i, entry in enumerate(knowledge) if entry.get("test_case", "").strip().lower() == test_case.strip().lower()),
        None
    )
    
    if existing_idx is not None:
        knowledge[existing_idx]["test_data_path"] = filename
    else:
        # If test case not found, still append it (though feedback usually saves it)
        knowledge.append({
            "test_case": test_case,
            "test_data_path": filename
        })
        
    with open(knowledge_path, "w", encoding="utf-8") as f:
        json.dump(knowledge, f, indent=2)
        
    return {"status": "success", "file": filename}

@app.get("/api/test-data/{test_case_hash}")
async def get_test_data(test_case_hash: str):
    # Retrieve by file name
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    file_path = os.path.join(base_dir, "data", test_case_hash)
    if os.path.exists(file_path):
        return FileResponse(file_path)
    raise HTTPException(status_code=404, detail="File not found")

@app.get("/api/stream")
async def stream_generation(test_case: str):
    
    def generate_node_summary(node_name: str, state_update: dict) -> str:
        """Extract a human-readable summary from each node's output."""
        if node_name == "planner":
            plan = state_update.get("plan", [])
            objects = [s.get("object", "?") for s in plan]
            actions = [s.get("action", "?") for s in plan]
            return f"Generated {len(plan)} plan step(s): {', '.join(f'{a} {o}' for a, o in zip(actions, objects))}"
        
        elif node_name == "validator":
            validated = state_update.get("validated_plan", [])
            return f"Validated {len(validated)} step(s) — all actions confirmed as valid."
        
        elif node_name == "retriever":
            ctx = state_update.get("retrieved_context", [])
            parts = []
            for c in ctx:
                obj = c.get("object", "?")
                field_count = len(c.get("fields", []))
                parts.append(f"{obj} ({field_count} fields)")
            return f"Retrieved selectors for: {', '.join(parts)}"
        
        elif node_name == "knowledge_retriever":
            learned = state_update.get("learned_context", [])
            if learned:
                cases = [e.get("test_case", "unknown") for e in learned]
                return f"Found {len(learned)} relevant past flow(s): {'; '.join(cases)}"
            return "No matching past flows found in knowledge base."
        
        elif node_name == "decomposer":
            steps = state_update.get("detailed_steps", [])
            return f"Decomposed plan into {len(steps)} detailed UI step(s)."
        
        elif node_name == "aggregator":
            output = state_update.get("final_output", "")
            line_count = len([l for l in output.strip().split('\n') if l.strip()])
            return f"Aggregated final test case — {line_count} lines generated."
        
        return "Task completed."

    async def event_generator():
        try:
            yield {"event": "status", "data": json.dumps({"step": "Starting workflow...", "agent": "System"})}
            
            # Stream execution from LangGraph
            # LangGraph's .stream() yields a dict with the node name as key and the state update as value
            for event in graph.stream({"test_case": test_case}):
                for node_name, state_update in event.items():
                    summary = generate_node_summary(node_name, state_update)
                    # Send node update to client
                    yield {
                        "event": "node_update",
                        "data": json.dumps({
                            "agent": node_name,
                            "update": state_update,
                            "summary": summary
                        })
                    }
                    # Small delay to let the UI animate gracefully
                    await asyncio.sleep(0.5)
                    
            yield {"event": "done", "data": json.dumps({"status": "completed"})}
        except Exception as e:
            yield {"event": "error", "data": json.dumps({"error": str(e)})}
            
    return EventSourceResponse(event_generator())

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.api.main:app", host="0.0.0.0", port=8000, reload=True)
