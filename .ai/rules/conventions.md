# Coding Conventions

All code in this repository must follow these conventions. They are enforced by ruff and mypy in CI and in the CodeAgent's retry loop.

---

## Python Version

**Python 3.12 only.** Use `from __future__ import annotations` at the top of every module for forward-reference support.

---

## Type Hints

Every function must have type hints on all parameters and the return value. No exceptions.

```python
# ✓ correct
def enforce_write_scope(agent_id: str, target_path: str | Path, allowed_dir: str) -> None: ...

# ✗ wrong — missing return type, untyped param
def enforce_write_scope(agent_id, target_path, allowed_dir): ...
```

Use `str | Path` unions (not `Union[str, Path]`). Use `list[str]` (not `List[str]`). Use `dict[str, Any]` (not `Dict`).

---

## Data Models

Use **Pydantic v2** for all data models. No `dataclasses` in `schemas/`. No `TypedDict` as a replacement for Pydantic.

```python
# ✓ correct
from pydantic import BaseModel, Field
class Task(BaseModel):
    task_id: str = Field(..., description="Unique task identifier")
    attempts: int = Field(default=0, ge=0)

# ✗ wrong — dataclass in schema module
from dataclasses import dataclass
@dataclass
class Task:
    task_id: str
```

---

## Logging

Use **structlog** for all logging. No `print()` in production code. Logging uses structlog/stdlib logging. Terminal UI in `agents/human_gate.py` and `orchestrator/pipeline.py` uses the Rich console (`console.print`), and `governance.audit.print_log` / `main()` write to stdout with `sys.stdout.write` for the `make audit` CLI display.

```python
# ✓ correct
import structlog
log = structlog.get_logger()
log.info("pipeline.start", session_id=session.session_id, project=project_name)
log.warning("pipeline.test_failed", task_id=task.task_id)

# ✗ wrong
print(f"Pipeline started: {session_id}")
```

Initialize structlog at startup in `orchestrator/main.py` with a JSON renderer and log level from config.

---

## Datetime

Use `datetime.now(UTC)` — **not** `datetime.utcnow()` (deprecated in Python 3.12).

```python
# ✓ correct
from datetime import datetime, UTC
timestamp = datetime.now(UTC).isoformat()

# ✗ wrong — deprecated
from datetime import datetime
timestamp = datetime.utcnow().isoformat()
```

All schemas already follow this; keep it that way.

---

## Shell Commands

Use **list-form subprocess** — never f-string shell commands.

```python
# ✓ correct
import subprocess
result = subprocess.run(
    ["ruff", "check", str(_PROJECT_DIR)],
    capture_output=True, text=True, cwd=str(_PROJECT_DIR)
)

# ✗ wrong — injection risk if _PROJECT_DIR contains spaces or special chars
result = subprocess.run(
    f"ruff check {_PROJECT_DIR}",
    shell=True, capture_output=True, text=True
)
```

---

## Agent Actions

Every agent action must follow this pattern:

```python
def run(self, task_id: str) -> None:
    # 1. Check permission first — before any I/O
    self.check_permission("FILE_WRITE_SOURCE")

    # 2. Do the work

    # 3. Audit every significant action
    self.audit(
        ActionType.FILE_WRITE,
        resource="poc/project/src/foo.py",
        outcome=Outcome.SUCCESS,
        task_id=task_id,
    )
```

Never skip `check_permission()`. Never skip `self.audit()` on a write or shell execution. The audit call must happen whether the action succeeds or fails — use `Outcome.FAILURE` on error.

---

## Function Size

Functions must be under 50 lines and have a single responsibility. If a method is approaching 50 lines, extract a private helper.

---

## File Organization

```
schemas/          — Pydantic models only, no logic
governance/       — RBAC, identity, audit
guardrails/       — scope_enforcer, failure_tracker, action_validator
agents/           — one file per agent + base_agent.py
orchestrator/     — pipeline, session_manager, task_queue, main
tools/            — filesystem, shell, anthropic_client
context/          — loader, spec_parser
poc/              — spec.md, project/ (generated code goes here)
state/            — runtime JSON state files
tests/            — mirrors source structure
```

---

## Imports

Use `from __future__ import annotations` as the first import in every file. Group imports: stdlib → third-party → local, separated by blank lines. No wildcard imports.

---

## Error Handling

Raise domain-specific exceptions (`ScopeViolation`, `EscalationTriggered`) rather than bare `RuntimeError` where the caller needs to distinguish error types. Document raised exceptions in the function that raises them, not in the caller.
