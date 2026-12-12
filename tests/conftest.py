from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import requests

if TYPE_CHECKING:
    from src.gui import StockAnalyzerGUI


@pytest.fixture(scope="session")
def real_gui() -> Iterator[StockAnalyzerGUI]:
    """One hidden main window shared by every real-Tk test.

    Creating Tk interpreters repeatedly in one process intermittently fails
    on Windows (Tcl cannot read its own library files), so the window is
    built once, with a few retries, and tests reset what they change.
    """
    import tkinter as tk

    from src import workflow
    from src.gui import StockAnalyzerGUI

    # No us_market handler: the banner would fetch from the network.
    handlers = {
        name: handler
        for name, handler in workflow.build_handlers().items()
        if name != "us_market"
    }
    error: tk.TclError | None = None
    for _attempt in range(3):
        try:
            window = StockAnalyzerGUI(handlers, "test")
            break
        except tk.TclError as exc:
            error = exc
    else:
        pytest.skip(f"Tk is not available: {error}")
    window.root.withdraw()
    try:
        yield window
    finally:
        logging.getLogger().removeHandler(window.log_handler)
        window.root.destroy()


@pytest.fixture(autouse=True)
def _isolate_order_audit_log(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Path:
    """Keep tests out of the real working folder (order audit log, price
    cache) and settings file."""
    monkeypatch.setenv("STOCK_ANALYZER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("src.paths.settings_path", lambda: tmp_path / "settings.json")
    monkeypatch.setattr("src.paths.legacy_settings_path", lambda: tmp_path / "legacy_settings.json")
    return tmp_path / "order_audit.jsonl"


@pytest.fixture(autouse=True)
def recorded_suggestions(monkeypatch: pytest.MonkeyPatch) -> list[tuple[object, ...]]:
    """Capture the analyze step's suggestion recording: many tests stub
    run_analyze, which then returns no suggestions to record."""
    calls: list[tuple[object, ...]] = []
    monkeypatch.setattr("src.workflow.record_suggestions", lambda *args: calls.append(args))
    return calls


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail US-market and exchange requests fast; tests that need data inject a fake getter."""

    def offline(*_args: object, **_kwargs: object) -> object:
        raise requests.ConnectionError("network disabled in tests")

    monkeypatch.setattr("src.us_market._http_get", offline)
    monkeypatch.setattr("src.price_adjustment._http_get", offline)
    monkeypatch.setattr("src.price_adjustment.REQUEST_PAUSE_SECONDS", 0)
    monkeypatch.setattr("src.statement_source._http_post", offline)
    monkeypatch.setattr("src.statement_source.REQUEST_PAUSE_SECONDS", 0)


def fake_contracts(stocks: dict[str, object]) -> object:
    """A Shioaji ``api.contracts`` stand-in: ``get`` finds a code among
    ``stocks`` and ``info`` returns its full contract."""
    from types import SimpleNamespace

    return SimpleNamespace(
        get=lambda code, security_type=None: code if code in stocks else None,
        info=lambda base: stocks[base],
    )


def analyze_call(*args: object, **kwargs: object) -> dict[str, object]:
    """A ``run_analyze`` call as one mapping, for fakes that capture it: the
    keyword arguments, the given frames by field name and the report
    context's fields."""
    from src.analysis import AnalysisFrames, ReportContext

    flat: dict[str, object] = {
        key: value for key, value in kwargs.items() if key != "context"
    }
    frames = next(arg for arg in args if isinstance(arg, AnalysisFrames))
    flat.update(frames.provided())
    context = kwargs.get("context") or ReportContext()
    assert isinstance(context, ReportContext)
    flat.update(vars(context))
    return flat
