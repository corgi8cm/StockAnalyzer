import queue
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest

from src import gui as gui_module
from src.gui import (
    Field,
    FORMS,
    StockAnalyzerGUI,
    TRACKER_PARAMETER_FIELDS,
    _parse_field_value,
    _write_trade_history_report,
)
from src.models import TradeSignal


def test_analysis_form_exposes_three_independent_actions() -> None:
    form = next(form for form in FORMS if form.action == "full_analysis")

    assert [(action, label) for action, label, _ in form.actions] == [
        ("download_data", "下載"),
        ("calculate", "計算"),
        ("analyze", "分析"),
    ]
    fields_by_action = {
        action: set(field_keys) for action, _, field_keys in form.actions
    }
    available_fields = {field.key for field in form.fields} | {
        field.key
        for tracker_fields in TRACKER_PARAMETER_FIELDS.values()
        for field in tracker_fields
    }
    assert all(
        action_fields <= available_fields
        for action_fields in fields_by_action.values()
    )
    assert fields_by_action["download_data"] == {
        "from_list",
        "date",
        "data_duration",
        "api_key",
        "api_key_name",
    }
    assert fields_by_action["calculate"] == {
        "date",
        "calculate_duration",
        "rsi_short_term_range",
        "rsi_long_term_range",
        "ma_short_term_range",
    }
    assert fields_by_action["analyze"] == {
        "date",
        "vip",
        "drawdown_refill_trigger_ratio",
        "bottom_rebound_rsi_limit",
        "bottom_rebound_vip_rsi_limit",
        "bottom_rebound_bias_change_min",
        "bottom_rebound_price_change_min",
        "bottom_rebound_rsi_change_min",
        "top_pullback_rsi_limit",
    }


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


def test_write_trade_history_report_creates_buy_and_sell_sheets(
    tmp_path: Path,
) -> None:
    output = tmp_path / "history.xlsx"
    signals = [
        TradeSignal("2330", "TSMC", "BUY", "2026-10-13", 1000, 2.5),
        TradeSignal("2317", "Hon Hai", "SELL", "2026-10-14", 200, -1.25),
    ]

    _write_trade_history_report(output, signals)

    with pd.ExcelFile(output) as workbook:
        assert workbook.sheet_names == ["買入訊號", "賣出訊號"]
        buys = pd.read_excel(workbook, sheet_name="買入訊號")
        sells = pd.read_excel(workbook, sheet_name="賣出訊號")
    assert buys.to_dict(orient="records") == [
        {
            "訊號日期": "2026-10-13",
            "股票代碼": 2330,
            "股票名稱": "TSMC",
            "訊號": "BUY",
            "當日收盤價": 1000,
            "相對最新收盤漲跌幅": 2.5,
        }
    ]
    assert sells.to_dict(orient="records") == [
        {
            "訊號日期": "2026-10-14",
            "股票代碼": 2317,
            "股票名稱": "Hon Hai",
            "訊號": "SELL",
            "當日收盤價": 200,
            "相對最新收盤漲跌幅": -1.25,
        }
    ]


def test_write_trade_history_report_keeps_headers_when_no_signals(
    tmp_path: Path,
) -> None:
    output = tmp_path / "empty_history.xlsx"

    _write_trade_history_report(output, [])

    with pd.ExcelFile(output) as workbook:
        assert workbook.sheet_names == ["買入訊號", "賣出訊號"]
        assert pd.read_excel(workbook, sheet_name="買入訊號").empty
        assert pd.read_excel(workbook, sheet_name="賣出訊號").empty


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
    app.history_signals = []
    app.export_history_button = Mock()
    app.log_widget = Mock()
    notify = Mock()
    monkeypatch.setattr(gui_module.messagebox, dialog, notify)

    app._drain_messages()

    assert app.running is False
    app.status_var.set.assert_called_once_with(expected_status)
    app.run_buttons[0].configure.assert_called_once_with(state=gui_module.tk.NORMAL)
    notify.assert_called_once()
    app.root.after.assert_called_once_with(100, app._drain_messages)


def test_history_success_retains_signals_and_enables_export(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    signal = TradeSignal("2330", "TSMC", "BUY", "2026-10-13", 1000, 2.5)
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.root = Mock()
    app.messages = queue.Queue()
    app.messages.put(("history_success", [signal]))
    app.status_var = Mock()
    app.run_buttons = [Mock()]
    app.history_signals = None
    app.export_history_button = Mock()
    app.log_widget = Mock()
    app.closed_history = Mock()
    app.open_history = Mock()
    populate = Mock()
    notify = Mock()
    monkeypatch.setattr(
        StockAnalyzerGUI, "_populate_trade_history", populate
    )
    monkeypatch.setattr(gui_module.messagebox, "showinfo", notify)

    app._drain_messages()

    assert app.history_signals == [signal]
    app.export_history_button.configure.assert_called_with(
        state=gui_module.tk.NORMAL
    )
    populate.assert_called_once_with(
        app.closed_history, app.open_history, [signal]
    )
    notify.assert_called_once()


def test_export_history_starts_background_excel_export(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    output = tmp_path / "history.xlsx"
    monkeypatch.setattr(
        gui_module.filedialog,
        "asksaveasfilename",
        Mock(return_value=str(output)),
    )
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
    signal = TradeSignal("2330", "TSMC", "BUY", "2026-10-13", 1000, 2.5)
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.running = False
    app.history_signals = [signal]
    app.status_var = Mock()
    app.run_buttons = [Mock()]
    app.messages = queue.Queue()

    app._export_history()

    assert app.running is True
    assert threads[0].started is True
    assert threads[0].daemon is True
    assert threads[0].args == (output, [signal])
    assert app.messages.get_nowait() == (
        "log",
        f"輸出買賣紀錄整理結果：{output}",
    )


def test_run_history_export_reports_saved_file(
    tmp_path: Path,
) -> None:
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.messages = queue.Queue()
    output = tmp_path / "history.xlsx"
    signal = TradeSignal("2330", "TSMC", "BUY", "2026-10-13", 1000, 2.5)

    app._run_history_export(output, [signal])

    assert output.is_file()
    assert app.messages.get_nowait() == (
        "history_export_success",
        str(output),
    )
