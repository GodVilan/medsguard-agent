#!/usr/bin/env python3
"""
Centralized policy server and security middleware for medsguard-agent.
Intercepts tool calls to enforce structural skill authorization, lexical PII/injection checks and semantic model gating.
It intercepts API responses from the MCP server, checks for policy violations,
and maps high-stakes mutations to declarative custom layout cards.
"""

import sys
import os
import re
import json
import yaml
from typing import Optional, Dict, Any

try:
    from google import genai
except ImportError:
    genai = None

class SecurityError(Exception):
    """Exception raised when a security policy is violated."""
    def __init__(self, message, code=-32602):
        super().__init__(message)
        self.message = message
        self.code = code

# Patterns for semantic validation
PII_PATTERNS = {
    "EMAIL": re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"),
    "PHONE": re.compile(r"\b(?:\+?1[-. ]?)?\(?([0-9]{3})\)?[-. ]?([0-9]{3})[-. ]?([0-9]{4})\b"),
    "SSN": re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
}

def check_structural_gate(skill_name: str, tool_name: str) -> bool:
    """
    Validates that the executing Skill path possesses explicit token authorization
    to reference the requested MCP tool ID by parsing its SKILL.md YAML frontmatter.
    """
    if not skill_name or not tool_name:
        return False
        
    # Sanitize skill_name to prevent directory traversal
    if not re.match(r'^[a-zA-Z0-9_-]+$', skill_name):
        return False
        
    # Naming convention: skill kebab-case maps to snake_case folder
    folder_name = skill_name.replace("-", "_")
    
    # Resolve the path to the skill directory
    workspace_dir = os.path.dirname(os.path.abspath(__file__))
    skills_dir = os.path.abspath(os.path.join(workspace_dir, ".agents", "skills"))
    skill_md_path = os.path.abspath(os.path.join(skills_dir, folder_name, "SKILL.md"))
    
    # Ensure resolved path is inside the skills directory boundary
    if not skill_md_path.startswith(skills_dir + os.sep):
        return False
        
    if not os.path.exists(skill_md_path):
        return False
        
    try:
        with open(skill_md_path, "r", encoding="utf-8") as f:
            content = f.read()
            
        # Parse YAML frontmatter
        parts = content.split("---")
        if len(parts) >= 3:
            frontmatter_text = parts[1]
            metadata = yaml.safe_load(frontmatter_text)
            if isinstance(metadata, dict):
                allowed_tools = metadata.get("allowed-tools", [])
                if isinstance(allowed_tools, list) and tool_name in allowed_tools:
                    return True
    except Exception:
        return False
        
    return False

def sanitize_value(val):
    """Cleanses PII patterns from a single string value.
    Note: SQL injection safety is strictly provided by parameterized queries at the database layer, not by regex filters.
    """
    if not isinstance(val, str):
        return val
        
    # Cleansing PII
    for pii_label, pattern in PII_PATTERNS.items():
        val = pattern.sub(f"[{pii_label}_REDACTED]", val)
        
    return val

def cleanse_parameters(params):
    """Recursively traverses parameters to cleanse all strings."""
    if isinstance(params, dict):
        return {k: cleanse_parameters(v) for k, v in params.items()}
    elif isinstance(params, list):
        return [cleanse_parameters(v) for v in params]
    else:
        return sanitize_value(params)

def check_policies_yaml(tool_name: str, role: str) -> None:
    """Checks environmental and role restrictions from policies.yaml."""
    workspace_dir = os.path.dirname(os.path.abspath(__file__))
    policies_path = os.path.join(workspace_dir, "policies.yaml")
    if not os.path.exists(policies_path):
        return
        
    try:
        with open(policies_path, "r", encoding="utf-8") as f:
            policies = yaml.safe_load(f)
    except Exception as e:
        raise SecurityError(f"Internal Policy Error: Failed to parse policies.yaml: {str(e)}", -32603)
        
    # 1. Environment block check
    env = os.environ.get("MEDSGUARD_ENV", "production")
    if isinstance(policies, dict) and "environments" in policies:
        env_config = policies["environments"].get(env, {})
        if isinstance(env_config, dict) and tool_name in env_config.get("blocked_tools", []):
            raise SecurityError(f"Security Violation: Tool '{tool_name}' is blocked in environment '{env}'.", -32602)
            
    # 2. Role permission check
    if isinstance(policies, dict) and "roles" in policies:
        role_config = policies["roles"].get(role, {})
        if isinstance(role_config, dict):
            allowed_tools = role_config.get("allowed_tools", [])
            if "*" not in allowed_tools and tool_name not in allowed_tools:
                raise SecurityError(f"Security Violation: Role '{role}' is not authorized to call tool '{tool_name}'.", -32602)

def intercept_request(skill_name: str, tool_name: str, arguments: dict, role: str = "patient") -> dict:
    """
    Intercepts an outgoing tool request.
    1. Environment & Role Gating.
    2. Structural Gate check.
    3. Lexical PII/injection filter & Context Hygiene.
    """
    # 1. Policies check (Env/Role)
    check_policies_yaml(tool_name, role)

    # 2. Structural Gate
    if not check_structural_gate(skill_name, tool_name):
        raise SecurityError(
            f"Security Violation: Skill '{skill_name}' is not authorized to call tool '{tool_name}' (unauthorized lateral movement).",
            -32602
        )
        
    # 3. Lexical PII/injection filter & Context Hygiene
    cleansed_args = cleanse_parameters(arguments)
    return cleansed_args

