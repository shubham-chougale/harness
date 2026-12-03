import sys
from pathlib import Path

import pytest

# Make the harness root importable so all modules resolve correctly
sys.path.insert(0, str(Path(__file__).parent))


@pytest.fixture(autouse=True)
def _isolated_audit_log(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Point the audit log at a per-test temp file so tests never touch state/audit_log.json."""
    log_path = tmp_path_factory.mktemp("audit") / "audit_log.json"
    monkeypatch.setenv("HARNESS_AUDIT_LOG", str(log_path))
