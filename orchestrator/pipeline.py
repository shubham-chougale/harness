from __future__ import annotations

import structlog
from rich.console import Console

from agents.code_agent import CodeAgent
from agents.errors import ErrorCategory, HarnessError
from agents.human_gate import HumanDecision, HumanGate
from agents.planner_agent import PlannerAgent
from agents.reviewer_agent import ReviewerAgent
from agents.test_agent import TestAgent
from governance.audit import log_escalation, log_event
from guardrails.failure_tracker import EscalationTriggered
from orchestrator.session_manager import SessionManager, default_operator
from orchestrator.task_queue import TaskQueueManager, resume_step
from schemas.audit import ActionType, Outcome
from schemas.session import MilestoneStatus, Session, SessionStatus
from schemas.task import Task, TaskStatus
from tools.config import configure_logging, harness_max_attempts

log = structlog.get_logger()
console = Console()

_REJECT_MARKER = "MILESTONE_REJECT"


class Pipeline:
    def __init__(self, session_manager: SessionManager, queue_manager: TaskQueueManager) -> None:
        self.session_manager = session_manager
        self.queue_manager = queue_manager
        self._retries: dict[str, int] = {}

    def run(self, resume: bool = False) -> None:
        configure_logging()
        if resume and self.session_manager.exists():
            session = self.session_manager.load()
            if session.status != SessionStatus.ACTIVE:
                self.session_manager.mark_active(session)
            log_event(
                session_id=session.session_id,
                agent_id="orchestrator",
                action_type=ActionType.PIPELINE_RESUME,
                resource="orchestrator.pipeline",
                outcome=Outcome.SUCCESS,
                detail=f"Resuming from task: {session.resume_from_task}",
                triggered_by="orchestrator.pipeline.Pipeline.run",
            )
            log.info(
                "pipeline.resume",
                session_id=session.session_id,
                resume_from=session.resume_from_task,
            )
        else:
            session = self._start_new_session()
            if not self._plan(session):
                return

        milestones = self.queue_manager.all_milestones()
        human_gate = HumanGate(session.session_id, self.queue_manager)
        for milestone in milestones:
            state = session.milestones.get(milestone)
            if state and state.status == MilestoneStatus.COMPLETE:
                log.info("pipeline.milestone.skip", milestone=milestone)
                continue
            if self._run_milestone(session, milestone, milestones, human_gate):
                return

        console.print("\n[bold green]All milestones complete. Pipeline finished.[/bold green]")

    def _start_new_session(self) -> Session:
        from context.loader import load_context
        from context.spec_parser import parse_milestones, parse_project_name

        context = load_context()
        project_name = parse_project_name(context["spec"])
        milestones = parse_milestones(context["spec"])
        session = self.session_manager.create_new(project_name, milestones)
        log_event(
            session_id=session.session_id,
            agent_id="orchestrator",
            action_type=ActionType.PIPELINE_START,
            resource="orchestrator.pipeline",
            outcome=Outcome.SUCCESS,
            detail=f"New session: {session.session_id}",
            triggered_by="orchestrator.pipeline.Pipeline.run",
        )
        log.info("pipeline.start", session_id=session.session_id, project=project_name)
        return session

    def _plan(self, session: Session) -> bool:
        """Run the planner. Malformed output escalates the session instead of crashing."""
        try:
            PlannerAgent(session.session_id, self.queue_manager).run()
        except HarnessError as err:
            log.error("pipeline.planner_failed", category=err.category.value, detail=err.detail)
            self._log_escalation(session.session_id, "planner", err.detail)
            self.session_manager.mark_escalated(session, f"Planner failed: {err.detail}")
            return False
        return True

    def _run_milestone(
        self, session: Session, milestone: str, milestones: list[str], gate: HumanGate
    ) -> bool:
        """Run one milestone to completion. Returns True if the pipeline must stop."""
        self.session_manager.set_milestone_status(session, milestone, MilestoneStatus.IN_PROGRESS)
        console.rule(f"[bold blue]Milestone: {milestone}[/bold blue]")

        while True:
            while True:
                task = self.queue_manager.next_actionable_task(
                    milestone=milestone, resume_from=session.resume_from_task
                )
                if task is None:
                    break
                if self._run_task(session, task, gate):
                    return True

            if not self.queue_manager.is_milestone_complete(milestone):
                return self._blocked(session, milestone)
            decision = gate.milestone_review(milestone)
            if decision == HumanDecision.STOP:
                self.session_manager.mark_stopped(session)
                return True
            if decision == HumanDecision.APPROVE:
                self._approve_milestone(session, milestone, milestones)
                return False
            if self._reopen_milestone(session, milestone, gate):
                return True

    def _blocked(self, session: Session, milestone: str) -> bool:
        """No actionable task and milestone incomplete: always stop the session.

        Either a task awaits a human (escalated/failed) or the milestone is
        deadlocked (e.g. pending tasks with unsatisfiable dependencies); both are
        recorded as an escalated session with a clear detail.
        """
        tasks = self.queue_manager.milestone_tasks(milestone)
        stuck = [
            t.task_id for t in tasks if t.status in (TaskStatus.ESCALATED, TaskStatus.FAILED)
        ]
        if stuck:
            detail = f"Milestone {milestone} blocked by escalated/failed tasks: {stuck}"
        else:
            waiting = [t.task_id for t in tasks if t.status != TaskStatus.DONE]
            detail = (
                f"Milestone {milestone} is deadlocked: no actionable task and nothing "
                f"escalated; unfinished tasks (check dependencies): {waiting}"
            )
        self.session_manager.mark_escalated(session, detail)
        console.print(f"[red]{detail}[/red]")
        return True

    def _approve_milestone(
        self, session: Session, milestone: str, milestones: list[str]
    ) -> None:
        operator = default_operator()
        self.session_manager.set_milestone_status(
            session, milestone, MilestoneStatus.COMPLETE, approved_by=operator
        )
        log_event(
            session_id=session.session_id,
            agent_id="orchestrator",
            action_type=ActionType.MILESTONE_COMPLETE,
            resource=milestone,
            outcome=Outcome.SUCCESS,
            milestone=milestone,
            detail=f"Approved by {operator}",
            triggered_by="orchestrator.pipeline.Pipeline.run",
        )
        self.session_manager.advance_milestone(session, milestones)

    def _reopen_milestone(self, session: Session, milestone: str, gate: HumanGate) -> bool:
        """Milestone REJECT (gap 1.3): re-open its tasks, or fail the session after budget.

        The round count is persisted in the first task's failure_log so it survives
        resume. Returns True if the session was failed and the pipeline must stop.
        """
        tasks = self.queue_manager.milestone_tasks(milestone)
        rounds = sum(1 for f in tasks[0].failure_log if f.startswith(_REJECT_MARKER)) + 1
        notes = getattr(gate, "milestone_notes", "")
        notes = notes if isinstance(notes, str) else ""
        if rounds > harness_max_attempts():
            self.session_manager.mark_failed(
                session, f"Milestone {milestone} rejected {rounds} times; budget exhausted"
            )
            return True
        for t in tasks:
            if t is tasks[0]:
                t.failure_log.append(f"{_REJECT_MARKER} round {rounds}: {notes or '(no notes)'}")
            self._reset_budget(t)
            t.status = TaskStatus.PENDING
            t.pr_approved = False
            t.human_notes = notes or t.human_notes
            self.queue_manager.update_task(t)
        self.session_manager.set_milestone_status(session, milestone, MilestoneStatus.IN_PROGRESS)
        log.info("pipeline.milestone.reopened", milestone=milestone, round=rounds)
        return False

    @staticmethod
    def _reset_budget(task: Task) -> None:
        """A human decision grants a fresh automatic-retry budget."""
        task.attempts = 0
        task.test_attempts = 0
        task.review_attempts = 0

    def _run_task(self, session: Session, task: Task, gate: HumanGate) -> bool:
        """Run one task from its resume step through the gate. Returns True to stop."""
        task_id = task.task_id
        step = resume_step(task)
        self.session_manager.set_resume_pointer(session, task_id)
        console.print(f"\n[cyan]Task:[/cyan] {task_id} — {task.title} (step: {step})")
        if step is None:
            self.session_manager.mark_failed(
                session, f"Task {task_id} in status '{task.status.value}' is not resumable"
            )
            return True
        try:
            if not self._run_stages(session, task_id, step):
                return False  # review failed with budget left; task is PENDING again
        except EscalationTriggered as exc:
            return self._escalate(session, task_id, gate, str(exc), already_logged=True)
        except HarnessError as err:
            return self._route_error(session, task_id, gate, err)

        decision = gate.pr_review(task_id)
        if decision == HumanDecision.STOP:
            self.session_manager.mark_stopped(session)
            return True
        if decision in (HumanDecision.REJECT, HumanDecision.MODIFY):
            self._grant_fresh_budget(task_id)
            return False
        self._finish(task_id)
        return False

    def _finish(self, task_id: str) -> None:
        self._mark_done(task_id)
        self._retries.pop(task_id, None)

    def _run_stages(self, session: Session, task_id: str, step: str = "code") -> bool:
        """Run code -> test -> review from `step` onward. True if the review passed.

        step "human_gate" means review already passed: no agent runs.
        """
        stages = (("code", CodeAgent), ("test", TestAgent), ("review", ReviewerAgent))
        names = [name for name, _ in stages]
        start = names.index(step) if step in names else len(stages)
        for _, agent_cls in stages[start:]:
            agent_cls(session.session_id, self.queue_manager).run(task_id)
        task = next(t for t in self.queue_manager.load().tasks if t.task_id == task_id)
        return task.status == TaskStatus.REVIEW_PASSED

    def _route_error(
        self, session: Session, task_id: str, gate: HumanGate, err: HarnessError
    ) -> bool:
        """Route by category: retryable -> retry (bounded), otherwise escalate (gap 2.1)."""
        count = self._retries.get(task_id, 0) + 1
        self._retries[task_id] = count
        if err.retryable and count <= harness_max_attempts():
            log.warning("pipeline.retry", task_id=task_id, category=err.category.value, n=count)
            self._set_status(task_id, TaskStatus.PENDING, only_from={TaskStatus.IN_PROGRESS})
            return False
        if err.category != ErrorCategory.TEST_FAILURE:
            self._append_failure(task_id, f"{err.category.value}: {err.detail}")
        # Test/review budget exhaustion is already audited by the agent itself.
        agent_logged = err.category in (ErrorCategory.TEST_FAILURE, ErrorCategory.REVIEW_FAILURE)
        return self._escalate(session, task_id, gate, err.detail, already_logged=agent_logged)

    def _escalate(
        self,
        session: Session,
        task_id: str,
        gate: HumanGate,
        detail: str,
        already_logged: bool = False,
    ) -> bool:
        console.print(f"[red]Escalation: {task_id}[/red]")
        self._set_status(task_id, TaskStatus.ESCALATED)
        if not already_logged:
            self._log_escalation(session.session_id, task_id, detail)
        decision = gate.escalation_review(task_id)
        if decision == HumanDecision.STOP:
            self.session_manager.mark_escalated(session, f"{task_id}: {detail}"[:500])
            return True
        self._grant_fresh_budget(task_id)
        return False

    def _log_escalation(self, session_id: str, resource: str, detail: str) -> None:
        log_escalation(
            session_id=session_id,
            agent_id="orchestrator",
            task_id=resource,
            detail=detail[:500],
        )

    def _grant_fresh_budget(self, task_id: str) -> None:
        self._retries.pop(task_id, None)
        queue = self.queue_manager.load()
        task = next((t for t in queue.tasks if t.task_id == task_id), None)
        if task is not None:
            self._reset_budget(task)
            self.queue_manager.update_task(task)

    def _set_status(
        self, task_id: str, status: TaskStatus, only_from: set[TaskStatus] | None = None
    ) -> None:
        task = next((t for t in self.queue_manager.load().tasks if t.task_id == task_id), None)
        if task is None or (only_from and task.status not in only_from):
            return
        task.status = status
        self.queue_manager.update_task(task)

    def _append_failure(self, task_id: str, entry: str) -> None:
        task = next((t for t in self.queue_manager.load().tasks if t.task_id == task_id), None)
        if task is not None:
            task.failure_log.append(entry)
            self.queue_manager.update_task(task)

    def _mark_done(self, task_id: str) -> None:
        self._set_status(task_id, TaskStatus.DONE)
