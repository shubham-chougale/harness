from __future__ import annotations

from pathlib import Path

from agents.base_agent import BaseAgent
from context.loader import load_context
from guardrails.scope_enforcer import ScopeViolation
from orchestrator.task_queue import TaskQueueManager
from schemas.audit import ActionType, Outcome
from schemas.task import Task, TaskStatus
from tools.anthropic_client import call_model
from tools.file_writer import parse_and_validate_model_json, write_files_with_scope
from tools.shell import run_command

_PROJECT_DIR = Path(__file__).parent.parent / "poc" / "project"

_SYSTEM_PROMPT = """
You are the Test Agent (test-agent-v1) in a governed AI agent harness.

You receive source code and a task description. Your job is to write comprehensive
pytest test cases covering: happy path, edge cases, validation failures, and boundary
conditions.

Output ONLY a JSON object — no prose, no markdown — in this schema:
{
  "files": [
    {
      "path": "tests/test_<module_name>.py",
      "content": "full pytest file content as a string"
    }
  ]
}

Rules:
- All test files go in poc/project/tests/ (path should start with tests/)
- Use pytest fixtures and parametrize where appropriate
- Every function tested must have at least: 1 happy path + 1 edge case
- Never write tests that always pass regardless of logic
- Never modify source code
- All paths relative to poc/project/
""".strip()


class TestAgent(BaseAgent):
    def __init__(self, session_id: str, queue_manager: TaskQueueManager) -> None:
        super().__init__("test-agent-v1", session_id)
        self.queue_manager = queue_manager

    def run(self, task_id: str) -> None:
        self.check_permission("FILE_WRITE_TESTS")
        queue = self.queue_manager.load()
        task = next((t for t in queue.tasks if t.task_id == task_id), None)
        if task is None:
            raise ValueError(f"Task not found: {task_id}")

        context = load_context()
        source_snapshot = self._read_source_files()
        user_message = self._build_prompt(task, context, source_snapshot)

        raw = call_model(system_prompt=_SYSTEM_PROMPT, user_message=user_message)
        ok, failure, parsed = parse_and_validate_model_json(raw)
        if not ok:
            self.audit(
                ActionType.FILE_WRITE,
                "test",
                Outcome.FAILURE,
                task_id=task_id,
                detail=failure,
            )
            raise RuntimeError(failure)

        try:
            write_files_with_scope(
                self.agent_id, parsed["files"], task_id,
                "poc/project/tests", _PROJECT_DIR, self.audit,
            )
        except ScopeViolation as exc:
            failure = f"Test agent scope violation: {exc}"
            raise RuntimeError(failure) from exc

        returncode, stdout, stderr = run_command(
            self.agent_id,
            self.session_id,
            f"pytest {_PROJECT_DIR / 'tests'} -v --tb=short",
            cwd=str(_PROJECT_DIR),
            task_id=task_id,
        )

        if returncode == 0:
            task.status = TaskStatus.TESTS_PASSED
            self.queue_manager.update_task(task)
            self.audit(
                ActionType.SHELL_EXEC,
                "pytest",
                Outcome.SUCCESS,
                task_id=task_id,
                detail="All tests passed",
            )
        else:
            failure = f"pytest failed (exit {returncode}):\n{stderr}\n{stdout}"
            task.failure_log.append(failure)
            task.status = TaskStatus.PENDING
            self.queue_manager.update_task(task)
            self.audit(
                ActionType.SHELL_EXEC,
                "pytest",
                Outcome.FAILURE,
                task_id=task_id,
                detail=failure,
            )
            # Signal pipeline to loop back to Code Agent
            raise RuntimeError(f"Tests failed for task {task_id}: {failure}")

    def _read_source_files(self) -> str:
        if not _PROJECT_DIR.exists():
            return "(no source files yet)"
        parts = []
        for p in sorted(_PROJECT_DIR.rglob("*.py")):
            if "tests" not in p.parts:
                rel = p.relative_to(_PROJECT_DIR)
                parts.append(f"=== {rel} ===\n{p.read_text(encoding='utf-8')}")
        return "\n\n".join(parts) if parts else "(no source files yet)"

    def _build_prompt(self, task: Task, context: dict[str, str], source: str) -> str:
        return "\n\n".join([
            f"<agents_context>\n{context['agents_md']}\n</agents_context>",
            f"<task_id>{task.task_id}</task_id>",
            f"<title>{task.title}</title>",
            f"<description>\n{task.description}\n</description>",
            "<acceptance_criteria>\n"
            + "\n".join(f"- {c}" for c in task.acceptance_criteria)
            + "\n</acceptance_criteria>",
            f"<source_code>\n{source}\n</source_code>",
        ])
