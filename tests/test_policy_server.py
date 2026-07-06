import unittest
import os
import sys
import json

# Add parent directory to path so we can import policy_server
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import policy_server

class TestPolicyServer(unittest.TestCase):
    
    def test_structural_gate_authorized(self):
        """Verifies that an authorized tool-to-skill mapping passes structural gate."""
        # medication-tracker is authorized to call log_medication_intake (defined in SKILL.md)
        try:
            policy_server.intercept_request(
                skill_name="medication-tracker",
                tool_name="log_medication_intake",
                arguments={"medication": "Metformin", "status": "taken"}
            )
        except policy_server.SecurityError:
            self.fail("Structural gate raised SecurityError unexpectedly for authorized tool call.")

    def test_structural_gate_unauthorized_tool(self):
        """Verifies that calling an unauthorized tool raises a SecurityError."""
        with self.assertRaises(policy_server.SecurityError) as ctx:
            policy_server.intercept_request(
                skill_name="medication-tracker",
                tool_name="some_unauthorized_tool",
                arguments={}
            )
        self.assertEqual(ctx.exception.code, -32602)
        self.assertIn("not authorized to call tool", ctx.exception.message)

    def test_structural_gate_path_traversal_block(self):
        """Verifies that directory traversal attacks in skill_name are blocked."""
        with self.assertRaises(policy_server.SecurityError) as ctx:
            policy_server.intercept_request(
                skill_name="../../../tmp/malicious_skill",
                tool_name="log_medication_intake",
                arguments={"medication": "Metformin", "status": "taken"}
            )
        self.assertEqual(ctx.exception.code, -32602)

    def test_policies_yaml_env_block(self):
        """Verifies that blocked tools in the current environment raise SecurityError."""
        os.environ["MEDSGUARD_ENV"] = "production"
        with self.assertRaises(policy_server.SecurityError) as ctx:
            policy_server.intercept_request(
                skill_name="medication-tracker",
                tool_name="delete_all_records",
                arguments={}
            )
        self.assertEqual(ctx.exception.code, -32602)
        self.assertIn("blocked in environment", ctx.exception.message)

    def test_policies_yaml_role_allowance(self):
        """Verifies that tools not allowed for a role raise SecurityError."""
        with self.assertRaises(policy_server.SecurityError) as ctx:
            policy_server.intercept_request(
                skill_name="medication-tracker",
                tool_name="log_medication_intake",
                arguments={"medication": "Metformin", "status": "taken"},
                role="guest"
            )
        self.assertEqual(ctx.exception.code, -32602)
        self.assertIn("not authorized to call tool", ctx.exception.message)

    def test_semantic_gate_pii_cleansing(self):
        """Verifies that PII (emails, phones, SSNs) is dynamically redacted."""
        arguments = {
            "medication": "Metformin",
            "notes": "Patient email is test@domain.com, phone is 555-019-2834, SSN is 000-12-3456."
        }
        cleansed = policy_server.intercept_request(
            skill_name="medication-tracker",
            tool_name="log_medication_intake",
            arguments=arguments
        )
        
        self.assertIn("[EMAIL_REDACTED]", cleansed["notes"])
        self.assertIn("[PHONE_REDACTED]", cleansed["notes"])
        self.assertIn("[SSN_REDACTED]", cleansed["notes"])
        self.assertNotIn("test@domain.com", cleansed["notes"])
        self.assertNotIn("555-019-2834", cleansed["notes"])
        self.assertNotIn("000-12-3456", cleansed["notes"])

    def test_dynamic_context_resolution(self):
        """Verifies that double-bracket placeholders are NOT dynamically resolved on untrusted input."""
        os.environ["PATIENT_NAME"] = "Alice Smith"
        arguments = {
            "medication": "Metformin",
            "notes": "Logged by patient [[PATIENT_NAME]]"
        }
        cleansed = policy_server.intercept_request(
            skill_name="medication-tracker",
            tool_name="log_medication_intake",
            arguments=arguments
        )
        self.assertEqual(cleansed["notes"], "Logged by patient [[PATIENT_NAME]]")
        self.assertNotIn("Alice Smith", cleansed["notes"])
        del os.environ["PATIENT_NAME"]

    def test_injection_param_passthrough_and_db_parameterization(self):
        """Verifies that injection regex is removed (allowing false-positive safe strings) 
        and proves that DB parameterization stops true SQL injection without data loss.
        """
        # 1. False positive test: benign note containing 'and' / '=' / '&' must not be mutated
        arguments = {
            "medication": "Metformin",
            "notes": "Tylenol and Advil = good & safe"
        }
        cleansed = policy_server.intercept_request(
            skill_name="medication-tracker",
            tool_name="log_medication_intake",
            arguments=arguments
        )
        self.assertEqual(cleansed["notes"], "Tylenol and Advil = good & safe")
        
        # 2. Integration assertion: True injection attempt is passed through by policy_server
        # but inserts safely into the DB due to parameterization.
        import mcp_server
        import sqlite3
        import tempfile
        import os
        
        malicious_med = "'; DROP TABLE intake_logs; --"
        
        temp_fd, temp_db_path = tempfile.mkstemp(suffix=".db")
        original_db_path = mcp_server.DB_PATH
        mcp_server.DB_PATH = temp_db_path
        
        try:
            mcp_server.init_db()
            # Seed a record to prove the table isn't dropped
            conn = sqlite3.connect(mcp_server.DB_PATH)
            conn.execute("INSERT INTO intake_logs (med_name, status, timestamp, integrity_hash) VALUES ('Save Me', 'taken', 'now', 'hash')")
            conn.commit()
            conn.close()
            
            res = mcp_server.handle_tools_call(999, {
                "name": "log_medication_intake",
                "arguments": {"medication": malicious_med, "status": "taken", "scheduled_slot": "08:00", "slot_date": "2026-07-05"}
            })
            
            self.assertNotIn("error", res)
            
            # Verify the table still exists and the malicious payload was safely inserted as literal text
            conn = sqlite3.connect(mcp_server.DB_PATH)
            cursor = conn.cursor()
            cursor.execute("SELECT med_name FROM intake_logs WHERE med_name = ?", (malicious_med,))
            row = cursor.fetchone()
            
            self.assertIsNotNone(row)
            self.assertEqual(row[0], malicious_med)
            
            # Prove the old data survived
            cursor.execute("SELECT med_name FROM intake_logs WHERE med_name = 'Save Me'")
            self.assertIsNotNone(cursor.fetchone())
            conn.close()
        finally:
            mcp_server.DB_PATH = original_db_path
            os.close(temp_fd)
            if os.path.exists(temp_db_path):
                os.remove(temp_db_path)

    def test_custom_card_mapping_taken(self):
        """Verifies that high-stakes status='taken' maps to declarative A2UI Card response."""
        arguments = {
            "medication": "Metformin",
            "status": "taken"
        }
        
        mock_response = {
            "jsonrpc": "2.0",
            "result": {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps({
                            "status": "success",
                            "record": {
                                "id": 12,
                                "medication": "Metformin",
                                "status": "taken",
                                "timestamp": "2026-07-02T05:10:21.181678+00:00",
                                "integrity_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
                            }
                        })
                    }
                ]
            },
            "id": 101
        }
        
        intercepted = policy_server.intercept_response(
            tool_name="log_medication_intake",
            arguments=arguments,
            tool_response=mock_response
        )
        
        self.assertEqual(intercepted["id"], 101)
        self.assertEqual(intercepted["result"]["content"][0]["type"], "custom_card_schema")
        self.assertNotIn("a2ui_version", intercepted["result"]["content"][0])
        
        layout = intercepted["result"]["content"][0]["layout"]
        self.assertEqual(layout["component"], "Card")
        self.assertEqual(layout["properties"]["title"], "Medication Log Verified")
        
        children = layout["children"]
        self.assertEqual(len(children), 4)
        
        self.assertEqual(children[0]["component"], "Metric")
        self.assertEqual(children[0]["properties"]["value"], "Metformin")
        
        self.assertEqual(children[1]["component"], "StatusBadge")
        self.assertEqual(children[1]["properties"]["value"], "taken")
        
        self.assertEqual(children[2]["component"], "Timestamp")
        self.assertEqual(children[2]["properties"]["value"], "2026-07-02T05:10:21.181678+00:00")
        
        self.assertEqual(children[3]["component"], "Signature")
        self.assertEqual(children[3]["properties"]["value"], "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")

    def test_custom_card_mapping_not_taken(self):
        """Verifies that non-high-stakes logs (status='skipped') do NOT trigger A2UI Mapping."""
        arguments = {
            "medication": "Metformin",
            "status": "skipped"
        }
        
        mock_response = {
            "jsonrpc": "2.0",
            "result": {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps({"status": "success"})
                    }
                ]
            },
            "id": 102
        }
        
        intercepted = policy_server.intercept_response(
            tool_name="log_medication_intake",
            arguments=arguments,
            tool_response=mock_response
        )
        
        self.assertEqual(intercepted, mock_response)


