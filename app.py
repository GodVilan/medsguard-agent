#!/usr/bin/env python3
"""
FastAPI Backend for medsguard-agent.
Exposes REST APIs to interact with the medication scheduler and coordinates the security-gated agentic pipeline.
"""

import sys
import os
import sqlite3
import json
import datetime
import hmac
import hashlib
import base64
import time
import secrets
from fastapi import FastAPI, HTTPException, Depends, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# Add skill path so we can import process_log
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".agents", "skills", "medication_tracker", "scripts"))

import mcp_server
import policy_server
import process_log

import subprocess
import threading
import select
from contextlib import asynccontextmanager

SESSION_SECRET = os.environ.get("SESSION_SECRET")
if not SESSION_SECRET:
    raise RuntimeError("SESSION_SECRET environment variable is required. Load this from a secure vault (e.g., Secret Manager) and do not commit to git.")

class MCPStdioClient:
    """Serialized stdio proxy for MCP Server communication."""
    def __init__(self, command, args):
        self.command = command
        self.args = args
        self.lock = threading.Lock()
        self.process = None
        self.req_id = 1
        
    def _start(self):
        self._terminate_and_clean()
        self.process = subprocess.Popen(
            [self.command] + self.args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=sys.stderr,
            text=True
        )
        self.req_id += 1
        self._send({"jsonrpc": "2.0", "method": "initialize", "params": {"capabilities": {}}, "id": self.req_id})
        self._recv(self.req_id, timeout=5.0)
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        
    def _terminate_and_clean(self):
        if self.process:
            self.process.terminate()
            try:
                self.process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self.process.kill()
            if self.process.stdin:
                self.process.stdin.close()
            if self.process.stdout:
                self.process.stdout.close()
            self.process = None

    def _send(self, msg):
        self.process.stdin.write(json.dumps(msg) + "\n")
        self.process.stdin.flush()
        
    def _recv(self, expected_id, timeout=5.0):
        start_time = time.time()
        while time.time() - start_time < timeout:
            ready, _, _ = select.select([self.process.stdout], [], [], timeout - (time.time() - start_time))
            if not ready:
                break
            line = self.process.stdout.readline()
            if not line:
                raise RuntimeError("MCP Server subprocess disconnected.")
            try:
                res = json.loads(line)
                if "id" in res and res["id"] == expected_id:
                    return res
            except json.JSONDecodeError:
                continue
                
        self._terminate_and_clean()
        raise TimeoutError("Read timeout from MCP Server")

    def call_tool(self, name, arguments):
        with self.lock:
            respawn_attempts = 0
            while respawn_attempts < 3:
                try:
                    if self.process is None or self.process.poll() is not None:
                        self._start()
                    
                    self.req_id += 1
                    expected_id = self.req_id
                    # Note: For timed-out writes, the DB's unique constraint acts as the retry-safety net.
                    self._send({
                        "jsonrpc": "2.0",
                        "method": "tools/call",
                        "params": {"name": name, "arguments": arguments},
                        "id": expected_id
                    })
                    return self._recv(expected_id, timeout=5.0)
                except (TimeoutError, RuntimeError, BrokenPipeError):
                    self._terminate_and_clean()
                    respawn_attempts += 1
                    
            raise RuntimeError("MCP Server permanently broken after 3 respawn attempts")

# Ensure DB is initialized
mcp_server.init_db()

mcp_server_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_server.py")
mcp_client = MCPStdioClient(sys.executable, [mcp_server_path])

@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    mcp_client._terminate_and_clean()

app = FastAPI(title="MedsGuard Agent API", version="1.0.0", lifespan=lifespan)

# Enable CORS for local development
allowed_origins = os.environ.get("ALLOWED_ORIGINS", "http://localhost:3000,https://app.medsguard.local").split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in allowed_origins if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

security = HTTPBearer()

def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')

def b64url_decode(b64: str) -> bytes:
    padding = '=' * (4 - (len(b64) % 4))
    return base64.urlsafe_b64decode(b64 + padding)

def sign_payload(payload: dict, secret: str) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    encoded_header = b64url_encode(json.dumps(header).encode('utf-8'))
    encoded_payload = b64url_encode(json.dumps(payload).encode('utf-8'))
    message = f"{encoded_header}.{encoded_payload}"
    signature = hmac.new(secret.encode('utf-8'), message.encode('utf-8'), hashlib.sha256).digest()
    encoded_signature = b64url_encode(signature)
    return f"{message}.{encoded_signature}"

