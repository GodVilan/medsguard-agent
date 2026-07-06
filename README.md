# An LLM-driven medication-logging agent with a deterministic safety spine.

## Problem & Value
Medication adherence logging inherently risks critical safety failures if a language model is granted unconstrained write access to health records. This agent tackles the Concierge track, proving that an LLM can parse natural language medication inputs while guaranteeing that a compromised model must not be able to write an off-schedule drug to the database.

## Architecture
The pipeline strictly enforces boundaries between probabilistic generation and deterministic execution. The LLM is load-bearing at exactly two edges: intent parsing and clarification screening. Everything between is deterministic Python.

```mermaid
flowchart TD
    subgraph Request 1: Parse
        A[Ingestion] --> B[Parse: LLM, structured nulls]
        B --> C[Resolve Slot: Deterministic]
        C -->|If Clarification| D[Semantic Gate Referee: LLM]
        D --> D2[Return screened clarification to user]
        C -->|If Success| E[Policy Screen]
        E --> F[Return Signed Confirm Token]
    end
    
    F -.->|user confirms → new request| G
    
    subgraph Request 2: Confirm
        G[Confirm Turn: Ingestion] --> H[Token Verification]
        H --> I[Policy Screen]
        I --> J[MCP Write: SQLite, BEGIN IMMEDIATE dedup]
        J --> K[Card Map]
    end
```

**Provable Property:** A compromised model cannot write an off-schedule drug, because the write path is gated by a signed token whose arguments the model never controls on the confirm turn.

## Security Features
- **Per-request HMAC session identity:** The HMAC signature proves the token is unforged (authenticity), while the downstream policy gate checks the verified role against policies.yaml (authorization).
- **HITL confirm-before-write:** Gated by a single-use JWT with a unique JTI, 300s TTL, and subject binding to guarantee the exact intended action is explicitly verified by a human before database insertion. On the confirm turn, the write executes strictly from the token's signed arguments, not from any re-submitted user text.
- **Semantic referee screening:** The one model-generated free-text path (clarification questions) is rigorously screened by a fail-closed LLM referee to prevent accidental medical advice or dosage guidance.
- **Deterministic dedup on the 4-part key:** The SQLite write path uses `BEGIN IMMEDIATE` and relies on a strictly deterministic 4-part key to prevent any duplicate dose logging.
- **Parser emits structured nulls:** Untrusted, free-form text input is forced into structured nulls `{medication, status}`, ensuring raw user input never reaches user-facing text payloads.

## Setup & Run
This project requires Python 3.13. 

1. Install dependencies:
```bash
pip install -r requirements.txt
```

2. Create an untracked `.env.local` file containing the three strictly required environment variables. Generate your own fixed secrets (e.g. `openssl rand -hex 16`) and never commit them. These must have **FIXED** values across runs. If these are unset, the system will fail-closed. *Warning: Random per-invocation values will cause a server/token secret mismatch, resulting in 401 Unauthorized errors.*
```env
SESSION_SECRET=<generated_session_secret>
MEDSGUARD_HMAC_SECRET=<generated_hmac_secret>
GEMINI_API_KEY=<your-gemini-key>
```

3. Ensure you source your environment before running (the model string is pinned to `gemini-3.1-pro-preview` internally):
```bash
set -a; source .env.local; set +a;
python app.py
```
The server will run on port `8080` (not 8000).

4. **Auth flow for the UI:** To interact with the web UI at `http://localhost:8080`, mint an auth token using the included script:
```bash
python mint_token.py
```
This prints a bare token. In your browser's developer console for the running application, run:
```javascript
localStorage.setItem('auth_token', '<token>')
```
Then reload the page.

*Note: This runs locally on SQLite with a stdio MCP subprocess. It is NOT deployed to a live endpoint. Deployment operations (Cloud SQL/transport) are explicitly out of scope for this submission, and the included Dockerfile is merely future-work scaffolding.*

## Testing/Eval
To run the full evaluation harness (which makes ~78 live Pro calls), source your environment and execute:
```bash
python test_harness.py
```
This hits the live-key real pipeline and rigorously verifies the golden dataset, `pass^k` consistency, LLM-judge adversarial screening on the clarification path, and strict injection-to-DB bounds. For a lighter verification of the critical set, run `python test_live.py` instead.

If running locally and facing Gemini rate limits, you can set `TEST_VERIFICATION_MODE=1` to immediately halt the test suite on API-quota errors instead of letting it gracefully degrade.

## Known Limitations
- The stateless `/api/log` endpoint doesn't carry clarification context across turns (a follow-up answer must restate the med entirely).
- The confirm-token TTL (300s) may be too tight for real users who get distracted before hitting "Confirm Action".
- The system operates strictly within a single-user local scope.
- Server-local timezone logic stands in for patient-local time.
