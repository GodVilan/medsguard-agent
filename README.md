# An LLM-driven medication-logging agent with a deterministic safety spine.

Case study: https://srikanthreddynandireddy.me/work/medsguard

## Problem & Value
Medication adherence logging inherently risks critical safety failures if a language model is granted unconstrained write access to health records. This agent tackles the Concierge track, showing that an LLM can parse natural language medication inputs while deterministic code, not the model, decides what reaches the database: a compromised model must not be able to write an off-schedule drug.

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
        E -->|status: taken| F[Return Signed Confirm Token]
        E -->|status: skipped or missed, no token| W[MCP Write: SQLite, BEGIN IMMEDIATE dedup]
    end
    
    F -.->|user confirms → new request| G
    
    subgraph Request 2: Confirm
        G[Confirm Turn: Ingestion] --> H[Token Verification]
        H --> I[Policy Screen]
        I --> J[MCP Write: SQLite, BEGIN IMMEDIATE dedup]
        J --> K[Card Map]
    end
```

**Property (designed for, not verified by a committed test run):** A compromised model cannot write an off-schedule drug. The medication is re-checked against the schedule after the model answers, and for a dose logged as taken, the confirm turn writes from the token's signed arguments, which the model never controls.

## Security Features
- **Per-request HMAC session identity:** The HMAC signature proves the token is unforged (authenticity), while the downstream policy gate checks the verified role against policies.yaml (authorization).
- **HITL confirm-before-write, for doses logged as taken:** a single-use JWT with a unique JTI, 300s TTL and subject binding. On the confirm turn, the write executes strictly from the token's signed arguments, not from any re-submitted user text. Skipped and missed doses are written straight after the policy screen, with no token and no confirmation step.
- **Semantic referee screening:** clarification questions are fixed templates filled from the schedule; a fail-closed LLM referee screens them before they're returned, so a referee outage withholds the question rather than sending it.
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
This calls the live model and runs the golden dataset, `pass^k` consistency, LLM-judge adversarial screening on the clarification path, and injection-to-DB checks. Its results aren't committed, so this README claims no pass rate. For a lighter verification of the critical set, run `python test_live.py` instead.

If running locally and facing Gemini rate limits, you can set `TEST_VERIFICATION_MODE=1` to immediately halt the test suite on API-quota errors instead of letting it gracefully degrade.

## Known Limitations
- The stateless `/api/log` endpoint doesn't carry clarification context across turns (a follow-up answer must restate the med entirely).
- The confirm-token TTL (300s) may be too tight for real users who get distracted before hitting "Confirm Action".
- The system operates strictly within a single-user local scope.
- Server-local timezone logic stands in for patient-local time.
