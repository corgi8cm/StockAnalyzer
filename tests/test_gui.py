import queue
from pathlib import Path
from unittest.mock import Mock

import pytest

from src import gui as gui_module
from src.gui import Field, StockAnalyzerGUI, _parse_field_value


def test_parse_field_value_checks_numeric_bounds() -> None:
    field = Field("ratio", "比例", "decimal", minimum=0.1, maximum=1.0)

    assert _parse_field_value(field, "0.5") == 0.5
    with pytest.raises(ValueError, match="大於或等於"):
        _parse_field_value(field, "0")


@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "not-a-number"])
def test_parse_field_value_rejects_non_finite_or_invalid_numbers(
    value: str,
) -> None:
    field = Field("ratio", "比例", "decimal")

    with pytest.raises(ValueError):
        _parse_field_value(field, value)


def test_parse_field_value_preserves_optional_empty_value() -> None:
    field = Field("vip", "VIP 清單", required=False)

    assert _parse_field_value(field, "  ") is None


def test_parse_field_value_checks_existing_input_file(tmp_path: Path) -> None:
    field = Field("input", "輸入檔案")
    input_file = tmp_path / "input.xlsx"
    input_file.touch()

    assert _parse_field_value(field, str(input_file)) == str(input_file)
    with pytest.raises(ValueError, match="檔案不存在"):
        _parse_field_value(field, str(tmp_path / "missing.xlsx"))


def test_parse_field_value_checks_date_format() -> None:
    field = Field("date", "資料日期", "date")

    assert _parse_field_value(field, "2026-10-14") == "2026-10-14"
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        _parse_field_value(field, "10/14/2026")


@pytest.mark.parametrize(
    ("handler_error", "expected_message"),
    [(None, ("success", "工作流程已執行完畢。")), (RuntimeError("failed"), ("error", "failed"))],
)
def test_run_handler_reports_result_to_message_queue(
    handler_error: Exception | None,
    expected_message: tuple[str, str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    handler = Mock(side_effect=handler_error)
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.handlers = {"analysis": handler}
    app.messages = queue.Queue()

    app._run_handler("analysis", {"duration": 5})

    assert app.messages.get_nowait() == expected_message
    handler.assert_called_once_with(duration=5)
    if handler_error is not None:
        assert "GUI workflow failed: analysis" in caplog.text


@pytest.mark.parametrize(
    "handler_error",
    [None, RuntimeError("report unavailable")],
)
def test_run_history_reports_result_to_message_queue(
    handler_error: Exception | None,
) -> None:
    rows = [object()]
    handler = Mock(side_effect=handler_error, return_value=rows)
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.messages = queue.Queue()

    app._run_history(handler, "analysis.xlsx")

    expected = (
        ("error", str(handler_error))
        if handler_error is not None
        else ("history_success", rows)
    )
    assert app.messages.get_nowait() == expected
    handler.assert_called_once_with("analysis.xlsx")


def test_start_dispatches_parsed_values_and_selected_trackers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Variable:
        def __init__(self, value: str | bool) -> None:
            self.value = value

        def get(self) -> str | bool:
            return self.value

    threads: list[object] = []

    class ThreadSpy:
        def __init__(self, *, target: object, args: tuple[object, ...], daemon: bool) -> None:
            self.target = target
            self.args = args
            self.daemon = daemon
            self.started = False
            threads.append(self)

        def start(self) -> None:
            self.started = True

    monkeypatch.setattr(gui_module.threading, "Thread", ThreadSpy)
    handler = Mock()
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.running = False
    app.fields = {
        "analysis": {
            "duration": (Field("duration", "天數", "number"), Variable("5")),
        }
    }
    app.strategy_vars = {
        "analysis": {
            "Buy": Variable(True),
            "Sell": Variable(False),
        }
    }
    app.handlers = {"analysis": handler}
    app.status_var = Mock()
    app.run_buttons = [Mock()]
    app.messages = queue.Queue()

    app._start("analysis")

    assert app.running is True
    assert threads[0].started is True
    assert threads[0].daemon is True
    assert threads[0].args == (
        "analysis",
        {"duration": 5, "enabled_trackers": ["Buy"]},
    )
    assert app.messages.get_nowait() == ("log", "開始執行：analysis")
    assert handler.call_count == 0


@pytest.mark.parametrize(
    ("message", "expected_status", "dialog"),
    [
        (("success", "done"), "完成", "showinfo"),
        (("error", "failed"), "執行失敗", "showerror"),
    ],
)
def test_drain_messages_finishes_workflow_and_notifies_user(
    monkeypatch: pytest.MonkeyPatch,
    message: tuple[str, str],
    expected_status: str,
    dialog: str,
) -> None:
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.root = Mock()
    app.messages = queue.Queue()
    app.messages.put(message)
    app.status_var = Mock()
    app.run_buttons = [Mock()]
    app.log_widget = Mock()
    notify = Mock()
    monkeypatch.setattr(gui_module.messagebox, dialog, notify)

    app._drain_messages()

    assert app.running is False
    app.status_var.set.assert_called_once_with(expected_status)
    app.run_buttons[0].configure.assert_called_once_with(state=gui_module.tk.NORMAL)
    notify.assert_called_once()
    app.root.after.assert_called_once_with(100, app._drain_messages)
