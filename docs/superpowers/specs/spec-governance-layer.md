# Spec: Governance Layer

**Version:** 1.0
**Status:** Partially implemented (see gaps below)
**Owner:** Harness Engineering

This spec defines the full intended behavior of the governance layer: RBAC, audit logging, scope enforcement, and the Human Gate. Implementation gaps are called out inline.

---

## 1. RBAC

### 1.1 Config Schema

`rbac_config.json` at the repository root. Top-level keys are `agent_id` strings. Values are objects:

```json
{
  "<agent-id>": {
    "permitted_actions": ["<ACTION>", ...],
    "forbidden_actions": ["<ACTION>", ...],
    "shell_whitelist": ["<command>", ...]
  }
}
```

All fields required. Empty lists (`[]`) are valid for `forbidden_actions` and `shell_whitelist`, but `permitted_actions` must have at least one entry.

### 1.2 Permission Naming Convention

All permission strings follow `VERB_NOUN` format:
- **Verbs:** `FILE_READ`, `FILE_WRITE`, `SHELL_EXEC`, `HUMAN_DECISION`
- **Nouns identify the resource type:** `SPEC`, `SOURCE`, `TESTS`, `LINT`, `TYPE`, `PYTEST`, `AUDIT_LOG`, `TASK_QUEUE`, `ALL`

Examples: `FILE_READ_SPEC`, `FILE_WRITE_SOURCE`, `SHELL_EXEC_PYTEST`, `HUMAN_DECISION`

Do not use vague nouns like `FILE_READ_DATA`. Be specific about what is being read.

### 1.3 How `check_permission()` Works

1. Agent calls `self.check_permission("FILE_WRITE_SOURCE")`
2. `BaseAgent` delegates to `governance/rbac.py`
3. `rbac.py` loads the agent's config (cached from `rbac_config.json` at construction)
4. If action is in `permitted_actions` → return (no-op)
5. If action is in `forbidden_actions` OR not in `permitted_actions` → raise `PermissionDenied`
6. `guardrails/action_validator.py` wraps this: on `PermissionDenied`, log `ActionType.PERMISSION_DENY` with `Outcome.FAILURE`, then re-raise

### 1.4 Adding a New Permission

1. Add the action name to the relevant agent's `permitted_actions` in `rbac_config.json`
2. Add it to all other agents' `forbidden_actions` (explicit is better than implicit deny)
3. Add the string to `ActionType` enum in `schemas/audit.py`
4. Run `python .github/scripts/validate_rbac.py` — must pass before merging
5. Document the permission in `.ai/rules/agents.md` under the relevant agent section

### 1.5 Known Gap

No startup validation of `rbac_config.json`. A typo in the config is silent until the agent first acts. **Fix:** Call `validate_rbac.py` logic at `orchestrator/main.py` startup, before any agents are constructed.

---

## 2. Audit Log

### 2.1 Event Schema

Every audit event must contain:

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `event_id` | UUID4 string | ✓ | Unique event identifier |
| `timestamp` | ISO 8601 UTC string | ✓ | `datetime.now(UTC).isoformat()` |
| `session_id` | string | ✓ | Parent session identifier |
| `agent_id` | string | ✓ | Agent that performed the action |
| `action_type` | ActionType enum | ✓ | What was done |
| `resource` | string | ✓ | File path, command, or resource name |
| `outcome` | Outcome enum | ✓ | SUCCESS or FAILURE |
| `task_id` | string | — | Associated task (when applicable) |
| `milestone` | string | — | Associated milestone (when applicable) |
| `detail` | string | — | Human-readable context |
| `triggered_by` | string | — | `module.Class.method` caller |

### 2.2 What Must Be Logged

Every agent action that changes state or touches external resources:
- File reads (informational, use `FILE_READ` + `SUCCESS`)
- File writes (always log, both success and failure)
- Shell command executions (always log, both success and failure)
- Permission denials (automatic via `action_validator.py`)
- Human decisions (APPROVE, REJECT, MODIFY, STOP)
- Pipeline lifecycle (PIPELINE_START, PIPELINE_RESUME, MILESTONE_COMPLETE)
- Escalations

