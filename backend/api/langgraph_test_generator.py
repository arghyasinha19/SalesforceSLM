import json
import os
import time
from typing import TypedDict, List, Dict, Any

from dotenv import load_dotenv
from pydantic import BaseModel, Field

from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage
from langgraph.graph import StateGraph, END

# -------------------------------------
# ✅ ENV SETUP
# -------------------------------------
load_dotenv()
if "open_api_key" in os.environ and "OPENAI_API_KEY" not in os.environ:
    os.environ["OPENAI_API_KEY"] = os.environ["open_api_key"]

# -------------------------------------
# ✅ STATE
# -------------------------------------
class AgentState(TypedDict):
    test_case: str
    plan: List[Dict[str, Any]]
    validated_plan: List[Dict[str, Any]]
    retrieved_context: List[Dict[str, Any]]
    learned_context: List[Dict[str, Any]]
    detailed_steps: List[str]
    final_output: str


# -------------------------------------
# ✅ SAFE LLM Wrapper
# -------------------------------------
def get_llm():
    return ChatOpenAI(model="gpt-4o", temperature=0)


def safe_llm_call(llm, messages, retries=3):
    for i in range(retries):
        try:
            return llm.invoke(messages)
        except Exception as e:
            print(f"[LLM RETRY {i+1}] {e}")
            time.sleep(1.5)
    raise RuntimeError("LLM failed after retries")


# -------------------------------------
# ✅ PLANNER
# -------------------------------------
class PlanStep(BaseModel):
    stepId: int
    object: str
    action: str
    parent: str | None = None


class PlanOutput(BaseModel):
    steps: List[PlanStep]


def planner_node(state: AgentState):
    llm = get_llm().with_structured_output(PlanOutput)

    prompt = f"""
    You are the Planner Agent.

    RULES:
    - Allowed actions: create, update, verify
    - Only use valid Salesforce objects from common domain (Account, Contact, Opportunity)
    - Maintain correct parent-child relationships

    TASK:
    Convert test into plan.

    TEST CASE:
    {state['test_case']}
    """

    response = safe_llm_call(llm, [HumanMessage(content=prompt)])

    plan = [step.model_dump() for step in response.steps]

    print("[PLANNER OUTPUT]", json.dumps(plan, indent=2))

    return {"plan": plan}


# -------------------------------------
# ✅ VALIDATION NODE
# -------------------------------------
def validation_node(state: AgentState):
    valid_actions = {"create", "update", "verify"}

    validated = []

    for step in state["plan"]:
        if step["action"] not in valid_actions:
            print(f"[VALIDATION] fixing action {step['action']} → create")
            step["action"] = "create"

        validated.append(step)

    return {"validated_plan": validated}


# -------------------------------------
# ✅ RETRIEVER (FILTERED)
# -------------------------------------
def retriever_node(state: AgentState):
    plan = state["validated_plan"]
    test_case = state["test_case"].lower()

    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    selectors_path = os.path.join(base_dir, "data", "selectors_model.json")

    with open(selectors_path, "r", encoding="utf-8") as f:
        selectors_data = json.load(f)

    if isinstance(selectors_data, dict):
        selectors_data = [selectors_data]

    retrieved_context = []

    for step in plan:
        obj_name = step["object"]

        obj_fields = []

        for obj in selectors_data:
            if obj["object"] == obj_name:
                rt = obj.get("recordTypes", [{}])[0]

                for field in rt.get("selectors", []):
                    label = field.get("label", "")

                    # ✅ FILTER relevant fields
                    if any(keyword in label.lower() for keyword in test_case.split()):
                        obj_fields.append(field)

                # fallback if nothing matched
                if not obj_fields:
                    obj_fields = rt.get("selectors", [])[:15]

        retrieved_context.append({
            "object": obj_name,
            "fields": obj_fields
        })

    print("[RETRIEVER CONTEXT SIZE]", len(retrieved_context))

    return {"retrieved_context": retrieved_context}


# -------------------------------------
# ✅ KNOWLEDGE RETRIEVER (Keyword Search)
# -------------------------------------
class ExtractedKeywords(BaseModel):
    keywords: List[str]


