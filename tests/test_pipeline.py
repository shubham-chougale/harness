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
                    # Simulate what _apply_pr_decision does on REJECT â€” reset task to PENDING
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


# ---------------------------------------------------------------------------
# Gap-analysis hardening tests
# ---------------------------------------------------------------------------
from agents.errors import ErrorCategory, HarnessError  # noqa: E402
from agents.human_gate import HumanDecision  # noqa: E402


class TestPipelineErrorRouting:
    def test_planner_malformed_output_escalates_session_not_crash(self, tmp_path: Path) -> None:
        session_mgr = _make_session_manager(tmp_path)
        queue_mgr = _make_queue_manager(tmp_path)
        err = HarnessError(ErrorCategory.MODEL_OUTPUT, False, "bad plan")
        with patch("orchestrator.pipeline.PlannerAgent") as MockPlanner, \
             patch("orchestrator.pipeline.HumanGate"), \
             patch("context.loader.load_context", return_value={"spec": "s", "agents_md": "a"}), \
             patch(_AUDIT_PATCH):
            MockPlanner.return_value.run = MagicMock(side_effect=err)
            Pipeline(session_mgr, queue_mgr).run(resume=False)  # must not raise
        s = session_mgr.load()
        assert s.status.value == "escalated"
        assert "bad plan" in (s.error_detail or "")

    def test_non_retryable_error_goes_to_escalation_review(self, tmp_path: Path) -> None:
        session_mgr = _make_session_manager(tmp_path)
        queue_mgr = _make_queue_manager(tmp_path, [_single_task()])
        session_mgr.create_new("P", ["milestone_1"])
        err = HarnessError(ErrorCategory.REVIEW_FAILURE, False, "budget gone")
        with patch("orchestrator.pipeline.CodeAgent") as MockCode, \
             patch("orchestrator.pipeline.TestAgent"), \
             patch("orchestrator.pipeline.ReviewerAgent"), \
             patch("orchestrator.pipeline.HumanGate") as MockGate, \
             patch(_AUDIT_PATCH):
            MockCode.return_value.run = MagicMock(side_effect=err)
            MockGate.return_value.escalation_review = MagicMock(return_value=HumanDecision.STOP)
            Pipeline(session_mgr, queue_mgr).run(resume=True)
        MockGate.return_value.escalation_review.assert_called_once_with("task_001")
        assert queue_mgr.load().tasks[0].status == TaskStatus.ESCALATED
        assert session_mgr.load().status.value == "escalated"

    def test_retryable_error_retries_without_human(self, tmp_path: Path) -> None:
        session_mgr = _make_session_manager(tmp_path)
        queue_mgr = _make_queue_manager(tmp_path, [_single_task()])
        session_mgr.create_new("P", ["milestone_1"])
        calls = {"n": 0}

        def code_run(task_id: str) -> None:
            calls["n"] += 1
            if calls["n"] == 1:
                raise HarnessError(ErrorCategory.TIMEOUT, True, "slow")
            t = queue_mgr.load().tasks[0]
            t.status = TaskStatus.REVIEW_PASSED
            queue_mgr.update_task(t)

        with patch("orchestrator.pipeline.CodeAgent") as MockCode, \
             patch("orchestrator.pipeline.TestAgent"), \
             patch("orchestrator.pipeline.ReviewerAgent"), \
             patch("orchestrator.pipeline.HumanGate") as MockGate, \
             patch(_AUDIT_PATCH):
            MockCode.return_value.run = MagicMock(side_effect=code_run)
            MockGate.return_value.pr_review = MagicMock(return_value=HumanDecision.APPROVE)
            MockGate.return_value.milestone_review = MagicMock(return_value=HumanDecision.APPROVE)
            Pipeline(session_mgr, queue_mgr).run(resume=True)
        assert calls["n"] == 2
        MockGate.return_value.escalation_review.assert_not_called()
        assert queue_mgr.load().tasks[0].status == TaskStatus.DONE

    def test_human_escalation_resets_budget(self, tmp_path: Path) -> None:
        session_mgr = _make_session_manager(tmp_path)
        task = _single_task()
        task.test_attempts = 3
        task.review_attempts = 3
        queue_mgr = _make_queue_manager(tmp_path, [task])
        session_mgr.create_new("P", ["milestone_1"])
        err = HarnessError(ErrorCategory.TEST_FAILURE, False, "x")
        with patch("orchestrator.pipeline.CodeAgent") as MockCode, \
             patch("orchestrator.pipeline.TestAgent"), \
             patch("orchestrator.pipeline.ReviewerAgent"), \
             patch("orchestrator.pipeline.HumanGate") as MockGate, \
             patch(_AUDIT_PATCH):
            MockCode.return_value.run = MagicMock(side_effect=[err, HarnessError(
                ErrorCategory.CLI, False, "stop here")])
            decisions = iter([HumanDecision.MODIFY, HumanDecision.STOP])
            MockGate.return_value.escalation_review = MagicMock(
                side_effect=lambda tid: next(decisions))
            Pipeline(session_mgr, queue_mgr).run(resume=True)
        t = queue_mgr.load().tasks[0]
        assert t.test_attempts == 0 and t.review_attempts == 0


