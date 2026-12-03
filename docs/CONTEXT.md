# Context — What's Done, What's Remaining

This is the living status document. Update it at the start and end of every session. It is the source of truth for what has been implemented, what is partial, what is broken, and what to do next.

Last updated: 2026-06-26 — Plan 001 COMPLETE + code review fixes applied

---

## ✅ Completed

### Governance Layer
- `governance/identity.py` — loads AgentConfig from `rbac_config.json` by agent_id
- `governance/rbac.py` — `check_permission()` enforces permitted/forbidden_actions, raises RBACViolation
- `governance/audit.py` — `log_event()` appends hash-chained JSON events to `state/audit_log.json` (locked, atomic)
- `rbac_config.json` — RBAC entries for all 5 agents with permitted, forbidden, shell_whitelist
- `guardrails/action_validator.py` — wraps check_permission + audits denials
- `guardrails/failure_tracker.py` — tracks attempts, appends failure_log, raises EscalationTriggered at max_attempts=3

### Schemas
- `schemas/task.py` — Task, TaskStatus, TaskQueue (Pydantic v2)
- `schemas/session.py` — Session, MilestoneState, MilestoneStatus
- `schemas/audit.py` — AuditEvent, ActionType, Outcome
- `schemas/agent.py` — AgentConfig

### Agents
- `agents/base_agent.py` — BaseAgent with check_permission(), audit(), session_id, agent_id
- `agents/planner_agent.py` — reads spec, calls LLM, parses task list, writes task_queue.json
- `agents/code_agent.py` — retry loop (up to 3), ruff+mypy feedback, EscalationTriggered on exhaustion
- `agents/test_agent.py` — writes pytest tests, runs pytest, loops back on failure
- `agents/reviewer_agent.py` — read-only review, emits review_notes JSON
- `agents/human_gate.py` — Rich UI, pr_review / milestone_review / escalation_review, all decisions audited

### Orchestrator
- `orchestrator/session_manager.py` — create/load/save/advance session state
- `orchestrator/task_queue.py` — load/save/update tasks, next_pending_task query
- `orchestrator/pipeline.py` — main milestone→task loop, all agent calls, escalation routing
- `orchestrator/main.py` — CLI entry point with --resume flag

### Context + POC
- `context/loader.py` — loads spec, AGENTS.md, and other context files
- `context/spec_parser.py` — parses project name and milestones from spec.md
- `AGENTS.md` — loaded into agent prompts by `context/loader.py`; for Claude Code sessions it is imported by `CLAUDE.md`. `.ai/rules/*` are NOT injected by AGENTS.md (see `.claude/rules/`)
- `poc/spec.md` — Freelance Rate Calculator specification

### Scope Enforcer (wired + code review fixes)
- `guardrails/scope_enforcer.py` — enforce_write_scope + enforce_read_scope fully implemented
- **NOW wired** — both `CodeAgent._write_files()` and `TestAgent._write_test_files()` call enforce_write_scope before writing
- Path traversal test added: `tests/test_guardrails.py::TestScopeEnforcer::test_path_traversal_attack_raises` ✅
- Attempts to escape `poc/project/` (e.g., `../../.env`) are caught and logged as FAILURE ✅
- **Code review fixes applied:**
  - CodeAgent: ScopeViolation now caught in run() with retry/escalation logic (matching JSON parse error pattern)
  - TestAgent: boundary corrected to `poc/project/tests` per plan spec
  - TestAgent: ScopeViolation + JSONDecodeError now caught and audited before propagating to pipeline

### Tests
- 65 tests passing (64 + 1 new path traversal test)
- lint: clean (ruff)
- type: passing (mypy)

---

## ⚠️ Partial — Implemented But Incomplete

### Feedback Loops
- Lint (ruff), type (mypy) and pytest failures are fed back to CodeAgent ✅
- Test failures increment `task.test_attempts` and escalate at `max_attempts` ✅

### Audit Log Immutability
- Events are logged correctly ✅
- Hash-chained (`prev_hash`/`hash`), `verify_chain()` ✅
- Locked (`<log>.lock`) and atomic (temp file + `os.replace`) writes ✅
- Limits: tamper-evident only. A sidecar head hash (`<log>.head`) detects tail truncation; a full recomputed rewrite is undetectable without external anchoring ⚠️

