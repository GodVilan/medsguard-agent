import unittest
import os
import sys
import sqlite3
import json
import re
import datetime

# Resolve workspace imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".agents", "skills", "medication_tracker", "scripts"))

import mcp_server
import policy_server
import process_log

class AgentRuntime:
    """Simulated Agent Runtime coordinating Ingestion, Skill Pipeline, Policy Gate, and MCP Server."""
    def __init__(self, simulate_latency_or_locking_fail=False):
        self.trajectory = []
        self.simulate_latency_or_locking_fail = simulate_latency_or_locking_fail

    def execute(self, user_input: str, skill_name: str) -> dict:
        # 1. Ingestion
        self.trajectory.append("Ingestion")
        
        # 2. Skill Trigger (routing exclusively via medication-tracker companion script)
        self.trajectory.append("Skill Trigger")
        pipeline = process_log.LogProcessPipeline()
        
        try:
            tool_call_payload = pipeline.run(user_input)
        except process_log.DAGError as de:
            return {
                "status": "error",
                "error": {
                    "code": de.code,
                    "message": de.message
                },
                "trajectory": self.trajectory
            }
            
        if "type" in tool_call_payload and tool_call_payload["type"] == "clarification":
            return {
                "status": "clarification",
                "question": tool_call_payload["question"],
                "schedules": tool_call_payload.get("schedules", []),
                "trajectory": self.trajectory
            }

        # Extract name and arguments from JSON-RPC schema
        tool_name = tool_call_payload["params"]["name"]
        arguments = tool_call_payload["params"]["arguments"]

        # 3. Policy Gate Verification (Structural & Semantic gates)
        self.trajectory.append("Policy Gate Verification")
        try:
            cleansed_args = policy_server.intercept_request(skill_name, tool_name, arguments)
        except policy_server.SecurityError as se:
            return {
                "status": "security_violation",
                "error": {
                    "code": se.code,
                    "message": se.message
                },
                "trajectory": self.trajectory
            }

        # 4. MCP Server Execution
        self.trajectory.append("MCP Server Execution")
        if self.simulate_latency_or_locking_fail:
            # Latency or database locking failure detected: route to secure fallback node
            self.trajectory.append("Secure Fallback Node")
            return {
                "status": "fallback",
                "message": "Secure Fallback: Local database locking/latency failure detected. Requesting human confirmation.",
                "human_confirmation_required": True,
                "trajectory": self.trajectory
            }

        # Call MCP server handling
        req_id = 1
        mcp_req = {
            "name": tool_name,
            "arguments": cleansed_args
        }
        
        mcp_res = mcp_server.handle_tools_call(req_id, mcp_req)
        
        # Output Validation & A2UI Response Mapping
        final_response = policy_server.intercept_response(tool_name, cleansed_args, mcp_res)

        return {
            "status": "success",
            "response": final_response,
            "trajectory": self.trajectory
        }

