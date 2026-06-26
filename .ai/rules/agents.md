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
**Known gap:** No JSON parse retry. If the model returns malformed JSON, the run crashes immediately. Fix tracked in `docs/superpowers/plans/plan-002-test-feedback-loop.md`.

### Escalation Path
No direct escalation — a crash propagates to the orchestrator, which aborts the pipeline. Add JSON parse retry (up to `max_attempts`) before wiring escalation.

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

**Known gap:** `_write_files()` does not call `enforce_write_scope()`. Fix: `docs/superpowers/plans/plan-001-scope-enforcer-wiring.md`.

**Known gap:** Shell commands use f-string interpolation (`f"ruff check {_PROJECT_DIR}"`). Must be converted to list-form subprocess.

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
On pytest failure: raises `RuntimeError`. Pipeline catches it at `pipeline.py:106` and calls `continue`.

**Known gap:** pytest failure output is NOT passed back to CodeAgent. The agent retries writing the same code without seeing the test failure. Fix: `docs/superpowers/plans/plan-002-test-feedback-loop.md`.

**Known gap:** `task.attempts` is not incremented on test failures. `EscalationTriggered` is imported but unused. Test failures can loop indefinitely.

### Escalation Path
Not yet wired. Should: increment `task.attempts`, raise `EscalationTriggered` at `max_attempts`. Currently loops forever.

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
Single-pass — no retry loop. Sets `task.status = REVIEW_PASSED` or `REVIEW_FAILED`.

**Known gap:** `review_notes` is not validated against a Pydantic model before write.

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
- **STOP** — calls `session_manager.mark_stopped()`, saves state for `--resume`

### Known Gaps
- Blocks on `input()` with no timeout — pipeline hangs in CI
- No `HARNESS_AUTO_APPROVE=true` env flag for non-interactive runs
- REJECT: human notes are not appended to CodeAgent's next prompt
- STOP in `pr_review`: leaves task status as `PENDING` instead of `PAUSED`
