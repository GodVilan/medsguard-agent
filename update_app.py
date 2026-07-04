import re

with open("app.py", "r") as f:
    content = f.read()

# Add imports
imports = """import hmac
import hashlib
import base64
import time
import secrets
from fastapi import FastAPI, HTTPException, Depends, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
"""

content = re.sub(r'from fastapi import FastAPI, HTTPException', imports, content)

# Modify CORS
cors_old = """app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)"""

cors_new = """allowed_origins = os.environ.get("ALLOWED_ORIGINS", "http://localhost:3000,https://app.medsguard.local").split(",")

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
    secret = os.environ.get("SESSION_SECRET", "default-dev-secret-do-not-use-in-prod")
    try:
        payload = verify_token(credentials.credentials, secret, expected_aud="session")
        if "role" not in payload or "sub" not in payload:
            raise ValueError("Missing role or sub claims")
        return payload
    except Exception as e:
        raise HTTPException(status_code=401, detail=f"Unauthorized: {str(e)}")
"""

content = content.replace(cors_old, cors_new)

# Update LogRequest schema
log_req_old = """class LogRequest(BaseModel):
    statement: str"""

log_req_new = """from typing import Optional
class LogRequest(BaseModel):
    statement: str
    confirmation_token: Optional[str] = None"""

content = content.replace(log_req_old, log_req_new)

# Protect endpoints
content = content.replace('def get_logs():', 'def get_logs(session: dict = Depends(verify_session)):')
content = content.replace('def log_medication(req: LogRequest):', 'def log_medication(req: LogRequest, session: dict = Depends(verify_session)):')

# Add High Stakes Logic inside log_medication
# We need to find the place after Step 3 and before Step 4.
step_3_str = """    # Step 4: MCP Database Transaction Execution"""

high_stakes_logic = """    # HITL Confirmation for High-Stakes Writes
    if tool_name == "log_medication_intake" and arguments.get("status") == "taken":
        secret = os.environ.get("SESSION_SECRET", "default-dev-secret-do-not-use-in-prod")
        
        if not req.confirmation_token:
            jti = secrets.token_hex(16)
            payload = {
                "sub": session["sub"],
                "aud": "confirmation",
                "exp": time.time() + 300, # 5 minutes TTL
                "jti": jti,
                "action": "log_medication_intake",
                "arguments": arguments
            }
            token = sign_payload(payload, secret)
            trajectory[-1].update({
                "status": "completed",
                "details": "High-stakes write intercepted. Requesting human confirmation."
            })
            return {
                "status": "confirmation_required",
                "message": f"Please confirm you want to log {arguments.get('medication')} as TAKEN.",
                "human_confirmation_required": True,
                "confirmation_token": token,
                "pending_arguments": arguments,
                "trajectory": trajectory
            }
        else:
            try:
                conf_payload = verify_token(req.confirmation_token, secret, expected_aud="confirmation")
                if conf_payload["sub"] != session["sub"]:
                    raise ValueError("Confirmation token subject mismatch")
                if conf_payload["action"] != "log_medication_intake":
                    raise ValueError("Invalid confirmation action")
                if conf_payload["arguments"] != arguments:
                    raise ValueError("Arguments mismatch. Token tampering detected.")
                
                # Single-use check
                conn = sqlite3.connect(mcp_server.DB_PATH)
                try:
                    cursor = conn.cursor()
                    cursor.execute("SELECT used_at FROM used_tokens WHERE jti = ?", (conf_payload["jti"],))
                    if cursor.fetchone():
                        raise ValueError("Confirmation token already used")
                    cursor.execute("INSERT INTO used_tokens (jti, used_at) VALUES (?, ?)", 
                                   (conf_payload["jti"], datetime.datetime.now(datetime.timezone.utc).isoformat()))
                    conn.commit()
                except Exception as db_err:
                    conn.rollback()
                    raise ValueError(f"Database error enforcing single-use token: {db_err}")
                finally:
                    conn.close()
            except Exception as e:
                trajectory[-1].update({"status": "failed", "details": f"Confirmation failed: {str(e)}"})
                return {
                    "status": "security_violation",
                    "error_type": "security_violation",
                    "message": f"Invalid confirmation token: {str(e)}",
                    "trajectory": trajectory
                }

    # Step 4: MCP Database Transaction Execution"""

content = content.replace(step_3_str, high_stakes_logic)

# Update intercept_request call to pass role
old_intercept = 'cleansed_args = policy_server.intercept_request("medication-tracker", tool_name, arguments)'
new_intercept = 'cleansed_args = policy_server.intercept_request("medication-tracker", tool_name, arguments, role=session.get("role", "patient"))'
content = content.replace(old_intercept, new_intercept)

with open("app.py", "w") as f:
    f.write(content)

