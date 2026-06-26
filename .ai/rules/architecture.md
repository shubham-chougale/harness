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
**Failure scenario:** If `rbac_config.json` contains a typo or missing agent entry, the error is silent at startup — the agent either gets no permissions (blocks immediately) or inherits a stale config.

### 2. Immutable Audit Log
**Status:** ⚠️ Partial
**Files:** `governance/audit.py`, `state/audit_log.json`
**Enforces:** Every agent action is logged with UUID, UTC timestamp, agent_id, action_type, resource, outcome. `BaseAgent.audit()` makes logging trivial.
**Gap:** Log uses load→append→save. A compromised process can rewrite history. No hash-chaining. Not SOC 2 immutable.
**Failure scenario:** Concurrent pipeline runs corrupt `audit_log.json` (no file locking). A process crash mid-write truncates the log.

### 3. Scope Enforcer
**Status:** ⚠️ Partial — logic implemented, not wired
**Files:** `guardrails/scope_enforcer.py`
**Enforces:** `enforce_write_scope()` validates that a target path resolves inside the allowed directory before any write. `enforce_read_scope()` does the same for reads.
**Gap:** `CodeAgent._write_files()` calls `target.write_text()` directly — `enforce_write_scope()` is never called. The guardrail is dead code.
**Failure scenario:** A hallucinated path like `../../.env` or `../governance/rbac.py` is written without any error. No detection, no audit.

### 4. Failure Tracker
**Status:** ✅ Complete
**Files:** `guardrails/failure_tracker.py`
**Enforces:** `task.attempts` incremented on each failure. `task.failure_log` accumulates structured failure entries. `EscalationTriggered` raised at `max_attempts` (default: 3). Escalation routes to `human_gate.escalation_review()`.
**Failure scenario:** TestAgent failures bypass the tracker entirely — `task.attempts` is not incremented on pytest failure. Test loop is unbounded.

### 5. Feedback Loops
**Status:** ⚠️ Partial
**Files:** `agents/code_agent.py`, `orchestrator/pipeline.py`
**Enforces:** Lint (ruff) and type check (mypy) errors are injected into the CodeAgent's next prompt as `<error_feedback>`. Pipeline loops PENDING tasks back through the full Code→Test→Review chain on rejection.
**Gap:** pytest failure output is caught at `pipeline.py:106` with bare `continue`. No error detail is passed back to CodeAgent. The agent re-generates the same code because it never sees why tests failed.
**Failure scenario:** Infinite retry loop where CodeAgent writes passing-lint but failing-test code, TestAgent fails silently, pipeline loops back, CodeAgent writes identical code again.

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

**Why audit is append-only JSON (not a database):** Simplicity for a POC. The structure is correct; the append-only guarantee needs hardening to JSONL with hash-chaining (see `docs/superpowers/plans/plan-003-audit-hardening.md`).

**Why scope enforcer is a Python guardrail, not an OS sandbox:** An OS-level sandbox (Docker, seccomp) would isolate the entire process. A Python guardrail can be inspected, tested, and selectively applied per-agent. The tradeoff is that it requires wiring — which is currently missing.

**Why one session/task JSON file per pipeline run:** Enables `--resume` without a database dependency. The files are human-readable for debugging. The tradeoff is no concurrent access and no atomic writes.
