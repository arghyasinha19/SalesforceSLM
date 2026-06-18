# Salesforce Metadata Extraction Layer

This repository provides a robust backend and set of extraction scripts to connect to a Salesforce Org, extract structured metadata (objects, fields, layouts), extract UI locators (selectors), and dynamically model dependencies between fields. This data is used downstream for automated test creation via LangGraph and Playwright.

## Project Structure

```
SalesforceSLM/
├── backend/
│   ├── api/
│   │   ├── main.py                     # FastAPI backend
│   │   └── langgraph_test_generator.py # LangGraph automated test generator
│   ├── extractors/
│   │   ├── extract.py                  # Extracts base object/field/layout metadata
│   │   ├── selector_extractor.py       # Playwright-based UI locator extraction
│   │   ├── dynamic_dependency_extractor.py # Maps dynamic UI dependencies
│   │   ├── llm_dependency_extractor.py # Uses LLMs to infer complex dependencies
│   │   └── build_navigation_graph.py   # Builds navigation state graph
│   └── scripts/
│       ├── get_token.py                # OAuth token fetch utility
│       └── update_script.py            # Utility script for mass updates
├── frontend/                           # React frontend application
├── data/                               # Generated JSON models
│   ├── salesforce_metadata.json        # Base Salesforce schema
│   ├── selectors_model.json            # Extracted UI selectors and locators
│   ├── navigation_graph.json           # UI state machine graph
│   └── test_out.json
├── tests/                              # Pytest suite
│   └── test_*.py
├── debug/                              # Debug output (HTML, screenshots)
├── .env                                # Environment variables (Auth credentials)
└── requirements.txt                    # Python dependencies
```

## Prerequisites

1. Python 3.10+
2. Node.js (for frontend)
3. Playwright browsers installed (`playwright install`)

Create a `.env` file in the root directory:
```env
# Authenticate via access token (Session)
access_token='YOUR_SALESFORCE_SESSION_ID'
instance_url='https://YOUR_ORG.lightning.force.com'

# OR Authenticate via Connected App (Client Credentials flow)
consumer_key='YOUR_CONSUMER_KEY'
consumer_secret='YOUR_CONSUMER_SECRET'
base_salesforce_url='https://YOUR_ORG.lightning.force.com'
```

## Installation

```bash
pip install -r requirements.txt
playwright install chromium
```

## Running the Application

### 1. Extraction Pipeline (Data Generation)

Run these scripts from the **root directory** as Python modules to populate the `/data` folder:

**Step A: Extract Base Metadata**
```bash
python -m backend.extractors.extract --objects Account Contact --output data/salesforce_metadata.json
```

**Step B: Extract Selectors (Playwright Headless)**
```bash
python -m backend.extractors.selector_extractor --objects Account --metadata data/salesforce_metadata.json --output data/selectors_model.json
```

**Step C: Extract Dynamic Dependencies**
```bash
python -m backend.extractors.dynamic_dependency_extractor --objects Account --output data/selectors_model.json
```

**Step D: Build Navigation Graph**
```bash
python -m backend.extractors.build_navigation_graph --metadata data/salesforce_metadata.json --selectors data/selectors_model.json --output data/navigation_graph.json
```

### 2. Start the Backend API

The FastAPI server provides the LangGraph workflow endpoints.

```bash
uvicorn backend.api.main:app --host 0.0.0.0 --port 8000 --reload
```
The backend runs at `http://localhost:8000`.

### 3. Start the Frontend Application

```bash
cd frontend
npm install
npm run dev
```

## Running Tests

Run the full Pytest suite from the root directory:

```bash
pytest tests/
```# SalesforceSLM
