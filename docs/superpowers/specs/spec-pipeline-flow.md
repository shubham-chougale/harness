# Spec: Pipeline Flow

**Version:** 1.0
**Status:** Mostly implemented (gaps noted inline)
**Owner:** Harness Engineering

This spec defines the complete intended behavior of the pipeline: task lifecycle, milestone lifecycle, resume, escalation, feedback loops, and CI mode.

---

## 1. Task Lifecycle

### 1.1 States

| State | Meaning |
|-------|---------|
| `PENDING` | Ready to be picked up by CodeAgent |
| `IN_PROGRESS` | CodeAgent is currently working on this task |
| `CODE_COMPLETE` | Ruff + mypy both pass; waiting for TestAgent |
| `TESTS_PASSED` | Pytest passes; waiting for ReviewerAgent |
| `REVIEW_PASSED` | Reviewer approved; waiting for Human Gate |
| `DONE` | Human Gate APPROVE; task complete |
| `ESCALATED` | CodeAgent exhausted max_attempts; at Human Gate escalation review |
| `PAUSED` | Human Gate STOP; pipeline paused for resume |

### 1.2 Transitions

```
PENDING
  │
  ▼ CodeAgent.run() picks up task
IN_PROGRESS (attempt=1)
  │
  ├── lint/type pass on attempt N ─────────────────► CODE_COMPLETE
  │                                                       │
  ├── lint/type fail, attempt < max ──────────────────────┤ loop back
  │   (error_feedback injected into next prompt)          │ to IN_PROGRESS
  │                                                       ▼
  └── attempt == max_attempts ──────────────────────► ESCALATED
                                                          │
                                                 HumanGate.escalation_review()
                                                          │
                                    ┌─────────────────────┤
                                    │                     │
                               MODIFY/STOP           REJECT
                               (re-queue or         (abandon
                               halt pipeline)        task)

CODE_COMPLETE
  │
  ▼ TestAgent.run()
  │
  ├── pytest pass ────────────────────────────────► TESTS_PASSED
  │
  └── pytest fail ────────────────────────────────► PENDING
      [SPEC: store failure in task.failure_log,           │
       increment task.attempts,                     loop back to
       raise EscalationTriggered at max]            CodeAgent
      [CURRENT BUG: bare continue, no feedback]

TESTS_PASSED
  │
  ▼ ReviewerAgent.run()
  │
  ├── review passed ──────────────────────────────► REVIEW_PASSED
  │
  └── review failed ──────────────────────────────► PENDING
      (loops back to CodeAgent; attempts not reset)

REVIEW_PASSED
  │
  ▼ HumanGate.pr_review()
  │
  ├── APPROVE ──────────────────────────────────── ► DONE
  ├── REJECT  ──────────────────────────────────── ► PENDING (loops back)
  ├── MODIFY  ──────────────────────────────────── ► PENDING (description updated)
  └── STOP    ──────────────────────────────────── ► PAUSED [spec] / PENDING [bug]
```

### 1.3 Attempt Counter Rules

The `task.attempts` counter must increment on:
- Every CodeAgent attempt (currently implemented ✅)
- Every TestAgent failure (currently NOT implemented ❌)

It must NOT increment on:
- ReviewerAgent failures (these are not retry-limited; reviewer re-runs until it passes)
- Human Gate REJECT/MODIFY (human decisions reset the loop, but attempts carry over)

When `task.attempts >= task.max_attempts`, the next failure must raise `EscalationTriggered` rather than attempting again.

---

## 2. Milestone Lifecycle

### 2.1 States

| State | Meaning |
|-------|---------|
| `PENDING` | Not yet started |
| `IN_PROGRESS` | First task in milestone has started |
| `COMPLETE` | All tasks DONE, Human Gate milestone review APPROVE |
| `STOPPED` | Human Gate STOP during milestone review |

### 2.2 Transitions

```
PENDING
  │
  ▼ Pipeline picks up first task in milestone
IN_PROGRESS
  │
  ▼ All tasks reach DONE
  HumanGate.milestone_review()
  │
  ├── APPROVE ──────────────────────────────────── ► COMPLETE
  └── STOP    ──────────────────────────────────── ► STOPPED
```

### 2.3 Milestone Ordering

Milestones are processed in the order returned by `TaskQueueManager.all_milestones()`, which reflects the order they appear in `task_queue.json`. The PlannerAgent controls this order by emitting tasks in milestone-grouped order.

