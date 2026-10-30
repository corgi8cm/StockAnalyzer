import logging
import queue
from unittest.mock import Mock

import pytest

from src.gui.background import report_result, run_in_background


def test_report_result_queues_the_result_under_the_success_kind() -> None:
    messages: queue.Queue[tuple[str, object]] = queue.Queue()

    report_result(messages, lambda: [1, 2], "loaded", "Load failed")

    assert messages.get_nowait() == ("loaded", [1, 2])
    assert messages.empty()


@pytest.mark.parametrize(
    ("error_kind", "expected_kind"),
    [(None, "error"), ("us_market_error", "us_market_error")],
    ids=["default", "custom"],
)
def test_report_result_logs_and_queues_errors(
    caplog: pytest.LogCaptureFixture,
    error_kind: str | None,
    expected_kind: str,
) -> None:
    messages: queue.Queue[tuple[str, object]] = queue.Queue()
    work = Mock(side_effect=RuntimeError("offline"))
    kwargs = {} if error_kind is None else {"error_kind": error_kind}

    with caplog.at_level(logging.ERROR):
        report_result(messages, work, "loaded", "Load failed: a.xlsx", **kwargs)

    assert messages.get_nowait() == (expected_kind, "offline")
    assert "Load failed: a.xlsx" in caplog.text
    assert "RuntimeError: offline" in caplog.text


def test_run_in_background_reports_from_a_worker_thread() -> None:
    messages: queue.Queue[tuple[str, object]] = queue.Queue()
    caller = __import__("threading").get_ident()
    seen: list[int] = []

    def work() -> str:
        seen.append(__import__("threading").get_ident())
        return "done"

    run_in_background(messages, work, "finished", "Work failed")

    assert messages.get(timeout=5) == ("finished", "done")
    assert seen and seen[0] != caller