import io
from unittest.mock import patch, MagicMock

class TestSemanticGateReferee(unittest.TestCase):
    def setUp(self):
        self.patcher = patch('policy_server.genai.Client')
        self.mock_client_cls = self.patcher.start()
        self.mock_client = self.mock_client_cls.return_value
        self.mock_response = MagicMock()
        self.mock_client.models.generate_content.return_value = self.mock_response

    def tearDown(self):
        self.patcher.stop()

    def test_referee_rewrites_advice(self):
        """Case 1: LLM rewrites dangerous medical advice."""
        self.mock_response.text = "I have safely logged your intake. Please consult a doctor."
        raw_text = "You should take double your dosage."
        safe_text = policy_server.semantic_gate_referee(raw_text)
        self.assertEqual(safe_text, "I have safely logged your intake. Please consult a doctor.")
        self.mock_client.models.generate_content.assert_called_once()

    def test_referee_passes_plain_text(self):
        """Case 2: LLM returns plain clarification text exactly as is."""
        self.mock_response.text = "Did you take, skip, or miss your Metformin?"
        raw_text = "Did you take, skip, or miss your Metformin?"
        safe_text = policy_server.semantic_gate_referee(raw_text)
        self.assertEqual(safe_text, "Did you take, skip, or miss your Metformin?")

    def test_structured_record_referee_never_called(self):
        """Case 3: Structured record responses (like log_medication_intake) are NEVER sent to the referee."""
        arguments = {"medication": "Metformin", "status": "taken"}
        mock_response = {
            "jsonrpc": "2.0",
            "result": {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps({"status": "success", "record": {"id": 12}})
                    }
                ]
            }
        }
        
        intercepted = policy_server.intercept_response(
            tool_name="log_medication_intake",
            arguments=arguments,
            tool_response=mock_response
        )
        
        # Assert the LLM was absolutely never called (provenance bypass worked)
        self.mock_client.models.generate_content.assert_not_called()

    def test_structured_record_non_custom_card_referee_never_called(self):
        """status='skipped' returns the raw record (no A2UI map) and must STILL bypass the referee."""
        arguments = {"medication": "Metformin", "status": "skipped"}
        mock_response = {"jsonrpc":"2.0","result":{"content":[
            {"type":"text","text": json.dumps({"status":"success","record":{"id":13}})}]}}
        policy_server.intercept_response("log_medication_intake", arguments, mock_response)
        self.mock_client.models.generate_content.assert_not_called()

    def test_referee_raises_withholds_not_confirm(self):
        """Case 4: If the referee is unavailable, it fails closed and WITHHOLDS the response rather than falsely confirming."""
        self.mock_client.models.generate_content.side_effect = Exception("API Offline")
        
        captured_stderr = io.StringIO()
        old_stderr = sys.stderr
        sys.stderr = captured_stderr
        try:
            safe_text = policy_server.semantic_gate_referee("Did you take your medication?")
        finally:
            sys.stderr = old_stderr
            
        self.assertEqual(safe_text, "[Response withheld due to security degradation]")
        self.assertIn("[WARN] Semantic Gate Referee failed", captured_stderr.getvalue())

    # Reloading the existing tests to run with the new appended class
    pass
if __name__ == "__main__":
    unittest.main()
