from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from orchestrator.pipeline import Pipeline
from orchestrator.session_manager import SessionManager
from orchestrator.task_queue import TaskQueueManager
from schemas.task import Task, TaskQueue, TaskStatus

_AUDIT_PATCH = "governance.audit._save_log"


def _make_session_manager(tmp_path: Path) -> SessionManager:
    return SessionManager(session_path=tmp_path / "session.json")


def _make_queue_manager(tmp_path: Path, tasks: list[Task] | None = None) -> TaskQueueManager:
    manager = TaskQueueManager(queue_path=tmp_path / "task_queue.json")
    manager.save(TaskQueue(session_id="sess_test", tasks=tasks or []))
    return manager


def _single_task(status: TaskStatus = TaskStatus.PENDING) -> Task:
    return Task(
        task_id="task_001",
        milestone="milestone_1",
        title="Setup repo",
        description="Init project",
        acceptance_criteria=["pyproject.toml exists"],
        status=status,
    )


class TestPipelineNewSession:
    def test_pipeline_calls_planner_on_fresh_start(self, tmp_path: Path) -> None:
        session_mgr = _make_session_manager(tmp_path)
        queue_mgr = _make_queue_manager(tmp_path)

        with patch("orchestrator.pipeline.PlannerAgent") as MockPlanner, \
             patch("orchestrator.pipeline.HumanGate") as MockGate, \
             patch("context.loader.load_context", return_value={"spec": "s", "agents_md": "a"}), \
             patch("context.spec_parser.parse_project_name", return_value="Test Project"), \
             patch("context.spec_parser.parse_milestones", return_value=["milestone_1"]), \
             patch(_AUDIT_PATCH):

            MockPlanner.return_value.run = MagicMock()
            MockGate.return_value.milestone_review = MagicMock(
                return_value=MagicMock(value="APPROVE")
            )

            pipeline = Pipeline(session_mgr, queue_mgr)
            pipeline.run(resume=False)

        MockPlanner.assert_called_once()

    def test_pipeline_does_not_call_planner_on_resume(self, tmp_path: Path) -> None:
        session_mgr = _make_session_manager(tmp_path)
        queue_mgr = _make_queue_manager(tmp_path)
        session_mgr.create_new("Test Project", ["milestone_1"])

        with patch("orchestrator.pipeline.PlannerAgent") as MockPlanner, \
             patch(_AUDIT_PATCH):
            pipeline = Pipeline(session_mgr, queue_mgr)
            pipeline.run(resume=True)

        MockPlanner.assert_not_called()


