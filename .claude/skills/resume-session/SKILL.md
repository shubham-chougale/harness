---
name: resume-session
description: Resume an interrupted or escalated harness pipeline session from saved state. Use when the user says resume, continue the pipeline, or a run was interrupted.
---

# Resume a session

Equivalent commands: `make resume` or `uv run python -m orchestrator.main --resume`.

1. Inspect state first (read-only):
   - `state/session.json`: session status, milestone states, `resume_from_task`.
   - `state/task_queue.json`: each task's status, `attempts`, `failure_log`, `human_notes`.
2. Report what will be resumed: in-flight tasks (not `done`/terminal), tasks `escalated`, and milestones already complete (these are skipped).
3. If a task is `escalated`, explain its `failure_log` and let the user decide before resuming; escalation means the attempt limit (`HARNESS_MAX_ATTEMPTS`, default 3) was reached.
4. Run `make resume`. The human gate is interactive; do not answer it on the user's behalf.
5. Never edit `state/audit_log.json`. Only the orchestrator advances task status; do not hand-edit state files to force progress.

If no `state/session.json` exists there is nothing to resume; use `run-pipeline` instead.
