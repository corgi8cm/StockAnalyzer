from pathlib import Path

import pytest
import requests


@pytest.fixture(autouse=True)
def _isolate_order_audit_log(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Path:
    """Keep tests from appending to the real order_audit.jsonl."""
    path = tmp_path / "order_audit.jsonl"
    monkeypatch.setattr("src.trading.ORDER_AUDIT_PATH", path)
    return path


@pytest.fixture(autouse=True)
def _block_us_market_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail US-market requests fast; tests that need data inject a fake getter."""

    def offline(*_args: object, **_kwargs: object) -> object:
        raise requests.ConnectionError("network disabled in tests")

    monkeypatch.setattr("src.us_market._http_get", offline)
