# Architecture — Harness Engineering

## What This Harness Is

The harness is a governance-first autonomous coding pipeline. It takes a plain-English specification (`poc/spec.md`) and autonomously implements it as production-quality Python, with a layered governance system ensuring every agent action is permission-checked, scoped, and audited.

"Governance-first" means the governance layer runs before the pipeline, not alongside it. An agent cannot write a file, run a shell command, or make a decision without first passing an RBAC check and emitting an audit event. The pipeline is the happy path. Governance is the floor everything runs on.

This design is the gap in the open-source landscape: MetaGPT, Open SWE, ChatDev, OpenHands, and mini-swe-agent all have agent pipeline structure. None have governance-first design with scoped agent identities, immutable audit logs, and human gates as first-class pipeline citizens.

---

## Pipeline Flow

```
poc/spec.md
     │
     ▼
┌─────────────────┐
│  PlannerAgent   │  reads spec → emits structured task list
│  planner-v1     │  RBAC: FILE_READ_SPEC, FILE_WRITE_TASK_QUEUE
└────────┬────────┘
         │ state/task_queue.json
         ▼
┌─────────────────────────────────────────────────────────┐
│  For each milestone:                                     │
│                                                          │
│    For each task (PENDING → DONE):                       │
│                                                          │
│    ┌──────────────┐  attempt 1..max_attempts             │
│    │  CodeAgent   │◄────────────────────────┐           │
│    │  code-v1     │  lint + type feedback    │           │
│    └──────┬───────┘                          │           │
│           │ CODE_COMPLETE                    │           │
│           ▼                        EscalationTriggered  │
│    ┌──────────────┐  failure ──────────────► HumanGate  │
│    │  TestAgent   │                          escalation  │
│    │  test-v1     │                                      │
│    └──────┬───────┘  [BUG: failure not fed back]         │
│           │ TESTS_PASSED                                  │
│           ▼                                              │
│    ┌──────────────┐                                      │
│    │ReviewerAgent │  read-only, emits review_notes       │
│    │  reviewer-v1 │                                      │
│    └──────┬───────┘                                      │
│           │ REVIEW_PASSED                                │
│           ▼                                              │
│    ┌──────────────┐  APPROVE → task DONE                 │
│    │  HumanGate   │  REJECT/MODIFY → loop back           │
│    │  PR Review   │  STOP → save state, exit             │
│    └──────┬───────┘                                      │
│           │ all tasks DONE                               │
│    ┌──────────────┐                                      │
│    │  HumanGate   │  APPROVE → milestone COMPLETE        │
│    │  Milestone   │  STOP → save state, exit             │
│    └──────────────┘                                      │
└─────────────────────────────────────────────────────────┘
```

---

## Agent Interaction Diagram

```
                  ┌─────────────┐
                  │  rbac_config│
                  │    .json    │
                  └──────┬──────┘
                         │ permissions
          ┌──────────────▼──────────────────────┐
          │           BaseAgent                  │
          │  check_permission() · audit()        │
          └──┬─────┬──────┬──────┬──────┬───────┘
             │     │      │      │      │
     ┌───────┘ ┌───┘  ┌───┘  ┌──┘  ┌───┘
     ▼         ▼      ▼      ▼      ▼
 Planner   Code    Test  Reviewer  HumanGate
  Agent    Agent   Agent   Agent
     │         │      │      │       │
     │     ┌───┴──┐   │   ┌──┴──┐   │
     │     │scope │   │   │audit│   │
     │     │enforc│   │   │log  │   │
     │     │[BUG] │   │   │     │   │
     │     └──────┘   │   └─────┘   │
     ▼                ▼             ▼
task_queue.json  poc/project/  session.json
                 src/ tests/
```

---

## Task State Machine

```
                   ┌─────────┐
                   │ PENDING │
                   └────┬────┘
                        │ CodeAgent.run()
                        ▼
                  ┌───────────┐
            ┌────►│IN_PROGRESS│◄────────────────┐
            │     └─────┬─────┘                 │
            │           │ lint/type fail         │
            │           │ (attempt < max)        │
            │           ├──────────────────────►─┘
            │           │ lint+type pass
            │           ▼
            │     ┌─────────────┐
            │     │CODE_COMPLETE│
            │     └──────┬──────┘
            │            │ TestAgent.run()
            │            ▼
            │     ┌─────────────┐
            │     │TESTS_PASSED │
            │     └──────┬──────┘
            │            │ ReviewerAgent.run()
            │            ▼
            │     ┌─────────────┐
            │     │REVIEW_PASSED│
            │     └──────┬──────┘
            │            │ HumanGate.pr_review()
            │    REJECT/ │              │ APPROVE
            │    MODIFY  │              ▼
            └────────────┘          ┌──────┐
                                    │ DONE │
                                    └──────┘

   attempt >= max_attempts:
   IN_PROGRESS → ┌───────────┐ → HumanGate.escalation_review()
                 │ ESCALATED │
                 └───────────┘
```

---

## 7 Governance Components

