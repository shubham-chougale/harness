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

audit:
	uv run python -c "from governance.audit import print_log; print_log()"

clean-state:
	del /f state\task_queue.json state\session.json 2>nul || true

poc-reset:
	if exist poc\project rmdir /s /q poc\project
	mkdir poc\project
