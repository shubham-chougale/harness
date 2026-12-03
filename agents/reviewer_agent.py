from __future__ import annotations

from pathlib import Path
from typing import Any

from agents.base_agent import BaseAgent
from agents.errors import ErrorCategory, HarnessError
from agents.retry import call_with_retry
from agents.snapshot import build_snapshot
from context.loader import load_context
from orchestrator.task_queue import TaskQueueManager
from schemas.audit import ActionType, Outcome
from schemas.outputs import ReviewerOutput
from schemas.task import Task, TaskStatus
from tools.anthropic_client import call_model

_PROJECT_DIR = Path(__file__).parent.parent / "poc" / "project"

_SYSTEM_PROMPT = """
You are the Reviewer Agent (reviewer-agent-v1) in a governed AI agent harness.

You review completed code and tests against:
1. The original task description and acceptance criteria
2. Architecture constraints (from AGENTS.md)
3. SOC 2 / governance compliance (no hardcoded secrets, proper error handling)
4. Code quality: no over-abstraction, no unused code, functions under 50 lines

You are also given the test output; a green run does not prove the criteria are met.

Output ONLY valid JSON — no prose, no markdown — in this schema:
{
  "passed": true,
  "issues": [
    {"severity": "critical|warning", "location": "file:line", "description": "..."}
  ],
  "recommendations": ["..."]
}

Rules:
- Be strict but fair. Flag real problems, not style preferences.
- "passed" is false if ANY critical issue exists.
- Do NOT modify code or approve tasks — that is the human's job.
- You may read audit_log.json and source/test files.

Examples of ambiguous cases:
1. Missing type hint on a private helper -> "warning", passed stays true.
2. Hardcoded API key or a path that writes outside poc/project/ -> "critical",
   passed false.
3. An acceptance criterion has no corresponding test -> "critical" if the behaviour is
   unverified, otherwise "warning" with a recommendation to add a test.
""".strip()


class ReviewerAgent(BaseAgent):
    allowed_statuses = frozenset({TaskStatus.TESTS_PASSED})

    def __init__(self, session_id: str, queue_manager: TaskQueueManager) -> None:
        super().__init__("reviewer-agent-v1", session_id)
        self.queue_manager = queue_manager

    def _generate(self, message: str) -> str:
        self.begin_llm_call()
        raw = call_model(
            system_prompt=_SYSTEM_PROMPT,
            user_message=message,
            json_schema=ReviewerOutput.model_json_schema(),
        )
        self.audit_llm_call(_SYSTEM_PROMPT, message, raw, task_id=self._task_id)
        return raw

    def run(self, task_id: str) -> None:
        self.check_permission("FILE_WRITE_TASK_QUEUE_REVIEW_NOTES", task_id=task_id)
        task = self.load_task(self.queue_manager, task_id)
        context = load_context()
        source, stats = build_snapshot(
            _PROJECT_DIR, include_tests=True, empty_text="(no project files)"
        )
        self.audit(
            ActionType.FILE_READ, "poc/project/", Outcome.SUCCESS,
            task_id=task_id, detail=f"review snapshot: {stats.summary()}",
        )
        test_output = task.test_output or "(not recorded)"

        review = call_with_retry(
            self._generate, self._build_prompt(task, context, source, test_output),
            ReviewerOutput,
        )
        notes: dict[str, Any] = review.model_dump()
        task.review_notes = notes
        if review.passed:
            task.status = TaskStatus.REVIEW_PASSED
        else:
            self._record_failed_review(task, review)

        self.queue_manager.update_task(task)
        self.audit(
            ActionType.FILE_WRITE, "state/task_queue.json", Outcome.SUCCESS,
            task_id=task_id, detail=f"Review {'passed' if review.passed else 'failed'}",
        )
        if task.status == TaskStatus.ESCALATED:
            self.escalate(task_id, f"Review attempts exhausted ({task.review_attempts})")
            raise HarnessError(
                ErrorCategory.REVIEW_FAILURE,
                False,
                f"Review failed {task.review_attempts}/{task.max_attempts} times "
                f"for task {task_id}",
            )

    def _record_failed_review(self, task: Task, review: ReviewerOutput) -> None:
        """Count the failed review against the persisted budget (gap 1.1)."""
        task.review_attempts += 1
        findings = "; ".join(f"[{i.severity}] {i.location} {i.description}" for i in review.issues)
        task.failure_log.append(f"Review failed (round {task.review_attempts}): {findings}")
        exhausted = task.review_attempts >= task.max_attempts
        task.status = TaskStatus.ESCALATED if exhausted else TaskStatus.PENDING

    def _build_prompt(
        self, task: Task, context: dict[str, str], source: str, test_output: str
    ) -> str:
        return "\n\n".join([
            f"<agents_context>\n{context['agents_md']}\n</agents_context>",
            f"<task_id>{task.task_id}</task_id>",
            f"<title>{task.title}</title>",
            f"<description>\n{task.description}\n</description>",
            "<acceptance_criteria>\n"
            + "\n".join(f"- {c}" for c in task.acceptance_criteria)
            + "\n</acceptance_criteria>",
            f"<test_output>\n{test_output}\n</test_output>",
            f"<project_files>\n{source}\n</project_files>",
        ])
