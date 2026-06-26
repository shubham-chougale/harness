from __future__ import annotations

import structlog
from rich.console import Console

from agents.code_agent import CodeAgent
from agents.human_gate import HumanDecision, HumanGate
from agents.planner_agent import PlannerAgent
from agents.reviewer_agent import ReviewerAgent
from agents.test_agent import TestAgent
from governance.audit import log_event
from guardrails.failure_tracker import EscalationTriggered
from orchestrator.session_manager import SessionManager
from orchestrator.task_queue import TaskQueueManager
from schemas.audit import ActionType, Outcome
from schemas.session import MilestoneStatus
from schemas.task import TaskStatus

log = structlog.get_logger()
console = Console()


class Pipeline:
    def __init__(self, session_manager: SessionManager, queue_manager: TaskQueueManager) -> None:
        self.session_manager = session_manager
        self.queue_manager = queue_manager

    def run(self, resume: bool = False) -> None:
        if resume and self.session_manager.exists():
            session = self.session_manager.load()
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

            planner = PlannerAgent(session.session_id, self.queue_manager)
            planner.run()

        milestones = self.queue_manager.all_milestones()
        human_gate = HumanGate(session.session_id, self.queue_manager)

        for milestone in milestones:
            if session.milestones.get(milestone) and \
               session.milestones[milestone].status == MilestoneStatus.COMPLETE:
                log.info("pipeline.milestone.skip", milestone=milestone)
                continue

            self.session_manager.set_milestone_status(
                session, milestone, MilestoneStatus.IN_PROGRESS
            )
            console.rule(f"[bold blue]Milestone: {milestone}[/bold blue]")

            while True:
                task = self.queue_manager.next_pending_task(milestone=milestone)
                if task is None:
                    break

                self.session_manager.set_resume_pointer(session, task.task_id)
                console.print(f"\n[cyan]Task:[/cyan] {task.task_id} — {task.title}")

                # Code Agent
                code_agent = CodeAgent(session.session_id, self.queue_manager)
                try:
                    code_agent.run(task.task_id)
                except EscalationTriggered:
                    console.print(f"[red]Escalation: {task.task_id}[/red]")
                    decision = human_gate.escalation_review(task.task_id)
                    if decision == HumanDecision.STOP:
                        self.session_manager.mark_stopped(session)
                        return
                    continue

                # Test Agent
                test_agent = TestAgent(session.session_id, self.queue_manager)
                try:
                    test_agent.run(task.task_id)
                except RuntimeError:
                    log.warning("pipeline.test_failed", task_id=task.task_id)
                    continue

                # Reviewer Agent
                reviewer = ReviewerAgent(session.session_id, self.queue_manager)
                reviewer.run(task.task_id)

                # Human Gate — PR Review
                decision = human_gate.pr_review(task.task_id)
                if decision == HumanDecision.STOP:
                    self.session_manager.mark_stopped(session)
                    return
                if decision in (HumanDecision.REJECT, HumanDecision.MODIFY):
                    continue

                # Mark done
                queue = self.queue_manager.load()
                t = next(x for x in queue.tasks if x.task_id == task.task_id)
                t.status = TaskStatus.DONE
                self.queue_manager.update_task(t)

            # Milestone complete — human review
            if self.queue_manager.is_milestone_complete(milestone):
                decision = human_gate.milestone_review(milestone)
                if decision == HumanDecision.STOP:
                    self.session_manager.mark_stopped(session)
                    return
                if decision == HumanDecision.APPROVE:
                    self.session_manager.set_milestone_status(
                        session, milestone, MilestoneStatus.COMPLETE
                    )
                    log_event(
                        session_id=session.session_id,
                        agent_id="orchestrator",
                        action_type=ActionType.MILESTONE_COMPLETE,
                        resource=milestone,
                        outcome=Outcome.SUCCESS,
                        milestone=milestone,
                        triggered_by="orchestrator.pipeline.Pipeline.run",
                    )
                    self.session_manager.advance_milestone(session, milestones)

        console.print("\n[bold green]All milestones complete. Pipeline finished.[/bold green]")
