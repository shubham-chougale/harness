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
4. Within a milestone: only processes tasks with status `PENDING` or `IN_PROGRESS`
5. Tasks with status `DONE` are skipped automatically by `next_pending_task()`

**What gets re-run on resume:** Any task that was `IN_PROGRESS` when the pipeline stopped (its state was not advanced to `DONE`).

---

## Active Bugs

### Bug 1 — Scope Enforcer Not Wired (crash risk)
`agents/code_agent.py._write_files()` calls `target.write_text()` without calling `enforce_write_scope()`. A hallucinated path escaping `poc/project/` writes with no error.
**Fix:** `docs/superpowers/plans/plan-001-scope-enforcer-wiring.md`

### Bug 2 — Test Failure Not Fed Back (silent retry loop)
`orchestrator/pipeline.py:106` catches `RuntimeError` from TestAgent with `continue`. The task loops back to CodeAgent with no error context. CodeAgent re-generates the same failing code.
```python
# current — line 106
except RuntimeError:
    log.warning("pipeline.test_failed", task_id=task.task_id)
    continue  # ← no error detail captured or passed back
```
**Fix:** `docs/superpowers/plans/plan-002-test-feedback-loop.md`

### Bug 3 — TestAgent Attempt Counter Not Incremented (infinite loop)
`agents/test_agent.py` does not call `task.attempts += 1` or `failure_tracker` on test failure. `EscalationTriggered` is imported but never raised from the test path. Test loops are unbounded.
**Fix:** Same plan as Bug 2.

---

## Pipeline Module Map

| Module | Responsibility |
|--------|---------------|
| `orchestrator/main.py` | CLI entry point, `--resume` flag, env loading |
| `orchestrator/pipeline.py` | Main loop: milestones → tasks → agent calls |
| `orchestrator/session_manager.py` | Create, load, save, advance session state |
| `orchestrator/task_queue.py` | Load, save, update tasks; query next pending |