def verify_token(token: str, secret: str, expected_aud: str = None) -> dict:
    parts = token.split('.')
    if len(parts) != 3:
        raise ValueError("Invalid token format")
    message = f"{parts[0]}.{parts[1]}"
    signature = b64url_decode(parts[2])
    expected_signature = hmac.new(secret.encode('utf-8'), message.encode('utf-8'), hashlib.sha256).digest()
    if not hmac.compare_digest(signature, expected_signature):
        raise ValueError("Invalid token signature")
    payload = json.loads(b64url_decode(parts[1]).decode('utf-8'))
    if payload.get("exp", 0) < time.time():
        raise ValueError("Token expired")
    if expected_aud and payload.get("aud") != expected_aud:
        raise ValueError("Invalid audience")
    return payload

def verify_session(credentials: HTTPAuthorizationCredentials = Depends(security)) -> dict:
    try:
        payload = verify_token(credentials.credentials, SESSION_SECRET, expected_aud="session")
        if "role" not in payload or "sub" not in payload:
            raise ValueError("Missing role or sub claims")
        return payload
    except Exception as e:
        raise HTTPException(status_code=401, detail=f"Unauthorized: {str(e)}")


from typing import Optional
class LogRequest(BaseModel):
    statement: str
    confirmation_token: Optional[str] = None



@app.get("/api/schedule")
def get_schedule(session: dict = Depends(verify_session)):
    """Retrieves active medication schedules."""
    try:
        policy_server.check_policies_yaml("get_medication_schedule", role=session.get("role", "patient"))
    except policy_server.SecurityError as se:
        raise HTTPException(status_code=403, detail=se.message)
        
    mcp_res = mcp_client.call_tool("get_medication_schedule", {})
    if "error" in mcp_res:
        raise HTTPException(status_code=500, detail=mcp_res["error"]["message"])
    
    try:
        content_text = mcp_res["result"]["content"][0]["text"]
        return json.loads(content_text)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to parse schedule: {str(e)}")

@app.get("/api/logs")
def get_logs(session: dict = Depends(verify_session)):
    """Retrieves all signed intake logs from the database."""
    conn = sqlite3.connect(mcp_server.DB_PATH)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT id, med_name, status, timestamp, integrity_hash FROM intake_logs ORDER BY id DESC")
        rows = cursor.fetchall()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Database query failed: {str(e)}")
    finally:
        conn.close()

    return [
        {
            "id": row[0],
            "medication": row[1],
            "status": row[2],
            "timestamp": row[3],
            "integrity_hash": row[4]
        }
        for row in rows
    ]

