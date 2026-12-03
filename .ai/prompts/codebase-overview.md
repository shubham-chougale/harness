# Codebase Overview — Load This First

You are working inside `harness/` — a governance-first autonomous coding pipeline. Read this entire file before touching any code. It gives you the complete picture of what exists, what's broken, and what the conventions are.

---

## What This Project Is

A multi-agent pipeline that autonomously implements a software project from a spec file. The pipeline is unusual because governance runs first: every agent action is permission-checked, scoped, and audited before it executes. No agent can exceed its declared permissions. Human gates interrupt the pipeline at PR review and milestone review points.

The proof-of-concept project is a Freelance Rate Calculator defined in `poc/spec.md`.

---

## 5 Agents

| Agent ID | File | Role |
|----------|------|------|
| `planner-agent-v1` | `agents/planner_agent.py` | Reads spec → emits structured task list |
| `code-agent-v1` | `agents/code_agent.py` | Writes Python source, retries on lint/type errors |
| `test-agent-v1` | `agents/test_agent.py` | Writes pytest tests, runs them |
| `reviewer-agent-v1` | `agents/reviewer_agent.py` | Reviews source+tests against spec; read-only |
| `human-gate` | `agents/human_gate.py` | Rich terminal UI for APPROVE/REJECT/MODIFY/STOP |

All agents extend `agents/base_agent.py`, which provides `check_permission()`, `audit()`, `session_id`, and `agent_id`.

---

## 7 Governance Components

| # | Component | Status | Files |
|---|-----------|--------|-------|
| 1 | Scoped Agent Identities / RBAC | ✅ Complete | `governance/rbac.py`, `governance/rbac_config.json` |
| 2 | Immutable Audit Log | ✅ Hash-chained (tamper-evident, see limits) | `governance/audit.py` — locked, atomic, `verify_chain()` |
| 3 | Scope Enforcer | ✅ Wired | `guardrails/scope_enforcer.py` — called from `tools/file_writer.py` |
| 4 | Failure Tracker | ✅ Complete | `guardrails/failure_tracker.py` |
| 5 | Feedback Loops | ✅ Complete | lint, type and pytest failures fed back to CodeAgent |
| 6 | State Management | ✅ Complete | `orchestrator/session_manager.py` |
| 7 | Human Gate | ✅ Complete | `agents/human_gate.py` — no CI mode |

---

## Former Active Bugs (fixed in the 2026-12 hardening change set)

All three bugs below, plus the shell whitelist, resume of in-flight tasks, `human_notes` injection, malformed JSON handling, atomic state writes and hash-chained audit, are fixed. Kept for history.

### Bug 1: Scope Enforcer Dead Code
`agents/code_agent.py._write_files()` calls `target.write_text()` without calling `enforce_write_scope()`. A hallucinated path like `../../.env` would be written with no error.
- **Fix:** Add `enforce_write_scope(self.agent_id, file_spec["path"], "poc/project/")` before `target.write_text()` in `code_agent._write_files()`
- **Plan:** `docs/superpowers/plans/plan-001-scope-enforcer-wiring.md`

### Bug 2: Pytest Failure Not Fed Back to CodeAgent
`orchestrator/pipeline.py:106` catches `RuntimeError` from TestAgent with bare `continue`. CodeAgent retries without seeing why tests failed.
- **Fix:** Capture the error message, store it on `task.failure_log` or `task.last_error`, pass it as `error_feedback` when CodeAgent re-runs
- **Plan:** `docs/superpowers/plans/plan-002-test-feedback-loop.md`

### Bug 3: TestAgent Attempt Counter Not Incremented
`task.attempts` is not incremented on test failure. `EscalationTriggered` is imported in `test_agent.py` but never raised. Test failures loop forever.
- **Fix:** Same plan as Bug 2

---

## File Structure

```
harness/
├── .ai/
│   ├── rules/          ← rules for AI agents (you are reading this)
│   └── prompts/        ← prompt templates
├── .github/
│   ├── scripts/        ← validate_rbac.py
│   └── workflows/      ← ci.yaml, rbac-validate.yaml
├── agents/             ← 5 agent implementations
├── context/            ← spec parser, context loader
├── docs/
│   ├── ARCHITECTURE.md
│   ├── CONTEXT.md      ← living status doc (check this every session)
│   ├── DOC-BOT.md
│   ├── migrations/     ← design decisions log
│   └── superpowers/
│       ├── plans/      ← fix plans with problem/risk/solution
│       └── specs/      ← formal specs for components
├── governance/         ← rbac, identity, audit
├── guardrails/         ← scope_enforcer, failure_tracker, action_validator
├── orchestrator/       ← pipeline, session_manager, task_queue, main
├── poc/
│   ├── spec.md         ← the project being built
│   └── project/        ← generated code goes here
├── schemas/            ← Pydantic models only
├── state/              ← runtime JSON (session.json, task_queue.json, audit_log.json)
├── tests/              ← mirrors source structure
├── tools/              ← filesystem, shell, anthropic_client
├── AGENTS.md           ← injected into every agent session
└── pyproject.toml
```

---

## Tech Stack

- **Python 3.12** with strict type hints everywhere
- **Pydantic v2** for all data models (schemas/ only)
- **structlog** for all logging (no print(); the Rich console is used for Human Gate / pipeline terminal UI, and `governance.audit.print_log` writes to stdout via `sys.stdout.write` for `make audit`)
- **Rich** for Human Gate terminal UI
- **`claude` CLI** for LLM calls (`tools/anthropic_client.py` wraps the CLI; there is no Anthropic SDK dependency)
- **ruff** for linting, **mypy** for type checking
- **pytest** for tests
- **uv** for dependency management

---

## Coding Conventions (Critical)

- `datetime.now(UTC)` not `datetime.utcnow()`
- List-form subprocess, never `f"ruff check {path}"` — injection risk
- Every agent action: `self.check_permission()` first, `self.audit()` after
- `enforce_write_scope()` before any file write in any agent
- Functions under 50 lines, single responsibility
- No `print()` — use `log.info()` from structlog

---

## How to Run

```bash
# First run
uv run python -m orchestrator.main

# Resume after stop
uv run python -m orchestrator.main --resume

# Tests
uv run pytest tests/ -v

# Lint
uv run ruff check .
uv run mypy .
```

The harness needs the `claude` CLI installed and authenticated. It needs no `ANTHROPIC_API_KEY` and does not read one.
