---
name: run-pipeline
description: Run the governed harness pipeline end to end (plan, code, test, review, human gate) against poc/spec.md. Use when the user asks to run, start, or kick off the pipeline.
---

# Run the pipeline

Entry point: `main.py` delegates to `orchestrator/main.py`. Equivalent: `make run`.

1. Confirm `poc/spec.md` exists. The planner reads it; without it the run fails.
2. Check for stale state: if `state/session.json` or `state/task_queue.json` exists, a previous run was started. Ask whether to resume (use the `resume-session` skill) or start fresh (`make clean-state`; Windows `del`, so confirm first, and never touch `state/audit_log.json`).
3. Run `uv run python -m orchestrator.main` (or `make run`). The CLI validates `governance/rbac_config.json` at startup and exits non-zero if invalid.
4. The run is interactive: the human gate prompts for approval at milestones. Do not auto-answer it; hand control to the user.
5. Output is written only under `poc/project/`. Pipeline state is in `state/`.
6. Afterwards, summarise with the `audit-summary` skill.

Optional env vars: `HARNESS_MODEL`, `HARNESS_MAX_ATTEMPTS`, `HARNESS_LOG_LEVEL`, `HARNESS_OPERATOR`. See `.env.example`.

Do not set `HARNESS_AGENT_ID` in a normal developer session; it is read only by the PreToolUse hook (the harness's Python never sets it) and makes the PreToolUse hook confine writes to `poc/project/`.
