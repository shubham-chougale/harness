# Schemas — Pydantic Models Reference

All data models live in `schemas/`. Import from there; never redefine models in agent or orchestrator files.

---

## TaskStatus (Enum)

**File:** `schemas/task.py`

```python
class TaskStatus(str, Enum):
    PENDING       = "pending"
    IN_PROGRESS   = "in_progress"
    CODE_COMPLETE = "code_complete"
    TESTS_PASSED  = "tests_passed"
    REVIEW_PASSED = "review_passed"
    DONE          = "done"
    ESCALATED     = "escalated"
    PAUSED        = "paused"      # intended for STOP decision; not yet used
```

Valid transitions: see `orchestrator.md` task lifecycle diagram.

---

## Task

**File:** `schemas/task.py`

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `task_id` | `str` | required | Unique ID, format `task_001` |
| `title` | `str` | required | Short title for display |
| `description` | `str` | required | Full task description for CodeAgent prompt |
| `acceptance_criteria` | `list[str]` | required | Criteria list injected into CodeAgent and ReviewerAgent prompts |
| `milestone` | `str` | required | Parent milestone name |
| `dependencies` | `list[str]` | `[]` | task_ids this task depends on (enforced: `orchestrator/task_queue.py` only runs a task once its dependencies are done; `schemas/outputs.py` rejects unknown ids, self-dependencies and cycles in planner output) |
| `status` | `TaskStatus` | `PENDING` | Current lifecycle state |
| `attempts` | `int` | `0` | Number of CodeAgent attempts |
| `max_attempts` | `int` | `3` | Escalation threshold |
| `failure_log` | `list[str]` | `[]` | Accumulated failure descriptions |
| `review_notes` | `dict \| None` | `None` | ReviewerAgent output: `{passed, issues, recommendations}` |
| `pr_approved` | `bool` | `False` | Set to True by HumanGate APPROVE |
| `created_at` | `str` | now(UTC) | ISO timestamp |
| `updated_at` | `str` | now(UTC) | Updated on every state change |

Timestamps default to timezone-aware `datetime.now(UTC)`. `test_output: str | None` holds the Test Agent's pytest output tail (legacy `review_notes["test_output"]` is migrated on load).

---

## MilestoneStatus (Enum)

**File:** `schemas/session.py`

```python
class MilestoneStatus(str, Enum):
    PENDING     = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETE    = "complete"
    STOPPED     = "stopped"
```

---

## MilestoneState

**File:** `schemas/session.py`

| Field | Type | Description |
|-------|------|-------------|
| `status` | `MilestoneStatus` | Current milestone state |
| `started_at` | `str \| None` | ISO timestamp when IN_PROGRESS |
| `completed_at` | `str \| None` | ISO timestamp when COMPLETE |

---

## Session

**File:** `schemas/session.py`

| Field | Type | Description |
|-------|------|-------------|
| `session_id` | `str` | Format: `session_YYYYMMDD_<8hex>` |
| `project_name` | `str` | Parsed from `poc/spec.md` |
| `milestones` | `dict[str, MilestoneState]` | Keyed by milestone name |
| `resume_from_task` | `str \| None` | task_id of last active task |
| `is_stopped` | `bool` | True if pipeline was stopped by human |
| `is_complete` | `bool` | True if all milestones are COMPLETE |
| `created_at` | `str` | ISO timestamp |
| `updated_at` | `str` | ISO timestamp |

---

## ActionType (Enum)

**File:** `schemas/audit.py`

```python
class ActionType(str, Enum):
    FILE_READ          = "FILE_READ"
    FILE_WRITE         = "FILE_WRITE"
    SHELL_EXEC         = "SHELL_EXEC"
    HUMAN_DECISION     = "HUMAN_DECISION"
    PIPELINE_START     = "PIPELINE_START"
    PIPELINE_RESUME    = "PIPELINE_RESUME"
    MILESTONE_COMPLETE = "MILESTONE_COMPLETE"
    PERMISSION_DENY    = "PERMISSION_DENY"
    ESCALATION         = "ESCALATION"
```

Extend this enum when adding a new loggable event type.

---

## Outcome (Enum)

**File:** `schemas/audit.py`

```python
class Outcome(str, Enum):
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"
    PENDING = "PENDING"
```

---

## AuditEvent

**File:** `schemas/audit.py`

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `event_id` | `str` | ✓ | UUID4 |
| `timestamp` | `str` | ✓ | ISO 8601 UTC |
| `session_id` | `str` | ✓ | Parent session |
| `agent_id` | `str` | ✓ | Agent that acted |
| `action_type` | `ActionType` | ✓ | What was done |
| `resource` | `str` | ✓ | File path, URL, or resource name |
| `outcome` | `Outcome` | ✓ | SUCCESS or FAILURE |
| `task_id` | `str \| None` | — | Associated task |
| `milestone` | `str \| None` | — | Associated milestone |
| `detail` | `str \| None` | — | Human-readable context |
| `triggered_by` | `str \| None` | — | Caller module.class.method |

---

## AgentConfig

**File:** `schemas/agent.py`

| Field | Type | Description |
|-------|------|-------------|
| `agent_id` | `str` | Must match key in `rbac_config.json` |
| `permitted_actions` | `list[str]` | Loaded from RBAC config |
| `forbidden_actions` | `list[str]` | Loaded from RBAC config |
| `shell_whitelist` | `list[str]` | Specific commands allowed (e.g. `["ruff", "mypy"]`) |

---

## TaskQueue

**File:** `schemas/task.py` (or `orchestrator/task_queue.py`)

| Field | Type | Description |
|-------|------|-------------|
| `session_id` | `str` | Parent session |
| `tasks` | `list[Task]` | All tasks for this session |
| `created_at` | `str` | ISO timestamp |
| `updated_at` | `str` | ISO timestamp |
