# Migration: Harness Initial Design Decisions

**Date:** June 2026
**Author:** Harness Engineering
**Status:** Decided and implemented

This document records the design decisions made when building the initial harness. These decisions should be revisited if requirements change significantly, but they should not be reversed without documenting why.

---

## Decision 1: JSON-file State Management (Not a Database)

**Decision:** Use `state/session.json` and `state/task_queue.json` as the persistence layer. No SQLite, no Postgres, no Redis.

**Why:**
- Zero external dependencies — the pipeline runs anywhere Python runs
- Human-readable state for debugging: open `task_queue.json` and you can see exactly where the pipeline is
- Sufficient for a single-process, single-session pipeline
- `--resume` is trivial: load the JSON, read the `resume_from_task` pointer, skip completed milestones

**Tradeoffs accepted:**
- No concurrent access — two pipeline instances would corrupt state files
- No atomic writes — a crash mid-write can corrupt state (no integrity check on load — this is a known gap)
- No query capability — finding all ESCALATED tasks requires a full file scan

**When to revisit:** If the pipeline needs to run multiple concurrent sessions, or if state needs to be queried across sessions, migrate to SQLite with a simple schema.

---

## Decision 2: Per-agent RBAC Config Files (Not Code-level Decorators)

**Decision:** `rbac_config.json` declares permissions. `governance/rbac.py` loads and enforces at runtime. No `@requires_permission("FILE_WRITE")` decorators on agent methods.

**Why:**
- Config files can be diffed, reviewed, and validated without running the code
- `.github/scripts/validate_rbac.py` can check all 5 agents for completeness in CI, purely from the JSON
- Permissions are auditable by non-engineers who can read JSON but not Python
- Adding a new permission doesn't require modifying multiple files — one entry in `rbac_config.json` and one string in `ActionType` enum

**Tradeoffs accepted:**
- Runtime enforcement only — the config is loaded when the agent is constructed, not at import time
- No static analysis of "which methods call which permissions" without tooling
- Config typos are silent until the agent tries to act (no startup validation — this is a known gap)

**When to revisit:** If the number of permissions grows beyond ~20 per agent, consider a layered config with inheritance. Not needed now.

---

## Decision 3: Rich for Human Gate (Not a Web UI)

**Decision:** `agents/human_gate.py` uses the Rich library for terminal output — Panel, Table, Rule. No Flask, no web UI, no Slack bot.

**Why:**
- This is a developer tool, run by engineers in a terminal
- Rich gives structured, readable output (tables, colored panels) without a browser dependency
- No network stack, no port management, no browser needed
- Decisions are captured with `input()` — simple, auditable, no state management for the UI

**Tradeoffs accepted:**
- Blocks on `input()` — incompatible with CI without an auto-approve mode (known gap: `HARNESS_AUTO_APPROVE` not yet implemented)
- No async decisions — the pipeline stops at every gate until a human types a response
- No persistent UI state — if the terminal closes during a gate, the pipeline must be restarted

**When to revisit:** If the pipeline needs to run unattended in CI with optional human interruption points, add `HARNESS_AUTO_APPROVE=true` env flag to auto-approve gates. If a web UI is genuinely needed, add a separate API layer on top of the existing gate logic — don't replace the terminal UI.

---

## Decision 4: ruff + mypy as the CodeAgent Feedback Loop

**Decision:** After each code generation attempt, run `ruff check .` and `mypy src/`. Inject error output into the next prompt as `<error_feedback>`. Do not use `pylint`, `flake8`, `bandit`, or other tools.

**Why:**
- ruff is fast (Rust-based) and produces parseable output that the LLM can act on
- mypy provides type-level correctness that ruff doesn't cover
- Together they catch the majority of Python quality issues that a code review would flag
- Both tools are already in the codebase for developer use — adding them to the feedback loop is zero additional dependency

**Tradeoffs accepted:**
- ruff auto-fix (`--fix`) is not run before retry — fixable errors consume a retry attempt (known gap: add `ruff --fix` before retry)
- No security scanning (bandit) — acceptable for POC
- No test coverage enforcement — acceptable for POC; planned as a future addition

**When to revisit:** Add `ruff --fix` auto-correction before the retry prompt. Add pytest `--cov` enforcement as a third feedback signal after tests pass.

---

## Decision 5: What We Decided NOT to Build

These were explicitly discussed and ruled out for the initial implementation.

**Streaming LLM responses:** CodeAgent blocks on the full response. Streaming would improve UX for large code generation but adds complexity (partial JSON handling, UI updates). Not needed for a POC where code files are small.

**Async pipeline execution:** The pipeline is synchronous. Async would allow multiple tasks to run concurrently, but introduces concurrency bugs in shared state (task_queue.json). Single-process sequential execution is correct and debuggable.

**Distributed state:** session.json and task_queue.json are local files. A distributed state store (Redis, S3) would enable multiple workers. Not needed until we have multiple workers.

**Automatic PR creation:** The Human Gate shows a review UI but does not create a GitHub PR. Automating GitHub integration was explicitly deferred — the human gate is the control point, not GitHub.

**Agent-to-agent direct messaging:** Agents do not call each other. All communication is via shared state (task_queue.json) and the orchestrator. This is intentional — the orchestrator is the only entity that knows the full pipeline state, and direct agent-to-agent calls would bypass RBAC and audit.
