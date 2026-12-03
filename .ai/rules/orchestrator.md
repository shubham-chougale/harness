# Orchestrator — Pipeline Execution

The orchestrator coordinates agent execution, manages task and session state, and routes escalations to the Human Gate. Entry point: `orchestrator/main.py`.

---

## Session Lifecycle

```
uv run python -m orchestrator.main
    │
    ├── resume=False → SessionManager.create_new()
    │       creates session.json with new session_id, milestone list
    │       PlannerAgent.run() → writes task_queue.json
    │
    └── resume=True (--resume flag) → SessionManager.load()
            loads existing session.json
            skips milestones with status=COMPLETE
```

**Session state files:**
- `state/session.json` — session_id, project_name, milestone states, resume_from_task, stopped/completed flags
- `state/task_queue.json` — all tasks with full status and failure_log

---

## Task Lifecycle

```
PENDING
  │
  ▼ CodeAgent.run() starts
IN_PROGRESS
  │
  ├──► (lint/type fail, attempt < max) → IN_PROGRESS (next attempt)
  │
  ├──► (lint/type pass) → CODE_COMPLETE
  │         │
  │         ▼ TestAgent.run()
  │     TESTS_PASSED
  │         │
  │         ▼ ReviewerAgent.run()
  │     REVIEW_PASSED
  │         │
  │         ▼ HumanGate.pr_review()
  │         ├── APPROVE → DONE
  │         ├── REJECT  → PENDING (loops back to CodeAgent)
  │         └── MODIFY  → PENDING (description updated, loops back)
  │
  └──► (attempt >= max_attempts) → ESCALATED
            │
            ▼ HumanGate.escalation_review()
            ├── MODIFY  → PENDING (reset attempts, loops back)
            ├── REJECT  → ESCALATED (task abandoned)
            └── STOP    → pipeline halted, session saved
```

---

## Milestone Lifecycle

```
PENDING → IN_PROGRESS (first task starts)
       → COMPLETE (all tasks DONE, human approves milestone)
       → STOPPED (HumanGate returns STOP)
```

The pipeline iterates milestones in the order returned by `queue_manager.all_milestones()`. Within each milestone, tasks are processed in order from `queue_manager.next_pending_task(milestone=milestone)`.

---

## Resume Behavior

`pipeline.run(resume=True)`:
1. Loads `session.json` — gets `resume_from_task` pointer
2. Loads `task_queue.json` — gets all task states
3. For each milestone: if `session.milestones[milestone].status == COMPLETE`, skip
4. Within a milestone: `next_actionable_task()` resumes any non-terminal task at the step given by `resume_step()` (code, test, review, human_gate)
5. Tasks with status `DONE` or `APPROVED` count as complete for dependencies and milestones

**What gets re-run on resume:** any in-flight task, re-entering at the step matching its status (e.g. code-complete -> test, tests-passed -> review, review-passed -> human gate).

---

## Bug Status

The original bugs below were addressed in the 2026-12 hardening change set (verify against code; code is ground truth).

| Item | Status |
|------|--------|
| Bug 1 - scope enforcer not wired; prefix check let `project2` pass as `project` | Fixed in this change set: path-aware scope enforcement, wired into file writes |
| Bug 2 - test failure not fed back to CodeAgent | Fixed in this change set (see `plan-002`) |
| Bug 3 - unbounded Test/Review failure loops | Fixed in this change set: attempt counting and escalation, persisted across human rounds |
| Shell whitelist used `startswith` with `shell=True` | Fixed in this change set |
| `--resume` skipped in-flight tasks | Fixed in this change set |
| `human_notes` never injected into CodeAgent prompt | Fixed in this change set |
| Malformed Planner/Reviewer JSON crashed the run (`pipeline.fatal`) | Fixed in this change set: parse, validate, retry |
| State writes non-atomic | Fixed in this change set: temp file + rename, with lock |
| Audit log mutable | Fixed in this change set: hash-chained events (`governance.audit.verify_chain`) |

Still open (see `../demo/doc-harness/harness-gap-analysis.md`): milestone REJECT handling, `SessionStatus.FAILED`, human approval of a failed review, structured error types, and other P1/P2 items not listed above.

---

## Pipeline Module Map

| Module | Responsibility |
|--------|---------------|
| `orchestrator/main.py` | CLI entry point, `--resume` flag, env loading |
| `orchestrator/pipeline.py` | Main loop: milestones → tasks → agent calls |
| `orchestrator/session_manager.py` | Create, load, save, advance session state |
| `orchestrator/task_queue.py` | Load, save, update tasks; query next pending |