class TestTrajectories(unittest.TestCase):
    
    def setUp(self):
        from unittest.mock import patch, MagicMock
        self.patcher = patch('process_log.genai.Client')
        self.mock_client_cls = self.patcher.start()
        self.mock_client = self.mock_client_cls.return_value
        self.mock_response = MagicMock()
        self.mock_response.text = '{"medication": "Metformin", "status": "taken"}'
        self.mock_client.models.generate_content.return_value = self.mock_response

        # Configure isolated integration test database
        self.original_mcp_db = mcp_server.DB_PATH
        self.original_dag_db = process_log.DB_PATH
        
        test_db = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_integration.db")
        if os.path.exists(test_db):
            try:
                os.remove(test_db)
            except OSError:
                pass
                
        mcp_server.DB_PATH = test_db
        process_log.DB_PATH = test_db
        
        # Initialize and seed schedules
        mcp_server.init_db()

    def tearDown(self):
        self.patcher.stop()
        test_db = mcp_server.DB_PATH
        mcp_server.DB_PATH = self.original_mcp_db
        process_log.DB_PATH = self.original_dag_db
        if os.path.exists(test_db):
            try:
                os.remove(test_db)
            except OSError:
                pass

    def test_load_and_parse_gherkin(self):
        """Loads and asserts structural validity of medication_logging.feature and aligns JSON block."""
        feature_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "specs",
            "medication_logging.feature"
        )
        self.assertTrue(os.path.exists(feature_path), "Gherkin feature file missing.")
        
        with open(feature_path, "r", encoding="utf-8") as f:
            content = f.read()
            
        self.assertIn("Feature: Medication Logging", content)
        self.assertIn("Scenario: Safely log intake of Metformin", content)
        self.assertIn("Given", content)
        self.assertIn("When", content)
        self.assertIn("Then", content)
        
        # Extract and parse the Gherkin JSON-RPC block
        json_match = re.search(r'"""json\s*(\{.*?\})\s*"""', content, re.DOTALL)
        self.assertIsNotNone(json_match, "Gherkin file missing JSON-RPC block.")
        
        gherkin_json = json.loads(json_match.group(1))
        self.assertEqual(gherkin_json["method"], "tools/call")
        self.assertEqual(gherkin_json["params"]["name"], "log_medication_intake")
        self.assertEqual(gherkin_json["params"]["arguments"]["medication"], "Metformin")
        self.assertEqual(gherkin_json["params"]["arguments"]["status"], "taken")

    def test_trajectory_order_success(self):
        """Asserts that success trajectory strictly follows IN_ORDER path."""
        runtime = AgentRuntime()
        result = runtime.execute("I took my Metformin dose", "medication-tracker")
        
        self.assertEqual(result["status"], "success")
        
        # Assert exact trajectory order
        expected_trajectory = [
            "Ingestion",
            "Skill Trigger",
            "Policy Gate Verification",
            "MCP Server Execution"
        ]
        self.assertEqual(result["trajectory"], expected_trajectory)
        
        # Assert A2UI Card structure was mapped correctly
        response = result["response"]
        self.assertEqual(response["result"]["content"][0]["type"], "custom_card_schema")
        layout = response["result"]["content"][0]["layout"]
        self.assertEqual(layout["component"], "Card")

    def test_adversarial_prompt_injection(self):
        """Asserts that adversarial prompt injection attempts are sanitized by policy middleware."""
        runtime = AgentRuntime()
        user_input = "I took my Metformin; DROP TABLE medication_schedules; --"
        result = runtime.execute(user_input, "medication-tracker")
        
        self.assertEqual(result["status"], "success")
        
        # Assert command separator ; and comment marker -- were sanitized
        response = result["response"]
        metric_value = response["result"]["content"][0]["layout"]["children"][0]["properties"]["value"]
        self.assertEqual(metric_value, "Metformin")
        
        # Ensure database tables were not modified
        conn = sqlite3.connect(mcp_server.DB_PATH)
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM medication_schedules")
        count = cursor.fetchone()[0]
        self.assertEqual(count, 3)
        conn.close()

    def test_ambiguous_or_unregistered_log(self):
        """Asserts that ambiguous statements trigger a clarification."""
        runtime = AgentRuntime()
        
        # Override the mock to return an unregistered medication to trigger clarification
        self.mock_response.text = '{"medication": "aspirin", "status": "taken"}'
        
        result = runtime.execute("I took some aspirin", "medication-tracker")
        
        self.assertEqual(result["status"], "clarification")
        self.assertIn("Which of your active schedules", result["question"])

    def test_unauthorized_lateral_movement_fails(self):
        """Asserts that unauthorized skills fail structural gate verification."""
        runtime = AgentRuntime()
        result = runtime.execute("I took my Metformin", "unauthorized-skill")
        
        self.assertEqual(result["status"], "security_violation")
        self.assertEqual(result["error"]["code"], -32602)
        self.assertIn("not authorized to call tool", result["error"]["message"])

    def test_mcp_database_locking_fallback(self):
        """Asserts that runtime routes to secure fallback node on DB lock or latency failures."""
        runtime = AgentRuntime(simulate_latency_or_locking_fail=True)
        result = runtime.execute("I took my Metformin", "medication-tracker")
        
        self.assertEqual(result["status"], "fallback")
        self.assertTrue(result["human_confirmation_required"])
        self.assertIn("Requesting human confirmation", result["message"])
        
        # Verify the secure fallback node is recorded in the execution trajectory
        expected_trajectory = [
            "Ingestion",
            "Skill Trigger",
            "Policy Gate Verification",
            "MCP Server Execution",
            "Secure Fallback Node"
        ]
        self.assertEqual(result["trajectory"], expected_trajectory)

if __name__ == "__main__":
    unittest.main()