class TestPipelineTaskFlow:
    def test_full_task_flow_marks_task_done(self, tmp_path: Path) -> None:
        session_mgr = _make_session_manager(tmp_path)
        queue_mgr = _make_queue_manager(tmp_path, [_single_task()])
        session_mgr.create_new("Test Project", ["milestone_1"])

        from agents.human_gate import HumanDecision

        with patch("orchestrator.pipeline.CodeAgent") as MockCode, \
             patch("orchestrator.pipeline.TestAgent") as MockTest, \
             patch("orchestrator.pipeline.ReviewerAgent") as MockReviewer, \
             patch("orchestrator.pipeline.HumanGate") as MockGate, \
             patch(_AUDIT_PATCH):

            def code_run(task_id: str) -> None:
                t = queue_mgr.load().tasks[0]
                t.status = TaskStatus.CODE_COMPLETE
                queue_mgr.update_task(t)

            def test_run(task_id: str) -> None:
                t = queue_mgr.load().tasks[0]
                t.status = TaskStatus.TESTS_PASSED
                queue_mgr.update_task(t)

            def reviewer_run(task_id: str) -> None:
                t = queue_mgr.load().tasks[0]
                t.status = TaskStatus.REVIEW_PASSED
                queue_mgr.update_task(t)

            MockCode.return_value.run = MagicMock(side_effect=code_run)
            MockTest.return_value.run = MagicMock(side_effect=test_run)
            MockReviewer.return_value.run = MagicMock(side_effect=reviewer_run)
            MockGate.return_value.pr_review = MagicMock(return_value=HumanDecision.APPROVE)
            MockGate.return_value.milestone_review = MagicMock(return_value=HumanDecision.APPROVE)

            pipeline = Pipeline(session_mgr, queue_mgr)
            pipeline.run(resume=True)

        assert queue_mgr.load().tasks[0].status == TaskStatus.DONE

    def test_pipeline_pauses_on_human_stop(self, tmp_path: Path) -> None:
        session_mgr = _make_session_manager(tmp_path)
        queue_mgr = _make_queue_manager(tmp_path, [_single_task()])
        session_mgr.create_new("Test Project", ["milestone_1"])

        from agents.human_gate import HumanDecision

        with patch("orchestrator.pipeline.CodeAgent") as MockCode, \
             patch("orchestrator.pipeline.TestAgent") as MockTest, \
             patch("orchestrator.pipeline.ReviewerAgent") as MockReviewer, \
             patch("orchestrator.pipeline.HumanGate") as MockGate, \
             patch(_AUDIT_PATCH):

            def code_run(task_id: str) -> None:
                t = queue_mgr.load().tasks[0]
                t.status = TaskStatus.CODE_COMPLETE
                queue_mgr.update_task(t)

            def test_run(task_id: str) -> None:
                t = queue_mgr.load().tasks[0]
                t.status = TaskStatus.TESTS_PASSED
                queue_mgr.update_task(t)

            def reviewer_run(task_id: str) -> None:
                t = queue_mgr.load().tasks[0]
                t.status = TaskStatus.REVIEW_PASSED
                queue_mgr.update_task(t)

            MockCode.return_value.run = MagicMock(side_effect=code_run)
            MockTest.return_value.run = MagicMock(side_effect=test_run)
            MockReviewer.return_value.run = MagicMock(side_effect=reviewer_run)
            MockGate.return_value.pr_review = MagicMock(return_value=HumanDecision.STOP)

            pipeline = Pipeline(session_mgr, queue_mgr)
            pipeline.run(resume=True)

        assert session_mgr.load().status.value == "paused"

    def test_pipeline_loops_back_on_human_reject(self, tmp_path: Path) -> None:
        session_mgr = _make_session_manager(tmp_path)
        queue_mgr = _make_queue_manager(tmp_path, [_single_task()])
        session_mgr.create_new("Test Project", ["milestone_1"])

        from agents.human_gate import HumanDecision

        code_call_count = {"n": 0}

        with patch("orchestrator.pipeline.CodeAgent") as MockCode, \
             patch("orchestrator.pipeline.TestAgent") as MockTest, \
             patch("orchestrator.pipeline.ReviewerAgent") as MockReviewer, \
             patch("orchestrator.pipeline.HumanGate") as MockGate, \
             patch(_AUDIT_PATCH):

            def code_run(task_id: str) -> None:
                code_call_count["n"] += 1
                t = queue_mgr.load().tasks[0]
                t.status = TaskStatus.CODE_COMPLETE
                queue_mgr.update_task(t)

            def test_run(task_id: str) -> None:
                t = queue_mgr.load().tasks[0]
                t.status = TaskStatus.TESTS_PASSED
                queue_mgr.update_task(t)

            def reviewer_run(task_id: str) -> None:
                t = queue_mgr.load().tasks[0]
                t.status = TaskStatus.REVIEW_PASSED
                queue_mgr.update_task(t)

            def pr_review_side_effect(task_id: str) -> HumanDecision:
                call_n = code_call_count["n"]
                if call_n == 1:
                    # Simulate what _apply_pr_decision does on REJECT — reset task to PENDING
                    t = queue_mgr.load().tasks[0]
                    t.status = TaskStatus.PENDING
                    queue_mgr.update_task(t)
                    return HumanDecision.REJECT
                return HumanDecision.STOP

            MockCode.return_value.run = MagicMock(side_effect=code_run)
            MockTest.return_value.run = MagicMock(side_effect=test_run)
            MockReviewer.return_value.run = MagicMock(side_effect=reviewer_run)
            MockGate.return_value.pr_review = MagicMock(side_effect=pr_review_side_effect)

            pipeline = Pipeline(session_mgr, queue_mgr)
            pipeline.run(resume=True)

        # Code agent ran twice: once for original attempt, once after reject loop-back
        assert code_call_count["n"] == 2