### Human Gate — CI Mode
- All gate types functional ✅
- Blocks on `input()` — no timeout, no HARNESS_AUTO_APPROVE ❌
- STOP leaves task as PENDING not PAUSED ❌
- REJECT/MODIFY human notes are passed to CodeAgent as `<human_notes>` ✅

---

## Former Active Bugs (fixed in the 2026-12 hardening change set)

Fixed in this change set: scope enforcer prefix bug and wiring, shell whitelist, unbounded Test/Review loops, resume of in-flight tasks, `human_notes` injection, malformed JSON handling, atomic state writes, hash-chained audit log. The entries below are kept for history. Code is ground truth.

### Bug 1: Scope Enforcer Dead Code
**File:** `agents/code_agent.py`, line ~129 (`_write_files`)
**Symptom:** A hallucinated path like `../../.env` would be written without any error or audit event
**Fix:** Add one line: `enforce_write_scope(self.agent_id, file_spec["path"], "poc/project/")` before `target.write_text()`
**Plan:** `docs/superpowers/plans/plan-001-scope-enforcer-wiring.md`
**Status:** FIXED

### Bug 2: Pytest Failure Not Fed Back to CodeAgent
**File:** `orchestrator/pipeline.py`, line 106
**Symptom:** CodeAgent retries without seeing test failure output → writes same broken code indefinitely
**Code:** `except RuntimeError: continue` (no error captured, no context passed)
**Fix:** Capture error message, store on `task.failure_log`, pass as `error_feedback` on CodeAgent re-run
**Plan:** `docs/superpowers/plans/plan-002-test-feedback-loop.md`
**Status:** FIXED

### Bug 3: TestAgent Attempt Counter Not Incremented
**File:** `agents/test_agent.py`
**Symptom (historical):** Test failures did not count toward max_attempts → test loop was unbounded
**Fix:** Increment `task.attempts` on failure, raise `EscalationTriggered` at max_attempts (same plan as Bug 2)
**Status:** FIXED

---

## 📋 Next Steps — Ordered by Priority

| # | Task | Files | Status |
|---|------|-------|--------|
| 1 | Wire scope_enforcer into code_agent._write_files() | `agents/code_agent.py` | ✅ Done |
| 2 | Wire scope_enforcer into test_agent write paths | `agents/test_agent.py` | ✅ Done |
| 3 | Pass pytest failure output back to CodeAgent | `orchestrator/pipeline.py:106` | ✅ Done |
| 4 | Increment task.attempts in TestAgent, raise EscalationTriggered | `agents/test_agent.py` | ✅ Done |
| 5 | Add JSON parse retry to PlannerAgent | `agents/planner_agent.py` | ✅ Done |
| 6 | Authenticate the `claude` CLI and run make run (Phase 6; no API key needed) | n/a | ⬜ Operator step |
| 7 | Fix datetime.utcnow() → datetime.now(UTC) in schemas | `schemas/*.py` | ✅ Done |
| 8 | Create core/config.py with pydantic-settings | `core/config.py` | ⬜ Not done |
| 9 | Add HARNESS_AUTO_APPROVE CI mode to HumanGate | `agents/human_gate.py` | ⬜ Not done |
| 10 | Migrate audit_log.json to append-only JSONL | `governance/audit.py` | ✅ Done |
| 11 | Fix shell f-string injection in CodeAgent | `agents/code_agent.py` | ✅ Done |
| 12 | Validate review_notes with Pydantic schema | `agents/reviewer_agent.py` | ✅ Done |

---

## Session Notes

Use this section to log what was done in each session and any decisions made.

### 2026-06-25
- Phase 1–5 completed: all schemas, governance, guardrails, 5 agents, orchestrator, context, POC spec
- First run attempted: blocked on LLM authentication (historical; calls now go through the `claude` CLI, no API key)
- 64/64 tests passing, lint clean, 74 deprecation warnings (datetime.utcnow)
- Identified 3 crash-risk bugs (scope enforcer, test feedback, attempt counter)
- Created full doc structure: .ai/rules, .ai/prompts, .github, docs/
