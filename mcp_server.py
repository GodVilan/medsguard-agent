#!/usr/bin/env python3
"""
Model Context Protocol (MCP) Server for medsguard-agent.
Implements stdio transport, embedded SQLite database tracking, and cryptographic log signing.
"""

import sys
import os
import json
import sqlite3
import datetime
import hashlib
import hmac

# Database location isolated within the workspace
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "medsguard.db")

def init_db():
    """Initializes the SQLite database with the specified schemas and seeds schedules."""
    conn = sqlite3.connect(DB_PATH)
    try:
        cursor = conn.cursor()
        
        # Create medication_schedules table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS medication_schedules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                med_name TEXT NOT NULL,
                scheduled_time TEXT NOT NULL,
                dosage TEXT NOT NULL
            )
        """)
        
        # Create intake_logs table with integrity_hash for cryptographic validation
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS intake_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                med_name TEXT NOT NULL,
                status TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                integrity_hash TEXT NOT NULL,
                scheduled_slot TEXT,
                slot_date TEXT
            )
        """)
        
        # Ensure new columns exist for older DB files
        try:
            cursor.execute("ALTER TABLE intake_logs ADD COLUMN scheduled_slot TEXT")
        except sqlite3.OperationalError:
            pass
            
        try:
            cursor.execute("ALTER TABLE intake_logs ADD COLUMN slot_date TEXT")
        except sqlite3.OperationalError:
            pass
        
        # Create used_tokens table for single-use HITL confirmation tokens
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS used_tokens (
                jti TEXT PRIMARY KEY,
                used_at TEXT NOT NULL
            )
        """)
        
        # Seed schedules if empty to facilitate testing
        cursor.execute("SELECT COUNT(*) FROM medication_schedules")
        if cursor.fetchone()[0] == 0:
            cursor.executemany("""
                INSERT INTO medication_schedules (med_name, scheduled_time, dosage)
                VALUES (?, ?, ?)
            """, [
                ("Metformin", "08:00", "500mg"),
                ("Metformin", "20:00", "500mg"),
                ("Lisinopril", "09:00", "10mg")
            ])
            conn.commit()
    finally:
        conn.close()

def log_error(msg: str):
    """Outputs error log messages to stderr."""
    sys.stderr.write(f"[ERROR] {msg}\n")
    sys.stderr.flush()

def log_info(msg: str):
    """Outputs informational log messages to stderr."""
    sys.stderr.write(f"[INFO] {msg}\n")
    sys.stderr.flush()

def generate_integrity_hash(med_name: str, status: str, timestamp: str) -> str:
    """Generates a SHA-256 HMAC for the log entry data to prove cryptographic integrity."""
    # Load HMAC secret key securely from environment variable
    secret_str = os.environ.get("MEDSGUARD_HMAC_SECRET")
    if not secret_str:
        raise RuntimeError("MEDSGUARD_HMAC_SECRET environment variable is required. Load this from a secure vault (e.g., Secret Manager) and do not commit to git.")
    secret = secret_str.encode('utf-8')
    message = f"{med_name}|{status}|{timestamp}".encode('utf-8')
    return hmac.new(secret, message, hashlib.sha256).hexdigest()

def send_response(response: dict):
    """Encodes and writes a single JSON-RPC response message to stdout."""
    sys.stdout.write(json.dumps(response) + "\n")
    sys.stdout.flush()

def handle_initialize(req_id, params):
    """Handles the MCP 'initialize' handshake."""
    return {
        "jsonrpc": "2.0",
        "result": {
            "protocolVersion": "2024-11-05",
            "capabilities": {
                "tools": {}
            },
            "serverInfo": {
                "name": "medsguard-mcp-server",
                "version": "1.0.0"
            }
        },
        "id": req_id
    }

def handle_tools_list(req_id):
    """Exposes the two structural tools defined by the system requirements."""
    return {
        "jsonrpc": "2.0",
        "result": {
            "tools": [
                {
                    "name": "get_medication_schedule",
                    "description": "Queries the database and returns a structured JSON payload of active prescriptions.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {}
                    }
                },
                {
                    "name": "log_medication_intake",
                    "description": "Accepts parameters for medication and status, inserts a validated cryptographic log record, and returns a confirmation structure.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "medication": {
                                "type": "string",
                                "description": "Name of the medication"
                            },
                            "status": {
                                "type": "string",
                                "description": "Adherence status (e.g., 'taken', 'missed', 'skipped')"
                            },
                            "scheduled_slot": {
                                "type": "string",
                                "description": "The resolved schedule time slot (e.g., '08:00')"
                            },
                            "slot_date": {
                                "type": "string",
                                "description": "The resolved calendar date for the slot (e.g., '2026-07-04')"
                            }
                        },
                        "required": ["medication", "status", "scheduled_slot", "slot_date"]
                    }
                }
            ]
        },
        "id": req_id
    }

def handle_tools_call(req_id, params):
    """Handles standard tool invocations, enforcing schema validation and JSON-RPC errors."""
    if not isinstance(params, dict) or "name" not in params:
        return {
            "jsonrpc": "2.0",
            "error": {
                "code": -32602,
                "message": "Invalid params: Missing tool name."
            },
            "id": req_id
        }
    
    tool_name = params["name"]
    arguments = params.get("arguments", {})
    
    if tool_name == "get_medication_schedule":
        try:
            conn = sqlite3.connect(DB_PATH)
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT id, med_name, scheduled_time, dosage FROM medication_schedules")
                rows = cursor.fetchall()
            finally:
                conn.close()
            
            schedules = [
                {
                    "id": row[0],
                    "medication": row[1],
                    "scheduled_time": row[2],
                    "dosage": row[3]
                }
                for row in rows
            ]
            
            return {
                "jsonrpc": "2.0",
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(schedules)
                        }
                    ]
                },
                "id": req_id
            }
        except Exception as e:
            log_error(f"Database query failed: {str(e)}")
            return {
                "jsonrpc": "2.0",
                "error": {
                    "code": -32603,
                    "message": "Internal database query error occurred."
                },
                "id": req_id
            }
            
    elif tool_name == "log_medication_intake":
        required_keys = ["medication", "status", "scheduled_slot", "slot_date"]
        if not isinstance(arguments, dict) or not all(k in arguments for k in required_keys):
            return {
                "jsonrpc": "2.0",
                "error": {
                    "code": -32602,
                    "message": "Invalid params: 'medication', 'status', 'scheduled_slot', and 'slot_date' arguments are required."
                },
                "id": req_id
            }
        
        medication = arguments["medication"]
        status = arguments["status"]
        scheduled_slot = arguments["scheduled_slot"]
        slot_date = arguments["slot_date"]
        
        if not isinstance(medication, str) or not isinstance(status, str) or not medication.strip() or not status.strip():
            return {
                "jsonrpc": "2.0",
                "error": {
                    "code": -32602,
                    "message": "Invalid params: 'medication' and 'status' must be non-empty strings."
                },
                "id": req_id
            }
            
        try:
            timestamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
            integrity_hash = generate_integrity_hash(medication, status, timestamp)
            
            conn = sqlite3.connect(DB_PATH)
            try:
                # Use immediate transaction to lock database and avoid insertion race conditions
                conn.execute("BEGIN IMMEDIATE TRANSACTION")
                cursor = conn.cursor()
                
                # Internal double-check to prevent double logging (block exact matches on structural key)
                cursor.execute(
                    "SELECT status FROM intake_logs WHERE med_name = ? AND scheduled_slot = ? AND slot_date = ? ORDER BY id DESC LIMIT 1",
                    (medication, scheduled_slot, slot_date)
                )
                row = cursor.fetchone()
                if row and row[0] == status:
                    conn.rollback()
                    return {
                        "jsonrpc": "2.0",
                        "error": {
                            "code": -32602,
                            "message": f"Duplicate intake log detected. '{medication}' was already logged as '{status}' for {slot_date} {scheduled_slot}."
                        },
                        "id": req_id
                    }
                
                cursor.execute(
                    "INSERT INTO intake_logs (med_name, status, timestamp, integrity_hash, scheduled_slot, slot_date) VALUES (?, ?, ?, ?, ?, ?)",
                    (medication, status, timestamp, integrity_hash, scheduled_slot, slot_date)
                )
                log_id = cursor.lastrowid
                conn.commit()
            except Exception as e:
                conn.rollback()
                raise e
            finally:
                conn.close()
            
            confirmation = {
                "status": "success",
                "record": {
                    "id": log_id,
                    "medication": medication,
                    "status": status,
                    "timestamp": timestamp,
                    "integrity_hash": integrity_hash,
                    "scheduled_slot": scheduled_slot,
                    "slot_date": slot_date
                }
            }
            
            return {
                "jsonrpc": "2.0",
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(confirmation)
                        }
                    ]
                },
                "id": req_id
            }
        except Exception as e:
            log_error(f"Database insertion failed: {str(e)}")
            return {
                "jsonrpc": "2.0",
                "error": {
                    "code": -32603,
                    "message": "Internal database insertion error occurred."
                },
                "id": req_id
            }
            
    else:
        return {
            "jsonrpc": "2.0",
            "error": {
                "code": -32601,
                "message": f"Method not found: Tool '{tool_name}' does not exist."
            },
            "id": req_id
        }

def main():
    log_info("Starting medsguard-agent MCP server...")
    
    # Enforce Secret at Startup before serving loop
    if not os.environ.get("MEDSGUARD_HMAC_SECRET"):
        log_error("Fatal error: MEDSGUARD_HMAC_SECRET environment variable is required. Load this from a secure vault (e.g., Secret Manager) and do not commit to git.")
        sys.exit(1)
        
    try:
        init_db()
        log_info(f"Database initialized at {DB_PATH}")
    except Exception as e:
        log_error(f"Fatal error initializing database: {str(e)}")
        sys.exit(1)
        
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
            
        req_id = None
        try:
            req = json.loads(line)
        except json.JSONDecodeError as e:
            log_error(f"Failed to parse JSON request: {line}")
            send_response({
                "jsonrpc": "2.0",
                "error": {
                    "code": -32700,
                    "message": f"Parse error: {str(e)}"
                },
                "id": None
            })
            continue
            
        if not isinstance(req, dict) or req.get("jsonrpc") != "2.0":
            send_response({
                "jsonrpc": "2.0",
                "error": {
                    "code": -32600,
                    "message": "Invalid Request: Expected JSON-RPC 2.0 object."
                },
                "id": req.get("id") if isinstance(req, dict) else None
            })
            continue
            
        req_id = req.get("id")
        method = req.get("method")
        params = req.get("params")
        
        if not method:
            send_response({
                "jsonrpc": "2.0",
                "error": {
                    "code": -32600,
                    "message": "Invalid Request: Missing 'method' field."
                },
                "id": req_id
            })
            continue
            
        # Dispatch request methods
        if method == "initialize":
            send_response(handle_initialize(req_id, params))
        elif method == "notifications/initialized":
            log_info("Client completed initialization.")
        elif method == "tools/list":
            send_response(handle_tools_list(req_id))
        elif method == "tools/call":
            send_response(handle_tools_call(req_id, params))
        elif method.startswith("$/"):
            log_info(f"Received notification-like message: {method}")
        else:
            send_response({
                "jsonrpc": "2.0",
                "error": {
                    "code": -32601,
                    "message": f"Method not found: '{method}' is not supported."
                },
                "id": req_id
            })

if __name__ == "__main__":
    main()
