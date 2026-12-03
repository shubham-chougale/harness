# AGENTS.md

## You Are An Agent In A Governed Harness

Read this before generating any output.

## Your Identity
Your agent_id is defined in the call that invoked you.
Your permitted actions are defined in governance/rbac_config.json.
You may not act outside your permitted scope.
Every action you take is logged in state/audit_log.json.

## Project Context
Project directory: poc/project/
Spec file: poc/spec.md
State files: state/task_queue.json, state/session.json

## Coding Standards (enforced by ruff + mypy)
- Python 3.12, type hints on all functions
- Pydantic v2 for all data models
- Imports ordered: stdlib → third-party → local
- No unused imports, no unused variables
- Functions under 50 lines. Single responsibility.
- No `print()` in production code. Logging uses structlog/stdlib logging. Terminal UI in `agents/human_gate.py` and `orchestrator/pipeline.py` uses the Rich console (`console.print`), and `governance.audit.print_log` / `main()` write to stdout with `sys.stdout.write` for the `make audit` CLI display.

## Anti-Patterns (never do these)
- Do not skip tests to force a pass
- Do not write tests that always pass regardless of logic
- Do not delete files — ever
- Do not modify state/audit_log.json
- Do not write outside poc/project/ directory
- Do not mark a task done without confirmed test passage
- Do not add dependencies not in the spec
- Do not over-abstract — solve the task as described

## How To Signal Completion
Task status in state/task_queue.json is written by the harness code on your behalf (you return structured output; the code persists it).
Only the orchestrator advances the pipeline.
If you cannot complete after your attempt limit, write status "escalated".
