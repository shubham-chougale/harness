"""Shared parse -> validate -> re-prompt helper (gaps 4.2, 4.3)."""

from __future__ import annotations

import json
from collections.abc import Callable

import structlog
from pydantic import BaseModel, ValidationError

from agents.errors import ErrorCategory, HarnessError
from tools.config import harness_max_attempts

log = structlog.get_logger()


def with_feedback(message: str, feedback: str) -> str:
    """Append the specific failure to a prompt in <error_feedback> tags."""
    if not feedback:
        return message
    return f"{message}\n\n<error_feedback>\n{feedback}\n</error_feedback>"


def _summarize(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors()[:8]:
        loc = ".".join(str(p) for p in err["loc"]) or "(root)"
        parts.append(f"{loc}: {err['msg']}")
    return "; ".join(parts)


def parse_model[M: BaseModel](raw: str, model_cls: type[M]) -> M:
    """Parse JSON text and validate it against ``model_cls``.

    Raises a retryable HarnessError(MODEL_OUTPUT) naming the specific problem.
    """
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HarnessError(ErrorCategory.MODEL_OUTPUT, True, f"JSON parse error: {exc}") from exc
    try:
        return model_cls.model_validate(data)
    except ValidationError as exc:
        detail = f"{model_cls.__name__} validation failed: {_summarize(exc)}"
        raise HarnessError(ErrorCategory.MODEL_OUTPUT, True, detail) from exc


def call_with_retry[M: BaseModel](
    call: Callable[[str], str],
    message: str,
    model_cls: type[M],
    *,
    max_attempts: int | None = None,
    on_failure: Callable[[int, str], None] | None = None,
) -> M:
    """Call the model, validate, and re-prompt with the error on failure.

    Bounded by ``max_attempts`` (default HARNESS_MAX_ATTEMPTS). Malformed output
    feeds the specific error back in <error_feedback>; retryable transport errors
    (timeout/CLI) retry the same prompt. When attempts are exhausted a
    non-retryable HarnessError is raised so the pipeline escalates instead of
    crashing.
    """
    limit = max_attempts or harness_max_attempts()
    feedback = ""
    last: HarnessError | None = None
    for attempt in range(1, limit + 1):
        try:
            return parse_model(call(with_feedback(message, feedback)), model_cls)
        except HarnessError as exc:
            if not exc.retryable:
                raise
            last = exc
            if exc.category == ErrorCategory.MODEL_OUTPUT:
                feedback = exc.detail
            log.warning("retry.failed", attempt=attempt, category=exc.category.value)
            if on_failure:
                on_failure(attempt, exc.detail)
    detail = last.detail if last else "no attempts made"
    category = last.category if last else ErrorCategory.MODEL_OUTPUT
    raise HarnessError(category, False, f"{detail} (after {limit} attempts)")
