from __future__ import annotations

import os
import subprocess
import tempfile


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


def call_model(
    system_prompt: str,
    user_message: str,
    model: str = "claude-sonnet-4-6",
    max_tokens: int = 8096,
) -> str:
    """Single-turn model call via the claude CLI.

    Routes through Claude Code's own authentication — no ANTHROPIC_API_KEY needed.
    System prompt is written to a temp file to avoid Windows command-line
    escaping issues with multi-line strings.
    """
    tmp = tempfile.NamedTemporaryFile(
        mode="w", suffix=".txt", delete=False, encoding="utf-8"
    )
    try:
        tmp.write(system_prompt)
        tmp.flush()
        tmp.close()

        result = subprocess.run(
            [
                "claude",
                "-p",
                "--system-prompt-file", tmp.name,
                "--output-format", "text",
                "--no-session-persistence",
                "--model", model,
            ],
            input=user_message,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=180,
        )
    finally:
        os.unlink(tmp.name)

    if result.returncode != 0:
        err = (result.stderr or result.stdout).strip()
        raise RuntimeError(f"claude CLI failed (exit {result.returncode}): {err}")

    return _extract_json(result.stdout.strip())
