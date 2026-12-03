from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from typing import Any

from agents.errors import ErrorCategory, HarnessError
from tools.config import harness_model

DEFAULT_MAX_TURNS = 5
_TIMEOUT_S = 180

# NOTE: the claude CLI (checked against 2.1.x ``claude -p --help``) has no
# --max-tokens flag, so the former ``max_tokens`` parameter was dead and has
# been removed. Output length is bounded by --max-turns and the CLI's own limits.


@dataclass(frozen=True)
class ModelUsage:
    """Model id and token counts reported by the CLI's json output (any may be None)."""

    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


_usage_local = threading.local()


def last_usage() -> ModelUsage | None:
    """Usage of the most recent call_model() on this thread, or None if unavailable."""
    usage: ModelUsage | None = getattr(_usage_local, "usage", None)
    return usage


def reset_usage() -> None:
    """Clear recorded usage so a stale value is never attributed to a later call."""
    _usage_local.usage = None


def _int_or_none(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _extract_usage(stdout: str, requested_model: str) -> ModelUsage:
    """Read token counts from the CLI's result event; model falls back to the request."""
    try:
        data: Any = json.loads(stdout)
    except json.JSONDecodeError:
        return ModelUsage(model=requested_model)
    events = data if isinstance(data, list) else [data]
    for event in reversed(events):
        if isinstance(event, dict) and event.get("type") == "result":
            usage = event.get("usage")
            usage = usage if isinstance(usage, dict) else {}
            parts = [
                _int_or_none(usage.get(k))
                for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
            ]
            known = [p for p in parts if p is not None]
            input_tokens = sum(known) if known else None
            return ModelUsage(
                model=requested_model,
                input_tokens=input_tokens,
                output_tokens=_int_or_none(usage.get("output_tokens")),
            )
    return ModelUsage(model=requested_model)


def _extract_json(text: str) -> str:
    """Strip markdown code fences and surrounding prose.

    Finds the outermost JSON object or array by locating the first { or [
    and the last matching } or ]. Handles prose prefixes, suffixes, and
    ```json ... ``` fences that models commonly emit despite instructions.
    """
    obj_start = text.find("{")
    arr_start = text.find("[")

    if obj_start == -1 and arr_start == -1:
        return text

    if arr_start == -1 or (obj_start != -1 and obj_start < arr_start):
        start, close = obj_start, "}"
    else:
        start, close = arr_start, "]"

    end = text.rfind(close)
    return text[start : end + 1] if end > start else text


def _result_text(stdout: str) -> str:
    """Pull the model's answer out of ``--output-format json`` output.

    The CLI emits either one result object or a list of events that ends with
    a ``type == "result"`` event. With ``--json-schema`` the validated object
    is in ``structured_output``; otherwise the text is in ``result``.
    """
    try:
        data: Any = json.loads(stdout)
    except json.JSONDecodeError:
        return _extract_json(stdout.strip())
    events = data if isinstance(data, list) else [data]
    for event in reversed(events):
        if isinstance(event, dict) and event.get("type") == "result":
            if event.get("is_error"):
                detail = f"claude CLI error: {event.get('result')}"
                raise HarnessError(ErrorCategory.CLI, True, detail)
            if event.get("structured_output") is not None:
                return json.dumps(event["structured_output"])
            return _extract_json(str(event.get("result", "")).strip())
    return _extract_json(stdout.strip())


def _build_command(
    prompt_file: str, model: str, json_schema: dict[str, Any] | None, max_turns: int
) -> list[str]:
    cmd = [
        "claude",
        "-p",
        "--system-prompt-file", prompt_file,
        "--output-format", "json",
        "--no-session-persistence",
        "--model", model,
        "--max-turns", str(max_turns),
    ]
    if json_schema is not None:
        cmd += ["--json-schema", json.dumps(json_schema)]
    return cmd


def call_model(
    system_prompt: str,
    user_message: str,
    model: str | None = None,
    json_schema: dict[str, Any] | None = None,
    max_turns: int = DEFAULT_MAX_TURNS,
) -> str:
    """Single-turn model call via the claude CLI; returns JSON/text of the answer.

    Routes through Claude Code's own authentication - no ANTHROPIC_API_KEY needed.
    System prompt is written to a temp file to avoid Windows command-line
    escaping issues. Model defaults to HARNESS_MODEL. Raises HarnessError
    (never bare RuntimeError / TimeoutExpired).
    """
    tmp = tempfile.NamedTemporaryFile(
        mode="w", suffix=".txt", delete=False, encoding="utf-8"
    )
    try:
        tmp.write(system_prompt)
        tmp.flush()
        tmp.close()
        used_model = model or harness_model()
        cmd = _build_command(tmp.name, used_model, json_schema, max_turns)
        result = subprocess.run(
            cmd,
            input=user_message,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as exc:
        raise HarnessError(
            ErrorCategory.TIMEOUT, True, f"claude CLI timed out after {_TIMEOUT_S}s"
        ) from exc
    except FileNotFoundError as exc:
        raise HarnessError(ErrorCategory.CLI, False, "claude CLI not found on PATH") from exc
    finally:
        os.unlink(tmp.name)

    if result.returncode != 0:
        err = (result.stderr or result.stdout).strip()
        raise HarnessError(
            ErrorCategory.CLI, True, f"claude CLI failed (exit {result.returncode}): {err}"
        )

    _usage_local.usage = _extract_usage(result.stdout, used_model)
    return _result_text(result.stdout)
