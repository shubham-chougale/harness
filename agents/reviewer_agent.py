from __future__ import annotations

import json
from pathlib import Path

from agents.base_agent import BaseAgent
from context.loader import load_context
from orchestrator.task_queue import TaskQueueManager
from schemas.audit import ActionType, Outcome
from schemas.task import Task, TaskStatus
from tools.anthropic_client import call_model

_PROJECT_DIR = Path(__file__).parent.parent / "poc" / "project"

_SYSTEM_PROMPT = """
You are the Reviewer Agent (reviewer-agent-v1) in a governed AI agent harness.

You review completed code and tests against:
1. The original task acceptance criteria
2. Architecture constraints (from AGENTS.md)
3. SOC 2 / governance compliance (no hardcoded secrets, proper error handling)
4. Code quality: no over-abstraction, no unused code, functions under 50 lines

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
""".strip()


class ReviewerAgent(BaseAgent):
    def __init__(self, session_id: str, queue_manager: TaskQueueManager) -> None:
        super().__init__("reviewer-agent-v1", session_id)
        self.queue_manager = queue_manager

    def run(self, task_id: str) -> None:
        self.check_permission("FILE_WRITE_TASK_QUEUE_REVIEW_NOTES")
        queue = self.queue_manager.load()
        task = next((t for t in queue.tasks if t.task_id == task_id), None)
        if task is None:
            raise ValueError(f"Task not found: {task_id}")

        context = load_context()
        source_snapshot = self._read_project_files()
        user_message = self._build_prompt(task, context, source_snapshot)

        raw = call_model(system_prompt=_SYSTEM_PROMPT, user_message=user_message)
        review_notes = json.loads(raw)

        task.review_notes = review_notes
        if review_notes.get("passed", False):
            task.status = TaskStatus.REVIEW_PASSED
        else:
            task.status = TaskStatus.PENDING

        self.queue_manager.update_task(task)
        self.audit(
            ActionType.FILE_WRITE,
            "state/task_queue.json",
            Outcome.SUCCESS,
            task_id=task_id,
            detail=f"Review {'passed' if review_notes.get('passed') else 'failed'}",
        )

    def _read_project_files(self) -> str:
        if not _PROJECT_DIR.exists():
            return "(no project files)"
        parts = []
        for p in sorted(_PROJECT_DIR.rglob("*.py")):
            rel = p.relative_to(_PROJECT_DIR)
            parts.append(f"=== {rel} ===\n{p.read_text(encoding='utf-8')}")
        return "\n\n".join(parts) if parts else "(no project files)"

    def _build_prompt(self, task: Task, context: dict[str, str], source: str) -> str:
        return "\n\n".join([
            f"<agents_context>\n{context['agents_md']}\n</agents_context>",
            f"<task_id>{task.task_id}</task_id>",
            f"<title>{task.title}</title>",
            "<acceptance_criteria>\n"
            + "\n".join(f"- {c}" for c in task.acceptance_criteria)
            + "\n</acceptance_criteria>",
            f"<project_files>\n{source}\n</project_files>",
        ])
