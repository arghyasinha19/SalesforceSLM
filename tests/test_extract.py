import unittest
from unittest.mock import AsyncMock, MagicMock, patch
import json
import asyncio

import sys
import os

# Add root project folder to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from backend.extractors.extract import (
    normalize_url,
    map_to_ui_type,
    clean_identifier,
    parse_describe_fields,
    parse_layout_json,
    get_highest_version,
    get_objects_list,
    extract_object_metadata
)

class TestSalesforceExtractor(unittest.TestCase):

    def test_normalize_url(self):
        """Verify URL domain normalization and HTTPS enforcement."""
        self.assertEqual(
            normalize_url("https://mycompany.lightning.force.com"),
            "https://mycompany.lightning.force.com"
        )
        self.assertEqual(
            normalize_url("mycompany.lightning.force.com/"),
            "https://mycompany.lightning.force.com"
        )
        self.assertEqual(
            normalize_url("https://mycompany.my.salesforce.com"),
            "https://mycompany.my.salesforce.com"
        )
        self.assertEqual(
            normalize_url("http://localhost:8080"),
            "https://localhost:8080"
        )

    def test_map_to_ui_type(self):
        """Verify database types map to UI components correctly."""
        self.assertEqual(map_to_ui_type("string"), "input")
        self.assertEqual(map_to_ui_type("textarea"), "textarea")
        self.assertEqual(map_to_ui_type("picklist"), "dropdown")
        self.assertEqual(map_to_ui_type("multipicklist"), "multi-select")
        self.assertEqual(map_to_ui_type("boolean"), "checkbox")
        self.assertEqual(map_to_ui_type("date"), "datepicker")
        self.assertEqual(map_to_ui_type("datetime"), "datetimepicker")
        self.assertEqual(map_to_ui_type("reference"), "lookup")
        self.assertEqual(map_to_ui_type("currency"), "input")
        self.assertEqual(map_to_ui_type("percent"), "input")
        self.assertEqual(map_to_ui_type("unknown_type"), "input")

    def test_clean_identifier(self):
        """Verify record type name cleaning for graph state IDs."""
        self.assertEqual(clean_identifier("Business Account"), "Business_Account")
        self.assertEqual(clean_identifier("Partner-Portal-V2"), "Partner_Portal_V2")
        self.assertEqual(clean_identifier("  Spaces  And   Dashes  "), "Spaces_And_Dashes")
        self.assertEqual(clean_identifier("Custom_Type__c"), "Custom_Type__c")

    def test_parse_describe_fields(self):
        """Verify parsing of Salesforce describe fields."""
        fields_raw = [
            {
                "name": "Name",
                "label": "Account Name",
                "type": "string",
                "length": 255,
                "nillable": False,
                "createable": True,
                "updateable": True,
                "custom": False,
                "picklistValues": [],
                "referenceTo": []
            },
            {
                "name": "KYC_Status__c",
                "label": "KYC Status",
                "type": "picklist",
                "length": 40,
                "nillable": True,
                "createable": True,
                "updateable": True,
                "custom": True,
                "picklistValues": [
                    {"value": "Pending", "label": "Pending", "active": True},
                    {"value": "Approved", "label": "Approved", "active": True},
                    {"value": "Retired", "label": "Retired", "active": False}
                ],
                "referenceTo": [],
                "dependentPicklist": True,
                "controllerName": "Status_Controller__c"
            }
        ]
        
        parsed = parse_describe_fields(fields_raw)
        self.assertEqual(len(parsed), 2)
        
        # Standard field check
        self.assertEqual(parsed[0]["name"], "Name")
        self.assertEqual(parsed[0]["uiType"], "input")
        self.assertFalse(parsed[0]["isCustom"])
        self.assertTrue(parsed[0]["required"])
        self.assertIsNone(parsed[0]["dependsOn"])
        
        # Custom dependent picklist check
        self.assertEqual(parsed[1]["name"], "KYC_Status__c")
        self.assertEqual(parsed[1]["uiType"], "dropdown")
        self.assertTrue(parsed[1]["isCustom"])
        self.assertFalse(parsed[1]["required"])
        self.assertEqual(parsed[1]["picklistValues"], ["Pending", "Approved"]) # 'Retired' is inactive
        self.assertEqual(parsed[1]["dependsOn"], "Status_Controller__c")

    def test_parse_layout_json(self):
        """Verify extraction of sections and field positions from layout JSON."""
        layout_json = {
            "sections": [
                {
                    "heading": "System Information",
                    "layoutRows": [
                        {
                            "layoutItems": [
                                {
                                    "layoutComponents": [
                                        {"componentType": "Field", "apiName": "CreatedById"},
                                        {"componentType": "CustomLink", "apiName": "MyLink"}
                                    ]
                                }
                            ]
                        }
                    ]
                }
            ]
        }
        
        parsed = parse_layout_json(layout_json)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["section"], "System Information")
        self.assertEqual(parsed[0]["fields"], ["CreatedById"])  # CustomLink is ignored

    def test_get_highest_version(self):
        """Verify latest version detection logic."""
        versions = [
            {"label": "Winter 23", "version": "57.0", "url": "/services/data/v57.0"},
            {"label": "Spring 24", "version": "60.0", "url": "/services/data/v60.0"},
            {"label": "Winter 24", "version": "59.0", "url": "/services/data/v59.0"}
        ]
        self.assertEqual(get_highest_version(versions), "60.0")

    @patch("backend.extractors.extract.request_with_retry")
    def test_get_objects_list(self, mock_request):
        """Verify retrieving and filtering of sobjects."""
        mock_response = MagicMock()
        mock_response.json.return_mock = None
        mock_response.json.return_value = {
            "sobjects": [
                {"name": "Account", "label": "Account", "custom": False, "queryable": True, "retrieveable": True, "layoutable": True},
                {"name": "Contact", "label": "Contact", "custom": False, "queryable": True, "retrieveable": True, "layoutable": True},
                {"name": "Task", "label": "Task", "custom": False, "queryable": True, "retrieveable": True, "layoutable": False},
                {"name": "CustomObj__c", "label": "Custom Object", "custom": True, "queryable": True, "retrieveable": True, "layoutable": True},
                {"name": "NonReadable__c", "label": "Secret", "custom": True, "queryable": False, "retrieveable": False, "layoutable": True}
            ]
        }
        mock_request.return_value = mock_response
        
        client = AsyncMock()
        
        # Test Default filters (include custom, include only layoutable)
        res = asyncio.run(get_objects_list(
            client, "https://mock.instance", "60.0", {}, None, True, False
        ))
        
        names = {o["name"] for o in res}
        self.assertIn("Account", names)
        self.assertIn("Contact", names)
        self.assertIn("CustomObj__c", names)
        self.assertNotIn("Task", names)         # layoutable is False
        self.assertNotIn("NonReadable__c", names) # queryable/retrieveable are False
        
        # Test Exclude Custom Objects
        res_no_custom = asyncio.run(get_objects_list(
            client, "https://mock.instance", "60.0", {}, None, False, False
        ))
        names_no_custom = {o["name"] for o in res_no_custom}
        self.assertIn("Account", names_no_custom)
        self.assertNotIn("CustomObj__c", names_no_custom)
        
        # Test Include Non-Layoutable Objects
        res_non_layout = asyncio.run(get_objects_list(
            client, "https://mock.instance", "60.0", {}, None, True, True
        ))
        names_non_layout = {o["name"] for o in res_non_layout}
        self.assertIn("Task", names_non_layout)
        
        # Test Whitelist filter
        res_whitelist = asyncio.run(get_objects_list(
            client, "https://mock.instance", "60.0", {}, {"Account"}, True, False
        ))
        names_whitelist = {o["name"] for o in res_whitelist}
        self.assertEqual(names_whitelist, {"Account"})

    @patch("backend.extractors.extract.request_with_retry")
    def test_extract_object_metadata_success(self, mock_request):
        """Verify full metadata extraction flow for standard and custom record types."""
        client = MagicMock()
        
        # Mock Describe Response
        describe_response = MagicMock()
        describe_response.status_code = 200
        describe_response.json.return_value = {
            "fields": [
                {"name": "Name", "label": "Account Name", "type": "string", "nillable": False, "createable": True, "updateable": True, "custom": False},
                {"name": "KYC__c", "label": "KYC", "type": "string", "nillable": True, "createable": True, "updateable": True, "custom": True}
            ]
        }
        mock_request.return_value = describe_response
        
        # Mock Object Info Response (Record Types)
        object_info_response = MagicMock()
        object_info_response.status_code = 200
        object_info_response.json.return_value = {
            "recordTypeInfos": {
                "012000000000000AAA": {
                    "available": True,
                    "defaultRecordTypeMapping": False,
                    "name": "Master"
                },
                "012111111111111BBB": {
                    "available": True,
                    "defaultRecordTypeMapping": True,
                    "name": "Business Account"
                }
            }
        }
        client.get = AsyncMock(side_effect=[
            object_info_response, # Info call
            # Layout call for Master
            MagicMock(status_code=200, json=lambda: {"sections": [{"heading": "Header 1", "layoutRows": [{"layoutItems": [{"layoutComponents": [{"componentType": "Field", "apiName": "Name"}]}]}]}]}),
            # Layout call for Business Account
            MagicMock(status_code=200, json=lambda: {"sections": [{"heading": "Header 2", "layoutRows": [{"layoutItems": [{"layoutComponents": [{"componentType": "Field", "apiName": "Name"}]}, {"layoutComponents": [{"componentType": "Field", "apiName": "KYC__c"}]}]}]}]})
        ])
        
        semaphore = asyncio.Semaphore(1)
        errors = []
        obj_info = {"name": "Account", "label": "Account", "isCustomObject": False}
        
        res = asyncio.run(extract_object_metadata(
            client, "https://mock.instance", "60.0", {}, obj_info, semaphore, errors
        ))
        
        self.assertEqual(len(res), 2)
        
        # Check Master entry
        master_entry = res[0] if res[0]["recordTypes"][0]["name"] == "Master" else res[1]
        business_entry = res[1] if res[1]["recordTypes"][0]["name"] == "Business Account" else res[0]
        
        self.assertEqual(master_entry["stateId"], "Account_Master_Default")
        # KYC__c is not in Master layout, should be visible=False
        name_field = next(f for f in master_entry["fields"] if f["name"] == "Name")
        kyc_field = next(f for f in master_entry["fields"] if f["name"] == "KYC__c")
        self.assertTrue(name_field["visible"])
        self.assertFalse(kyc_field["visible"])
        self.assertEqual(name_field["visibilitySource"], "layout")
        
        # Check Business Account entry
        self.assertEqual(business_entry["stateId"], "Account_Business_Account_Default")
        name_field_b = next(f for f in business_entry["fields"] if f["name"] == "Name")
        kyc_field_b = next(f for f in business_entry["fields"] if f["name"] == "KYC__c")
        self.assertTrue(name_field_b["visible"])
        self.assertTrue(kyc_field_b["visible"])  # Included in Business layout

    @patch("backend.extractors.extract.request_with_retry")
    def test_extract_object_metadata_fallback(self, mock_request):
        """Verify UI API unsupported results trigger describe fallback flow."""
        client = MagicMock()
        
        # Mock Describe Response
        describe_response = MagicMock()
        describe_response.status_code = 200
        describe_response.json.return_value = {
            "fields": [
                {"name": "Name", "label": "Account Name", "type": "string", "nillable": False, "createable": True, "updateable": True, "custom": False}
            ]
        }
        mock_request.return_value = describe_response
        
        # Mock Object Info Response (404 UI API unsupported)
        object_info_response = MagicMock()
        object_info_response.status_code = 404
        client.get = AsyncMock(return_value=object_info_response)
        
        semaphore = asyncio.Semaphore(1)
        errors = []
        obj_info = {"name": "AccountHistory", "label": "Account History", "isCustomObject": False}
        
        res = asyncio.run(extract_object_metadata(
            client, "https://mock.instance", "60.0", {}, obj_info, semaphore, errors
        ))
        
        self.assertEqual(len(res), 1)
        fallback_entry = res[0]
        
        self.assertEqual(fallback_entry["stateId"], "AccountHistory_Master_Default")
        self.assertEqual(fallback_entry["recordTypes"][0]["id"], "012000000000000AAA")
        self.assertEqual(fallback_entry["recordTypes"][0]["name"], "Master")
        
        # Fields must have visible=True, visibilitySource="fallback"
        self.assertTrue(fallback_entry["fields"][0]["visible"])
        self.assertEqual(fallback_entry["fields"][0]["visibilitySource"], "fallback")
        
        # Error must be recorded
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["object"], "AccountHistory")
        self.assertEqual(errors[0]["stage"], "layout")
        self.assertEqual(errors[0]["reason"], "UI API unsupported (status 404)")

    def test_enrich_metadata(self):
        """Verify the data enrichment post-processing pipeline."""
        from backend.extractors.extract import enrich_metadata
        
        output_data = {
            "objects": [
                {
                    "name": "Account",
                    "label": "Account",
                    "isCustomObject": False,
                    "recordTypes": [
                        {"id": "012Business", "name": "Business", "default": True}
                    ],
                    "fields": [
                        {"name": "Id", "createable": False, "updateable": False, "type": "id", "uiType": "input"},
                        {"name": "Name", "createable": True, "updateable": True, "type": "string", "uiType": "input"},
                        {"name": "CreatedDate", "createable": False, "updateable": False, "type": "datetime", "uiType": "datetimepicker"},
                        {"name": "KYC_Status__c", "createable": True, "updateable": True, "type": "picklist", "uiType": "dropdown"}
                    ],
                    "layout": [
                        {
                            "section": "General",
                            "fields": ["name", "Name", "UNKNOWN_FIELD__c"]  # casing mismatch & missing field & duplicates
                        }
                    ]
                },
                {
                    "name": "Account",
                    "label": "Account",
                    "isCustomObject": False,
                    "recordTypes": [
                        {"id": "012Personal", "name": "Personal", "default": False}
                    ],
                    "fields": [
                        {"name": "Id", "createable": False, "updateable": False, "type": "id", "uiType": "input"},
                        {"name": "Name", "createable": True, "updateable": True, "type": "string", "uiType": "input"},
                        {"name": "CreatedDate", "createable": False, "updateable": False, "type": "datetime", "uiType": "datetimepicker"},
                        {"name": "KYC_Status__c", "createable": True, "updateable": True, "type": "picklist", "uiType": "dropdown"}
                    ],
                    "layout": [
                        {
                            "section": "General",
                            "fields": ["Name", "KYC_Status__c"]
                        }
                    ]
                }
            ],
            "errors": []
        }
        
        enrich_metadata(output_data)
        
        # Verify object level attributes
        self.assertEqual(output_data["objects"][0]["stateId"], "Account_Business_Default")
        self.assertEqual(output_data["objects"][0]["actions"], ["view", "edit", "create"])
        self.assertEqual(output_data["objects"][1]["stateId"], "Account_Personal_Default")
        
        # Verify describe fields in Business Account entry
        fields_business = {f["name"]: f for f in output_data["objects"][0]["fields"]}
        
        # Audit field checks
        self.assertTrue(fields_business["CreatedDate"]["isSystemField"])
        self.assertFalse(fields_business["CreatedDate"]["isEditable"])
        self.assertTrue(fields_business["CreatedDate"]["isDisplayOnly"])
        self.assertEqual(fields_business["CreatedDate"]["category"], "audit")
        self.assertFalse(fields_business["CreatedDate"]["isUiRelevant"])
        
        # System field checks
        self.assertTrue(fields_business["Id"]["isSystemField"])
        self.assertEqual(fields_business["Id"]["category"], "system")
        self.assertFalse(fields_business["Id"]["isUiRelevant"])
        
        # Business field checks
        self.assertFalse(fields_business["Name"]["isSystemField"])
        self.assertTrue(fields_business["Name"]["isEditable"])
        self.assertFalse(fields_business["Name"]["isDisplayOnly"])
        self.assertEqual(fields_business["Name"]["category"], "business")
        self.assertTrue(fields_business["Name"]["isUiRelevant"])
        
        # Visibility and visibleIn checks
        self.assertEqual(fields_business["Name"]["visibleIn"], ["012Business", "012Personal"])
        self.assertTrue(fields_business["Name"]["visible"])
        
        self.assertEqual(fields_business["KYC_Status__c"]["visibleIn"], ["012Personal"])
        self.assertTrue(fields_business["KYC_Status__c"]["visible"])
        
        self.assertEqual(fields_business["Id"]["visibleIn"], [])
        self.assertFalse(fields_business["Id"]["visible"])
        
        # Layout normalization and validation checks
        layout_business = output_data["objects"][0]["layout"]
        self.assertEqual(len(layout_business), 1)
        # duplicates removed, lowercase "name" normalized to "Name", unknown field removed
        self.assertEqual(layout_business[0]["fields"], ["Name"])
        
        # Inconsistency error recorded
        self.assertEqual(len(output_data["errors"]), 1)
        self.assertEqual(output_data["errors"][0]["field"], "UNKNOWN_FIELD__c")
        self.assertEqual(output_data["errors"][0]["issue"], "Field in layout not found in describe")

if __name__ == "__main__":
    unittest.main()