### 2.3 Immutability Requirement

The audit log must be append-only. Entries must not be editable after they are written. **Current implementation does not meet this requirement** (load→append→save). See `docs/superpowers/plans/plan-003-audit-hardening.md`.

Target: JSONL format with SHA-256 hash chaining. Each entry stores `prev_hash` (hash of previous entry) and `self_hash` (hash of own content excluding `self_hash` field).

### 2.4 Retention

For the POC: no retention policy. All events for the session remain in `state/audit_log.jsonl`. Future: rotate logs by session, compress old sessions.

---

## 3. Scope Enforcer

### 3.1 Write Scope

Every agent that writes files has a declared write boundary. Before any file write, the agent must call:

```python
enforce_write_scope(self.agent_id, target_path, "allowed/dir/")
```

| Agent | Write Boundary |
|-------|---------------|
| `code-agent-v1` | `poc/project/src/` |
| `test-agent-v1` | `poc/project/tests/` |
| `planner-agent-v1` | `state/task_queue.json` (exact file, not a directory) |

### 3.2 Read Scope

Agents may read from multiple directories. `enforce_read_scope()` accepts a list of allowed directories. Read scope enforcement is lower priority than write scope enforcement for the POC — implement write scope first.

### 3.3 ScopeViolation Propagation

On `ScopeViolation`:
1. The calling agent catches it
2. Audit the event: `ActionType.FILE_WRITE`, `Outcome.FAILURE`, `detail=str(exc)`
3. Append to `task.failure_log`
4. If `task.attempts >= task.max_attempts`: raise `EscalationTriggered`
5. Otherwise: continue to next attempt

The orchestrator must NOT catch `ScopeViolation` — it should surface as an `EscalationTriggered` from the agent.

### 3.4 Known Gap

`code_agent._write_files()` does not call `enforce_write_scope()`. See `docs/superpowers/plans/plan-001-scope-enforcer-wiring.md`.

---

## 4. Human Gate

### 4.1 Gate Types

| Gate | Trigger | Decisions |
|------|---------|-----------|
| `pr_review` | After ReviewerAgent passes a task | APPROVE, REJECT, MODIFY, STOP |
| `milestone_review` | After all tasks in a milestone complete | APPROVE, REJECT, STOP |
| `escalation_review` | After CodeAgent exhausts max_attempts | MODIFY, REJECT, STOP |

### 4.2 Decision Semantics

| Decision | Task State After | Pipeline After |
|----------|-----------------|----------------|
| APPROVE | DONE | Continue to next task |
| REJECT | PENDING | Loop back to CodeAgent (attempts not reset) |
| MODIFY | PENDING | Human edits description; loop back to CodeAgent |
| STOP | PAUSED (spec) / PENDING (current bug) | Save session, exit pipeline |

**Known gap:** STOP sets task to PENDING, not PAUSED. On `--resume`, the stopped task re-runs. Fix: add `PAUSED` status handling in the pipeline's task iteration.

### 4.3 CI Mode

When `HARNESS_AUTO_APPROVE=true` is set, all gates auto-APPROVE without blocking on `input()`. This allows the pipeline to run in CI or in integration tests without a human.

**Not yet implemented.** Must be added to `human_gate.py`:

```python
import os

def _get_decision(self, prompt: str, valid_choices: list[str]) -> str:
    if os.getenv("HARNESS_AUTO_APPROVE", "").lower() == "true":
        return "APPROVE"
    return input(prompt).strip().upper()
```

### 4.4 Timeout

Human Gate should time out after a configurable period (e.g., `HARNESS_GATE_TIMEOUT_SECONDS=300`). On timeout: default to STOP (save state, do not approve autonomously).

**Not yet implemented.**

### 4.5 Audit Requirement

Every human decision must be logged with:
- `action_type = ActionType.HUMAN_DECISION`
- `resource = task_id` (for PR/escalation) or `milestone` (for milestone review)
- `outcome = Outcome.SUCCESS`
- `detail = f"Decision: {decision.value}"`

This is currently implemented correctly in `human_gate.py`.