def knowledge_retriever_node(state: AgentState):
    """
    Uses the LLM to extract intent keywords from the test case,
    then searches learned_knowledge.json for matching entries.
    Only matched entries are added to state.
    """
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    knowledge_path = os.path.join(base_dir, "data", "learned_knowledge.json")

    # If no knowledge file or empty, skip
    if not os.path.exists(knowledge_path):
        print("[KNOWLEDGE RETRIEVER] No knowledge file found, skipping.")
        return {"learned_context": []}

    with open(knowledge_path, "r", encoding="utf-8") as f:
        try:
            all_knowledge = json.load(f)
        except Exception:
            all_knowledge = []

    if not all_knowledge:
        print("[KNOWLEDGE RETRIEVER] Knowledge base is empty, skipping.")
        return {"learned_context": []}

    # Step 1: Use LLM to analyse intent and extract core keywords
    llm = get_llm().with_structured_output(ExtractedKeywords)

    prompt = f"""
    You are an intent analysis agent.

    STEP 1: First, analyse the CORE INTENT of the test case below. What specific Salesforce business process or domain action is the user trying to test?

    STEP 2: Based on the intent, extract ONLY the core domain-specific keywords that uniquely identify this test scenario. These keywords will be used to search a knowledge base for similar past test cases.

    RULES:
    - Do NOT include generic action words like "validate", "verify", "check", "update", "create", "click", "navigate"
    - Do NOT include generic domain words like "customer", "user", "record", "field", "document"
    - ONLY include specific business concepts, Salesforce object names, and domain-specific terms that make this test case unique
    - Keep the list short (3-5 keywords max)

    Examples:
    - "Validate customer KYC" → Intent: Testing KYC verification process → Keywords: ["kyc", "account"]
    - "Create Account with billing address" → Intent: Account creation with billing details → Keywords: ["account", "billing"]
    - "Add a Contact to an existing Opportunity" → Intent: Linking contact to opportunity → Keywords: ["contact", "opportunity"]
    - "Update SLA expiration date for an Account" → Intent: Modifying SLA details → Keywords: ["sla", "expiration", "account"]

    TEST CASE:
    {state['test_case']}
    """

    response = safe_llm_call(llm, [HumanMessage(content=prompt)])
    keywords = [kw.lower().strip() for kw in response.keywords]

    print(f"[KNOWLEDGE RETRIEVER] Extracted keywords: {keywords}")

    # Step 2: Search learned_knowledge.json using keyword matching
    matched_entries = []
    for entry in all_knowledge:
        entry_text = (entry.get("test_case", "") + " " + entry.get("approved_flow", "")).lower()
        match_count = sum(1 for kw in keywords if kw in entry_text)
        if match_count >= 1:  # At least 1 core keyword match
            matched_entries.append({
                "entry": entry,
                "score": match_count
            })

    # Sort by match score descending, take top 3
    matched_entries.sort(key=lambda x: x["score"], reverse=True)
    top_matches = [m["entry"] for m in matched_entries[:3]]

    print(f"[KNOWLEDGE RETRIEVER] Found {len(matched_entries)} matches, using top {len(top_matches)}")

    return {"learned_context": top_matches}


# -------------------------------------
# ✅ DECOMPOSER
# -------------------------------------
class DetailedSteps(BaseModel):
    steps: List[str]


def decomposer_node(state: AgentState):
    llm = get_llm().with_structured_output(DetailedSteps)

    # Build learned context section only if we have matched knowledge
    learned_section = ""
    if state.get("learned_context"):
        learned_section = "\n\n    LEARNED KNOWLEDGE (Relevant Past User Approved Flows):\n    " + json.dumps(state["learned_context"], indent=2)

    prompt = f"""
    You are the Decomposer Agent.

    RULES:
    - Use ONLY provided field labels and selectors from CONTEXT (FIELDS) section. Every field you reference MUST exist in the CONTEXT.
    - DO NOT use API names
    - Wrap labels in quotes
    - Always generate field-level steps
    - The output MUST be a complete END-TO-END test case. It MUST start with Login, Navigation, Object Tab Selection, and end with Verification and Logout.
    - LEARNED KNOWLEDGE RULES:
      - If LEARNED KNOWLEDGE is provided, use it ONLY as a STRUCTURAL REFERENCE for the flow pattern (e.g. step ordering, navigation sequence, which objects to interact with).
      - DO NOT copy-paste steps from LEARNED KNOWLEDGE. You MUST regenerate every step by validating each field and selector against the current CONTEXT.
      - If a field exists in LEARNED KNOWLEDGE but NOT in CONTEXT, DO NOT include that field.
      - If a field exists in CONTEXT but NOT in LEARNED KNOWLEDGE, you MAY still include it if it is relevant to the test case.

    TEST CASE:
    {state['test_case']}

    PLAN:
    {json.dumps(state['validated_plan'], indent=2)}

    CONTEXT (FIELDS):
    {json.dumps(state['retrieved_context'], indent=2)}{learned_section}

    OUTPUT:
    List of steps like:
    - Navigate to Salesforce Login URL
    - Enter "Username"
    - Enter "Password"
    - Click "Log In"
    - Click "App Launcher"
    - Search and select "Sales" app
    - Click on "Accounts" tab
    - Click "New"
    - Enter "Account Name"
    - Enter "Billing City"
    - Click "Save"
    - Verify record is created successfully
    - Click "Profile"
    - Click "Log Out"
    """

    response = safe_llm_call(llm, [HumanMessage(content=prompt)])

    steps = list(dict.fromkeys(response.steps))  # ✅ dedup

    print("[DECOMPOSER STEPS COUNT]", len(steps))

    return {"detailed_steps": steps}


# -------------------------------------
# ✅ AGGREGATOR (PURE PYTHON ✅)
# -------------------------------------
def aggregator_node(state: AgentState):
    steps = state["detailed_steps"]

    output = "DETAILED TEST CASE STEPS:\n\n"

    for i, step in enumerate(steps, 1):
        clean_step = step.lstrip("0123456789. -*").strip()
        output += f"{i}. {clean_step}\n"

    return {"final_output": output}


# -------------------------------------
# ✅ BUILD GRAPH
# -------------------------------------
def build_graph():
    graph = StateGraph(AgentState)

    graph.add_node("planner", planner_node)
    graph.add_node("validator", validation_node)
    graph.add_node("retriever", retriever_node)
    graph.add_node("knowledge_retriever", knowledge_retriever_node)
    graph.add_node("decomposer", decomposer_node)
    graph.add_node("aggregator", aggregator_node)

    graph.set_entry_point("planner")

    graph.add_edge("planner", "validator")
    graph.add_edge("validator", "retriever")
    graph.add_edge("retriever", "knowledge_retriever")
    graph.add_edge("knowledge_retriever", "decomposer")
    graph.add_edge("decomposer", "aggregator")
    graph.add_edge("aggregator", END)

    return graph.compile()


# -------------------------------------
# ✅ MAIN
# -------------------------------------
if __name__ == "__main__":
    graph = build_graph()

    test_case = "Create a new Account with billing address and add a Contact"

    result = graph.invoke({
        "test_case": test_case
    })

    print("\n✅ FINAL OUTPUT:\n")
    print(result["final_output"])