### 1. Scoped Agent Identities / RBAC — ✅ Complete
`rbac_config.json` declares `permitted_actions`, `forbidden_actions`, and `shell_whitelist` per agent. `governance/rbac.py` loads and enforces. `governance/identity.py` maps agent_id to config at construction. `guardrails/action_validator.py` wraps checks with audit-on-deny.

### 2. Immutable Audit Log — ✅ Hash-chained (tamper-evident)
`governance/audit.py` logs every event to `state/audit_log.json` with UUID, UTC timestamp, agent_id, action_type, resource, outcome. Events are hash-chained (`prev_hash`/`hash`, `verify_chain()`), written under an OS file lock and atomically. Limits: a sidecar head hash (`<log>.head`) detects tail truncation; a full recomputed rewrite is not detectable without external anchoring.

### 3. Scope Enforcer — ✅ Wired
`guardrails/scope_enforcer.py` implements `enforce_write_scope()` and `enforce_read_scope()` using `Path.resolve()`. Called from `tools/file_writer.py` for every model-supplied path; violations raise `ScopeViolation`.

### 4. Failure Tracker — ✅ Complete
`guardrails/failure_tracker.py` increments attempts, accumulates failure_log, raises `EscalationTriggered` at `max_attempts`. CodeAgent uses it on JSON parse and lint/type failures. TestAgent attempt counting and escalation were added in the 2026-12 change set.

### 5. Feedback Loops — ✅ Complete
Lint, mypy and pytest failures are recorded and injected into CodeAgent's next prompt (`<error_feedback>`, `<prior_failures>`, `<human_notes>`). `Pipeline._route_error` routes categorised errors (`agents/errors.py`): retryable ones retry within budget, the rest escalate.

### 6. State Management — ✅ Complete
`SessionManager` persists `session.json`. `TaskQueueManager` persists `task_queue.json`. `--resume` reloads both and skips completed milestones. No integrity check on load.

### 7. Human Gate — ✅ Complete
Three gate types with APPROVE/REJECT/MODIFY/STOP. All decisions audited. Rich terminal UI. Human notes from REJECT/MODIFY are propagated to CodeAgent as `<human_notes>`. Missing: timeout and CI mode (`HARNESS_AUTO_APPROVE`).

---

## Key Design Decisions

### JSON-file State, Not a Database
POC simplicity. Human-readable for debugging. No external dependency. Tradeoff: no concurrent access and no query capability. State writes are now atomic (temp file + rename, with a lock). Acceptable for a single-process pipeline.

### Config-driven RBAC, Not Decorators
`rbac_config.json` can be audited, diffed, and validated (`.github/scripts/validate_rbac.py`) without running Python. A decorator requires code execution to inspect permissions, making static analysis harder.

### Python-level Scope Enforcement, Not OS Sandbox
An OS sandbox (Docker, seccomp) isolates the process. A Python guardrail can be selectively applied per-agent, tested in isolation, and gradually hardened. The tradeoff is that it requires explicit wiring; it is now wired into file writes (2026-12 change set).

### ruff + mypy as CodeAgent Feedback Loop
Fast, deterministic, parseable output. The CodeAgent's retry loop is: write code → lint → type check → if errors, inject as `<error_feedback>` → retry. Test failures are fed back as well (fixed in the 2026-12 change set).

### Rich for Human Gate
No web UI dependency for a terminal-native tool. Rich's Panel and Table give structured, readable output without a browser. Tradeoff: blocks on `input()`, incompatible with CI without an auto-approve mode.

---

## Notes

### `tools/filesystem.py` is retained but unused
Agents write through `tools/file_writer.py`. `tools/filesystem.py` is dead code: nothing imports it. It is intentionally left in place (AGENTS.md forbids deleting files) and must not be wired in without an RBAC and scope review. Safe to remove in a deliberate cleanup.

### MCP is intentionally not used
There is no `.mcp.json`. The pipeline is a deterministic Python orchestrator where each agent is a one-shot `claude -p` call returning JSON text; Python does all file writes and shell runs behind RBAC and scope checks. Giving the model MCP tools would bypass those gates. Revisit only if an external system integration is added.

### Claude Code layer
`CLAUDE.md` imports `AGENTS.md` and the core rules. `.claude/rules/*.md` are path-scoped pointers to `.ai/rules/*` (source of truth). `.claude/settings.json` holds shared permissions and a PreToolUse hook (`.claude/hooks/pre_tool_use.py`) that always denies writes to the audit log and, when `HARNESS_AGENT_ID` is set, denies writes outside `poc/project/`. Skills live in `.claude/skills/`.

### Who writes task status, and print()
Task status in the task queue is written by the harness code (agents' Python and the orchestrator), not by the model; the model only returns JSON text. Only the orchestrator advances the pipeline. The "no print()" rule applies to production code. Terminal UI uses the Rich console in `agents/human_gate.py` and `orchestrator/pipeline.py`; `governance.audit.print_log` and `main()` write to stdout via `sys.stdout.write` for `make audit`.
