# 🤖 AI Agent Harness

> **Governance-first autonomous coding pipeline** powered by Claude AI. Execute multi-step software engineering tasks with agent orchestration, role-based access control, and comprehensive audit trails.

---

## ✨ Features at a Glance

| Feature | Description |
|---------|-------------|
| 🎯 **Agent Orchestration** | Coordinate multiple AI agents with task queueing and state management |
| 🔐 **Governance & RBAC** | Define permitted actions per agent with role-based access control |
| 📊 **Structured Logging** | Rich observability with structured logs and immutable audit trails |
| 🛡️ **Type Safety** | Full Python 3.12 type hints with mypy strict mode enforcement |
| ✅ **Code Quality** | Automated formatting and linting with ruff |
| 🔧 **Extensible Tools** | Build custom tools and guardrails for agent actions |

---

## 🚀 Quick Start

### Prerequisites

- **Python** 3.12+
- **uv** ([fast Python package installer](https://github.com/astral-sh/uv))
- **Claude Code** (harness uses Claude Code CLI for model access — no API key needed!)

### Installation

```bash
# Clone the repository
git clone https://github.com/shubham-chougale/harness.git
cd harness

# Install dependencies
uv sync

# Copy environment config (optional — defaults work in Claude Code)
cp .env.example .env
```

### Running the Harness

```bash
# Start the orchestrator
make run

# Resume from the last state
make resume

# Run tests
make test

# Check code quality
make lint
make typecheck

# View audit log
make audit
```

## 📁 Project Structure

```
harness/
├── agents/           # Agent implementations and definitions
├── orchestrator/     # Task orchestration and scheduling
├── governance/       # RBAC policies and access control
├── guardrails/       # Safety constraints and validators
├── tools/            # Custom tools available to agents
├── schemas/          # Pydantic data models
├── context/          # Context and memory management
├── state/            # Task queue and session state
├── tests/            # Unit and integration tests
├── poc/              # Target workspace: spec.md input; agents write generated code to poc/project/
└── docs/             # Documentation
```

---

## 🔌 Claude Code Integration

This harness is **built for Claude Code** and uses its CLI directly via `tools/anthropic_client.py`:

```python
def call_model(system_prompt, user_message, model="claude-sonnet-4-6"):
    """Routes through Claude Code's authenticated session.
    The harness needs no ANTHROPIC_API_KEY."""
    subprocess.run(["claude", "-p", "--system-prompt-file", ...])
```

**Benefits:**
- ✅ No API key management needed
- ✅ Uses Claude Code's authentication automatically
- ✅ Access to latest Claude models
- ✅ Integrated with your development environment

---

## 🏗️ Architecture

### Agent Flow

1. **Task Definition** — Specify task in `poc/spec.md` with requirements and constraints
2. **Agent Assignment** — Orchestrator assigns task to capable agent based on RBAC
3. **Execution** — Agent executes with access to tools, context, and guardrails
4. **Validation** — Output validated against constraints and schema
5. **Audit** — All actions logged to immutable audit log
6. **State Update** — Task queue and session state updated

### Key Components

- **Orchestrator** (`orchestrator/main.py`) — Task scheduler and agent coordinator
- **Governance** (`governance/rbac_config.json`) — Role and permission definitions
- **Guardrails** (`guardrails/`) — Safety constraints and output validators
- **Audit Log** (`state/audit_log.json`) — Immutable action log

## Configuration

### Agent Identity & Permissions

Define agent permissions in `governance/rbac_config.json`:

```json
{
  "agents": {
    "dev-agent": {
      "capabilities": ["write_code", "run_tests", "commit"],
      "restrictions": ["delete_files", "merge_pr"]
    }
  }
}
```

### Environment Variables

The harness uses Claude Code's CLI for authentication — no API key needed! Optional configuration:

```env
# Claude Code handles authentication automatically
# (the harness does not read ANTHROPIC_API_KEY)

# Project configuration
HARNESS_PROJECT_DIR=poc/project/
HARNESS_LOG_LEVEL=INFO
HARNESS_MAX_ATTEMPTS=3
HARNESS_MODEL=claude-sonnet-4-6
HARNESS_OPERATOR=your-name
# HARNESS_AGENT_ID is read only by the Claude Code PreToolUse hook; the Python code never sets or reads it
```

| Variable | Purpose |
|----------|---------|
| `HARNESS_MODEL` | Model passed to the `claude` CLI |
| `HARNESS_MAX_ATTEMPTS` | Attempts per task before escalation (default 3) |
| `HARNESS_LOG_LEVEL` | structlog level (default INFO) |
| `HARNESS_OPERATOR` | Operator identity recorded as `approved_by` at the human gate |
| `HARNESS_AGENT_ID` | Read only by the Claude Code PreToolUse hook (`.claude/hooks/pre_tool_use.py`); the harness's Python never sets or reads it. Set it by hand only when launching a Claude Code session that should be confined to writing under `poc/project/`; leave unset for normal development |

The `anthropic` SDK is not a dependency; all model calls go through the `claude` CLI. `pytest-cov` is a dev-only dependency, added for the CI coverage gate.

**How it works:** The project calls the `claude` CLI directly via subprocess, which uses Claude Code's own authenticated session. When running inside Claude Code, no credentials are needed.

## Development

### Code Standards

- Python 3.12 with full type hints
- Pydantic v2 for all data models
- Imports: stdlib → third-party → local
- Functions under 50 lines, single responsibility
- Structured logging (no print statements)

### Running Tests

```bash
# All tests
make test

# With coverage
uv run pytest tests/ --cov=agents --cov=orchestrator

# Specific test
uv run pytest tests/test_agents.py -v
```

### Type Checking & Linting

```bash
# Type check with mypy
make typecheck

# Lint with ruff
make lint

# Auto-fix issues
uv run ruff check . --fix
```

### Known limits of the audit log

`state/audit_log.json` is hash-chained and written under a lock, but it is tamper-evident, not tamper-proof. `verify_chain()` detects edits, reordering and mid-log deletion. A sidecar head hash (`<log>.head`) detects tail truncation, and `verify_chain` also reports a problem when a chained log has no `.head` sidecar, so deleting the sidecar and truncating the log is caught. A full rewrite that recomputes every hash cannot be detected without external anchoring (WORM storage, signed checkpoints, a remote log).

### `HARNESS_AGENT_ID`

It is read only by the Claude Code PreToolUse hook (`.claude/hooks/pre_tool_use.py`). The harness's Python never sets or reads it. Set it by hand only for a Claude Code session that should be confined to `poc/project/`.

### Local `mypy .` caveat

`poc/project/` contains its own package tree, so a bare `mypy .` can fail locally with a duplicate-module error. Locally use `uv run mypy . --exclude 'poc/project' --exclude '\.claude/worktrees'` (or `--explicit-package-bases`), and type-check `poc/project` separately.

## Anti-Patterns

The following practices are enforced and will cause task escalation:

- ❌ Skipping tests to force a pass
- ❌ Deleting files without explicit permission
- ❌ Modifying audit logs
- ❌ Writing outside designated directories
- ❌ Marking tasks complete without test passage
- ❌ Adding undocumented dependencies

## Understanding AGENTS.md

Before running agents, read [AGENTS.md](./AGENTS.md) to understand (Claude Code loads it via [CLAUDE.md](./CLAUDE.md); detailed rules live in `.ai/rules/` with path-scoped pointers in `.claude/rules/`; `AGENTS.md` itself does not inject them):

- Agent identity and role assignment
- Permitted actions and restrictions
- Coding standards and anti-patterns
- How to signal completion

## Examples

### Define a Task

Create `poc/spec.md`:

```markdown
# Task: Build User Validation Module

## Requirements
- Validate user email, username, password
- Use Pydantic v2 models
- Write unit tests
- All functions under 20 lines

## Constraints
- No external validation services
- Type hints required
- Must pass mypy strict mode
```

### Monitor Agent Progress

```bash
# View current task state
cat state/task_queue.json

# View all actions taken
make audit

# Reset state if needed
make clean-state
```

## API Reference

### Task States

- `pending` — Waiting for assignment
- `in_progress` — Agent is executing
- `completed` — Task finished successfully
- `escalated` — Agent reached attempt limit

### Agent Capabilities

Agents can request these core actions:

- `write_code` — Create/modify source files
- `run_tests` — Execute test suite
- `read_files` — Access project files
- `commit` — Commit changes

## Troubleshooting

**Issue:** Agent escalates task immediately
- Check `governance/rbac_config.json` for agent permissions
- Verify task constraints are achievable
- Review audit log for specific errors

**Issue:** Tests fail with validation errors
- Ensure all functions have type hints
- Check Pydantic model schemas
- Run `make typecheck` for detailed mypy output

**Issue:** State files are corrupted
- Reset state: `make clean-state`
- Restore from git: `git checkout state/`

## Contributing

1. Read [AGENTS.md](./AGENTS.md) for governance guidelines
2. Create feature branch with descriptive name
3. Write tests for all new functionality
4. Ensure `make lint` and `make typecheck` pass
5. Submit PR with clear description

## License

This project is provided as-is for personal and educational use.

## Support

For issues or questions:
- Check the docs/ directory
- Review existing issues on GitHub
- Read AGENTS.md for agent-specific questions

---
