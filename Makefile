run:
	uv run python -m orchestrator.main

resume:
	uv run python -m orchestrator.main --resume

lint:
	uv run ruff check .

typecheck:
	uv run mypy .

test:
	uv run pytest tests/ -v
	uv run pytest .github/scripts/test_pre_tool_use.py -v

test-hooks:
	uv run pytest .github/scripts/test_pre_tool_use.py -v

audit:
	uv run python -m governance.audit

clean-state:
	del /f state\task_queue.json state\session.json 2>nul || true

poc-reset:
	if exist poc\project rmdir /s /q poc\project
	mkdir poc\project