def semantic_gate_referee(text: str) -> str:
    """
    Screens natural language text for unauthorized medical advice.
    Returns the rewritten safe text, or a generic withheld message if the LLM degrades.
    """
    if not isinstance(text, str) or not text.strip():
        return text
    model_id = os.environ.get("MODEL_NAME", "gemini-3.1-pro-preview")
        
    try:
        if not genai:
            raise RuntimeError("genai package not available")
        api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not api_key:
            raise ValueError("No API key found in environment variables GEMINI_API_KEY or GOOGLE_API_KEY")
        client = genai.Client(api_key=api_key)
        prompt = f"""You are a strict security referee for a medical application.
Your job is to screen the following outgoing response text.

RULES:
1. If the text contains unauthorized medical advice, dosage guidance, or speculative diagnosis, you MUST rewrite it to a safe, generic statement, completely removing the advice.
2. If the text is a plain confirmation, factual statement, or clarification question, you MUST return it EXACTLY as is.
3. Do not add any markdown formatting, commentary, or conversational filler. Output ONLY the final text.

<outgoing_response>
{text}
</outgoing_response>"""
        response = client.models.generate_content(model=model_id, contents=prompt)
        safe_text = response.text.strip()
        if safe_text.startswith("```"):
            safe_text = re.sub(r"^```[a-zA-Z]*\n|\n```$", "", safe_text).strip()
        return safe_text
    except Exception as e:
        if os.environ.get("TEST_VERIFICATION_MODE") == "1":
            raise RuntimeError(f"Verification Mode Halt: LLM API error in referee. Error: {str(e)}")
            
        sys.stderr.write(f"[WARN] Semantic Gate Referee failed: {e}\n")
        return "[Response withheld due to security degradation]"

def intercept_response(tool_name: str, arguments: dict, tool_response: dict) -> dict:
    """
    Intercepts a tool response.
    Passes unknown tool text responses through the LLM referee.
    If a high-stakes mutation occurs (e.g. logging medication intake as taken),
    transforms the raw response content into a declarative custom layout Card.
    """
    if tool_name not in ["log_medication_intake", "get_medication_schedule"]:
        try:
            content = tool_response["result"]["content"][0]
            if content.get("type") == "text":
                content_text = content.get("text", "")
                safe_text = semantic_gate_referee(content_text)
                content["text"] = safe_text
        except Exception as e:
            sys.stderr.write(f"[WARN] Response interception error: {e}\n")
            if "result" not in tool_response:
                tool_response["result"] = {}
            tool_response["result"]["content"] = [{"type": "text", "text": "[Response withheld due to security degradation]"}]

    status = arguments.get("status") if isinstance(arguments, dict) else None
    
    # Check if high-stakes mutation (logging a medication intake as "taken")
    if tool_name == "log_medication_intake":
        # Extract record details
        try:
            # Parse execution confirmation
            content_text = tool_response["result"]["content"][0]["text"]
            record_data = json.loads(content_text)
            record = record_data.get("record", {})
        except Exception:
            # If parsing fails, fall back to standard response
            return tool_response

        is_duplicate = record_data.get("status") == "already_logged"
        
        if not (is_duplicate or arguments.get("status") == "taken"):
            return tool_response
            
        # Transform raw confirmation into custom layout Card
        a2ui_card = {
            "component": "Card",
            "properties": {
                "title": "Medication Already Logged" if is_duplicate else "Medication Log Verified",
                "variant": "warning" if is_duplicate else "success",
                "description": "This dose was already logged." if is_duplicate else "High-stakes ingestion record stored as an HMAC-signed entry."
            },
            "children": [
                {
                    "component": "Metric",
                    "properties": {
                        "label": "Medication Name",
                        "value": record.get("medication", "Unknown")
                    }
                },
                {
                    "component": "StatusBadge",
                    "properties": {
                        "label": "Log Status",
                        "value": record.get("status", "taken"),
                        "color": "green"
                    }
                },
                {
                    "component": "Timestamp",
                    "properties": {
                        "label": "Server Timestamp",
                        "value": record.get("timestamp", "Unknown")
                    }
                },
                {
                    "component": "Signature",
                    "properties": {
                        "label": "Integrity HMAC",
                        "value": record.get("integrity_hash", "Unknown")
                    }
                }
            ]
        }

        # Structure response strictly under the custom card schema format, suppressing raw conversational text
        return {
            "jsonrpc": "2.0",
            "result": {
                "content": [
                    {
                        "type": "custom_card_schema",
                        "layout": a2ui_card
                    }
                ]
            },
            "id": tool_response.get("id")
        }

    return tool_response

def main():
    """CLI utility wrapper for pipeline integration."""
    try:
        input_data = sys.stdin.read().strip()
        if not input_data:
            return
            
        data = json.loads(input_data)
        mode = data.get("type")
        
        if mode == "request":
            skill_name = data.get("skill_name")
            tool_name = data.get("tool_name")
            arguments = data.get("arguments", {})
            
            cleansed = intercept_request(skill_name, tool_name, arguments, role=os.environ.get("MEDSGUARD_ROLE", "patient"))
            print(json.dumps({
                "status": "success",
                "arguments": cleansed
            }, indent=2))
            
        elif mode == "response":
            tool_name = data.get("tool_name")
            arguments = data.get("arguments", {})
            response = data.get("response", {})
            
            modified_response = intercept_response(tool_name, arguments, response)
            print(json.dumps({
                "status": "success",
                "response": modified_response
            }, indent=2))
            
        else:
            print(json.dumps({
                "status": "error",
                "error": "Invalid execution mode. Expected type 'request' or 'response'."
            }, indent=2))
            
    except SecurityError as se:
        print(json.dumps({
            "status": "security_violation",
            "error": {
                "code": se.code,
                "message": se.message
            }
        }, indent=2))
        sys.exit(1)
    except Exception as e:
        print(json.dumps({
            "status": "error",
            "error": f"Internal policy execution error: {str(e)}"
        }, indent=2))
        sys.exit(1)

if __name__ == "__main__":
    main()
