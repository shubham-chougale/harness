from __future__ import annotations

import json
from datetime import UTC, datetime

from agents.base_agent import BaseAgent
from context.loader import load_context
from orchestrator.task_queue import TaskQueueManager
from schemas.audit import ActionType, Outcome
from schemas.task import Task, TaskQueue, TaskStatus
from tools.anthropic_client import call_model

_SYSTEM_PROMPT = """
You are the Planner Agent (planner-agent-v1) in a governed AI agent harness.

Your sole job is to read a project specification and decompose it into an ordered,
dependency-aware task list. Each task must be atomic, testable, and scoped to one
focused concern.

Output ONLY valid JSON — no prose, no markdown fences — in this exact schema:
{
  "tasks": [
    {
      "task_id": "task_001",
      "milestone": "milestone_1",
      "title": "Short title",
      "description": "Full description for the Code Agent",
      "acceptance_criteria": ["criterion 1", "criterion 2"],
      "dependencies": []
    }
  ]
}

Rules:
- task_id must be sequential: task_001, task_002, …
- dependencies is a list of task_ids that must be done first
- Only include milestones that are explicitly in the spec
- Do not invent tasks beyond what the spec requires
- Keep descriptions actionable and concrete for the Code Agent
""".strip()


class PlannerAgent(BaseAgent):
    def __init__(self, session_id: str, queue_manager: TaskQueueManager) -> None:
        super().__init__("planner-agent-v1", session_id)
        self.queue_manager = queue_manager

    def run(self, task_id: str = "") -> None:
        self.check_permission("FILE_READ_SPEC")
        context = load_context()
        spec_text = context["spec"]
        agents_md = context["agents_md"]

        self.audit(
            ActionType.FILE_READ,
            "poc/spec.md",
            Outcome.SUCCESS,
            triggered_by="agents.planner_agent.PlannerAgent.run",
        )

        user_message = (
            f"<agents_context>\n{agents_md}\n</agents_context>"
            f"\n\n<spec>\n{spec_text}\n</spec>"
        )
        raw = call_model(
            system_prompt=_SYSTEM_PROMPT,
            user_message=user_message,
        )

        parsed = json.loads(raw)
        now = datetime.now(UTC)

        tasks = [
            Task(
                task_id=t["task_id"],
                milestone=t["milestone"],
                title=t["title"],
                description=t["description"],
                acceptance_criteria=t["acceptance_criteria"],
                dependencies=t.get("dependencies", []),
                status=TaskStatus.PENDING,
                created_at=now,
                updated_at=now,
            )
            for t in parsed["tasks"]
        ]

        queue = TaskQueue(session_id=self.session_id, tasks=tasks)
        self.queue_manager.save(queue)

        self.audit(
            ActionType.FILE_WRITE,
            "state/task_queue.json",
            Outcome.SUCCESS,
            detail=f"Generated {len(tasks)} tasks",
            triggered_by="agents.planner_agent.PlannerAgent.run",
        )