@app.post("/api/log")
def log_medication(req: LogRequest, session: dict = Depends(verify_session)):
    """
    Coordinates the agent pipeline:
    [Ingestion] -> [Parse] -> [Resolve Slot] -> [Policy Screen] -> [HITL Confirm] -> [MCP Write] -> [Card Map]
    """
    trajectory = []
    
    # Step 1: Ingestion
    trajectory.append({"step": "Ingestion", "status": "completed", "details": "Raw user statement ingested successfully."})
    
    if req.confirmation_token:
        # HITL Confirmation Fast-Path: Bypass Parser
        trajectory.append({"step": "Token Verification", "status": "running", "details": "Validating confirmation token."})
        try:
            try:
                conf_payload = verify_token(req.confirmation_token, SESSION_SECRET, expected_aud="confirmation")
            except Exception as e:
                raise ValueError(f"Invalid or expired token: {str(e)}")
                
            sub = session.get("sub")
            if not sub:
                raise policy_server.SecurityError("Session subject is missing.")
                
            if conf_payload.get("sub") != sub:
                raise policy_server.SecurityError("Confirmation token subject mismatch.")
            
            tool_name = conf_payload.get("action")
            arguments = conf_payload.get("arguments")
            if not tool_name or arguments is None:
                raise policy_server.SecurityError("Confirmation token is missing action or arguments.")
            
            # Action Whitelist
            if tool_name != "log_medication_intake":
                raise policy_server.SecurityError(f"Action '{tool_name}' is not authorized for confirmation tokens.")
                
            # Atomic JTI Claim (Single-use check)
            conn = sqlite3.connect(mcp_server.DB_PATH)
            try:
                cursor = conn.cursor()
                try:
                    cursor.execute("INSERT INTO used_tokens (jti, used_at) VALUES (?, ?)", 
                                   (conf_payload["jti"], datetime.datetime.now(datetime.timezone.utc).isoformat()))
                    conn.commit()
                except sqlite3.IntegrityError:
                    conn.rollback()
                    raise ValueError("Confirmation token already used")
            except Exception as db_err:
                if isinstance(db_err, ValueError):
                    raise
                conn.rollback()
                raise ValueError(f"Database error enforcing single-use token: {db_err}")
            finally:
                conn.close()
                
            trajectory[-1].update({"status": "completed", "details": "Token verified and JTI claimed."})
            
            # Policy Screen Gate (Step 3) - Do not bypass
            trajectory.append({"step": "Policy Screen", "status": "running", "details": "Evaluating structural permissions for confirmed arguments."})
            role = session.get("role")
            if not role:
                raise policy_server.SecurityError("Session role is missing.")
            try:
                cleansed_args = policy_server.intercept_request("medication-tracker", tool_name, arguments, role=role)
            except policy_server.SecurityError as se:
                raise policy_server.SecurityError(f"Token spent, but policy gate rejected execution: {se.message}")
            trajectory[-1].update({"status": "completed", "details": "Gating and parameter cleansing passed successfully."})
            
        except policy_server.SecurityError as se:
            trajectory[-1].update({"status": "failed", "details": se.message})
            raise HTTPException(status_code=403, detail=se.message)
        except ValueError as e:
            trajectory[-1].update({"status": "failed", "details": str(e)})
            raise HTTPException(status_code=403, detail=str(e))
        except Exception as e:
            trajectory[-1].update({"status": "failed", "details": str(e)})
            raise HTTPException(status_code=500, detail=f"Internal error: {str(e)}")
            
    else:
        # Step 2: Skill Trigger / Pipeline Parsing
        trajectory.append({"step": "Skill Trigger", "status": "running", "details": "Invoking medication-tracker skill pipeline companion."})
        pipeline = process_log.LogProcessPipeline()
        try:
            tool_call_payload = pipeline.run(req.statement)
            
            if tool_call_payload.get("type") == "clarification":
                # Screen the clarification question with the Semantic Gate Referee
                raw_question = tool_call_payload.get("question", "")
                safe_question = policy_server.semantic_gate_referee(raw_question)
                
                trajectory[-1].update({
                    "status": "completed",
                    "details": "Clarification required from user."
                })
                return {
                    "status": "clarification",
                    "question": safe_question,
                    "schedules": tool_call_payload.get("schedules"),
                    "trajectory": trajectory
                }
                
            trajectory[-1].update({
                "status": "completed",
                "details": f"Statement parsed: medication={tool_call_payload['params']['arguments']['medication']}, status={tool_call_payload['params']['arguments']['status']}"
            })
        except process_log.PipelineError as de:
            trajectory[-1].update({"status": "failed", "details": de.message})
            return {
                "status": "error",
                "error_type": "parsing_failed",
                "message": de.message,
                "trajectory": trajectory
            }
        except Exception as e:
            trajectory[-1].update({"status": "failed", "details": str(e)})
            return {
                "status": "error",
                "error_type": "internal_error",
                "message": f"Pipeline internal failure: {str(e)}",
                "trajectory": trajectory
            }
            
        tool_name = tool_call_payload["params"]["name"]
        arguments = tool_call_payload["params"]["arguments"]

        # Step 3: Policy Screen Gate (Structural/Semantic check & Context Hygiene)
        trajectory.append({"step": "Policy Screen", "status": "running", "details": "Evaluating structural permissions and cleansing parameters."})
        try:
            # We enforce "medication-tracker" as the executing skill
            cleansed_args = policy_server.intercept_request("medication-tracker", tool_name, arguments, role=session.get("role", "patient"))
            trajectory[-1].update({
                "status": "completed",
                "details": "Gating and parameter cleansing passed successfully."
            })
        except policy_server.SecurityError as se:
            trajectory[-1].update({"status": "failed", "details": se.message})
            return {
                "status": "security_violation",
                "error_type": "security_violation",
                "message": se.message,
                "trajectory": trajectory
            }
        except Exception as e:
            trajectory[-1].update({"status": "failed", "details": str(e)})
            return {
                "status": "error",
                "error_type": "internal_error",
                "message": f"Policy Server internal failure: {str(e)}",
                "trajectory": trajectory
            }

        # Conditional HITL Token Generation for High-Stakes Writes
        if not req.confirmation_token and tool_name == "log_medication_intake" and arguments.get("status") == "taken":
            jti = secrets.token_hex(16)
            payload = {
                "sub": session["sub"],
                "aud": "confirmation",
                "exp": time.time() + 300, # 5 minutes TTL
                "jti": jti,
                "action": "log_medication_intake",
                "arguments": cleansed_args  # Embed cleansed arguments
            }
            token = sign_payload(payload, SESSION_SECRET)
            trajectory[-1].update({
                "status": "completed",
                "details": "High-stakes write intercepted. Requesting human confirmation."
            })
            return {
                "status": "confirmation_required",
                "message": f"Please confirm you want to log {cleansed_args.get('medication')} as TAKEN.",
                "human_confirmation_required": True,
                "confirmation_token": token,
                "pending_arguments": cleansed_args,
                "trajectory": trajectory
            }

    # Step 4: MCP Database Transaction Execution
    is_duplicate = False
    trajectory.append({"step": "MCP Execution", "status": "running", "details": "Acquiring sqlite connection under IMMEDIATE write lock."})
    try:
        mcp_res = mcp_client.call_tool(tool_name, cleansed_args)
    except Exception as e:
        trajectory[-1].update({"status": "failed", "details": str(e)})
        return {
            "status": "error",
            "error_type": "mcp_error",
            "message": f"MCP communication failed: {str(e)}",
            "trajectory": trajectory
        }
    
    if "error" in mcp_res:
        error_msg = mcp_res["error"]["message"]
        
        # Guard for timed-out-then-retried writes that actually succeeded
        if "Duplicate intake log detected" in error_msg:
            conn = sqlite3.connect(mcp_server.DB_PATH)
            try:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT id, status, timestamp, integrity_hash, scheduled_slot, slot_date FROM intake_logs WHERE med_name = ? AND status = ? AND scheduled_slot = ? AND slot_date = ? ORDER BY id DESC LIMIT 1",
                    (
                        cleansed_args.get("medication"),
                        cleansed_args.get("status"),
                        cleansed_args.get("scheduled_slot"),
                        cleansed_args.get("slot_date")
                    )
                )
                row = cursor.fetchone()
            finally:
                conn.close()
                
            if row:
                record = {
                    "id": row[0],
                    "medication": cleansed_args.get("medication"),
                    "status": row[1],
                    "timestamp": row[2],
                    "integrity_hash": row[3],
                    "scheduled_slot": row[4],
                    "slot_date": row[5]
                }
                # Rewrite mcp_res to mock a successful insertion for the intercept_response pipeline
                is_duplicate = True
                mcp_res = {
                    "jsonrpc": "2.0",
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"status": "already_logged", "duplicate": True, "record": record})}]
                    }
                }
            else:
                trajectory[-1].update({"status": "failed", "details": error_msg})
                return {
                    "status": "error",
                    "error_type": "mcp_error",
                    "message": error_msg,
                    "trajectory": trajectory
                }
        else:
            trajectory[-1].update({"status": "failed", "details": error_msg})
            return {
                "status": "error",
                "error_type": "mcp_error",
                "message": error_msg,
                "trajectory": trajectory
            }
        
    trajectory[-1].update({
        "status": "completed",
        "details": "Log entry committed to SQLite ledger securely (duplicate recovered if retry)."
    })

    # Step 5: Output Validation & Custom Card Mapping
    trajectory.append({"step": "Card Map", "status": "running", "details": "Evaluating layout transformations for high-stakes actions."})
    final_response = policy_server.intercept_response(tool_name, cleansed_args, mcp_res)
    
    # Check if mapped to custom layout
    content = final_response["result"]["content"][0]
    is_custom_card = content.get("type") == "custom_card_schema"
    
    trajectory[-1].update({
        "status": "completed",
        "details": "Custom card mapping completed." if is_custom_card else "Standard textual response mapping bypassed."
    })
        
    return {
        "status": "already_logged" if is_duplicate else "success",
        "duplicate": is_duplicate,
        "trajectory": trajectory,
        "is_custom_card": is_custom_card,
        "response": content
    }

# Mount static files to serve the frontend
static_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
if os.path.exists(static_path):
    app.mount("/", StaticFiles(directory=static_path, html=True), name="static")

if __name__ == "__main__":
    import uvicorn
    # Cloud Run defaults to PORT environment variable, fallback to 8080
    port = int(os.environ.get("PORT", 8080))
    uvicorn.run("app:app", host="0.0.0.0", port=port, reload=False)
