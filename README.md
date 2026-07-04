# MedsGuard Agent
**Safe, secure, and deterministic medication-adherence logging via natural language.**

## Problem & Why an Agentically-Engineered App
Patients often want to log their medications using quick, underspecified natural language like "I took my pill" or "I skipped my morning dose." Traditional form-based UIs are rigid, but raw LLMs are dangerous in medical contexts—they might hallucinate a medication name, accept ambiguous statements without clarification, or cross boundaries to offer medical advice.

An agentically-engineered, deterministic app is required to translate ambiguous language into deterministic writes, but it must be heavily constrained. MedsGuard uses a strict pipeline to parse intent and ask clarification questions, a Policy Server to referee safety, and an MCP server to parameterize the database writes, ensuring that a natural language interface doesn't compromise medical data integrity.

## Architecture

The system coordinates a 4-step secure deterministic pipeline:

```mermaid
flowchart TD
    A[A2UI / User Client] -->|Natural Language| B[App.py Ingestion]
    
    subgraph "1. Parsing & Intent"
    B --> C[LogProcessPipeline]
    C -->|Extracts Args| D[LLM parser]
    D --> C
    end
    
    subgraph "2. Policy & Authorization"
    C --> E[Policy Server]
    E -->|Structural Gate| F{Role & Action Allowed?}
    E -->|Semantic Referee| G{Medical Advice?}
    end
    
    subgraph "3. Execution (MCP)"
    F -->|Approved| H[MCP Server]
    H -->|Parameterized SQL| I[(medsguard.db)]
    I -->|Integrity Hash| I
    end
    
    F -->|HITL Confirm| J[Signed JTI Token generated]
    J -.->|Token via Client| B
    B -->|Bypass Pipeline| K[Verify Token & JTI]
    K --> E
```

**Features:**
- **Intent Parsing (Implemented):** Translates raw statements to expected parameters deterministically.
- **MCP Tool Execution (Implemented):** Uses standard MCP protocol (`log_medication_intake`, `get_medication_schedule`) locally over stdio.
- **Policy Server (Implemented):** Enforces a structural gate (RBAC/arguments) and a semantic referee (rejects medical advice).
- **HITL Confirm-Before-Write (Implemented):** High-stakes writes generate a cryptographically signed token asking the user for confirmation.
- **Single-Use JTI Replay Protection (Implemented):** Confirmed tokens are recorded in SQLite to prevent replay attacks.
- **Integrity Hash (Implemented):** Single-row HMAC checksum stored in the row it protects (detects casual edits, not a tamper-evident ledger; chaining is Roadmap).

## Course Concept Coverage

| Concept | Status | Notes |
|---------|--------|-------|
| Linear Parsing Pipeline | Implemented | Uses a multi-step deterministic pipeline for duplicate checking, clarification, and validation. |
| MCP Server | Implemented | DB operations exposed strictly over MCP stdio transport, fully implemented in the tree. |
| Security Features | Implemented | Parameterized SQL, single-use JTI, identity validation, structural/semantic gating. |
| Agent Skills | Implemented | `medication-tracker` skill handles core workflow. |
| Agent Loop | Roadmap | True autonomous looping behavior with decoupled state is not implemented (currently linear). |
| Deployability | Roadmap | Dockerfile present, but Cloud Run/Cloud SQL deployment pending. |
| Tamper-Evident Ledger | Roadmap | Single-row HMAC implemented; cryptographic chaining is on the roadmap. |

## Security Model
MedsGuard operates with reduced ambient authority:
- **Fail-Closed Posture:** The app refuses to start if `SESSION_SECRET` or `MEDSGUARD_HMAC_SECRET` are absent. Roles are verified strictly (fail-closed).
- **Parameterized SQL:** The MCP server strictly parameterizes all database queries. The regex/injection filtering is secondary defense; parameterization prevents SQLi.
- **Single-Use JTI:** Replay attacks on Human-in-the-Loop confirmation tokens are prevented by an atomic, unique `used_tokens` database claim.
- **Semantic Referee:** The Policy Server acts as an independent check on the LLM's clarification questions to ensure no medical advice is offered.

## Local Setup
**Requirements:** Python 3.13+

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Create an untracked `.env.local` file at the repository root and define the required variables (the app will fail-closed if missing):
   ```bash
   export GEMINI_API_KEY="<your-gemini-key>"
   export SESSION_SECRET="<your-session-secret>"
   export MEDSGUARD_HMAC_SECRET="<your-hmac-secret>"
   ```
3. Source the environment and start the app (ensuring the model is pinned to `gemini-3.1-pro-preview`):
   ```bash
   source .env.local
   python app.py
   ```

## MCP Server
The database interactions are strictly separated into a Model Context Protocol (MCP) server. `app.py` consumes this server natively using the `MCPStdioClient` over standard I/O (stdio) transport. This guarantees the web tier cannot directly access the DB file without going through the MCP interface contracts.

## Deployment
*Status: Roadmap (Targeting Cloud Run / Cloud SQL)*
- **Dockerfile:** A basic Dockerfile is included.
- **Target Architecture:** App and MCP Server running on Google Cloud Run, communicating with a managed Cloud SQL PostgreSQL database (replacing SQLite).
- **Secret Management:** Secrets (`SESSION_SECRET`, `MEDSGUARD_HMAC_SECRET`) will be mounted via Google Secret Manager.

## Testing & Evaluation
The project includes a robust golden set of evaluations and BDD tests.
- Run the full test suite via:
  ```bash
  python -m unittest discover -s tests
  ```
- **Evaluations:** Contains trajectory validations (`test_trajectories.py`) to verify the step-by-step pipeline and policy execution over a golden set of inputs.
- **Unit Tests:** Covers the Policy Server, MCP client/server boundaries, and security constraints.

## Limitations & Roadmap
- **Deployment:** Move from local SQLite to Cloud SQL.
- **A2UI:** A polished Frontend/A2UI is pending.
- **Authentication:** Integrate a real IdP (e.g., Firebase Auth) instead of issuing mock test tokens.
- **Cryptographic Chaining:** Evolve the row-based integrity hash into a fully chained ledger.

## License
MIT License. 

*Disclaimer: This project is for educational purposes only. It is not intended to provide medical advice, diagnosis, or treatment. Always consult with a qualified healthcare provider for medical decisions.*
