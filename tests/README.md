# Automated Verification Tests

This directory contains the automated test suite for verifying the behavior of `medsguard-agent` and its isolated skills against the specification defined in [AGENTS.md](../.agents/AGENTS.md) and [medication_logging.feature](../specs/medication_logging.feature).

## Test Strategy
- **BDD/Gherkin Tests**: Automated acceptance tests verifying routing and policy logic (e.g., `test_trajectories.py`).
- **Unit Tests**: Verifying that individual tools and parser modules do not attempt raw data mutation or calculation (`test_process_log.py`, `test_policy_server.py`).
- **Integration Tests**: Verifying the JSON-RPC 2.0 tool execution boundaries (`test_mcp_server.py`, `test_mcp_client.py`) and the full application flow (`test_app.py`).

## Running the Tests
To run the full test suite, navigate to the repository root and run:
```bash
python -m unittest discover -s tests
```
