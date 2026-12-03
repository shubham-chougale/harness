"""Pydantic v2 models for the structured output of each agent (gap 4.1, 4.4)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class FileSpec(BaseModel):
    path: str = Field(min_length=1)
    content: str


class CoderOutput(BaseModel):
    files: list[FileSpec] = Field(min_length=1)


class TesterOutput(BaseModel):
    files: list[FileSpec] = Field(min_length=1)


class PlannedTask(BaseModel):
    task_id: str = Field(pattern=r"^task_\d{3,}$")
    milestone: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    acceptance_criteria: list[str] = Field(min_length=1)
    dependencies: list[str] = Field(default_factory=list)


def _find_cycle(deps: dict[str, list[str]]) -> str | None:
    """Return a task id that is part of a dependency cycle, else None."""
    state: dict[str, int] = {}  # 1 = visiting, 2 = done

    def visit(node: str) -> str | None:
        if state.get(node) == 2:
            return None
        if state.get(node) == 1:
            return node
        state[node] = 1
        for dep in deps.get(node, []):
            hit = visit(dep)
            if hit:
                return hit
        state[node] = 2
        return None

    for node in deps:
        hit = visit(node)
        if hit:
            return hit
    return None


class PlannerOutput(BaseModel):
    tasks: list[PlannedTask] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_plan(self) -> PlannerOutput:
        ids = [t.task_id for t in self.tasks]
        expected = [f"task_{i:03d}" for i in range(1, len(ids) + 1)]
        if ids != expected:
            raise ValueError(f"task ids must be sequential task_001, task_002, ...; got {ids}")
        known = set(ids)
        for t in self.tasks:
            missing = [d for d in t.dependencies if d not in known]
            if missing:
                raise ValueError(f"{t.task_id} depends on unknown task ids {missing}")
            if t.task_id in t.dependencies:
                raise ValueError(f"{t.task_id} depends on itself")
        cyclic = _find_cycle({t.task_id: t.dependencies for t in self.tasks})
        if cyclic:
            raise ValueError(f"dependency cycle involving {cyclic}")
        return self


class ReviewIssue(BaseModel):
    severity: Literal["critical", "warning"]
    location: str = ""
    description: str = Field(min_length=1)


class ReviewerOutput(BaseModel):
    passed: bool
    issues: list[ReviewIssue] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _critical_means_failed(self) -> ReviewerOutput:
        if self.passed and any(i.severity == "critical" for i in self.issues):
            raise ValueError("passed must be false when any critical issue exists")
        return self
