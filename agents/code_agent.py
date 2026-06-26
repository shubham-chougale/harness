from __future__ import annotations

import json
from pathlib import Path

from agents.base_agent import BaseAgent
from context.loader import load_context
from guardrails.failure_tracker import EscalationTriggered
from guardrails.scope_enforcer import enforce_write_scope, ScopeViolation
from orchestrator.task_queue import TaskQueueManager
from schemas.audit import ActionType, Outcome
from schemas.task import Task, TaskStatus
from tools.anthropic_client import call_model
from tools.shell import run_command

_PROJECT_DIR = Path(__file__).parent.parent / "poc" / "project"

_SYSTEM_PROMPT = """
You are the Code Agent (code-agent-v1) in a governed AI agent harness.

You receive one task at a time. Your job is to write production-quality Python source code
that satisfies the task's acceptance criteria exactly.

Output ONLY a JSON object — no prose, no markdown — in this schema:
{
  "files": [
    {
      "path": "src/relative/path.py",
      "content": "full file content as a string"
    }
  ]
}

Rules:
- Python 3.12, strict type hints on every function
- Pydantic v2 for all data models
- No print() statements — use structlog or stdlib logging
- Functions under 50 lines, single responsibility
- No over-abstraction — solve exactly what the task requires
- Do not write test files
- All paths are relative to poc/project/
""".strip()


class CodeAgent(BaseAgent):
    def __init__(self, session_id: str, queue_manager: TaskQueueManager) -> None:
        super().__init__("code-agent-v1", session_id)
        self.queue_manager = queue_manager

    def run(self, task_id: str) -> None:
        self.check_permission("FILE_WRITE_SOURCE")
        queue = self.queue_manager.load()
        task = next((t for t in queue.tasks if t.task_id == task_id), None)
        if task is None:
            raise ValueError(f"Task not found: {task_id}")

        context = load_context()
        user_message = self._build_prompt(task, context)

        for attempt in range(1, task.max_attempts + 1):
            task.attempts = attempt
            task.status = TaskStatus.IN_PROGRESS
            self.queue_manager.update_task(task)

            raw = call_model(system_prompt=_SYSTEM_PROMPT, user_message=user_message)

            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as exc:
                failure = f"Attempt {attempt}: JSON parse error — {exc}"
                task.failure_log.append(failure)
                if attempt >= task.max_attempts:
                    task.status = TaskStatus.ESCALATED
                    self.queue_manager.update_task(task)
                    raise EscalationTriggered(task_id, attempt)
                continue

            try:
                self._write_files(parsed["files"], task_id)
            except ScopeViolation as exc:
                failure = f"Attempt {attempt}: scope violation — {exc}"
                task.failure_log.append(failure)
                self.audit(
                    ActionType.FILE_WRITE,
                    "SCOPE_VIOLATION",
                    Outcome.FAILURE,
                    task_id=task_id,
                    detail=str(exc),
                )
                if attempt >= task.max_attempts:
                    task.status = TaskStatus.ESCALATED
                    self.queue_manager.update_task(task)
                    raise EscalationTriggered(task_id, attempt)
                user_message = self._build_prompt(task, context, error_feedback=failure)
                continue

            lint_code, lint_out, lint_err = run_command(
                self.agent_id,
                self.session_id,
                "ruff check .",
                cwd=str(_PROJECT_DIR),
                task_id=task_id,
            )
            src_dir = _PROJECT_DIR / "src"
            py_files = list(src_dir.rglob("*.py")) if src_dir.exists() else []
            if py_files:
                type_code, type_out, type_err = run_command(
                    self.agent_id,
                    self.session_id,
                    "mypy src/ --ignore-missing-imports",
                    cwd=str(_PROJECT_DIR),
                    task_id=task_id,
                )
            else:
                type_code, type_out, type_err = 0, "No Python files to type-check yet.", ""

            if lint_code == 0 and type_code == 0:
                task.status = TaskStatus.CODE_COMPLETE
                self.queue_manager.update_task(task)
                self.audit(
                    ActionType.FILE_WRITE,
                    "poc/project/",
                    Outcome.SUCCESS,
                    task_id=task_id,
                    detail=f"Code complete on attempt {attempt}",
                )
                return

            # ruff/mypy write errors to stdout; combine both streams for the retry prompt
            lint_detail = (lint_out or lint_err).strip()
            type_detail = (type_out or type_err).strip()
            failure = (
                f"Attempt {attempt}: lint={lint_code} type={type_code}\n"
                f"LINT:\n{lint_detail}\nTYPE:\n{type_detail}"
            )
            task.failure_log.append(failure)
            # Feed errors back into next prompt
            user_message = self._build_prompt(task, context, error_feedback=failure)

        task.status = TaskStatus.ESCALATED
        self.queue_manager.update_task(task)
        raise EscalationTriggered(task_id, task.max_attempts)

    def _write_files(self, files: list[dict[str, str]], task_id: str) -> None:
        for file_spec in files:
            full_path = f"poc/project/{file_spec['path']}"
            try:
                enforce_write_scope(self.agent_id, full_path, "poc/project")
            except ScopeViolation as exc:
                self.audit(
                    ActionType.FILE_WRITE,
                    file_spec["path"],
                    Outcome.FAILURE,
                    task_id=task_id,
                    detail=str(exc),
                )
                raise
            target = _PROJECT_DIR / file_spec["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(file_spec["content"], encoding="utf-8")
            self.audit(
                ActionType.FILE_WRITE,
                file_spec["path"],
                Outcome.SUCCESS,
                task_id=task_id,
            )

    def _build_prompt(
        self,
        task: Task,
        context: dict[str, str],
        error_feedback: str = "",
    ) -> str:
        parts = [
            f"<agents_context>\n{context['agents_md']}\n</agents_context>",
            f"<task_id>{task.task_id}</task_id>",
            f"<title>{task.title}</title>",
            f"<description>\n{task.description}\n</description>",
            "<acceptance_criteria>\n"
            + "\n".join(f"- {c}" for c in task.acceptance_criteria)
            + "\n</acceptance_criteria>",
        ]
        if error_feedback:
            parts.append(f"<error_feedback>\n{error_feedback}\n</error_feedback>")
        return "\n\n".join(parts)
