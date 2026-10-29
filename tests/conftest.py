from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_order_audit_log(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Path:
    """Keep tests from appending to the real order_audit.jsonl."""
    path = tmp_path / "order_audit.jsonl"
    monkeypatch.setattr("src.trading.ORDER_AUDIT_PATH", path)
    return path
