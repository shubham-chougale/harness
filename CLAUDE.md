# CLAUDE.md

Governed multi-agent coding pipeline (Python 3.12, uv). Calls go through the `claude` CLI, not the Anthropic SDK.

@AGENTS.md
@.ai/rules/conventions.md
@.ai/rules/architecture.md

Path-scoped rules load automatically from `.claude/rules/` (agents, governance/guardrails, orchestrator, schemas, tools). `.ai/rules/` is the source of truth; the `.claude/rules/` files are scoped pointers.

## Commands
- `make run` / `make resume` - run or resume the pipeline
- `make lint` (ruff), `make typecheck` (mypy), `make test` (pytest tests/)
- `make audit` - print the audit log
- Local `mypy .` can hit a duplicate-module error because of `poc/project`; use `uv run mypy . --exclude 'poc/project' --exclude '\.claude/worktrees'`.

## Hard rules
- Never edit `state/audit_log.json`. Never delete files. The audit log is tamper-evident only: a sidecar head hash (`<log>.head`) detects tail truncation; a full recomputed rewrite needs external anchoring to detect.
- Pipeline output goes only under `poc/project/`.
- Ordinary developer sessions may edit the repo; `HARNESS_AGENT_ID` is not set by the harness. If you export it before launching a Claude Code session, the PreToolUse hook (`.claude/hooks/pre_tool_use.py`) confines that session's writes to `poc/project/`.
- Do not add dependencies that are not in the spec. MCP is intentionally not used.
