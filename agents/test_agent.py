from __future__ import annotations

import subprocess
from pathlib import Path
from typing import NoReturn

from agents.base_agent import BaseAgent
from agents.errors import ErrorCategory, HarnessError
from agents.retry import call_with_retry
from agents.snapshot import build_snapshot
from context.loader import load_context
from guardrails.action_validator import ValidationError
from guardrails.scope_enforcer import ScopeViolation
from orchestrator.task_queue import TaskQueueManager
from schemas.audit import ActionType, Outcome
from schemas.outputs import TesterOutput
from schemas.task import Task, TaskStatus
from tools.anthropic_client import call_model
from tools.file_writer import write_files_with_scope
from tools.shell import run_command

_PROJECT_DIR = Path(__file__).parent.parent / "poc" / "project"
_MAX_TEST_OUTPUT = 4000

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

Examples of ambiguous cases:
1. Source has a function that raises on bad input -> assert with pytest.raises and
   check the message; do not just call it.
2. Source is a pure constant/config module -> one test asserting the actual values is
   enough; do not invent behaviour.
3. Source is only partially implemented for this task -> test only what the task's
   acceptance criteria require; never assert on stubs you cannot see.
""".strip()


class TestAgent(BaseAgent):
    __test__ = False  # not a pytest test class

    allowed_statuses = frozenset({TaskStatus.CODE_COMPLETE})

    def __init__(self, session_id: str, queue_manager: TaskQueueManager) -> None:
        super().__init__("test-agent-v1", session_id)
        self.queue_manager = queue_manager

    def _generate(self, message: str) -> str:
        self.begin_llm_call()
        raw = call_model(
            system_prompt=_SYSTEM_PROMPT,
            user_message=message,
            json_schema=TesterOutput.model_json_schema(),
        )
        self.audit_llm_call(_SYSTEM_PROMPT, message, raw, task_id=self._task_id)
        return raw

    def run(self, task_id: str) -> None:
        self.check_permission("FILE_WRITE_TESTS", task_id=task_id)
        task = self.load_task(self.queue_manager, task_id)
        output = self._generate_tests(task, task_id)
        self._write_tests(task, task_id, output)
        stdout = self._run_pytest(task, task_id)

        task.status = TaskStatus.TESTS_PASSED
        task.test_attempts = 0
        # Hand test output to the Reviewer (gap 4.6) and the human gate (gap 5.7).
        task.test_output = stdout[-_MAX_TEST_OUTPUT:]
        self.queue_manager.update_task(task)
        self.audit(
            ActionType.SHELL_EXEC, "pytest", Outcome.SUCCESS,
            task_id=task_id, detail="All tests passed",
        )

    def _generate_tests(self, task: Task, task_id: str) -> TesterOutput:
        context = load_context()
        source, stats = build_snapshot(
            _PROJECT_DIR, include_tests=False, empty_text="(no source files yet)"
        )
        self.audit(
            ActionType.FILE_READ, "poc/project/", Outcome.SUCCESS,
            task_id=task_id, detail=f"source snapshot: {stats.summary()}",
        )
        try:
            return call_with_retry(
                self._generate, self._build_prompt(task, context, source), TesterOutput
            )
        except HarnessError as exc:
            self.audit(ActionType.FILE_WRITE, "test", Outcome.FAILURE,
                       task_id=task_id, detail=exc.detail)
            raise

    def _write_tests(self, task: Task, task_id: str, output: TesterOutput) -> None:
        try:
            write_files_with_scope(
                self.agent_id, [f.model_dump() for f in output.files], task_id,
                str(_PROJECT_DIR / "tests"), _PROJECT_DIR, self.audit,
                rbac_action="FILE_WRITE_TESTS", session_id=self.session_id,
            )
        except (ScopeViolation, ValidationError, ValueError) as exc:
            self._fail(task, f"Test agent scope/spec violation: {exc}")

    def _run_pytest(self, task: Task, task_id: str) -> str:
        try:
            returncode, stdout, stderr = run_command(
                self.agent_id, self.session_id,
                # Relative args + cwd: the project dir may contain spaces.
                "pytest tests -v --tb=short",
                cwd=str(_PROJECT_DIR), task_id=task_id,
            )
        except subprocess.TimeoutExpired as exc:
            self._fail(task, f"pytest timed out: {exc}")
        if returncode != 0:
            self._fail(task, f"pytest failed (exit {returncode}):\n{stderr}\n{stdout}")
        return stdout

    def _fail(self, task: Task, failure: str) -> NoReturn:
        """Record a test failure against the persisted budget and raise (gap 1.1)."""
        task.test_attempts += 1
        task.failure_log.append(failure)
        exhausted = task.test_attempts >= task.max_attempts
        task.status = TaskStatus.ESCALATED if exhausted else TaskStatus.PENDING
        self.queue_manager.update_task(task)
        self.audit(
            ActionType.SHELL_EXEC, "pytest", Outcome.FAILURE,
            task_id=task.task_id, detail=failure,
        )
        if exhausted:
            self.escalate(task.task_id, f"Test attempts exhausted: {failure}")
        raise HarnessError(
            ErrorCategory.TEST_FAILURE,
            not exhausted,
            f"Tests failed for task {task.task_id} "
            f"(round {task.test_attempts}/{task.max_attempts}): {failure}",
        )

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
