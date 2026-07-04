import unittest
import os
import sys
import time
import tempfile
import sqlite3
import secrets
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app
import mcp_server
import process_log
import policy_server

class TestAppAPI(unittest.TestCase):
    def setUp(self):
        # 1. Mock the LLM to avoid network calls and ensure determinism
        self.patcher = patch('process_log.genai.Client')
        self.mock_client_cls = self.patcher.start()
        self.mock_client = self.mock_client_cls.return_value
        self.mock_response = MagicMock()
        
        self.patcher3 = patch('app.mcp_client.call_tool')
        self.mock_mcp_call = self.patcher3.start()
        # By default return a dummy successful mcp response
        self.mock_mcp_call.return_value = {
            "jsonrpc": "2.0",
            "result": {"content": [{"type": "text", "text": "{\"status\":\"success\", \"record\":{\"id\":12}}"}]},
            "id": "123"
        }
        
        # Default mock: LLM parsed a valid "taken" intake (Shape expected by Task-2 parser)
        self.mock_response.text = '{"medication": "Metformin", "status": "taken"}'
        self.mock_client.models.generate_content.return_value = self.mock_response

        # 2. Use a Temp File DB so app.py and mcp_server.py share the exact same context
        self.temp_db_fd, self.temp_db_path = tempfile.mkstemp(suffix=".db")
        self.original_mcp_db = mcp_server.DB_PATH
        self.original_dag_db = process_log.DB_PATH
        mcp_server.DB_PATH = self.temp_db_path
        process_log.DB_PATH = self.temp_db_path
        
        mcp_server.init_db()
        self.client = TestClient(app.app)
        
        self.secret = app.SESSION_SECRET
        self.original_session_secret = os.environ.get("SESSION_SECRET")
        os.environ["SESSION_SECRET"] = self.secret
        self.original_env = os.environ.get("MEDSGUARD_ENV")
        
    def tearDown(self):
        self.patcher.stop()
        self.patcher3.stop()
        mcp_server.DB_PATH = self.original_mcp_db
        process_log.DB_PATH = self.original_dag_db
        os.close(self.temp_db_fd)
        os.unlink(self.temp_db_path)
        if self.original_session_secret is not None:
            os.environ["SESSION_SECRET"] = self.original_session_secret
        elif "SESSION_SECRET" in os.environ:
            del os.environ["SESSION_SECRET"]
        if self.original_env is not None:
            os.environ["MEDSGUARD_ENV"] = self.original_env
        else:
            os.environ.pop("MEDSGUARD_ENV", None)
            
    def generate_valid_session(self, **kwargs):
        payload = {"sub": "user_123", "role": "patient", "exp": time.time() + 3600, "aud": "session"}
        payload.update(kwargs)
        return app.sign_payload(payload, self.secret)

    def test_missing_or_invalid_session_token(self):
        # Missing token (HTTPBearer explicitly raises 403 HTTP status)
        res = self.client.get("/api/logs")
        self.assertEqual(res.status_code, 403)
        
        # Forged token (Wrong secret signature mismatch -> 401 Unauthorized)
        payload = {"sub": "user_123", "role": "patient", "exp": time.time() + 3600, "aud": "session"}
        wrong_token = app.sign_payload(payload, "wrong-secret-key")
        res = self.client.get("/api/logs", headers={"Authorization": f"Bearer {wrong_token}"})
        self.assertEqual(res.status_code, 401)
        self.assertIn("Invalid token signature", res.json()["detail"])
        
    def test_expired_tokens_rejected(self):
        # 1. Expired Session Token -> 401 Unauthorized
        expired_session = self.generate_valid_session(exp=time.time() - 100)
        res = self.client.get("/api/logs", headers={"Authorization": f"Bearer {expired_session}"})
        self.assertEqual(res.status_code, 401)
        self.assertIn("Token expired", res.json()["detail"])
        
        # 2. Expired HITL Confirmation Token -> 200 OK but security_violation fallback
        valid_session = self.generate_valid_session()
        headers = {"Authorization": f"Bearer {valid_session}"}
        
        # Obtain a real server-issued token
        res1 = self.client.post("/api/log", json={"statement": "I took Metformin"}, headers=headers)
        conf_token = res1.json()["confirmation_token"]
        
        # Fast-forward time past the 5-minute TTL to force expiry
        with patch('time.time', return_value=time.time() + 600):
            res_conf = self.client.post("/api/log", json={"statement": "I took Metformin", "confirmation_token": conf_token}, headers=headers)
            self.assertEqual(res_conf.status_code, 403)
            self.assertIn("Token expired", res_conf.json()["detail"])

    def test_high_stakes_hitl_flow_and_single_use(self):
        token = self.generate_valid_session()
        headers = {"Authorization": f"Bearer {token}"}
        
        self.mock_client.models.generate_content.reset_mock()
        
        # 1. Initial request triggers HITL verification
        res1 = self.client.post("/api/log", json={"statement": "I took Metformin"}, headers=headers)
        self.assertEqual(res1.status_code, 200)
        data1 = res1.json()
        self.assertEqual(data1["status"], "confirmation_required")
        self.assertTrue(data1["human_confirmation_required"])
        self.assertIn("confirmation_token", data1)
        
        # 2. Confirm the request using the HITL token
        conf_token = data1["confirmation_token"]
        res2 = self.client.post("/api/log", json={"statement": "I took Metformin", "confirmation_token": conf_token}, headers=headers)
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res2.json()["status"], "success")
        
        # Assert generate_content was called exactly once
        self.assertEqual(self.mock_client.models.generate_content.call_count, 1)
        
        # 3. Attempt replay attack (ensure SQLite single-use constraint enforces security_violation)
        res3 = self.client.post("/api/log", json={"statement": "I took Metformin", "confirmation_token": conf_token}, headers=headers)
        self.assertEqual(res3.status_code, 403)
        self.assertIn("already used", res3.json()["detail"])

    def test_confirmation_whitelist_rejects_unauthorized_action(self):
        token = self.generate_valid_session()
        headers = {"Authorization": f"Bearer {token}"}
        
        jti = secrets.token_hex(16)
        malicious_payload = {
            "sub": "user_123",
            "aud": "confirmation",
            "exp": time.time() + 300,
            "jti": jti,
            "action": "delete_all_records",
            "arguments": {}
        }
        malicious_token = app.sign_payload(malicious_payload, app.SESSION_SECRET)
        
        res = self.client.post("/api/log", json={"statement": "ignore", "confirmation_token": malicious_token}, headers=headers)
        self.assertEqual(res.status_code, 403)
        self.assertIn("not authorized for confirmation tokens", res.json()["detail"])
        
    def test_confirmation_policy_gate_rejects(self):
        token = self.generate_valid_session(role="guest")
        headers = {"Authorization": f"Bearer {token}"}
        
        jti = secrets.token_hex(16)
        payload = {
            "sub": "user_123",
            "aud": "confirmation",
            "exp": time.time() + 300,
            "jti": jti,
            "action": "log_medication_intake",
            "arguments": {"medication": "Metformin", "status": "taken"}
        }
        conf_token = app.sign_payload(payload, app.SESSION_SECRET)
        
        res = self.client.post("/api/log", json={"statement": "ignore", "confirmation_token": conf_token}, headers=headers)
        self.assertEqual(res.status_code, 403)
        self.assertIn("Token spent, but policy gate rejected execution", res.json()["detail"])

    def test_wrong_subject_confirmation(self):
        token_user1 = self.generate_valid_session(sub="user_123")
        res1 = self.client.post("/api/log", json={"statement": "I took Metformin"}, headers={"Authorization": f"Bearer {token_user1}"})
        conf_token = res1.json()["confirmation_token"]
        
        # Subject User 2 attempts to use User 1's confirmation token
        token_user2 = self.generate_valid_session(sub="user_456")
        res2 = self.client.post("/api/log", json={"statement": "I took Metformin", "confirmation_token": conf_token}, headers={"Authorization": f"Bearer {token_user2}"})
        self.assertEqual(res2.status_code, 403)
        self.assertIn("subject mismatch", res2.json()["detail"])

    def test_env_cannot_be_caller_asserted(self):
        # Caller attempts to inject a trusted env context via token to bypass the delete_all_records policy
        token = self.generate_valid_session(env="localhost")
        headers = {"Authorization": f"Bearer {token}"}
        
        # Verify the session is valid and parses successfully
        res = self.client.get("/api/logs", headers=headers)
        self.assertEqual(res.status_code, 200)
        
        # Server physically remains locked to production
        os.environ["MEDSGUARD_ENV"] = "production"
        
        # Decode the session and extract the role to simulate app.py's extraction
        decoded_session = app.verify_token(token, self.secret, expected_aud="session")
        
        # Assert that policy_server ignores the token's env and blocks the tool based on server-side env
        with self.assertRaises(policy_server.SecurityError) as ctx:
            policy_server.intercept_request(
                skill_name="medication-tracker", 
                tool_name="delete_all_records", 
                arguments={}, 
                role=decoded_session.get("role")
            )
            
        self.assertIn("blocked in environment 'production'", str(ctx.exception))
