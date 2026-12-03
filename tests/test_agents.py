from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from agents.code_agent import CodeAgent
from agents.planner_agent import PlannerAgent
from agents.reviewer_agent import ReviewerAgent
from orchestrator.task_queue import TaskQueueManager
from schemas.task import Task, TaskQueue, TaskStatus


def _make_queue(tmp_path: Path, tasks: list[Task] | None = None) -> TaskQueueManager:
    manager = TaskQueueManager(queue_path=tmp_path / "task_queue.json")
    manager.save(TaskQueue(session_id="sess_test", tasks=tasks or []))
    return manager


def _pending_task(task_id: str = "task_001") -> Task:
    return Task(
        task_id=task_id,
        milestone="milestone_1",
        title="Create main.py",
        description="Create a FastAPI app entry point.",
        acceptance_criteria=["src/main.py exists", "health endpoint returns 200"],
        status=TaskStatus.PENDING,
    )


# Patch target for audit: all agents call governance.audit.log_event via self.audit()
_AUDIT_PATCH = "governance.audit._save_log"


class TestPlannerAgent:
    def test_planner_writes_tasks_to_queue(self, tmp_path: Path) -> None:
        manager = _make_queue(tmp_path)
        planner = PlannerAgent(session_id="sess_test", queue_manager=manager)

        model_response = json.dumps({
            "tasks": [
                {
                    "task_id": "task_001",
                    "milestone": "milestone_1",
                    "title": "Repo setup",
                    "description": "Initialize project structure",
                    "acceptance_criteria": ["pyproject.toml exists"],
                    "dependencies": [],
                },
                {
                    "task_id": "task_002",
                    "milestone": "milestone_1",
                    "title": "README",
                    "description": "Create README.md",
                    "acceptance_criteria": ["README.md exists"],
                    "dependencies": ["task_001"],
                },
            ]
        })

        ctx = {"spec": "spec text", "agents_md": "ctx"}
        with patch("agents.planner_agent.call_model", return_value=model_response), \
             patch("agents.planner_agent.load_context", return_value=ctx), \
             patch(_AUDIT_PATCH):
            planner.run()

        queue = manager.load()
        assert len(queue.tasks) == 2
        assert queue.tasks[0].task_id == "task_001"
        assert queue.tasks[1].dependencies == ["task_001"]

    def test_planner_requires_file_read_spec_permission(self) -> None:
        from governance.rbac import check_permission
        check_permission("planner-agent-v1", "FILE_READ_SPEC")

    def test_planner_cannot_write_source(self) -> None:
        from governance.rbac import RBACViolation, check_permission
        with pytest.raises(RBACViolation):
            check_permission("planner-agent-v1", "FILE_WRITE_SOURCE")


class TestCodeAgent:
    def test_code_agent_sets_code_complete_on_success(self, tmp_path: Path) -> None:
        task = _pending_task()
        manager = _make_queue(tmp_path, [task])
        agent = CodeAgent(session_id="sess_test", queue_manager=manager)

        model_response = json.dumps({
            "files": [{"path": "src/main.py", "content": "# main\napp = None\n"}]
        })

        with patch("agents.code_agent.call_model", return_value=model_response), \
             patch("agents.code_agent.load_context", return_value={"agents_md": "ctx"}), \
             patch("agents.code_agent.run_command", return_value=(0, "", "")), \
             patch(_AUDIT_PATCH):
            agent.run("task_001")

        queue = manager.load()
        assert queue.tasks[0].status == TaskStatus.CODE_COMPLETE

    def test_code_agent_escalates_after_max_attempts(self, tmp_path: Path) -> None:
        from guardrails.failure_tracker import EscalationTriggered
        task = _pending_task()
        manager = _make_queue(tmp_path, [task])
        agent = CodeAgent(session_id="sess_test", queue_manager=manager)

        with patch("agents.code_agent.call_model", return_value="not json at all"), \
             patch("agents.code_agent.load_context", return_value={"agents_md": "ctx"}), \
             patch(_AUDIT_PATCH):
            with pytest.raises(EscalationTriggered):
                agent.run("task_001")

        queue = manager.load()
        assert queue.tasks[0].status == TaskStatus.ESCALATED

    def test_code_agent_retries_on_lint_failure_then_succeeds(self, tmp_path: Path) -> None:
        task = _pending_task()
        manager = _make_queue(tmp_path, [task])
        agent = CodeAgent(session_id="sess_test", queue_manager=manager)

        model_response = json.dumps({
            "files": [{"path": "src/main.py", "content": "app = None\n"}]
        })

        # First shell call fails lint, second succeeds
        with patch("agents.code_agent.call_model", return_value=model_response), \
             patch("agents.code_agent.load_context", return_value={"agents_md": "ctx"}), \
             patch("agents.code_agent.run_command", side_effect=[
                 (1, "", "E501 line too long"),  # lint fail attempt 1
                 (1, "", "error: type mismatch"),  # type fail attempt 1
                 (0, "", ""),  # lint pass attempt 2
                 (0, "", ""),  # type pass attempt 2
             ]), \
             patch(_AUDIT_PATCH):
            agent.run("task_001")

        queue = manager.load()
        assert queue.tasks[0].status == TaskStatus.CODE_COMPLETE

    def test_code_agent_cannot_write_tests(self) -> None:
        from governance.rbac import RBACViolation, check_permission
        with pytest.raises(RBACViolation):
            check_permission("code-agent-v1", "FILE_WRITE_TESTS")