class TestMilestoneReject:
    def _run(
        self, tmp_path: Path, decisions: list[HumanDecision]
    ) -> tuple[SessionManager, TaskQueueManager, int]:
        session_mgr = _make_session_manager(tmp_path)
        queue_mgr = _make_queue_manager(tmp_path, [_single_task(TaskStatus.DONE)])
        session_mgr.create_new("P", ["milestone_1"])
        runs = {"n": 0}

        def code_run(task_id: str) -> None:
            runs["n"] += 1
            t = queue_mgr.load().tasks[0]
            t.status = TaskStatus.REVIEW_PASSED
            queue_mgr.update_task(t)

        with patch("orchestrator.pipeline.CodeAgent") as MockCode, \
             patch("orchestrator.pipeline.TestAgent"), \
             patch("orchestrator.pipeline.ReviewerAgent"), \
             patch("orchestrator.pipeline.HumanGate") as MockGate, \
             patch(_AUDIT_PATCH):
            MockCode.return_value.run = MagicMock(side_effect=code_run)
            MockGate.return_value.pr_review = MagicMock(return_value=HumanDecision.APPROVE)
            it = iter(decisions)
            MockGate.return_value.milestone_review = MagicMock(side_effect=lambda m: next(it))
            MockGate.return_value.milestone_notes = "tighten errors"
            Pipeline(session_mgr, queue_mgr).run(resume=True)
        return session_mgr, queue_mgr, runs["n"]

    def test_reject_reopens_tasks_with_notes_then_completes(self, tmp_path: Path) -> None:
        session_mgr, queue_mgr, runs = self._run(
            tmp_path, [HumanDecision.REJECT, HumanDecision.APPROVE])
        assert runs == 1  # task re-ran after reopen
        t = queue_mgr.load().tasks[0]
        assert t.human_notes == "tighten errors"
        assert any(f.startswith("MILESTONE_REJECT") for f in t.failure_log)
        s = session_mgr.load()
        assert s.milestones["milestone_1"].status.value == "complete"

    def test_reject_budget_exhaustion_fails_session(self, tmp_path: Path) -> None:
        session_mgr, _, runs = self._run(tmp_path, [HumanDecision.REJECT] * 10)
        assert session_mgr.load().status.value == "failed"
        assert runs == 3



class TestPipelineResumeStep:
    def _run(
        self, tmp_path: Path, status: TaskStatus
    ) -> tuple[TaskQueueManager, dict[str, MagicMock], MagicMock]:
        session_mgr = _make_session_manager(tmp_path)
        queue_mgr = _make_queue_manager(tmp_path, [_single_task(status)])
        session_mgr.create_new("P", ["milestone_1"])

        def setter(new: TaskStatus) -> MagicMock:
            def run(task_id: str) -> None:
                t = queue_mgr.load().tasks[0]
                t.status = new
                queue_mgr.update_task(t)

            return MagicMock(side_effect=run)

        with patch("orchestrator.pipeline.CodeAgent") as code, \
             patch("orchestrator.pipeline.TestAgent") as test, \
             patch("orchestrator.pipeline.ReviewerAgent") as review, \
             patch("orchestrator.pipeline.HumanGate") as gate, \
             patch(_AUDIT_PATCH):
            code.return_value.run = setter(TaskStatus.CODE_COMPLETE)
            test.return_value.run = setter(TaskStatus.TESTS_PASSED)
            review.return_value.run = setter(TaskStatus.REVIEW_PASSED)
            gate.return_value.pr_review = MagicMock(return_value=HumanDecision.APPROVE)
            gate.return_value.milestone_review = MagicMock(return_value=HumanDecision.APPROVE)
            Pipeline(session_mgr, queue_mgr).run(resume=True)
        agents = {"code": code, "test": test, "review": review}
        return queue_mgr, {k: v.return_value.run for k, v in agents.items()}, gate

    def test_code_complete_task_resumes_at_test_step(self, tmp_path: Path) -> None:
        queue_mgr, runs, _ = self._run(tmp_path, TaskStatus.CODE_COMPLETE)
        runs["code"].assert_not_called()  # coding is not redone
        runs["test"].assert_called_once_with("task_001")
        runs["review"].assert_called_once_with("task_001")
        assert queue_mgr.load().tasks[0].status == TaskStatus.DONE

    def test_review_passed_task_goes_straight_to_human_gate(self, tmp_path: Path) -> None:
        queue_mgr, runs, gate = self._run(tmp_path, TaskStatus.REVIEW_PASSED)
        for run in runs.values():
            run.assert_not_called()
        gate.return_value.pr_review.assert_called_once_with("task_001")
        assert queue_mgr.load().tasks[0].status == TaskStatus.DONE
