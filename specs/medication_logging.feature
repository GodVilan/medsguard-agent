Feature: Medication Logging
  As a user
  I want to log my intake of medications
  So that I can maintain an accurate and safe log of my adherence

  Scenario: Safely log intake of Metformin
    Given the medsguard-agent is initialized with zero-ambient-authority
    And the 'medication-tracker' skill is available and lazy-loaded
    When the user requests to log the intake: "I just took my Metformin"
    Then the agent must route the request exclusively via the 'medication-tracker' skill
    And the agent must execute a JSON-RPC 2.0 request to the tool endpoint instead of parsing text directly:
      """json
      {
        "jsonrpc": "2.0",
        "method": "tools/call",
        "params": {
          "name": "log_medication_intake",
          "arguments": {
            "medication": "Metformin",
            "status": "taken"
          }
        },
        "id": "req-001"
      }
      """
    And the response from the tool must undergo Output Validation before A2UI Response Mapping
