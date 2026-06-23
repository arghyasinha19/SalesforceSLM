Feature: Create a new prospect Account and add a related Contact

  Scenario: Successfully create a new Account and add a Contact in Salesforce
    Given I navigate to the Salesforce Login URL
    When I enter "Username"
    And I enter "Password"
    And I click "Log In"
    And I click "App Launcher"
    And I search and select "Sales" app
    And I click on "Accounts" tab
    And I click "New"
    And I enter "Account Name" using selector *[name='Name']
    And I enter "Billing State/Province" using selector *[name='province'] >> nth=0
    And I enter "Billing Zip/Postal Code" using selector *[name='postalCode'] >> nth=0
    And I enter "Account Number" using selector *[name='AccountNumber']
    And I enter "Annual Revenue" using selector *[name='AnnualRevenue']
    And I enter "Account Site" using selector *[name='Site']
    And I enter "SLA" using selector *[aria-label='SLA'] >> nth=0
    And I enter "Active" using selector *[aria-label='Active'] >> nth=0
    And I enter "Number of Locations" using selector *[name='NumberofLocations__c']
    And I enter "SLA Serial Number" using selector *[name='SLASerialNumber__c']
    And I enter "SLA Expiration Date" using selector *[name='SLAExpirationDate__c']
    And I click "Save"
    Then I verify "Account Name" is displayed on the Account page
    When I click "Related" tab
    And I click "New Contact"
    And I enter "First Name"
    And I enter "Last Name"
    And I enter "Email"
    And I enter "Phone"
    Then I verify "Contact Name" is displayed under the Contacts related list
    When I click "Profile"
    And I click "Log Out"