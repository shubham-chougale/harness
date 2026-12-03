from __future__ import annotations

from datetime import UTC, datetime

from agents.base_agent import BaseAgent
from agents.errors import ErrorCategory, HarnessError
from agents.retry import call_with_retry
from context.loader import load_context
from context.spec_parser import parse_milestones
from orchestrator.task_queue import TaskQueueManager
from schemas.audit import ActionType, Outcome
from schemas.outputs import PlannerOutput
from schemas.task import Task, TaskQueue, TaskStatus
from tools.anthropic_client import call_model
from tools.config import harness_max_attempts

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
- dependencies is a list of task_ids that must be done first; they must exist and
  must not form a cycle
- Every task belongs to exactly one milestone from the spec
- Only include milestones that are explicitly in the spec
- Do not invent tasks beyond what the spec requires
- Keep descriptions actionable and concrete for the Code Agent

Examples of ambiguous cases:
1. Spec says "add tests" under Milestone 2 -> do NOT create a test-writing task;
   the Test Agent handles tests. Plan only the code that must be tested.
2. A task needs the output of another -> list the earlier id in "dependencies"
   (e.g. task_003 depends on ["task_002"]); never reference a later id.
3. The spec is vague about a detail -> state the narrowest reasonable reading in
   the task description instead of adding an extra task.
""".strip()


class PlannerAgent(BaseAgent):
    def __init__(self, session_id: str, queue_manager: TaskQueueManager) -> None:
        super().__init__("planner-agent-v1", session_id)
        self.queue_manager = queue_manager

    def _generate(self, message: str) -> str:
        self.begin_llm_call()
        raw = call_model(
            system_prompt=_SYSTEM_PROMPT,
            user_message=message,
            json_schema=PlannerOutput.model_json_schema(),
        )
        self.audit_llm_call(_SYSTEM_PROMPT, message, raw, task_id=self._task_id)
        return raw

    def run(self, task_id: str = "") -> None:
        self.check_permission("FILE_READ_SPEC")
        context = load_context()
        spec_text = context["spec"]

        self.audit(
            ActionType.FILE_READ,
            "poc/spec.md",
            Outcome.SUCCESS,
            triggered_by="agents.planner_agent.PlannerAgent.run",
        )

        user_message = (
            f"<agents_context>\n{context['agents_md']}\n</agents_context>"
            f"\n\n<spec>\n{spec_text}\n</spec>"
        )
        allowed = set(parse_milestones(spec_text))
        limit = harness_max_attempts()
        # Semantic milestone check runs inside the retry loop so the error is fed back.
        plan = call_with_retry(
            lambda msg: self._checked(self._generate(msg), allowed),
            user_message,
            PlannerOutput,
            max_attempts=limit,
            on_failure=self._log_failure,
        )
        now = datetime.now(UTC)
        tasks = [
            Task(
                **t.model_dump(),
                status=TaskStatus.PENDING,
                max_attempts=limit,
                created_at=now,
                updated_at=now,
            )
            for t in plan.tasks
        ]
        self.queue_manager.save(TaskQueue(session_id=self.session_id, tasks=tasks))
        self.audit(
            ActionType.FILE_WRITE,
            "state/task_queue.json",
            Outcome.SUCCESS,
            detail=f"Generated {len(tasks)} tasks",
            triggered_by="agents.planner_agent.PlannerAgent.run",
        )

    @staticmethod
    def _checked(raw: str, allowed: set[str]) -> str:
        """Reject plans whose tasks use a milestone that is not in the spec (gap 4.4)."""
        parse_ok = PlannerOutput.model_validate_json
        try:
            plan = parse_ok(raw)
        except ValueError:
            return raw  # let call_with_retry report the precise validation error
        unknown = sorted({t.milestone for t in plan.tasks} - allowed)
        if unknown:
            raise HarnessError(
                ErrorCategory.MODEL_OUTPUT,
                True,
                f"tasks reference milestones not in the spec: {unknown}; "
                f"allowed: {sorted(allowed)}",
            )
        return raw

    def _log_failure(self, attempt: int, detail: str) -> None:
        self.audit(
            ActionType.FILE_WRITE,
            "planner_output",
            Outcome.FAILURE,
            detail=f"attempt {attempt}: {detail}",
        )
