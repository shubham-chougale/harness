---
name: audit-summary
description: Summarise the harness audit log (state/audit_log.json) - who did what, denials, escalations, outcomes. Use when the user asks what happened in a run or to review the audit trail.
---

# Audit summary

The audit log is append-only and hash-chained. It is READ-ONLY for you: never edit, rewrite, or delete it.

1. Print it: `make audit` (calls `governance.audit.print_log`). For structured analysis, read `state/audit_log.json` directly.
2. Summarise:
   - Events per `agent_id` and per `action_type`.
   - Outcomes: count of success vs denied/failure; list every denial with agent, resource, reason.
   - Escalations and human-gate approvals (including the `approved_by` operator).
   - Time span and session id(s).
3. Verify integrity: `uv run python -c "from governance.audit import verify_chain; print(verify_chain())"` returns a list of errors (empty means the hash chain is intact). Report any break as a finding. Do not repair it. Limits: an intact chain does not prove no tampering, since a full recomputed rewrite is undetectable without external anchoring; a sidecar head hash (`<log>.head`) detects tail truncation.
4. Cross-check with `state/task_queue.json` for tasks whose status disagrees with the audit trail.

Keep the output short: a table of counts plus a bullet list of anomalies.
