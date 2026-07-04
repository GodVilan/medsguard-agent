import unittest
import os
import sqlite3
import json
import sys

# Add parent directory to path so we can import mcp_server
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mcp_server

class TestMCPServer(unittest.TestCase):
    def setUp(self):
        # Use an isolated test database
        mcp_server.DB_PATH = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "test_medsguard.db"
        )
        if os.path.exists(mcp_server.DB_PATH):
            try:
                os.remove(mcp_server.DB_PATH)
            except OSError:
                pass
        mcp_server.init_db()

    def tearDown(self):
        if os.path.exists(mcp_server.DB_PATH):
            try:
                os.remove(mcp_server.DB_PATH)
            except OSError:
                pass

    def test_database_initialization(self):
        """Verifies database tables exist and schedules are seeded."""
        conn = sqlite3.connect(mcp_server.DB_PATH)
        try:
            cursor = conn.cursor()
            
            # Verify tables exist
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tables = [row[0] for row in cursor.fetchall()]
            self.assertIn("medication_schedules", tables)
            self.assertIn("intake_logs", tables)
            
            # Verify seed data
            cursor.execute("SELECT COUNT(*) FROM medication_schedules")
            count = cursor.fetchone()[0]
            self.assertEqual(count, 3)
        finally:
            conn.close()

    def test_handle_initialize(self):
        """Verifies correct handshake response format."""
        response = mcp_server.handle_initialize(1, {})
        self.assertEqual(response["jsonrpc"], "2.0")
        self.assertEqual(response["id"], 1)
        self.assertEqual(response["result"]["protocolVersion"], "2024-11-05")

    def test_handle_tools_list(self):
        """Verifies correct tools exposure matching the requested list."""
        response = mcp_server.handle_tools_list(2)
        self.assertEqual(response["jsonrpc"], "2.0")
        self.assertEqual(response["id"], 2)
        tools = response["result"]["tools"]
        self.assertEqual(len(tools), 2)
        tool_names = [t["name"] for t in tools]
        self.assertIn("get_medication_schedule", tool_names)
        self.assertIn("log_medication_intake", tool_names)

    def test_handle_tools_call_get_schedule(self):
        """Verifies retrieving seeded schedules."""
        response = mcp_server.handle_tools_call(3, {
            "name": "get_medication_schedule",
            "arguments": {}
        })
        self.assertEqual(response["jsonrpc"], "2.0")
        self.assertEqual(response["id"], 3)
        self.assertIn("result", response)
        
        content = response["result"]["content"]
        self.assertEqual(len(content), 1)
        self.assertEqual(content[0]["type"], "text")
        
        schedules = json.loads(content[0]["text"])
        self.assertEqual(len(schedules), 3)
        self.assertEqual(schedules[0]["medication"], "Metformin")

    def test_handle_tools_call_log_intake_success(self):
        """Verifies recording medication intake with cryptographic signature."""
        response = mcp_server.handle_tools_call(4, {
            "name": "log_medication_intake",
            "arguments": {
                "medication": "Metformin",
                "status": "taken"
            }
        })
        self.assertEqual(response["jsonrpc"], "2.0")
        self.assertEqual(response["id"], 4)
        self.assertIn("result", response)
        
        content = response["result"]["content"]
        self.assertEqual(len(content), 1)
        
        confirmation = json.loads(content[0]["text"])
        self.assertEqual(confirmation["status"], "success")
        self.assertEqual(confirmation["record"]["medication"], "Metformin")
        self.assertEqual(confirmation["record"]["status"], "taken")
        self.assertTrue(len(confirmation["record"]["integrity_hash"]) > 0)
        
        # Verify db insert
        conn = sqlite3.connect(mcp_server.DB_PATH)
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT med_name, status, integrity_hash FROM intake_logs WHERE id=?", (confirmation["record"]["id"],))
            row = cursor.fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row[0], "Metformin")
            self.assertEqual(row[1], "taken")
            self.assertEqual(row[2], confirmation["record"]["integrity_hash"])
        finally:
            conn.close()

    def test_handle_tools_call_log_intake_duplicate_prevention(self):
        """Verifies duplicate log intake calls within 10 minutes fail at the server level."""
        # 1. Log Metformin successfully
        res1 = mcp_server.handle_tools_call(10, {
            "name": "log_medication_intake",
            "arguments": {
                "medication": "Metformin",
                "status": "taken"
            }
        })
        self.assertNotIn("error", res1)
        
        # 2. Try logging it again immediately (should fail due to 10 min window)
        res2 = mcp_server.handle_tools_call(11, {
            "name": "log_medication_intake",
            "arguments": {
                "medication": "Metformin",
                "status": "taken"
            }
        })
        self.assertIn("error", res2)
        self.assertEqual(res2["error"]["code"], -32602)
        self.assertIn("Duplicate intake log detected", res2["error"]["message"])

    def test_handle_tools_call_invalid_params(self):
        """Verifies that invalid params return -32602 error frames instead of raw traceback strings."""
        # Missing medication
        response = mcp_server.handle_tools_call(5, {
            "name": "log_medication_intake",
            "arguments": {
                "status": "taken"
            }
        })
        self.assertIn("error", response)
        self.assertEqual(response["error"]["code"], -32602)
        
        # Invalid arguments type
        response = mcp_server.handle_tools_call(6, {
            "name": "log_medication_intake",
            "arguments": {
                "medication": 123,
                "status": "taken"
            }
        })
        self.assertIn("error", response)
        self.assertEqual(response["error"]["code"], -32602)
        
        # Missing tool name
        response = mcp_server.handle_tools_call(7, {})
        self.assertIn("error", response)
        self.assertEqual(response["error"]["code"], -32602)

    def test_handle_tools_call_method_not_found(self):
        """Verifies that calling an unknown tool returns a method not found error (-32601)."""
        response = mcp_server.handle_tools_call(8, {
            "name": "unknown_tool",
            "arguments": {}
        })
        self.assertIn("error", response)
        self.assertEqual(response["error"]["code"], -32601)

if __name__ == "__main__":
    unittest.main()
