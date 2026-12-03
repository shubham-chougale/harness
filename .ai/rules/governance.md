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

`governance/rbac.py` loads the agent's config entry from `rbac_config.json` by `agent_id`. If the requested action is in `permitted_actions`, it returns. If it is in `forbidden_actions` or not in `permitted_actions`, it raises `RBACViolation`.

`governance/identity.py` maps `agent_id` → config at agent construction time.

`governance.rbac.check_action()` / `check_permission()` write one `RBAC_DENIED` audit event (`outcome=DENIED`, with session and task context) on every denial. `guardrails/action_validator.validate_action()` wraps `check_permission(audit=False)`, logs exactly one `RBAC_DENIED` event itself, and raises `ValidationError`. Delete-type actions are denied for every agent.

### On Deny

1. `RBACViolation` (or `ValidationError` via `validate_action`) raised
2. Audit event logged: `action_type=RBAC_DENIED`, `outcome=DENIED`, `detail="<action>: <reason>"`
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

### Integrity: hash-chained, atomic, locked

`state/audit_log.json` is a single JSON document (`{"log_version", "events": [...]}`), not JSONL. Integrity comes from:

- **Hash chain** - each event stores `prev_hash` and `hash` (SHA-256 over its canonical JSON); the first event chains from `GENESIS_HASH`. `governance.audit.verify_chain()` reports any tampering.
- **Head sidecar** - every write also stores the latest hash atomically in `<log>.head`; `verify_chain()` flags a mismatch (tail truncation) or a missing sidecar on a chained log. A full rewrite that recomputes every hash and the sidecar needs an external anchor to detect.
- **Locked writes** - `log_event()` holds an OS advisory lock on `state/audit_log.json.lock` while it reads, appends and writes (30s timeout), so concurrent writers cannot lose events.
- **Atomic writes** - temp file in the same directory, `fsync`, then `os.replace`.
- **LLM calls** - `LLM_CALL` events carry `model`, `input_tokens`/`output_tokens` (when the CLI reports them) and `prompt_sha256`/`response_sha256` (`audit.sha256_hex`).

The path can be overridden with `HARNESS_AUDIT_LOG` (tests do this so they never touch the real log). Nothing may edit the log; the Claude Code PreToolUse hook blocks writes to it.

---

## Scope Enforcer

### `enforce_write_scope()` Signature

```python
def enforce_write_scope(agent_id: str, target_path: str | Path, allowed_dir: str) -> None:
    """Raises ScopeViolation if target_path resolves outside allowed_dir."""
```

Rejects any path containing a `..` component outright, then resolves both paths with `Path.resolve()` (following symlinks) and requires the target to be the boundary or `is_relative_to` it. Raises `ScopeViolation` otherwise.

### `enforce_read_scope()` Signature

```python
def enforce_read_scope(agent_id: str, target_path: str | Path, allowed_dirs: list[str]) -> None:
    """Raises ScopeViolation if target_path is outside all allowed_dirs."""
```

Takes a list of allowed directories (an agent may read from multiple roots).

### Where Scope Enforcement Is Called

`tools.file_writer.write_files_with_scope()` is the single write path for agent-generated files. For each file it rejects delete specs, optionally validates the RBAC action (`rbac_action=`, with `session_id=` for the audit event), calls `enforce_write_scope()`, audits the outcome, and only then writes.

### Agents and Their Write Boundaries

| Agent | Write Boundary |
|-------|---------------|
| `code-agent-v1` | `poc/project/` |
| `test-agent-v1` | `poc/project/tests/` |
| `planner-agent-v1` | `state/task_queue.json` only |
| `reviewer-agent-v1` | No write access |
| `human-gate` | No write access |

### On ScopeViolation

`write_files_with_scope()` audits the violation (`FILE_WRITE`, `Outcome.FAILURE`) and re-raises. The Code and Test agents catch it, record it in `failure_log` and count it against the attempt budget.
