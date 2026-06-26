# Agent Design Template

Use this template when designing a new agent for the harness. Fill in every section. Do not skip the checklist — every item is required before the agent can be wired into the pipeline.

---

## Checklist: Every Agent Must Have

- [ ] Unique `agent_id` string matching an entry in `rbac_config.json`
- [ ] Entry in `rbac_config.json` with `permitted_actions`, `forbidden_actions`, `shell_whitelist`
- [ ] Class extending `BaseAgent` from `agents/base_agent.py`
- [ ] `__init__` calling `super().__init__(agent_id, session_id)`
- [ ] `run()` method calling `self.check_permission("<FIRST_ACTION>")` as the very first line
- [ ] `self.audit()` call for every significant action (read, write, shell exec)
- [ ] `enforce_write_scope()` called before every file write
- [ ] `enforce_read_scope()` called before every file read outside the project dir
- [ ] Retry loop using `task.attempts` and `task.max_attempts` (if the agent can fail and retry)
- [ ] `EscalationTriggered` raised when `task.attempts >= task.max_attempts`
- [ ] Error output captured and stored in `task.failure_log` for the next attempt
- [ ] Unit tests in `tests/test_<agent_name>.py`

---

## Template

```python
from __future__ import annotations

from agents.base_agent import BaseAgent
from guardrails.failure_tracker import EscalationTriggered
from guardrails.scope_enforcer import enforce_write_scope
from orchestrator.task_queue import TaskQueueManager
from schemas.audit import ActionType, Outcome
from schemas.task import TaskStatus


class <AgentName>Agent(BaseAgent):
    def __init__(self, session_id: str, queue_manager: TaskQueueManager) -> None:
        super().__init__("<agent-id>", session_id)
        self.queue_manager = queue_manager

    def run(self, task_id: str) -> None:
        # 1. RBAC check — first line, always
        self.check_permission("<FIRST_PERMISSION>")

        queue = self.queue_manager.load()
        task = next((t for t in queue.tasks if t.task_id == task_id), None)
        if task is None:
            raise ValueError(f"Task not found: {task_id}")

        for attempt in range(1, task.max_attempts + 1):
            task.attempts = attempt
            task.status = TaskStatus.IN_PROGRESS
            self.queue_manager.update_task(task)

            try:
                result = self._do_work(task)
            except Exception as exc:
                failure = f"Attempt {attempt}: {exc}"
                task.failure_log.append(failure)
                self.audit(
                    ActionType.<ACTION>,
                    resource="<resource>",
                    outcome=Outcome.FAILURE,
                    task_id=task_id,
                    detail=failure,
                )
                if attempt >= task.max_attempts:
                    task.status = TaskStatus.ESCALATED
                    self.queue_manager.update_task(task)
                    raise EscalationTriggered(task_id, attempt)
                continue

            # Success path
            task.status = TaskStatus.<NEXT_STATUS>
            self.queue_manager.update_task(task)
            self.audit(
                ActionType.<ACTION>,
                resource="<resource>",
                outcome=Outcome.SUCCESS,
                task_id=task_id,
                detail=f"Completed on attempt {attempt}",
            )
            return

    def _do_work(self, task: Task) -> <ReturnType>:
        # Core logic here
        # Call enforce_write_scope() before any file write:
        #   enforce_write_scope(self.agent_id, target_path, "allowed/dir/")
        ...
```

---

## rbac_config.json Entry Template

```json
"<agent-id>": {
  "permitted_actions": [
    "<VERB_NOUN>",
    "<VERB_NOUN>"
  ],
  "forbidden_actions": [
    "SHELL_EXEC_PYTEST",
    "FILE_WRITE_SOURCE",
    "HUMAN_DECISION"
  ],
  "shell_whitelist": []
}
```

Permission naming: `VERB_NOUN` where verb is one of `FILE_READ`, `FILE_WRITE`, `SHELL_EXEC`, `HUMAN_DECISION`.

---

## New Agent Questionnaire

Before writing code, answer these:

1. **What is the agent's single responsibility?** (If you need more than one sentence, split into two agents.)
2. **What does it read?** List every file path or state object.
3. **What does it write?** List every file path or state change.
4. **What shell commands does it run?** List each command and its purpose.
5. **Can it fail and retry?** If yes: what constitutes failure, what error context is passed to the next attempt?
6. **What is its escalation path?** At what attempt count does it escalate, and what does the Human Gate show?
7. **What other agents depend on its output?** This defines its output contract.
8. **What permissions should it NOT have?** Being explicit about forbidden_actions is as important as permitted_actions.

---

## Wiring Into the Pipeline

After the agent is implemented:

1. Import it in `orchestrator/pipeline.py`
2. Instantiate it inside the milestone/task loop at the correct sequence point
3. Call `agent.run(task.task_id)` wrapped in `try/except EscalationTriggered`
4. Update task status after the agent returns
5. Add the agent's output to the next agent's context (if it produces feedback)
6. Add integration tests in `tests/test_pipeline.py` covering the new agent's step
