from __future__ import annotations

import argparse
import sys

import structlog

from governance.identity import validate_rbac_config
from orchestrator.pipeline import Pipeline
from orchestrator.session_manager import SessionManager
from orchestrator.task_queue import TaskQueueManager

log = structlog.get_logger()

REQUIRED_AGENTS = {
    "planner-agent-v1",
    "code-agent-v1",
    "test-agent-v1",
    "reviewer-agent-v1",
    "human-gate",
}


def main() -> None:
    parser = argparse.ArgumentParser(description="AI Agent Harness — Autonomous coding pipeline")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume from the last saved session state",
    )
    args = parser.parse_args()

    rbac_errors = validate_rbac_config(REQUIRED_AGENTS)
    if rbac_errors:
        log.error("rbac.invalid", errors=rbac_errors)
        sys.exit(1)

    session_manager = SessionManager()
    queue_manager = TaskQueueManager()

    pipeline = Pipeline(session_manager, queue_manager)

    try:
        pipeline.run(resume=args.resume)
    except KeyboardInterrupt:
        log.info("pipeline.interrupted")
        session_manager.mark_stopped(session_manager.load()) if session_manager.exists() else None
        sys.exit(0)
    except Exception as exc:
        log.error("pipeline.fatal", error=str(exc))
        if session_manager.exists():
            session_manager.mark_failed(
                session_manager.load(), f"{type(exc).__name__}: {exc}"
            )
        raise


if __name__ == "__main__":
    main()
