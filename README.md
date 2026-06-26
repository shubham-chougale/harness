# AI Agent Harness

A governance-first autonomous coding pipeline powered by Claude AI. Execute multi-step software engineering tasks with agent orchestration, role-based access control, and comprehensive audit trails.

## Features

- **Agent Orchestration** — Coordinate multiple AI agents with task queueing and state management
- **Governance & RBAC** — Define permitted actions per agent with role-based access control
- **Structured Logging** — Rich observability with structured logs and audit trails
- **Type Safety** — Full Python 3.12 type hints with mypy strict mode
- **Code Quality** — Enforced formatting and linting with ruff
- **Extensible Tools** — Build custom tools and guardrails for agent actions

## Quick Start

### Prerequisites

- Python 3.12+
- [uv](https://github.com/astral-sh/uv) (fast Python package installer)
- Anthropic API key

### Installation

```bash
# Clone the repository
git clone https://github.com/ShubhamChougale01/harness.git
cd harness

# Install dependencies
uv sync

# Create environment file
cp .env.example .env
# Add your ANTHROPIC_API_KEY to .env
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

## Project Structure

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
├── poc/              # Proof of concept projects
└── docs/             # Documentation
```

## Architecture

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

```env
ANTHROPIC_API_KEY=sk-ant-...
LOG_LEVEL=info
AUDIT_LOG_PATH=state/audit_log.json
```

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

## Anti-Patterns

The following practices are enforced and will cause task escalation:

- ❌ Skipping tests to force a pass
- ❌ Deleting files without explicit permission
- ❌ Modifying audit logs
- ❌ Writing outside designated directories
- ❌ Marking tasks complete without test passage
- ❌ Adding undocumented dependencies

## Understanding AGENTS.md

Before running agents, read [AGENTS.md](./AGENTS.md) to understand:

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

Built with ❤️ using Claude AI and Python 3.12
