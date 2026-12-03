# Architecture — Governance-First AI Agent Pipeline

This harness is built around a governance layer that wraps every agent action. The core principle: no agent should be able to take an action that isn't explicitly permitted, logged, and scoped. The pipeline runs after governance, not alongside it.

---

## Pipeline Flow

```
poc/spec.md
     │
     ▼
┌─────────────┐
│ PlannerAgent│  reads spec → emits task_queue.json
└──────┬──────┘
       │ tasks[]
       ▼
┌─────────────────────────────────────────────┐
│  For each milestone → for each task:        │
│                                             │
│  ┌─────────────┐                            │
│  │  CodeAgent  │◄──────────────────────┐   │
│  │  (attempt 1)│  lint/type feedback   │   │
│  └──────┬──────┘                       │   │
│         │ CODE_COMPLETE                │   │
│         ▼                              │   │
│  ┌─────────────┐  failure → loop back ─┘   │
│  │  TestAgent  │                            │
│  └──────┬──────┘                            │
│         │ TESTS_PASSED                      │
│         ▼                                   │
│  ┌──────────────┐                           │
│  │ReviewerAgent │                           │
│  └──────┬───────┘                           │
│         │ REVIEW_PASSED                     │
│         ▼                                   │
│  ┌──────────────┐                           │
│  │  HumanGate   │ PR Review                 │
│  │ APPROVE/REJ/ │                           │
│  │ MODIFY/STOP  │                           │
│  └──────┬───────┘                           │
│         │ APPROVE → task DONE               │
└─────────┼─────────────────────────────────-─┘
          │ milestone complete
          ▼
   ┌──────────────┐
   │  HumanGate   │ Milestone Review
   │ APPROVE/STOP │
   └──────────────┘
```

---

## 7 Governance Components

### 1. Scoped Agent Identities / RBAC
**Status:** ✅ Complete
**Files:** `governance/rbac.py`, `governance/identity.py`, `rbac_config.json`
**Enforces:** Every agent has a fixed set of `permitted_actions` and `forbidden_actions`. `check_permission()` is called before every agent action. Denials are audited.
**Failure scenario:** A malformed or incomplete `governance/rbac_config.json` is rejected at startup by config validation instead of failing silently.

### 2. Immutable Audit Log
**Status:** ✅ Hash-chained, with documented limits
**Files:** `governance/audit.py`, `state/audit_log.json`
**Enforces:** Every agent action is logged with UUID, UTC timestamp, agent_id, action_type, resource, outcome. Each event stores `prev_hash` and `hash` (SHA-256 over its canonical JSON), chained from `GENESIS_HASH`; `verify_chain()` reports breaks. Writes happen under an OS file lock (`<log>.lock`) and are atomic (temp file, fsync, `os.replace`).
**Limits:** The log is a single JSON file, so it is tamper-evident, not tamper-proof. A sidecar head hash detects tail truncation (once the code agent adds it); a full rewrite that recomputes every hash cannot be detected without an external anchor (WORM storage, signed checkpoints, remote log). Not SOC 2 immutable.
**Failure scenario:** An attacker with write access rewrites and re-hashes the whole file; the chain still verifies.

### 3. Scope Enforcer
**Status:** ✅ Wired
**Files:** `guardrails/scope_enforcer.py`, `tools/file_writer.py`
**Enforces:** `enforce_write_scope()` validates that a target path resolves inside the allowed directory (path-aware, so `poc/project2` is rejected). `tools/file_writer.py` calls it (`_checked_target`) for every model-supplied path before writing; violations raise `ScopeViolation`. `enforce_read_scope()` does the same for reads.
**Failure scenario:** A hallucinated path like `../../.env` or `../governance/rbac.py` raises `ScopeViolation` and nothing is written. The guard is a Python check, not an OS sandbox.

### 4. Failure Tracker
**Status:** ✅ Complete
**Files:** `guardrails/failure_tracker.py`
**Enforces:** Per-task counters (`attempts`, `test_attempts`, `review_attempts`) are incremented on each failure and bounded by `max_attempts` (default 3, `HARNESS_MAX_ATTEMPTS`). `task.failure_log` accumulates structured entries. `EscalationTriggered` is raised at the limit and routes to `human_gate.escalation_review()`. A human decision grants a fresh budget.
**Failure scenario:** Repeated identical failures exhaust the budget and escalate; they never loop unbounded.

### 5. Feedback Loops
**Status:** ✅ Complete
**Files:** `agents/code_agent.py`, `agents/test_agent.py`, `orchestrator/pipeline.py`
**Enforces:** Lint (ruff), type (mypy) and pytest failures are recorded and injected into the CodeAgent's next prompt (`<error_feedback>`, `<prior_failures>`), as are reviewer/human notes (`<human_notes>`). Errors are categorised (`agents/errors.py`) and routed by `Pipeline._route_error`: retryable errors retry within budget, others escalate.
**Failure scenario:** The agent keeps producing failing code; the budget is exhausted and the task escalates to a human rather than looping.

### 6. State Management
**Status:** ✅ Complete
**Files:** `orchestrator/session_manager.py`, `orchestrator/task_queue.py`
**Enforces:** `session.json` stores resume pointer and milestone states. `task_queue.json` stores full task state. `pipeline.run(resume=True)` reloads both and skips completed milestones. `--resume` flag in `main.py`.
**Failure scenario:** Corrupted `session.json` raises unhandled `JSONDecodeError` on `--resume`. No integrity check, no recovery path.

### 7. Human Gate
**Status:** ✅ Complete
**Files:** `agents/human_gate.py`, `orchestrator/pipeline.py`
**Enforces:** Three gate types (pr_review, milestone_review, escalation_review) with APPROVE/REJECT/MODIFY/STOP decisions. All decisions logged. STOP saves state for resume.
**Gap:** Blocks on `input()` — pipeline hangs in CI. No `HARNESS_AUTO_APPROVE` env flag.
**Failure scenario:** Any automated or CI environment where stdin is not a TTY causes the pipeline to hang indefinitely with no timeout.

---

## Key Design Decisions

**Why RBAC is config-driven, not code-level decorators:** Config files can be audited, diffed, and validated by a separate script (`.github/scripts/validate_rbac.py`) without running Python. A decorator requires running the code to inspect permissions.

**Why audit is a JSON file (not a database):** Simplicity for a POC. It is hash-chained (`verify_chain()`), written atomically under an OS file lock, and never edited by agents.

**Why scope enforcer is a Python guardrail, not an OS sandbox:** An OS-level sandbox (Docker, seccomp) would isolate the entire process. A Python guardrail can be inspected, tested, and selectively applied per-agent. The tradeoff is that it must be wired into every write path (done in `tools/file_writer.py`).

**Why one session/task JSON file per pipeline run:** Enables `--resume` without a database dependency. The files are human-readable for debugging and are written atomically. The tradeoff is no concurrent pipeline runs.