---

## 3. Resume Semantics

### 3.1 What Gets Skipped

On `pipeline.run(resume=True)`:
- Milestones with `status == COMPLETE` are skipped entirely
- Tasks with `status == DONE` are skipped by `queue_manager.next_pending_task()`
- The session's `resume_from_task` pointer is logged but not used for skipping — task status is the authoritative skip signal

### 3.2 What Gets Re-run

- Any task with `status == IN_PROGRESS` when the pipeline stopped is treated as PENDING and re-run from the start of its attempt loop
- Any milestone with `status == IN_PROGRESS` re-runs from the next PENDING task

### 3.3 State Integrity on Resume

**Known gap:** No checksum on `session.json` or `task_queue.json`. A corrupted file raises `JSONDecodeError` with no recovery path. If this happens, delete state files and restart without `--resume`.

---

## 4. Escalation Semantics

### 4.1 What Triggers Escalation

`EscalationTriggered(task_id, attempt)` is raised by:
- `CodeAgent.run()` when `task.attempts >= task.max_attempts` after lint/type failure
- `CodeAgent.run()` when `task.attempts >= task.max_attempts` after JSON parse failure
- `TestAgent.run()` [spec; not yet implemented] when `task.attempts >= task.max_attempts` after test failure

### 4.2 What Human Gate Shows in Escalation Review

The escalation review presents:
- `task_id`, `title`, `description`
- Full `task.failure_log` — every failure message from every attempt
- `task.attempts` / `task.max_attempts`
- Decisions: MODIFY (reset attempts, update description, re-queue), REJECT (abandon task), STOP (save state, exit pipeline)

### 4.3 After Escalation Decision

| Decision | Task State | Pipeline |
|----------|-----------|---------|
| MODIFY | PENDING, attempts reset to 0 | CodeAgent re-runs |
| REJECT | ESCALATED (permanent) | Skip to next task |
| STOP | PAUSED | Save state, exit |

---

## 5. Feedback Loop Semantics

### 5.1 Lint/Type Feedback (Implemented ✅)

After `ruff check` or `mypy` failure:
```
error_output = (lint_out or lint_err).strip() + "\n" + (type_out or type_err).strip()
task.failure_log.append(f"Attempt {attempt}: lint={lint_code} type={type_code}\n{error_output}")
user_message = self._build_prompt(task, context, error_feedback=error_output)
```

The `<error_feedback>` block is injected into the next CodeAgent prompt. The agent sees exactly what ruff and mypy said.

### 5.2 Test Feedback (Spec — Not Yet Implemented ❌)

After `pytest` failure:
```
test_output = stdout + stderr from pytest
task.failure_log.append(f"Test failure on attempt {attempt}:\n{test_output}")
task.attempts += 1
```

The test failure output must be available as `error_feedback` when CodeAgent re-runs. The CodeAgent's `_build_prompt()` should include test failure in `<error_feedback>` alongside lint/type errors from the current attempt.

### 5.3 Review Feedback (Partial ✅)

ReviewerAgent sets `task.review_notes = {"passed": False, "issues": [...], "recommendations": [...]}`. This is stored on the task but is NOT currently passed back to CodeAgent as `<error_feedback>` when the task loops back after review failure. It should be.

### 5.4 Human REJECT Feedback (Not Yet Implemented ❌)

When Human Gate REJECT includes a reason, that reason must be appended to `task.failure_log` and passed as `error_feedback` on the next CodeAgent run. Currently the reason is discarded.

---

## 6. CI Mode

### 6.1 `HARNESS_AUTO_APPROVE` Environment Variable

When `HARNESS_AUTO_APPROVE=true`:
- All Human Gate decisions auto-approve without blocking on `input()`
- `pr_review` → APPROVE
- `milestone_review` → APPROVE
- `escalation_review` → REJECT (do not auto-approve escalated tasks; mark them abandoned and continue)

**Not yet implemented.** Must be added to `agents/human_gate.py`.

### 6.2 Use Cases

- Integration tests that run the full pipeline against a mock LLM
- CI validation that the pipeline completes without errors (not correctness testing)
- Demo runs that do not require a human at a keyboard

### 6.3 Scope

`HARNESS_AUTO_APPROVE` does not disable RBAC, audit logging, or scope enforcement. It only bypasses the `input()` prompt. All governance components continue to run.
