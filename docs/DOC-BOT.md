# Harness — What This Does

Read this file first if you are an AI agent or a new engineer opening this repository cold.

---

## One-Paragraph Summary

`harness/` is a governance-first autonomous coding pipeline. Given a plain-English spec (`poc/spec.md`), it runs five AI agents in sequence — Planner, Code, Test, Reviewer, Human Gate — to autonomously implement the specified project as production-quality Python. Every agent action is permission-checked against a per-agent RBAC config before execution, logged to an audit trail, and scoped to a declared directory. Human gates interrupt the pipeline at PR review and milestone review points, where a human can APPROVE, REJECT, MODIFY, or STOP. The pipeline can resume from any interruption point.

---

## How to Run

```bash
# First run
uv run python -m orchestrator.main

# Resume after STOP or interruption
uv run python -m orchestrator.main --resume

# Tests
uv run pytest tests/ -v

# Lint
uv run ruff check .

# RBAC config validation
python .github/scripts/validate_rbac.py
```

**Requires:** the `claude` CLI installed and authenticated (no `ANTHROPIC_API_KEY` is needed by the harness).

---

## The 5 Agents

| Agent | ID | What It Does |
|-------|----|-------------|
| Planner | `planner-agent-v1` | Reads `poc/spec.md`, calls LLM, emits structured task list to `state/task_queue.json` |
| Code | `code-agent-v1` | Writes Python source for each task. Retries up to 3x with ruff+mypy error feedback. Escalates to Human Gate on failure. |
| Test | `test-agent-v1` | Writes pytest test files, runs them, loops back to Code Agent on failure |
| Reviewer | `reviewer-agent-v1` | Read-only: reviews source + tests + spec, emits `review_notes` JSON. Cannot write or run shell. |
| Human Gate | `human-gate` | Rich terminal UI. APPROVE/REJECT/MODIFY/STOP at PR review, milestone review, and escalation points. All decisions audited. |

---

## The 7 Governance Components

| # | Component | Status | Notes |
|---|-----------|--------|-------|
| 1 | RBAC | ✅ | `governance/rbac_config.json` + `governance/rbac.py` |
| 2 | Audit Log | ✅ | Hash-chained, locked, atomic; tamper-evident only (see limits) |
| 3 | Scope Enforcer | ✅ | Wired into `tools/file_writer.py` |
| 4 | Failure Tracker | ✅ | Escalates at 3 attempts |
| 5 | Feedback Loops | ✅ | Lint, type and pytest failures fed back |
| 6 | State Management | ✅ | session.json + task_queue.json + --resume |
| 7 | Human Gate | ✅ | No CI mode yet (blocks on input()) |

---

## How RBAC Is Configured

`governance/rbac_config.json`. One entry per agent:

```json
"code-agent-v1": {
  "permitted_actions": ["FILE_WRITE_SOURCE", "SHELL_EXEC_LINT", "SHELL_EXEC_TYPE"],
  "forbidden_actions": ["SHELL_EXEC_PYTEST", "FILE_WRITE_TESTS", "HUMAN_DECISION"],
  "shell_whitelist": ["ruff", "mypy"]
}
```

To validate: `python .github/scripts/validate_rbac.py`

To add a permission: add the action name to `permitted_actions`, add it to all other agents' `forbidden_actions`, update `ActionType` enum in `schemas/audit.py`.

---

## How to Add a New Agent

1. Read `.ai/prompts/agent-design.md` — fill in the questionnaire and checklist
2. Create `agents/<name>_agent.py` extending `BaseAgent`
3. Add an entry to `governance/rbac_config.json`
4. Run `python .github/scripts/validate_rbac.py` — must pass
5. Wire the agent into `orchestrator/pipeline.py` at the correct sequence point
6. Add tests in `tests/test_<name>_agent.py`
7. Update `docs/CONTEXT.md` — add to Completed section

Every agent must:
- Call `self.check_permission()` before any action
- Call `self.audit()` on every write, shell exec, or decision
- Call `enforce_write_scope()` before any file write
- Use `task.attempts` + `EscalationTriggered` for retry logic

---

## Common Failure Modes

| Symptom | Cause | Fix |
|---------|-------|-----|
| LLM call fails on first run | `claude` CLI missing or not logged in | Install and authenticate the `claude` CLI |
| Pipeline loops forever without progress | Test failure not fed back to CodeAgent (Bug 2, fixed in 2026-12 change set; if seen, regression) | Check `pipeline.py` — see `docs/superpowers/plans/plan-002-test-feedback-loop.md` |
| Code written outside `poc/project/` | Scope enforcer bypassed (regression; it is wired in `tools/file_writer.py`) | Check `tools/file_writer.py::_checked_target` — see `plan-001` |
| `--resume` crashes with JSONDecodeError | Corrupted `state/session.json` | Do not delete files; reset state via the documented command (`make clean-state`) or ask the operator, then restart without `--resume` |
| Pipeline hangs waiting for input | Human Gate `input()` in non-TTY environment | Run in an interactive terminal; `HARNESS_AUTO_APPROVE` is not implemented |

---

## Key Files

| File | Purpose |
|------|---------|
| `poc/spec.md` | The project being built |
| `governance/rbac_config.json` | Agent permission declarations |
| `AGENTS.md` | Context file loaded into agent prompts; imported by `CLAUDE.md` for Claude Code |
| `state/session.json` | Runtime session state (created on first run) |
| `state/task_queue.json` | All tasks and their states |
| `state/audit_log.json` | Full audit trail |
| `docs/CONTEXT.md` | Living status doc — what's done, what's broken |
| `.ai/rules/` | Rules for AI agents working on this codebase |
| `.ai/prompts/` | Prompt templates for codebase overview and agent design |
| `docs/superpowers/plans/` | Specific fix plans for known bugs |
