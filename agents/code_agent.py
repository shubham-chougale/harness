from __future__ import annotations

import subprocess
from pathlib import Path

from agents.base_agent import BaseAgent
from agents.errors import ErrorCategory, HarnessError
from agents.retry import parse_model, with_feedback
from context.loader import load_context
from guardrails.failure_tracker import EscalationTriggered
from guardrails.scope_enforcer import ScopeViolation
from orchestrator.task_queue import TaskQueueManager
from schemas.audit import ActionType, Outcome
from schemas.outputs import CoderOutput
from schemas.task import Task, TaskStatus
from tools.anthropic_client import call_model
from tools.file_writer import write_files_with_scope
from tools.shell import run_command

_PROJECT_DIR = Path(__file__).parent.parent / "poc" / "project"
_MAX_PRIOR_FAILURES = 3
_MAX_FAILURE_CHARS = 2000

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
- If <human_notes>, <prior_failures> or <error_feedback> are present, address them
  explicitly: human notes override the original description where they conflict.

Examples of ambiguous cases:
1. Task needs a helper used by one function -> put it in the same module as a private
   function; do not create a new package.
2. Task mentions tests -> still write only source files; the Test Agent writes tests.
3. <error_feedback> shows a ruff/mypy error -> resend the COMPLETE corrected file(s),
   not a diff.
""".strip()


class CodeAgent(BaseAgent):
    allowed_statuses = frozenset({TaskStatus.PENDING, TaskStatus.IN_PROGRESS})

    def __init__(self, session_id: str, queue_manager: TaskQueueManager) -> None:
        super().__init__("code-agent-v1", session_id)
        self.queue_manager = queue_manager

    def run(self, task_id: str) -> None:
        self.check_permission("FILE_WRITE_SOURCE", task_id=task_id)
        task = self.load_task(self.queue_manager, task_id)
        context = load_context()
        prior = list(task.failure_log)  # failures from earlier rounds (gap 5.2)
        feedback = ""

        for attempt in range(1, task.max_attempts + 1):
            task.attempts = attempt
            task.status = TaskStatus.IN_PROGRESS
            self.queue_manager.update_task(task)

            message = with_feedback(self._build_prompt(task, context, prior), feedback)
            failure = self._attempt(task, message, attempt)
            if failure is None:
                return
            task.failure_log.append(failure)
            feedback = failure

        task.status = TaskStatus.ESCALATED
        self.queue_manager.update_task(task)
        self.escalate(
            task_id, f"Code attempts exhausted ({task.max_attempts}): {feedback}"
        )
        raise EscalationTriggered(task_id, task.max_attempts)

    def _attempt(self, task: Task, message: str, attempt: int) -> str | None:
        """One generate-write-check cycle. Returns a failure string, or None on success."""
        try:
            self.begin_llm_call()
            raw = call_model(
                system_prompt=_SYSTEM_PROMPT,
                user_message=message,
                json_schema=CoderOutput.model_json_schema(),
            )
            self.audit_llm_call(_SYSTEM_PROMPT, message, raw, task_id=task.task_id)
            parsed = parse_model(raw, CoderOutput)
        except HarnessError as exc:
            if not exc.retryable:
                raise
            return f"Attempt {attempt}: {exc.detail}"

        try:
            write_files_with_scope(
                self.agent_id,
                [f.model_dump() for f in parsed.files],
                task.task_id,
                str(_PROJECT_DIR),
                _PROJECT_DIR,
                self.audit,
                rbac_action="FILE_WRITE_SOURCE",
                session_id=self.session_id,
            )
        except ScopeViolation as exc:
            return f"Attempt {attempt}: scope violation — {exc}"
        except ValueError as exc:
            return f"Attempt {attempt}: invalid file spec — {exc}"

        try:
            failure = self._run_checks(task.task_id, attempt)
        except HarnessError as exc:
            return f"Attempt {attempt}: {exc.detail}"
        if failure is not None:
            return failure

        task.status = TaskStatus.CODE_COMPLETE
        self.queue_manager.update_task(task)
        self.audit(
            ActionType.FILE_WRITE,
            "poc/project/",
            Outcome.SUCCESS,
            task_id=task.task_id,
            detail=f"Code complete on attempt {attempt}",
        )
        return None

    def _run_checks(self, task_id: str, attempt: int) -> str | None:
        """Run ruff and mypy; return a failure description or None if both pass."""
        try:
            lint_code, lint_out, lint_err = run_command(
                self.agent_id, self.session_id, "ruff check .",
                cwd=str(_PROJECT_DIR), task_id=task_id,
            )
            src_dir = _PROJECT_DIR / "src"
            if src_dir.exists() and any(src_dir.rglob("*.py")):
                type_code, type_out, type_err = run_command(
                    self.agent_id, self.session_id, "mypy src/ --ignore-missing-imports",
                    cwd=str(_PROJECT_DIR), task_id=task_id,
                )
            else:
                type_code, type_out, type_err = 0, "No Python files to type-check yet.", ""
        except subprocess.TimeoutExpired as exc:
            detail = f"lint/type check timed out: {exc}"
            raise HarnessError(ErrorCategory.TIMEOUT, True, detail) from exc

        if lint_code == 0 and type_code == 0:
            return None
        # ruff/mypy write errors to stdout; combine both streams for the retry prompt
        return (
            f"Attempt {attempt}: lint={lint_code} type={type_code}\n"
            f"LINT:\n{(lint_out or lint_err).strip()}\nTYPE:\n{(type_out or type_err).strip()}"
        )

    def _build_prompt(
        self,
        task: Task,
        context: dict[str, str],
        prior_failures: list[str] | None = None,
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
        if task.human_notes:
            parts.append(f"<human_notes>\n{task.human_notes}\n</human_notes>")
        if prior_failures:
            recent = [f[:_MAX_FAILURE_CHARS] for f in prior_failures[-_MAX_PRIOR_FAILURES:]]
            parts.append(
                "<prior_failures>\n" + "\n---\n".join(recent) + "\n</prior_failures>"
            )
        return "\n\n".join(parts)