class TestTestAgent:
    def test_test_agent_marks_tests_passed_on_success(self, tmp_path: Path) -> None:
        from agents.test_agent import TestAgent as HarnessTestAgent
        task = Task(
            task_id="task_001", milestone="m1", title="T",
            description="d", acceptance_criteria=["a"],
            status=TaskStatus.CODE_COMPLETE,
        )
        manager = _make_queue(tmp_path, [task])
        agent = HarnessTestAgent(session_id="sess_test", queue_manager=manager)

        model_response = json.dumps({
            "files": [{"path": "tests/test_main.py", "content": "def test_ok(): pass\n"}]
        })

        with patch("agents.test_agent.call_model", return_value=model_response), \
             patch("agents.test_agent.load_context", return_value={"agents_md": "ctx"}), \
             patch("agents.test_agent.run_command", return_value=(0, "1 passed", "")), \
             patch(_AUDIT_PATCH):
            agent.run("task_001")

        queue = manager.load()
        assert queue.tasks[0].status == TaskStatus.TESTS_PASSED

    def test_test_agent_raises_on_pytest_failure(self, tmp_path: Path) -> None:
        from agents.test_agent import TestAgent as HarnessTestAgent
        task = Task(
            task_id="task_001", milestone="m1", title="T",
            description="d", acceptance_criteria=["a"],
            status=TaskStatus.CODE_COMPLETE,
        )
        manager = _make_queue(tmp_path, [task])
        agent = HarnessTestAgent(session_id="sess_test", queue_manager=manager)

        model_response = json.dumps({
            "files": [{"path": "tests/test_main.py", "content": "def test_fail(): assert False\n"}]
        })

        with patch("agents.test_agent.call_model", return_value=model_response), \
             patch("agents.test_agent.load_context", return_value={"agents_md": "ctx"}), \
             patch("agents.test_agent.run_command", return_value=(1, "", "AssertionError")), \
             patch(_AUDIT_PATCH):
            with pytest.raises(RuntimeError, match="Tests failed"):
                agent.run("task_001")

    def test_test_agent_cannot_modify_source(self) -> None:
        from governance.rbac import RBACViolation, check_permission
        with pytest.raises(RBACViolation):
            check_permission("test-agent-v1", "FILE_WRITE_SOURCE")


class TestReviewerAgent:
    def test_reviewer_sets_review_passed(self, tmp_path: Path) -> None:
        task = Task(
            task_id="task_001", milestone="m1", title="T",
            description="d", acceptance_criteria=["a"],
            status=TaskStatus.TESTS_PASSED,
        )
        manager = _make_queue(tmp_path, [task])
        agent = ReviewerAgent(session_id="sess_test", queue_manager=manager)

        model_response = json.dumps({
            "passed": True,
            "issues": [],
            "recommendations": ["Add type hints"],
        })

        with patch("agents.reviewer_agent.call_model", return_value=model_response), \
             patch("agents.reviewer_agent.load_context", return_value={"agents_md": "ctx"}), \
             patch(_AUDIT_PATCH):
            agent.run("task_001")

        queue = manager.load()
        assert queue.tasks[0].status == TaskStatus.REVIEW_PASSED
        notes = queue.tasks[0].review_notes
        assert notes is not None
        assert notes["passed"] is True

    def test_reviewer_sets_pending_on_critical_issue(self, tmp_path: Path) -> None:
        task = Task(
            task_id="task_001", milestone="m1", title="T",
            description="d", acceptance_criteria=["a"],
            status=TaskStatus.TESTS_PASSED,
        )
        manager = _make_queue(tmp_path, [task])
        agent = ReviewerAgent(session_id="sess_test", queue_manager=manager)

        model_response = json.dumps({
            "passed": False,
            "issues": [{"severity": "critical", "location": "src/main.py:10",
                         "description": "Hardcoded secret"}],
            "recommendations": [],
        })

        with patch("agents.reviewer_agent.call_model", return_value=model_response), \
             patch("agents.reviewer_agent.load_context", return_value={"agents_md": "ctx"}), \
             patch(_AUDIT_PATCH):
            agent.run("task_001")

        queue = manager.load()
        assert queue.tasks[0].status == TaskStatus.PENDING

    def test_reviewer_cannot_run_shell(self) -> None:
        from governance.rbac import RBACViolation, check_permission
        with pytest.raises(RBACViolation):
            check_permission("reviewer-agent-v1", "SHELL_EXEC")
