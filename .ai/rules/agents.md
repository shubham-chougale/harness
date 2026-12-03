# Agent Reference

Five agents are registered in this harness. Each has a fixed identity, scoped permissions, and a defined escalation path. No agent may act outside its RBAC config.

---

## planner-agent-v1

**File:** `agents/planner_agent.py`
**Role:** Reads the project spec and emits a structured task list into `task_queue.json`.

### RBAC
| Type | Permissions |
|------|-------------|
| Permitted | `FILE_READ_SPEC`, `FILE_WRITE_TASK_QUEUE` |
| Forbidden | All shell commands, all source writes, all audit reads |

### Reads
- `poc/spec.md` — project specification
- `AGENTS.md` — injected as `<agents_context>` in every prompt
- `context/` — loaded via `context.loader.load_context()`

### Writes
- `state/task_queue.json` — structured task list with `task_id`, `title`, `description`, `acceptance_criteria`, `milestone`, `dependencies`

### Retry Behavior
Malformed or schema-invalid output is re-prompted with `<error_feedback>` up to `HARNESS_MAX_ATTEMPTS` (`agents.retry.call_with_retry`).

### Escalation Path
When retries are exhausted a non-retryable `HarnessError` is raised; the pipeline marks the session `escalated` instead of crashing.

---

## code-agent-v1

**File:** `agents/code_agent.py`
**Role:** Writes Python source files for a given task, retries on lint/type failures, escalates to Human Gate at attempt 3.

### RBAC
| Type | Permissions |
|------|-------------|
| Permitted | `FILE_WRITE_SOURCE`, `SHELL_EXEC_LINT`, `SHELL_EXEC_TYPE` |
| Forbidden | `SHELL_EXEC_PYTEST`, `FILE_WRITE_TESTS`, `FILE_READ_AUDIT_LOG`, `HUMAN_DECISION` |

### Reads
- `poc/spec.md` — via `load_context()`
- `AGENTS.md` — injected as `<agents_context>`
- `task.failure_log` — previous attempt errors injected as `<error_feedback>`

### Writes
- `poc/project/src/**/*.py` — source files only, relative to `poc/project/`

### Retry Behavior
Loop of up to `task.max_attempts` (default: 3):
1. Call LLM → parse JSON → write files
2. Run `ruff check .` — if non-zero, inject lint output into next prompt
3. Run `mypy src/ --ignore-missing-imports` — if non-zero, inject type output
4. If both pass → `TaskStatus.CODE_COMPLETE`, return
5. On JSON parse error → append to `task.failure_log`, continue

Writes go through `tools.file_writer.write_files_with_scope()` (RBAC action + scope check + audit).

Shell commands run via `tools.shell.run_command` as an argv list with `shell=False`, using `cwd=` instead of path arguments.

### Escalation Path
After `max_attempts` failures: set `task.status = ESCALATED`, raise `EscalationTriggered`. Pipeline calls `human_gate.escalation_review(task_id)`.

---

## test-agent-v1

**File:** `agents/test_agent.py`
**Role:** Writes pytest test files for the implemented task, runs them, loops back to CodeAgent on failure.

### RBAC
| Type | Permissions |
|------|-------------|
| Permitted | `FILE_WRITE_TESTS`, `SHELL_EXEC_PYTEST` |
| Forbidden | `FILE_WRITE_SOURCE`, `SHELL_EXEC_LINT`, `SHELL_EXEC_TYPE`, `HUMAN_DECISION` |

### Reads
- `poc/project/src/**/*.py` — implemented source to write tests against
- `task.description` and `task.acceptance_criteria` — to scope test coverage

### Writes
- `poc/project/tests/test_<module>.py` — one test file per task

### Retry Behavior
On pytest failure: increments `task.test_attempts`, appends to `failure_log`, and raises a `HarnessError(TEST_FAILURE)`; retryable while budget remains. pytest runs as `pytest tests -v --tb=short` with `cwd=poc/project`, so paths with spaces work.

Failure output is stored in `failure_log` and fed to the Code Agent as `<prior_failures>`. On success the pytest tail is stored in `task.test_output` for the Reviewer and the human gate.

### Escalation Path
At `max_attempts` test failures the task becomes `ESCALATED`, an `ESCALATION` audit event is written (`BaseAgent.escalate`) and the pipeline calls `human_gate.escalation_review()`.

---

## reviewer-agent-v1

**File:** `agents/reviewer_agent.py`
**Role:** Reads source, tests, spec, and audit log; emits structured `review_notes` JSON; cannot modify code or run shell.

### RBAC
| Type | Permissions |
|------|-------------|
| Permitted | `FILE_READ_SOURCE`, `FILE_READ_TESTS`, `FILE_READ_SPEC`, `FILE_READ_AUDIT_LOG` |
| Forbidden | `FILE_WRITE_SOURCE`, `FILE_WRITE_TESTS`, `SHELL_EXEC_LINT`, `SHELL_EXEC_PYTEST`, `HUMAN_DECISION` |

### Reads
- `poc/project/src/**/*.py` — source files
- `poc/project/tests/**/*.py` — test files
- `poc/spec.md` — original spec
- `AGENTS.md` — agent conventions
- `state/audit_log.json` — full audit trail for this task

### Writes
- `task.review_notes` — JSON with fields: `passed: bool`, `issues: list[str]`, `recommendations: list[str]`

### Retry Behavior
Sets `REVIEW_PASSED`, or counts a failed review in `review_attempts` and returns the task to `PENDING` (escalating at the budget).

Reviewer output is validated against `schemas.outputs.ReviewerOutput` before it is written.

### Escalation Path
`REVIEW_FAILED` → pipeline loops task back through CodeAgent. Does not count against `task.attempts`.

---

## human-gate

**File:** `agents/human_gate.py`
**Role:** Rich terminal UI for human decisions at PR review, milestone review, and escalation points. All decisions are audited.

### RBAC
| Type | Permissions |
|------|-------------|
| Permitted | `HUMAN_DECISION`, `FILE_READ_ALL` |
| Forbidden | All write and shell permissions |

### Gate Types

| Gate | Called When | Decisions Available |
|------|-------------|---------------------|
| `pr_review` | After Reviewer passes a task | APPROVE, REJECT, MODIFY, STOP |
| `milestone_review` | After all tasks in a milestone complete | APPROVE, REJECT, STOP |
| `escalation_review` | After CodeAgent exhausts `max_attempts` | MODIFY, REJECT, STOP |

### Decision Effects
- **APPROVE** — marks `pr_approved=True`, pipeline continues
- **REJECT** — task loops back to CodeAgent (attempts not reset)
- **MODIFY** — human edits task description inline, then loops back
- **STOP** — `session_manager.mark_stopped()` (paused) at PR/milestone review, `mark_escalated()` at an escalation review; state is saved for `--resume`

### Known Gaps
- Blocks on `input()` with no timeout — pipeline hangs in CI
- No `HARNESS_AUTO_APPROVE=true` env flag for non-interactive runs
- (fixed) REJECT human notes are now appended to CodeAgent's next prompt as `<human_notes>`
- STOP in `pr_review` keeps the task at review-passed, so `--resume` returns to the gate; STOP at an escalation review resets it to `PENDING`
