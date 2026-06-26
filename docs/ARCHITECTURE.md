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

### 2. Immutable Audit Log — ⚠️ Partial
`governance/audit.py` logs every event to `state/audit_log.json` with UUID, UTC timestamp, agent_id, action_type, resource, outcome. Missing: hash-chaining between entries, append-only file writes, file locking.

### 3. Scope Enforcer — ⚠️ Partial (dead code)
`guardrails/scope_enforcer.py` implements `enforce_write_scope()` and `enforce_read_scope()` using `Path.resolve()`. Not called from `code_agent._write_files()` — the guardrail is present but unwired.

### 4. Failure Tracker — ✅ Complete
`guardrails/failure_tracker.py` increments attempts, accumulates failure_log, raises `EscalationTriggered` at `max_attempts`. CodeAgent uses it on JSON parse and lint/type failures. TestAgent does not yet use it (bug).

### 5. Feedback Loops — ⚠️ Partial
Lint and mypy errors from CodeAgent's retry loop are injected as `<error_feedback>`. Pytest failure output from TestAgent is not: `pipeline.py:106` catches `RuntimeError` with bare `continue`.

### 6. State Management — ✅ Complete
`SessionManager` persists `session.json`. `TaskQueueManager` persists `task_queue.json`. `--resume` reloads both and skips completed milestones. No integrity check on load.

### 7. Human Gate — ✅ Complete
Three gate types with APPROVE/REJECT/MODIFY/STOP. All decisions audited. Rich terminal UI. Missing: timeout, CI mode (`HARNESS_AUTO_APPROVE`), REJECT→CodeAgent notes propagation.

---

## Key Design Decisions

### JSON-file State, Not a Database
POC simplicity. Human-readable for debugging. No external dependency. Tradeoff: no concurrent access, no atomic writes, no query capability. Acceptable for a single-process pipeline.

### Config-driven RBAC, Not Decorators
`rbac_config.json` can be audited, diffed, and validated (`.github/scripts/validate_rbac.py`) without running Python. A decorator requires code execution to inspect permissions, making static analysis harder.

### Python-level Scope Enforcement, Not OS Sandbox
An OS sandbox (Docker, seccomp) isolates the process. A Python guardrail can be selectively applied per-agent, tested in isolation, and gradually hardened. The tradeoff is that it requires explicit wiring — currently missing from CodeAgent.

### ruff + mypy as CodeAgent Feedback Loop
Fast, deterministic, parseable output. The CodeAgent's retry loop is: write code → lint → type check → if errors, inject as `<error_feedback>` → retry. Test failures are the next layer (currently broken — see Bug 2).

### Rich for Human Gate
No web UI dependency for a terminal-native tool. Rich's Panel and Table give structured, readable output without a browser. Tradeoff: blocks on `input()`, incompatible with CI without an auto-approve mode.
