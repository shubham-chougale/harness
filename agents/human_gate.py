from __future__ import annotations

import subprocess
from enum import StrEnum
from pathlib import Path
from typing import Any

from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from governance.audit import log_event
from orchestrator.session_manager import default_operator
from orchestrator.task_queue import TaskQueueManager
from schemas.audit import ActionType, Outcome
from schemas.task import Task, TaskStatus

console = Console()

_ROOT = Path(__file__).parent.parent
_MAX_DIFF_CHARS = 4000
_MAX_TEST_CHARS = 1200


class HumanDecision(StrEnum):
    APPROVE = "APPROVE"
    REJECT = "REJECT"
    MODIFY = "MODIFY"
    STOP = "STOP"


def review_blocks_approval(task: Task) -> bool:
    """True unless the reviewer explicitly passed the task (gap 1.5)."""
    return not (task.review_notes and task.review_notes.get("passed") is True)


def _project_diff() -> str:
    """Show uncommitted changes under poc/project (read-only, fixed argv, no shell)."""
    try:
        result = subprocess.run(
            ["git", "diff", "--no-color", "HEAD", "--", "poc/project"],
            cwd=_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return f"(diff unavailable: {exc})"
    out = result.stdout.strip()
    if not out:
        return "(no tracked changes under poc/project; new files may be untracked)"
    return out[:_MAX_DIFF_CHARS] + ("\n... [diff truncated]" if len(out) > _MAX_DIFF_CHARS else "")


def _findings_text(notes: dict[str, Any] | None) -> str:
    if not notes or "passed" not in notes:
        return "No reviewer findings recorded."
    lines = [f"Reviewer verdict: {'PASSED' if notes['passed'] else 'FAILED'}"]
    for issue in notes.get("issues", []):
        lines.append(
            f"  [{issue.get('severity')}] {issue.get('location', '')} {issue.get('description')}"
        )
    for rec in notes.get("recommendations", []):
        lines.append(f"  recommendation: {rec}")
    return "\n".join(lines)


class HumanGate:
    """
    Surfaces decisions to the human operator and blocks until a response.
    Never makes approval decisions itself.
    """

    AGENT_ID = "human-gate"

    def __init__(self, session_id: str, queue_manager: TaskQueueManager) -> None:
        self.session_id = session_id
        self.queue_manager = queue_manager
        self.operator = default_operator()
        self.milestone_notes = ""

    def pr_review(self, task_id: str) -> HumanDecision:
        queue = self.queue_manager.load()
        task = next((t for t in queue.tasks if t.task_id == task_id), None)
        if task is None:
            raise ValueError(f"Task not found: {task_id}")

        self._display_task_review(task)
        options = [
            HumanDecision.APPROVE,
            HumanDecision.REJECT,
            HumanDecision.MODIFY,
            HumanDecision.STOP,
        ]
        while True:
            decision = self._prompt_decision(options=options)
            if decision != HumanDecision.APPROVE or not review_blocks_approval(task):
                break
            if self._record_override(task):
                break
            console.print("[red]Approval blocked: the review did not pass.[/red]")
        self._apply_pr_decision(task, decision)
        return decision

    def _record_override(self, task: Task) -> bool:
        """Ask for an explicit override reason; blank cancels the approval."""
        reason = input("Review did not pass. Override reason (blank to cancel): ").strip()
        if not reason:
            return False
        notes = dict(task.review_notes or {})
        notes["override_reason"] = reason
        notes["override_by"] = self.operator
        task.review_notes = notes
        return True

    def milestone_review(self, milestone_id: str) -> HumanDecision:
        queue = self.queue_manager.load()
        milestone_tasks = [t for t in queue.tasks if t.milestone == milestone_id]
        self._display_milestone_review(milestone_id, milestone_tasks)
        decision = self._prompt_decision(
            options=[HumanDecision.APPROVE, HumanDecision.REJECT, HumanDecision.STOP]
        )
        self.milestone_notes = ""
        if decision == HumanDecision.REJECT:
            self.milestone_notes = input("Enter notes for re-opened tasks (optional): ").strip()
        log_event(
            session_id=self.session_id,
            agent_id=self.AGENT_ID,
            action_type=ActionType.HUMAN_DECISION,
            resource=f"milestone:{milestone_id}",
            outcome=Outcome.SUCCESS,
            milestone=milestone_id,
            detail=f"Human decision: {decision.value} by {self.operator}",
            triggered_by="agents.human_gate.HumanGate.milestone_review",
        )
        return decision

    def escalation_review(self, task_id: str) -> HumanDecision:
        queue = self.queue_manager.load()
        task = next((t for t in queue.tasks if t.task_id == task_id), None)
        if task is None:
            raise ValueError(f"Task not found: {task_id}")

        console.print(Panel(
            f"[bold red]ESCALATION[/bold red]\n\n"
            f"Task [bold]{task.task_id}[/bold]: {task.title}\n"
            f"Failed after {task.attempts} attempts "
            f"(tests {task.test_attempts}, reviews {task.review_attempts}).\n\n"
            f"Failure log:\n" + "\n".join(f"  • {f}" for f in task.failure_log),
            title="Human Gate — Escalation",
            border_style="red",
        ))
        decision = self._prompt_decision(
            options=[HumanDecision.MODIFY, HumanDecision.REJECT, HumanDecision.STOP]
        )
        self._apply_pr_decision(task, decision)
        return decision

    def _display_task_review(self, task: Task) -> None:
        table = Table(box=box.ROUNDED, show_header=False)
        table.add_column("Field", style="bold cyan")
        table.add_column("Value")
        table.add_row("Task ID", task.task_id)
        table.add_row("Title", task.title)
        table.add_row("Status", task.status.value)
        table.add_row("Attempts", str(task.attempts))
        test_out = task.test_output or "(none recorded)"
        table.add_row("Test summary", test_out[-_MAX_TEST_CHARS:])
        table.add_row("Reviewer findings", _findings_text(task.review_notes))
        table.add_row("Diff", _project_diff())
        console.print(Panel(table, title="Human Gate — PR Review", border_style="yellow"))

    def _display_milestone_review(self, milestone_id: str, tasks: list[Task]) -> None:
        table = Table(box=box.ROUNDED)
        table.add_column("Task ID")
        table.add_column("Title")
        table.add_column("Status")
        for t in tasks:
            table.add_row(t.task_id, t.title, t.status.value)
        console.print(
            Panel(table, title=f"Human Gate — Milestone: {milestone_id}", border_style="green")
        )

    def _prompt_decision(self, options: list[HumanDecision]) -> HumanDecision:
        options_str = " / ".join(f"[bold]{o.value}[/bold]" for o in options)
        console.print(f"\nDecision required: {options_str}")
        while True:
            raw = input("Your decision: ").strip().upper()
            try:
                decision = HumanDecision(raw)
                if decision in options:
                    return decision
            except ValueError:
                pass
            console.print(f"[red]Invalid. Choose from: {', '.join(o.value for o in options)}[/red]")

    def _apply_pr_decision(self, task: Task, decision: HumanDecision) -> None:
        if decision == HumanDecision.APPROVE:
            task.status = TaskStatus.APPROVED
            task.pr_approved = True
        elif decision in (HumanDecision.REJECT, HumanDecision.MODIFY):
            if decision == HumanDecision.MODIFY:
                new_desc = input("Enter updated task description: ").strip()
                if new_desc:
                    task.description = new_desc
            notes = input("Enter notes for Code Agent (optional): ").strip()
            task.human_notes = notes or None
            task.status = TaskStatus.PENDING
        elif task.status == TaskStatus.ESCALATED:
            task.status = TaskStatus.PENDING  # STOP at escalation: resume retries the task
        # STOP at PR review leaves the status (review-passed): resume returns to the gate.

        self.queue_manager.update_task(task)
        override = (task.review_notes or {}).get("override_reason")
        approving = decision == HumanDecision.APPROVE
        suffix = f" (review override: {override})" if override and approving else ""
        log_event(
            session_id=self.session_id,
            agent_id=self.AGENT_ID,
            action_type=ActionType.HUMAN_DECISION,
            resource=f"task:{task.task_id}",
            outcome=Outcome.SUCCESS,
            task_id=task.task_id,
            detail=f"Human decision: {decision.value} by {self.operator}{suffix}",
            triggered_by="agents.human_gate.HumanGate._apply_pr_decision",
        )
