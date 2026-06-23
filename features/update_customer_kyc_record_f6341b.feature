Feature: Update customer KYC record

  Scenario: Successfully update a customer's KYC record in Salesforce
    Given I navigate to the Salesforce Login URL
    When I enter "Username"
    And I enter "Password"
    And I click "Log In"
    And I click "App Launcher"
    And I search and select "Sales" app
    And I click on "Accounts" tab
    And I locate the desired account using the "Customer Priority" field
    Then I verify the "Customer Priority" field is displayed correctly
    When I navigate to the "Contacts" related list within the selected account
    And I select the specific "Contact" record to update
    Then I verify the "Contact" record details are displayed
    When I click "Edit" on the "Contact" record
    And I update necessary fields in the "Contact" record
    And I click "Save" to apply changes
    Then I verify the "Contact" record is updated successfully
    When I click "Profile"
    And I go to "Account"
    And I click "Log Out"