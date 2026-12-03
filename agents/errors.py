"""Structured error type shared by agents and the pipeline (gap 2.1)."""

from __future__ import annotations

from enum import StrEnum


class ErrorCategory(StrEnum):
    MODEL_OUTPUT = "model_output"  # unparseable / schema-invalid model response
    TIMEOUT = "timeout"
    CLI = "cli"  # claude CLI missing or exited non-zero
    SCOPE = "scope"
    VALIDATION = "validation"
    TEST_FAILURE = "test_failure"
    REVIEW_FAILURE = "review_failure"
    PRECONDITION = "precondition"
    NOT_FOUND = "not_found"


class HarnessError(RuntimeError):
    """Error with a category and a retryable flag so the pipeline can route it.

    Subclasses RuntimeError so legacy ``except RuntimeError`` callers still work.
    """

    def __init__(self, category: ErrorCategory, retryable: bool, detail: str) -> None:
        self.category = category
        self.retryable = retryable
        self.detail = detail
        super().__init__(f"[{category.value}] {detail}")
