# Plan 002: Fix Test Failure Feedback Loop

**Status:** NOT DONE
**Priority:** P0 — silent infinite retry loop
**Estimated effort:** 1–2 hours
**Files changed:** `orchestrator/pipeline.py`, `agents/test_agent.py`, `schemas/task.py`

---

## Problem

When the TestAgent runs pytest and tests fail, `pipeline.py:106` catches the `RuntimeError` with:

```python
except RuntimeError:
    log.warning("pipeline.test_failed", task_id=task.task_id)
    continue  # ← task status reset to PENDING, CodeAgent re-runs
```

Two bugs in this single `continue`:

1. **No error context passed back.** The pytest failure output is inside the `RuntimeError` message, but it is discarded. CodeAgent receives no `<error_feedback>` on the next attempt — it re-generates the same code with no information about why tests failed.

2. **`task.attempts` not incremented.** Test failures do not count toward the 3-attempt escalation limit. A task can loop through test failures indefinitely without ever reaching `EscalationTriggered`.

Additionally, `agents/test_agent.py` imports `EscalationTriggered` but never raises it — it's a dead import.

---

## Fix — Part 1: Capture and Store Test Failure in TestAgent

In `agents/test_agent.py`, when pytest fails, the `RuntimeError` should contain the failure output. Verify this is the case — the error message should include the pytest stdout/stderr.

If not, change TestAgent to raise with the output included:

```python
if exit_code != 0:
    error_message = f"pytest failed (exit {exit_code}):\n{stdout}\n{stderr}"
    raise RuntimeError(error_message)
```

Also increment `task.attempts` and raise `EscalationTriggered` at the limit:

```python
task.attempts += 1
self.queue_manager.update_task(task)

if task.attempts >= task.max_attempts:
    task.status = TaskStatus.ESCALATED
    self.queue_manager.update_task(task)
    raise EscalationTriggered(task.task_id, task.attempts)

raise RuntimeError(error_message)
```

---

## Fix — Part 2: Pass Failure Context to CodeAgent in Pipeline

In `orchestrator/pipeline.py`, change the except block at line 106:

```python
# BEFORE (current — broken)
except RuntimeError:
    log.warning("pipeline.test_failed", task_id=task.task_id)
    continue

# AFTER (fixed)
except RuntimeError as exc:
    test_failure_output = str(exc)
    log.warning("pipeline.test_failed", task_id=task.task_id, reason=test_failure_output[:200])

    # Store failure on task so CodeAgent can read it on next attempt
    queue = self.queue_manager.load()
    t = next(x for x in queue.tasks if x.task_id == task.task_id)
    t.failure_log.append(f"Test failure:\n{test_failure_output}")
    t.status = TaskStatus.PENDING
    self.queue_manager.update_task(t)
    continue
```

---

## Fix — Part 3: CodeAgent Reads Test Failures in Prompt

`code_agent._build_prompt()` already injects `error_feedback`. Since test failure output is now stored in `task.failure_log`, it will be included in the next attempt's prompt if `_build_prompt` reads from `failure_log`.

Check whether `_build_prompt` reads `task.failure_log` or only `error_feedback` passed as argument. If only the argument:

Option A — Pass the last failure from failure_log as error_feedback in the pipeline:
```python
# In pipeline.py, when calling code_agent.run():
# The CodeAgent reads task.failure_log internally in _build_prompt
```

Option B — Update `_build_prompt` to include the full `task.failure_log` in the prompt context, so every attempt has all prior failure context, not just the most recent.

**Recommended:** Option B. The agent should see the full history, not just the last error.

---

## Optional: Add `last_error` Field to Task Schema

If you want a cleaner API than reading `failure_log[-1]`:

```python
# In schemas/task.py, add to Task model:
last_error: str | None = Field(default=None, description="Most recent failure output")
```

Then in TestAgent: `task.last_error = test_failure_output`
And in CodeAgent `_build_prompt`: read `task.last_error` as the primary error_feedback.

This separates the structured failure log (all entries) from the current retry context (just the last error).

---

## Tests to Add

```python
def test_test_failure_increments_attempts():
    """task.attempts must increment on pytest failure."""
    ...

def test_test_failure_stores_output_in_failure_log():
    """pytest output must appear in task.failure_log after failure."""
    ...

def test_pipeline_passes_test_failure_to_code_agent():
    """On test failure loop-back, CodeAgent must receive the pytest output."""
    # Mock CodeAgent to capture its prompt input
    # Run pipeline with a deliberately failing test
    # Assert the CodeAgent prompt contains the pytest failure output
    ...

def test_test_escalates_after_max_attempts():
    """TestAgent must raise EscalationTriggered after max_attempts test failures."""
    ...
```

---

## Verification

After implementing:
1. Create a task where the generated code will fail tests
2. Run the pipeline
3. Confirm `state/task_queue.json` shows `failure_log` growing with pytest output after each test loop
4. Confirm `task.attempts` increments on each test failure
5. Confirm the pipeline escalates to Human Gate after 3 test failures
6. Confirm CodeAgent on retry 2+ receives `<error_feedback>` containing the pytest output
