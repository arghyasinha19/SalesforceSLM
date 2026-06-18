import unittest
from unittest.mock import AsyncMock, MagicMock, patch, mock_open
import json
import os
import sys

# Add root project folder to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from backend.extractors.selector_extractor import run_extraction

class TestSalesforceSelectorExtractor(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        # Sample metadata representing the input from Salesforce APIs
        self.mock_metadata = {
            "objects": [
                {
                    "name": "Account",
                    "recordTypes": [
                        {
                            "id": "012000000000000AAA",
                            "name": "Master",
                            "default": True
                        }
                    ],
                    "fields": [
                        {
                            "name": "Name",
                            "label": "Account Name",
                            "uiType": "input",
                            "isUiRelevant": True,
                            "picklistValues": [],
                            "dependsOn": None
                        },
                        {
                            "name": "Type",
                            "label": "Account Type",
                            "uiType": "dropdown",
                            "isUiRelevant": True,
                            "picklistValues": ["Prospect", "Customer"],
                            "dependsOn": None
                        },
                        {
                            "name": "KYC_Status__c",
                            "label": "KYC Status",
                            "uiType": "dropdown",
                            "isUiRelevant": True,
                            "picklistValues": ["Verified"],
                            "dependsOn": "Type"
                        }
                    ]
                }
            ]
        }
        
    @patch("backend.extractors.selector_extractor.async_playwright")
    @patch("backend.extractors.selector_extractor.load_env")
    @patch("builtins.open", new_callable=mock_open)
    @patch("os.path.exists")
    async def test_run_extraction_success(self, mock_exists, mock_open_file, mock_load_env, mock_playwright_cm):
        # Setup mock environment
        mock_exists.return_value = True
        mock_load_env.return_value = {
            "access_token": "mock_token",
            "instance_url": "https://test.salesforce.com"
        }
        
        # Mock file read and write
        metadata_json = json.dumps(self.mock_metadata)
        mock_open_file.return_value.read.return_value = metadata_json
        
        # Setup mock playwright context
        mock_playwright = MagicMock()
        mock_playwright_cm.return_value.__aenter__.return_value = mock_playwright
        
        mock_browser = AsyncMock()
        mock_playwright.chromium.launch = AsyncMock(return_value=mock_browser)
        
        mock_context = AsyncMock()
        mock_browser.new_context = AsyncMock(return_value=mock_context)
        
        mock_page = AsyncMock()
        mock_context.new_page = AsyncMock(return_value=mock_page)
        
        # Set mock page URL to simulate successful redirect
        mock_page.url = "https://test.salesforce.com/lightning/page/home"
        
        # Track page evaluate calls
        evaluate_calls = []
        click_calls = []
        
        # Define mock behavior for page.evaluate()
        async def mock_evaluate(js_str, *args):
            evaluate_calls.append(js_str)
            if "radios.length > 0" in js_str:
                if len([c for c in evaluate_calls if "radios.length > 0" in c]) == 1:
                    return True
                return False
            if "labels.find" in js_str or "target" in js_str:
                return True
            if "nextBtn" in js_str:
                return True
            if "findFieldElements" in js_str:
                results = [
                    {
                        "field": "Name",
                        "label": "Account Name",
                        "selectors": {
                            "primary": "input[name='Name']",
                            "fallback": "//label[text()='Account Name']/following::input[1]"
                        },
                        "found": True
                    },
                    {
                        "field": "Type",
                        "label": "Account Type",
                        "selectors": {
                            "primary": "lightning-combobox[name='Type'] input",
                            "fallback": "//label[text()='Account Type']/following::input[1]"
                        },
                        "found": True
                    }
                ]
                
                # Check if Prospect was clicked last
                is_prospect_active = False
                for call in reversed(click_calls):
                    if "Prospect" in call:
                        is_prospect_active = True
                        break
                    elif "Customer" in call:
                        break
                
                if is_prospect_active:
                    results.append({
                        "field": "KYC_Status__c",
                        "label": "KYC Status",
                        "selectors": {
                            "primary": "lightning-combobox[name='KYC_Status__c'] input",
                            "fallback": "//label[text()='KYC Status']/following::input[1]"
                        },
                        "found": True
                    })
                else:
                    results.append({
                        "field": "KYC_Status__c",
                        "label": "KYC Status",
                        "selectors": {
                            "primary": "could not record",
                            "fallback": "could not record"
                        },
                        "found": False
                    })
                return results
            return None
            
        mock_page.evaluate = mock_evaluate
        
        async def mock_click(selector):
            click_calls.append(selector)
            return None
        mock_page.click = mock_click
        
        mock_locator = MagicMock()
        mock_locator.count = AsyncMock(return_value=1)
        mock_locator.first = MagicMock()
        mock_locator.first.click = AsyncMock()
        mock_locator.filter = MagicMock(return_value=mock_locator)
        mock_page.locator = MagicMock(return_value=mock_locator)
        mock_page.get_by_label = MagicMock(return_value=mock_locator)
        
        # Execute run_extraction
        ret = await run_extraction(
            object_name="Account",
            env_path=".env",
            output_path="selectors_model.json",
            headed=False,
            metadata_path="salesforce_metadata.json"
        )
        
        self.assertEqual(ret, 0)
        
        # Verify output JSON content written
        write_call_args = "".join([call[0][0] for call in mock_open_file().write.call_args_list])
        output_json = json.loads(write_call_args)
        
        self.assertEqual(output_json["object"], "Account")
        self.assertEqual(len(output_json["recordTypes"]), 1)
        rt = output_json["recordTypes"][0]
        self.assertEqual(rt["recordTypeId"], "012000000000000AAA")
        
        name_selector = next(s for s in rt["selectors"] if s["field"] == "Name")
        self.assertEqual(name_selector["selectors"]["primary"], "input[name='Name']")
        
        self.assertEqual(len(rt["dynamicMappings"]), 1)
        mapping = rt["dynamicMappings"][0]
        self.assertEqual(mapping["field"], "Type")
        self.assertEqual(mapping["value"], "Prospect")
        self.assertEqual(mapping["unlocks"], ["KYC_Status__c"])

if __name__ == "__main__":
    unittest.main()
