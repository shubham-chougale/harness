# .ai/rules — AI Agent Context Files

This folder contains rules and guidelines for AI agents (Claude Code, Cursor, review bots) to understand and work with this codebase efficiently. This folder is the source of truth. `AGENTS.md` does NOT inject these files. Claude Code loads them through `CLAUDE.md` (`@` imports) and the path-scoped pointers in `.claude/rules/*.md` (agents -> `agents/**`, governance -> `governance/**` and `guardrails/**`, orchestrator -> `orchestrator/**`, schemas -> `schemas/**`).

Do not modify these files without also updating `AGENTS.md` and `docs/CONTEXT.md`.

## Rule Files

| File | Purpose |
|------|---------|
| `agents.md` | Per-agent identity: agent_id, RBAC permissions, reads, writes, retry behavior, escalation path |
| `architecture.md` | 7 governance components, pipeline flow, failure scenarios per component |
| `conventions.md` | Python coding conventions enforced in this codebase (type hints, logging, subprocess, etc.) |
| `governance.md` | How RBAC, audit logging, and scope enforcement work at runtime |
| `orchestrator.md` | Pipeline execution flow, task/session lifecycle, resume behavior, resolved bugs (history) |
| `schemas.md` | All Pydantic models: fields, types, validation rules, where each is used |

## How These Files Are Used

1. **Claude Code sessions** — `CLAUDE.md` imports `AGENTS.md`, `conventions.md` and `architecture.md`; `.claude/rules/*.md` load the rest when matching paths are touched. Other tools (Cursor, bots) must be pointed at this folder explicitly.
2. **Review bots** — Any PR to `agents/`, `guardrails/`, `governance/`, or `orchestrator/` should be reviewed against the rules in `architecture.md` and `governance.md`.
3. **New agent design** — See `.ai/prompts/agent-design.md` for a template that enforces the checklist from these rules.

## Rule Priority

When rules conflict with code, trust the code and file a discrepancy note in `docs/CONTEXT.md`. These files describe intent, not ground truth — the source files are ground truth.
