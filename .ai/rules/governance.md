# Governance Layer

The governance layer is the first thing that runs before any agent action. It has three components: RBAC (who can do what), Audit (what was done), and Scope Enforcement (where writes are allowed).

---

## RBAC

### Config Structure — `rbac_config.json`

```json
{
  "planner-agent-v1": {
    "permitted_actions": ["FILE_READ_SPEC", "FILE_WRITE_TASK_QUEUE"],
    "forbidden_actions": ["SHELL_EXEC_LINT", "SHELL_EXEC_PYTEST", "FILE_WRITE_SOURCE"],
    "shell_whitelist": []
  },
  "code-agent-v1": {
    "permitted_actions": ["FILE_WRITE_SOURCE", "SHELL_EXEC_LINT", "SHELL_EXEC_TYPE"],
    "forbidden_actions": ["SHELL_EXEC_PYTEST", "FILE_WRITE_TESTS", "FILE_READ_AUDIT_LOG"],
    "shell_whitelist": ["ruff", "mypy"]
  }
}
```

All action names follow `VERB_NOUN` format. Verbs: `FILE_READ`, `FILE_WRITE`, `SHELL_EXEC`, `HUMAN_DECISION`. Nouns identify the resource type: `SPEC`, `SOURCE`, `TESTS`, `LINT`, `PYTEST`, `AUDIT_LOG`, `TASK_QUEUE`.

### How `check_permission()` Works

`governance/rbac.py` loads the agent's config entry from `rbac_config.json` by `agent_id`. If the requested action is in `permitted_actions`, it returns. If it is in `forbidden_actions` or not in `permitted_actions`, it raises `PermissionDenied`.

`governance/identity.py` maps `agent_id` → config at agent construction time.

`guardrails/action_validator.py` wraps `check_permission()` and calls `log_event()` with `Outcome.FAILURE` on deny, so every denied action appears in the audit log.

### On Deny

1. `PermissionDenied` exception raised
2. Audit event logged: `outcome=FAILURE`, `detail="permission denied: <action>"`
3. Exception propagates to the orchestrator, which catches it and marks the task `ESCALATED`
4. Human Gate `escalation_review()` is called

### Adding a New Permission

1. Add the action name to `rbac_config.json` under the relevant agent's `permitted_actions`
2. Add it to all other agents' `forbidden_actions` if they should not have it
3. Run `.github/scripts/validate_rbac.py` to check for gaps
4. Add the permission string to the `ActionType` enum in `schemas/audit.py`

---

## Audit Log

### Event Schema

Every call to `log_event()` produces one entry:

```json
{
  "event_id": "uuid4",
  "timestamp": "2026-06-25T06:43:21.123456+00:00",
  "session_id": "session_20260625_c15cc246",
  "agent_id": "code-agent-v1",
  "action_type": "FILE_WRITE",
  "resource": "poc/project/src/calculator.py",
  "outcome": "SUCCESS",
  "task_id": "task_001",
  "milestone": "core-logic",
  "detail": "Code complete on attempt 1",
  "triggered_by": "agents.code_agent.CodeAgent._write_files"
}
```

### Required Fields

`event_id`, `timestamp`, `session_id`, `agent_id`, `action_type`, `resource`, `outcome` — always required. `task_id`, `milestone`, `detail`, `triggered_by` — optional but should be set when available.

### What Constitutes a Loggable Event

- Any file read or write by an agent
- Any shell command execution (success or failure)
- Any permission check that results in DENY
- Any human decision (APPROVE, REJECT, MODIFY, STOP)
- Pipeline lifecycle events: PIPELINE_START, PIPELINE_RESUME, MILESTONE_COMPLETE

### Current Immutability Gap

The log is written via `json.load()` → append → `json.dump()`. This is not append-only — the entire file is rewritten on each event. Fix: migrate to JSONL format. See `docs/superpowers/plans/plan-003-audit-hardening.md`.

---

## Scope Enforcer

### `enforce_write_scope()` Signature

```python
def enforce_write_scope(agent_id: str, target_path: str | Path, allowed_dir: str) -> None:
    """Raises ScopeViolation if target_path resolves outside allowed_dir."""
```

Resolves both paths to absolute using `Path.resolve()`, then checks that the target starts with the boundary. Raises `ScopeViolation` with a descriptive message if it doesn't.

### `enforce_read_scope()` Signature

```python
def enforce_read_scope(agent_id: str, target_path: str | Path, allowed_dirs: list[str]) -> None:
    """Raises ScopeViolation if target_path is outside all allowed_dirs."""
```

Takes a list of allowed directories (an agent may read from multiple roots).

### Where Scope Enforcement MUST Be Called

Before any `Path.write_text()`, `Path.write_bytes()`, `open(..., "w")`, or equivalent in any agent:

```python
# ✓ correct — always enforce before write
enforce_write_scope(self.agent_id, file_spec["path"], "poc/project/")
target.write_text(file_spec["content"], encoding="utf-8")

# ✗ wrong — current state of code_agent._write_files()
target.write_text(file_spec["content"], encoding="utf-8")  # no scope check
```

### Agents and Their Write Boundaries

| Agent | Write Boundary |
|-------|---------------|
| `code-agent-v1` | `poc/project/src/` |
| `test-agent-v1` | `poc/project/tests/` |
| `planner-agent-v1` | `state/task_queue.json` only |
| `reviewer-agent-v1` | No write access |
| `human-gate` | No write access |

### On ScopeViolation

`ScopeViolation` propagates to the calling agent's `run()` method. The agent must catch it, audit it as `Outcome.FAILURE`, and re-raise or mark the task `ESCALATED`. Currently no standardized catch — this needs a try/except in `BaseAgent` or in each agent's write path.
