# Automated Verification Tests

This directory contains the automated test suite for verifying the behavior of `medsguard-agent` and its isolated skills against the specification defined in [AGENTS.md](file:///Users/srikanth/Documents/Projects/medsguard-agent/.agents/AGENTS.md) and [medication_logging.feature](file:///Users/srikanth/Documents/Projects/medsguard-agent/specs/medication_logging.feature).

## Test Strategy
- **BDD/Gherkin Tests**: Automated acceptance tests verifying routing and policy logic.
- **Unit Tests**: Verifying that individual tools and parser modules do not attempt raw data mutation or calculation.
- **Integration Tests**: Verifying the JSON-RPC 2.0 tool execution boundaries.
