# medsguard-agent Specification

This document defines the core architecture, operational boundaries, and execution roadmap for the `medsguard-agent`.

## System Objective
The `medsguard-agent` is a localized medical assistant designed to coordinate user intent. It is planned to be a zero-ambient-authority system [TARGET - Task 4] that acts solely as an orchestrator [TARGET - Task 4] and does not possess direct execution authority or raw database modification access over patient data without invoking validated skill interfaces.

## Boundary Constraints
To ensure patient safety, reliability, and security, the agent operates under the following absolute constraints:
1. **No LLM-calculated Dosages or Logs**: Under no circumstances shall the Large Language Model (LLM) compute dosages, schedules, or directly write intake records to storage. All calculations and writes must be outsourced to deterministic, pre-verified external software systems.
2. **Dynamic Lazy-loading of Specialized Skills** [TARGET - implemented in later tasks]: Skills are loaded on-demand (lazy-loaded) based on semantic matching of user intent, minimizing the runtime footprint and context-window pollution.
3. **Semantic Response Gating** [TARGET - implemented in later tasks]: All outgoing responses must pass a safety evaluation filter to prevent the generation of unauthorized medical advice or speculative diagnostic statements.

## Trajectory Roadmap
The life-cycle of a user request follows a strict linear pipeline:
```
[Ingestion] -> [Intent Parsing] -> [Skill Resolution] -> [Policy Screen] -> [MCP Tool Execution] -> [Output Validation] -> [Response Mapping]
```

1. **Ingestion**: Raw query or event is received from the user interface.
2. **Intent Parsing**: The query is parsed into a structured representation of the user's goal.
3. **Skill Resolution**: The agent maps the intent to the correct isolated capability (e.g., `medication-tracker`).
4. **Policy Screen**: A deterministic policy checker verifies if the action violates any safety constraints.
5. **MCP Tool Execution** [TARGET]: The agent calls an external MCP tool via a structured JSON-RPC 2.0 channel to execute the command.
6. **Output Validation** [TARGET]: The execution result is validated against predefined schemas.
7. **Response Mapping**: The validated output is transformed into a standard UI format. (Note: "A2UI v0.9" terminology and features become accurate in Task 6).
