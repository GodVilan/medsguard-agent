import unittest
import sys
import os
import json
import time
from unittest.mock import MagicMock, patch

from app import MCPStdioClient

class TestMCPStdioClient(unittest.TestCase):
    def setUp(self):
        self.client = MCPStdioClient("python", ["mcp_server.py"])
        # Mock subprocess to avoid real subprocess creation
        self.patcher = patch('app.subprocess.Popen')
        self.mock_popen = self.patcher.start()
        
        self.mock_process = MagicMock()
        self.mock_popen.return_value = self.mock_process
        
        self.patcher_select = patch('app.select.select')
        self.mock_select = self.patcher_select.start()
        self.mock_select.return_value = ([self.mock_process.stdout], [], [])
        
        # Setup mock stdout
        self.mock_process.stdout.readline.return_value = '{"jsonrpc": "2.0", "id": 2, "result": "initialized"}\n'
        self.mock_process.poll.return_value = None
        
    def tearDown(self):
        self.patcher.stop()
        self.patcher_select.stop()

    def test_start_handshake(self):
        """Verify the client properly executes the MCP initialize handshake."""
        # The mock stdout will return a generic initialized response
        self.mock_process.stdout.readline.return_value = '{"jsonrpc": "2.0", "id": 2, "result": {"capabilities": {}}}\n'
        self.client._start()
        
        # Verify it wrote initialize
        write_calls = self.mock_process.stdin.write.call_args_list
        init_call = write_calls[0][0][0]
        self.assertIn("initialize", init_call)
        
        # Verify it wrote notifications/initialized
        notif_call = write_calls[1][0][0]
        self.assertIn("notifications/initialized", notif_call)

    def test_desync_resilience(self):
        """Assert _recv ignores non-matching IDs and garbage logs until the target ID matches."""
        self.client.process = self.mock_process
        
        # Feed garbage lines, an out-of-order id, then the correct id
        self.mock_process.stdout.readline.side_effect = [
            "some random stdout log\n",
            '{"jsonrpc": "2.0", "method": "notifications/progress"}\n',
            '{"jsonrpc": "2.0", "id": 999, "result": "wrong"}\n',
            '{"jsonrpc": "2.0", "id": 5, "result": "correct"}\n'
        ]
        
        res = self.client._recv(expected_id=5, timeout=5.0)
        self.assertEqual(res["result"], "correct")
        
    def test_call_tool_respawns_on_timeout(self):
        """Assert that if _recv times out, the client kills the subprocess and respawns up to 3 times."""
        # For this test, we patch _start, _send, and _recv directly to track behavior
        with patch.object(self.client, '_start') as mock_start, \
             patch.object(self.client, '_send') as mock_send, \
             patch.object(self.client, '_recv') as mock_recv:
            
            # _recv times out repeatedly
            mock_recv.side_effect = TimeoutError("Timed out")
            
            # Force the internal process state to be "started" so call_tool bypasses initial _start
            self.client.process = self.mock_process
            self.client.process.poll.return_value = None
            
            with self.assertRaisesRegex(RuntimeError, "permanently broken"):
                self.client.call_tool("some_tool", {})
                
            # It should have attempted to send the request 3 times total
            self.assertEqual(mock_send.call_count, 3)
            # The respawn attempts (_start) will occur on attempts 2 and 3 because the initial state was started
            self.assertEqual(mock_start.call_count, 2)

class TestLiveMCPStdioClient(unittest.TestCase):
    def test_live_roundtrip(self):
        """Asserts the client can physically launch and communicate with mcp_server.py via JSON-RPC over stdio."""
        import app
        # Ensure we use the absolute path to the real script
        mcp_server_path = os.path.join(os.path.dirname(os.path.abspath(app.__file__)), "mcp_server.py")
        client = MCPStdioClient(sys.executable, [mcp_server_path])
        
        try:
            # 1. Initialize is done automatically on first call_tool if not started, 
            # or we can force start it to prove it doesn't crash
            client._start()
            
            # 2. Make a real tool call that doesn't require DB auth (get_medication_schedule)
            res = client.call_tool("get_medication_schedule", {})
            
            self.assertIn("result", res)
            self.assertIn("content", res["result"])
            self.assertEqual(res["result"]["content"][0]["type"], "text")
            
            # 3. Call a non-existent tool to verify error JSON-RPC parsing
            res_err = client.call_tool("does_not_exist", {})
            self.assertIn("error", res_err)
            self.assertEqual(res_err["error"]["code"], -32601)
            
        finally:
            client._terminate_and_clean()
