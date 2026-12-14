import queue
import tkinter as tk
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from types import SimpleNamespace
from typing import Callable
from unittest.mock import Mock

import pandas as pd
import pytest

from src import gui as gui_module
from src.gui import (
    FORMS,
    TARGET_PRICE_FIELDS,
    TRACKER_PARAMETER_FIELDS,
    Field,
    HistoryPanel,
    OrderReview,
    OrderReviewItem,
    OrderSubmission,
    OrderSubmissionOutcome,
    StockAnalyzerGUI,
    _field_validation_error,
    _parse_field_value,
    _write_trade_history_report,
    export_trade_history,
    submit_orders,
)
from src.gui import base as gui_base
from src.models import TradeSignal
from src.tracker import MACDTracker, VolumeChipOscillationTracker
from src.trading import OrderRecommendation, OrderSession


@dataclass(frozen=True)
class BackgroundTask:
    work: Callable[[], object]
    success_kind: str
    failure: str
    error_kind: str


@pytest.fixture
def background(monkeypatch: pytest.MonkeyPatch) -> list[BackgroundTask]:
    """Record the work the GUI hands to a worker thread instead of running it."""
    tasks: list[BackgroundTask] = []

    def record(
        _messages: object,
        work: Callable[[], object],
        success_kind: str,
        failure: str,
        error_kind: str = "error",
    ) -> None:
        tasks.append(BackgroundTask(work, success_kind, failure, error_kind))

    monkeypatch.setattr(gui_base, "run_in_background", record)
    return tasks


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
    } | {field.key for field in TARGET_PRICE_FIELDS} | {
        field.key for field in gui_module.BACKTEST_FIELDS
    }
    assert MACDTracker in gui_module.TRACKERS
    assert VolumeChipOscillationTracker in gui_module.TRACKERS
    assert {
        field.key
        for field in TRACKER_PARAMETER_FIELDS[MACDTracker.NAME]
    } == {
        "macd_fast_period",
        "macd_slow_period",
        "macd_signal_period",
        "macd_history_days",
        "macd_confirmation_days",
        "macd_opposite_signal_cooldown_days",
    }
    assert {
        field.key
        for field in TRACKER_PARAMETER_FIELDS[
            VolumeChipOscillationTracker.NAME
        ]
    } == {
        "volume_chip_ma_days",
        "volume_chip_low_days",
        "volume_chip_low_mild_days",
        "volume_chip_surge_ratio",
        "volume_chip_volume_mild_ratio",
        "volume_chip_volume_high_score",
        "volume_chip_volume_mild_score",
        "volume_chip_low_high_score",
        "volume_chip_low_mild_score",
        "volume_chip_reversal_score",
        "volume_chip_buy_score_threshold",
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
        "macd_fast_period",
        "macd_slow_period",
        "macd_signal_period",
        "macd_history_days",
        "volume_chip_ma_days",
        "target_price_strategy",
        "target_price_atr_days",
        "target_price_atr_multiple",
        "target_price_high_days",
        "target_price_bollinger_days",
        "target_price_bollinger_std",
    }
    assert fields_by_action["analyze"] == {
        "date",
        "vip",
        "backtest_fill",
        "backtest_slippage_percent",
        "allocation_cash",
        "allocation_amount_per_buy",
        "drawdown_refill_trigger_ratio",
        "bottom_rebound_rsi_limit",
        "bottom_rebound_vip_rsi_limit",
        "bottom_rebound_bias_change_min",
        "bottom_rebound_price_change_min",
        "bottom_rebound_rsi_change_min",
        "top_pullback_rsi_limit",
        "macd_confirmation_days",
        "macd_opposite_signal_cooldown_days",
        "volume_chip_ma_days",
        "volume_chip_low_days",
        "volume_chip_low_mild_days",
        "volume_chip_surge_ratio",
        "volume_chip_volume_mild_ratio",
        "volume_chip_volume_high_score",
        "volume_chip_volume_mild_score",
        "volume_chip_low_high_score",
        "volume_chip_low_mild_score",
        "volume_chip_reversal_score",
        "volume_chip_buy_score_threshold",
    }


def test_volume_chip_score_fields_allow_zero_weight() -> None:
    weight_field = next(
        field
        for field in TRACKER_PARAMETER_FIELDS[
            VolumeChipOscillationTracker.NAME
        ]
        if field.key == "volume_chip_reversal_score"
    )

    assert _parse_field_value(weight_field, "0") == 0.0


def test_form_mousewheel_binding_scrolls_from_nested_widgets() -> None:
    class FakeWidget:
        def __init__(
            self,
            children: list["FakeWidget"] | None = None,
        ) -> None:
            self.children = children or []
            self.bindings: dict[str, Callable[..., object]] = {}

        def bind(
            self,
            sequence: str,
            callback: Callable[..., object],
            add: str | None = None,
        ) -> None:
            assert add == "+"
            self.bindings[sequence] = callback

        def winfo_children(self) -> list["FakeWidget"]:
            return self.children

    nested_widget = FakeWidget()
    content = FakeWidget([FakeWidget([nested_widget])])
    canvas = Mock()

    StockAnalyzerGUI._bind_mousewheel_to_widget_tree(content, canvas)

    nested_widget.bindings["<MouseWheel>"](SimpleNamespace(delta=-120))

    canvas.yview_scroll.assert_called_once_with(5, "units")


def test_tracker_parameters_start_collapsed_and_can_be_toggled() -> None:
    parameters_frame = Mock()
    toggle_button = Mock()
    expanded = Mock()
    expanded.get.side_effect = [False, True]

    StockAnalyzerGUI._toggle_tracker_parameters(
        parameters_frame, toggle_button, expanded
    )

    parameters_frame.grid.assert_called_once_with()
    expanded.set.assert_called_once_with(True)
    toggle_button.configure.assert_called_once_with(text="隱藏策略參數 ▾")

    StockAnalyzerGUI._toggle_tracker_parameters(
        parameters_frame, toggle_button, expanded
    )

    parameters_frame.grid_remove.assert_called_once_with()
    assert [call.args for call in expanded.set.call_args_list] == [
        (True,),
        (False,),
    ]
    toggle_button.configure.assert_called_with(text="顯示策略參數 ▸")


def test_parse_field_value_maps_choice_labels_to_values() -> None:
    (strategy_field,) = (
        field for field in TARGET_PRICE_FIELDS if field.key == "target_price_strategy"
    )

    assert strategy_field.default == "布林通道上緣"
    assert _parse_field_value(strategy_field, "布林通道上緣") == "bollinger"
    assert _parse_field_value(strategy_field, "recent_high") == "recent_high"
    with pytest.raises(ValueError, match="選項無效"):
        _parse_field_value(strategy_field, "typo")


def test_parse_field_value_checks_numeric_bounds() -> None:
    field = Field("ratio", "比例", "decimal", minimum=0.1, maximum=1.0)

    assert _parse_field_value(field, "0.5") == 0.5
    with pytest.raises(ValueError, match="大於或等於"):
        _parse_field_value(field, "0")


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        (
            Field("ratio", "拉回比例", "decimal", maximum=1.0),
            "1.1",
            "「拉回比例」必須小於或等於 1。",
        ),
        (
            Field("duration", "回溯天數", "number"),
            "1.5",
            "「回溯天數」必須是有效的正整數。",
        ),
        (Field("required", "必填欄位"), " ", "請填寫「必填欄位」。"),
        (Field("optional", "選填欄位", required=False), " ", None),
        (Field("ratio", "拉回比例", "decimal", maximum=1.0), "0.9", None),
    ],
)
def test_field_validation_error_matches_submit_validation(
    field: Field,
    value: str,
    expected: str | None,
) -> None:
    assert _field_validation_error(field, value) == expected


def test_start_shows_inline_error_for_invalid_field(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    field = Field("ratio", "拉回比例", "decimal", maximum=1.0)
    error_var = Mock()
    showerror = Mock()
    monkeypatch.setattr(messagebox, "showerror", showerror)
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.running = False
    app.fields = {
        "analysis": {
            "ratio": (field, SimpleNamespace(get=lambda: "1.1")),
        }
    }
    app.field_error_vars = {"ratio": error_var}
    app.root = Mock()

    app._start("analysis")

    error_var.set.assert_called_once_with(
        "「拉回比例」必須小於或等於 1。"
    )
    showerror.assert_called_once_with(
        "輸入無效",
        "「拉回比例」必須小於或等於 1。",
        parent=app.root,
    )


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


def test_order_setup_treats_credential_section_as_text(
    tmp_path: Path,
    background: list[BackgroundTask],
) -> None:
    api_key_path = tmp_path / "api_key.yaml"
    api_key_path.touch()
    report_path = tmp_path / "analysis.xlsx"
    report_path.touch()

    def variable(value: object) -> SimpleNamespace:
        return SimpleNamespace(get=lambda: value, set=Mock())

    handler = Mock()
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.running = False
    app.order_session = None
    app.order_api_key_var = variable(str(api_key_path))
    app.order_api_key_name_var = variable("SecondKey")
    app.order_report_var = variable(str(report_path))
    app.order_simulation_var = variable(True)
    app.order_ca_password_var = variable("")
    app.status_var = SimpleNamespace(set=Mock())
    app.run_buttons = []
    app.handlers = {"order_setup": handler}
    app.messages = queue.Queue()

    app._load_order_setup()

    (task,) = background
    assert task.success_kind == "order_setup_success"
    task.work()
    handler.assert_called_once_with(
        api_key=str(api_key_path),
        api_key_name="SecondKey",
        analyze_report=str(report_path),
        simulation=True,
    )


def test_parse_field_value_checks_date_format() -> None:
    field = Field("date", "資料日期", "date")

    assert _parse_field_value(field, "2026-10-14") == "2026-10-14"
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        _parse_field_value(field, "10/14/2026")


def test_load_history_summarizes_report_in_background(
    tmp_path: Path,
    background: list[BackgroundTask],
) -> None:
    report = tmp_path / "analysis.xlsx"
    report.touch()
    handler = Mock(return_value=[])
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.running = False
    app.history_file_var = SimpleNamespace(get=lambda: str(report))
    app.handlers = {"trade_history": handler}
    app.status_var = Mock()
    app.run_buttons = []
    app.messages = queue.Queue()
    app.closed_history = HistoryPanel(Mock(), Mock(winfo_children=Mock(return_value=[])), {})
    app.open_history = HistoryPanel(Mock(), Mock(winfo_children=Mock(return_value=[])), {})
    app.export_history_button = Mock()

    app._load_history()

    (task,) = background
    assert (task.success_kind, task.error_kind) == ("history_success", "error")
    assert task.failure == f"Failed to summarize analyze report: {report}"
    assert task.work() == []
    handler.assert_called_once_with(str(report))
    assert app.history_signals is None


def test_selected_order_submissions_include_checked_rows_and_edits() -> None:
    selected = OrderReviewItem(
        OrderRecommendation("2330", "TSMC", "BUY", 100, 2),
        SimpleNamespace(get=lambda: True),
        SimpleNamespace(get=lambda: "3"),
        SimpleNamespace(get=lambda: "IntradayOdd"),
    )
    skipped = OrderReviewItem(
        OrderRecommendation("2317", "Hon Hai", "SELL", 200, 1),
        SimpleNamespace(get=lambda: False),
        SimpleNamespace(get=lambda: "invalid"),
        SimpleNamespace(get=lambda: "unsupported"),
    )
    review = OrderReview(
        window=Mock(),
        account=Mock(),
        rows=[selected, skipped],
        submit_button=Mock(),
        controls=[],
    )

    assert StockAnalyzerGUI._get_selected_order_submissions(review) == [
        OrderSubmission(selected.recommendation, 3, "IntradayOdd")
    ]


@pytest.mark.parametrize(
    ("quantity", "message"),
    [("abc", "正整數"), ("0", "大於 0")],
)
def test_selected_order_submissions_reject_invalid_quantity(
    quantity: str,
    message: str,
) -> None:
    row = OrderReviewItem(
        OrderRecommendation("2330", "TSMC", "BUY", 100, 2),
        SimpleNamespace(get=lambda: True),
        SimpleNamespace(get=lambda: quantity),
        SimpleNamespace(get=lambda: "Common"),
    )
    review = OrderReview(
        window=Mock(),
        account=Mock(),
        rows=[row],
        submit_button=Mock(),
        controls=[],
    )

    with pytest.raises(ValueError, match=message):
        StockAnalyzerGUI._get_selected_order_submissions(review)


def test_selected_order_submissions_require_at_least_one_selection() -> None:
    review = OrderReview(
        window=Mock(),
        account=Mock(),
        rows=[],
        submit_button=Mock(),
        controls=[],
    )

    with pytest.raises(ValueError, match="至少勾選一筆"):
        StockAnalyzerGUI._get_selected_order_submissions(review)


def test_submit_reviewed_orders_dispatches_selected_batch_after_confirmation(
    monkeypatch: pytest.MonkeyPatch,
    background: list[BackgroundTask],
) -> None:
    handler = Mock()
    session = OrderSession(Mock(), Mock(), [], simulation=True)
    account = object()
    rows = [
        OrderReviewItem(
            OrderRecommendation("2330", "TSMC", "BUY", 100, 2),
            SimpleNamespace(get=lambda: True),
            SimpleNamespace(get=lambda: "3"),
            SimpleNamespace(get=lambda: "IntradayOdd"),
        ),
        OrderReviewItem(
            OrderRecommendation("2317", "Hon Hai", "SELL", 200, 1),
            SimpleNamespace(get=lambda: True),
            SimpleNamespace(get=lambda: "1"),
            SimpleNamespace(get=lambda: "Common"),
        ),
    ]
    review = OrderReview(
        window=object(),
        account=account,
        rows=rows,
        submit_button=Mock(),
        controls=[Mock(), Mock()],
    )
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.running = False
    app.order_review = review
    app.order_session = session
    app.handlers = {"place_order": handler}
    app.status_var = Mock()
    app.progress_bar = Mock()
    app.run_buttons = []
    app.messages = queue.Queue()
    confirm = Mock(return_value=True)
    monkeypatch.setattr(messagebox, "askyesno", confirm)

    app._submit_reviewed_orders()

    (task,) = background
    assert task.success_kind == "order_batch_submit_complete"
    assert isinstance(task.work, partial) and task.work.func is submit_orders
    assert task.work.args == (
        handler,
        session,
        account,
        [
            OrderSubmission(rows[0].recommendation, 3, "IntradayOdd"),
            OrderSubmission(rows[1].recommendation, 1, "Common"),
        ],
    )
    assert confirm.call_args.args[1].count("即將送出 2 筆模擬") == 1
    assert "2330" in confirm.call_args.args[1]
    assert "2317" in confirm.call_args.args[1]
    assert app.messages.get_nowait() == ("log", "送出批次委託：2 筆")


def test_submit_reviewed_orders_requires_valid_checked_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    showerror = Mock()
    monkeypatch.setattr(messagebox, "showerror", showerror)
    session = OrderSession(Mock(), Mock(), [], simulation=True)
    row = OrderReviewItem(
        OrderRecommendation("2330", "TSMC", "BUY", 100, 2),
        SimpleNamespace(get=lambda: True),
        SimpleNamespace(get=lambda: "0"),
        SimpleNamespace(get=lambda: "Common"),
    )
    review = OrderReview(
        window=object(),
        account=Mock(),
        rows=[row],
        submit_button=Mock(),
        controls=[],
    )
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.running = False
    app.order_review = review
    app.order_session = session

    app._submit_reviewed_orders()

    showerror.assert_called_once_with(
        "委託資料無效",
        "股票 2330 的委託數量必須大於 0。",
        parent=review.window,
    )


def test_submit_reviewed_orders_does_not_dispatch_when_confirmation_is_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    confirm = Mock(return_value=False)
    monkeypatch.setattr(messagebox, "askyesno", confirm)
    session = OrderSession(Mock(), Mock(), [], simulation=True)
    row = OrderReviewItem(
        OrderRecommendation("2330", "TSMC", "BUY", 100, 2),
        SimpleNamespace(get=lambda: True),
        SimpleNamespace(get=lambda: "1"),
        SimpleNamespace(get=lambda: "Common"),
    )
    review = OrderReview(
        window=object(),
        account=Mock(),
        rows=[row],
        submit_button=Mock(),
        controls=[],
    )
    handler = Mock()
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.running = False
    app.order_review = review
    app.order_session = session
    app.handlers = {"place_order": handler}

    app._submit_reviewed_orders()

    confirm.assert_called_once()
    handler.assert_not_called()
    assert app.running is False


def test_submit_orders_reports_partial_failure_and_continues() -> None:
    submissions = [
        OrderSubmission(
            OrderRecommendation("2330", "TSMC", "BUY", 100, 2),
            1,
            "Common",
        ),
        OrderSubmission(
            OrderRecommendation("2317", "Hon Hai", "SELL", 200, 1),
            2,
            "IntradayOdd",
        ),
    ]
    handler = Mock(side_effect=["accepted", RuntimeError("broker rejected")])
    session = OrderSession(Mock(), Mock(), [], simulation=True)
    account = Mock()

    outcomes = submit_orders(handler, session, account, submissions)

    assert outcomes == [
        OrderSubmissionOutcome(submissions[0], result="accepted"),
        OrderSubmissionOutcome(
            submissions[1], error="broker rejected"
        ),
    ]
    assert handler.call_count == 2


def test_drain_messages_summarizes_partial_batch_order_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    submissions = [
        OrderSubmission(
            OrderRecommendation("2330", "TSMC", "BUY", 100, 2),
            1,
            "Common",
        ),
        OrderSubmission(
            OrderRecommendation("2317", "Hon Hai", "SELL", 200, 1),
            2,
            "IntradayOdd",
        ),
    ]
    review_window = Mock()
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.root = Mock()
    app.messages = queue.Queue()
    app.messages.put(
        (
            "order_batch_submit_complete",
            [
                OrderSubmissionOutcome(submissions[0], result="accepted"),
                OrderSubmissionOutcome(
                    submissions[1], error="broker rejected"
                ),
            ],
        )
    )
    app.order_review = SimpleNamespace(window=review_window)
    app._append_log = Mock()
    app._finish = Mock()
    app._order_result_description = Mock(return_value="委託編號 123")
    notify = Mock()
    monkeypatch.setattr(messagebox, "showwarning", notify)

    app._drain_messages()

    app._finish.assert_called_once_with("批次委託完成：成功 1 筆、失敗 1 筆")
    review_window.destroy.assert_called_once_with()
    assert app.order_review is None
    app._append_log.assert_any_call(
        "買入委託已送出：2330 1張 @ 100；委託編號 123"
    )
    app._append_log.assert_any_call(
        "賣出委託失敗：2317 2股；broker rejected"
    )
    notify.assert_called_once()
    app.root.after.assert_called_once_with(100, app._drain_messages)


def test_write_trade_history_report_creates_buy_and_sell_sheets(
    tmp_path: Path,
) -> None:
    output = tmp_path / "history.xlsx"
    signals = [
        TradeSignal(
            "2330", "TSMC", "BUY", "2026-10-13", 1000, 2.5,
            strategies="Bottom Rebound", us_market="美股 2026-10-10：S&P +0.50%",
        ),
        TradeSignal(
            "2317", "Hon Hai", "SELL", "2026-10-14", 200, -1.25,
            strategies="Top Pullback、MACD Short Swing", us_market="前一交易日美股：無資料",
        ),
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
            "判斷策略": "Bottom Rebound",
            "前一交易日美股": "美股 2026-10-10：S&P +0.50%",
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
            "判斷策略": "Top Pullback、MACD Short Swing",
            "前一交易日美股": "前一交易日美股：無資料",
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
    background: list[BackgroundTask],
) -> None:
    class Variable:
        def __init__(self, value: str | bool) -> None:
            self.value = value

        def get(self) -> str | bool:
            return self.value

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
    app.progress_bar = Mock()
    app.run_buttons = [Mock()]
    app.messages = queue.Queue()

    app._start("analysis")

    assert app.running is True
    app.progress_bar.start.assert_called_once_with(10)
    (task,) = background
    assert task.success_kind == "workflow_success"
    assert task.failure == "GUI workflow failed: analysis"
    assert app.messages.get_nowait() == ("log", "開始執行：analysis")
    assert handler.call_count == 0
    task.work()
    handler.assert_called_once_with(duration=5, enabled_trackers=["Buy"])


@pytest.mark.parametrize(
    ("message", "expected_status", "dialog"),
    [
        (("workflow_success", None), "完成", "showinfo"),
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
    app.progress_bar = Mock()
    app.run_buttons = [Mock()]
    app.history_signals = []
    app.export_history_button = Mock()
    app.log_widget = Mock()
    notify = Mock()
    monkeypatch.setattr(messagebox, dialog, notify)

    app._drain_messages()

    assert app.running is False
    app.status_var.set.assert_called_once_with(expected_status)
    app.progress_bar.stop.assert_called_once_with()
    app.run_buttons[0].configure.assert_called_once_with(state=tk.NORMAL)
    notify.assert_called_once()
    app.root.after.assert_called_once_with(100, app._drain_messages)


def test_history_success_retains_signals_and_enables_export(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.trade_report import StockPerformance, TradeHistory

    signal = TradeSignal("2330", "TSMC", "BUY", "2026-10-13", 1000, 2.5)
    performance = {"2330": StockPerformance(3, 2, 1, 4.5)}
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.root = Mock()
    app.messages = queue.Queue()
    app.messages.put(("history_success", TradeHistory([signal], performance)))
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
    monkeypatch.setattr(messagebox, "showinfo", notify)

    app._drain_messages()

    assert app.history_signals == [signal]
    app.export_history_button.configure.assert_called_with(
        state=tk.NORMAL
    )
    populate.assert_called_once_with(
        app.closed_history, app.open_history, [signal], performance
    )
    notify.assert_called_once()


@pytest.mark.parametrize(
    ("signal", "visible_key", "hidden_key"),
    [("BUY", "closed_history", "open_history"),
     ("SELL", "open_history", "closed_history")],
)
def test_show_history_panel_displays_selected_signal_only(
    signal: str,
    visible_key: str,
    hidden_key: str,
) -> None:
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.closed_history = SimpleNamespace(frame=Mock())
    app.open_history = SimpleNamespace(frame=Mock())
    app.history_signal_buttons = {
        "BUY": Mock(),
        "SELL": Mock(),
    }

    app._show_history_panel(signal)

    getattr(app, hidden_key).frame.grid_remove.assert_called_once_with()
    getattr(app, visible_key).frame.grid.assert_called_once_with(
        row=0,
        column=0,
        columnspan=2,
        sticky=tk.NSEW,
        padx=4,
        pady=5,
    )
    for button_signal, button in app.history_signal_buttons.items():
        button.configure.assert_called_once_with(
            style="Primary.TButton" if button_signal == signal else "TButton"
        )


def test_history_table_mousewheel_scrolls_history_panel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = Mock()
    history = Mock()
    canvas = Mock()
    parent = Mock()
    parent.master = canvas
    monkeypatch.setattr(ttk, "LabelFrame", Mock(return_value=table))
    monkeypatch.setattr(ttk, "Treeview", Mock(return_value=history))
    signal = TradeSignal("9904", "寶成", "SELL", "2026-10-28", 30, -1.5)

    StockAnalyzerGUI._create_stock_history_table(parent, signal)

    table_scroll = table.bind.call_args.args[1]
    history_scroll = history.bind.call_args.args[1]
    table_scroll(SimpleNamespace(delta=-120))
    history_scroll(SimpleNamespace(delta=120))

    assert table.bind.call_args.args[0] == "<MouseWheel>"
    assert history.bind.call_args.args[0] == "<MouseWheel>"
    assert table_scroll is history_scroll
    assert [
        call.args for call in canvas.yview_scroll.call_args_list
    ] == [(5, "units"), (-5, "units")]


def test_export_history_starts_background_excel_export(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    background: list[BackgroundTask],
) -> None:
    output = tmp_path / "history.xlsx"
    monkeypatch.setattr(
        filedialog,
        "asksaveasfilename",
        Mock(return_value=str(output)),
    )
    signal = TradeSignal("2330", "TSMC", "BUY", "2026-10-13", 1000, 2.5)
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.running = False
    app.history_signals = [signal]
    app.status_var = Mock()
    app.run_buttons = [Mock()]
    app.messages = queue.Queue()

    app._export_history()

    assert app.running is True
    (task,) = background
    assert task.success_kind == "history_export_success"
    assert isinstance(task.work, partial) and task.work.func is export_trade_history
    assert task.work.args == (output, [signal])
    assert app.messages.get_nowait() == (
        "log",
        f"輸出買賣紀錄整理結果：{output}",
    )


def test_export_trade_history_writes_file_and_returns_its_path(
    tmp_path: Path,
) -> None:
    output = tmp_path / "history.xlsx"
    signal = TradeSignal("2330", "TSMC", "BUY", "2026-10-13", 1000, 2.5)

    assert export_trade_history(output, [signal]) == str(output)
    assert output.is_file()


def test_gui_window_builds_with_real_tk_and_workflow_handlers(
    real_gui: StockAnalyzerGUI,
) -> None:
    """Smoke test: constructing the real window catches startup errors."""
    real_gui.root.update_idletasks()
    assert real_gui.root.title().startswith("Stock Analyzer")
    assert set(real_gui.fields) >= {"download_data", "calculate", "analyze"}
    assert {"place_order", "order_setup", "trade_suggestions", "rule_trial"} <= set(real_gui.handlers)
    assert real_gui.notebook.tab(real_gui.trial_table.master.master, "text") == "試算規則"
    checked = {
        name: variable.get()
        for variables in real_gui.strategy_vars.values()
        for name, variable in variables.items()
    }
    assert checked == {
        "Drawdown Refill": True,
        "Bottom Rebound": True,
        "Top Pullback": True,
        "MACD Short Swing": False,
        "Volume & Chip Oscillation": True,
    }


def test_download_defaults_to_one_year_of_kbars() -> None:
    (data_duration,) = [
        field
        for form in FORMS
        for field in form.fields
        if field.key == "data_duration"
    ]

    assert data_duration.default == "650"
    assert _field_validation_error(data_duration, data_duration.default) is None



# --- US market banner -------------------------------------------------------

def _us_market_app() -> StockAnalyzerGUI:
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.us_market_status_var = Mock()
    app.us_market_refresh_button = Mock()
    app.us_market_values = Mock(winfo_children=Mock(return_value=[]))
    app.messages = queue.Queue()
    return app


def test_us_market_banner_starts_background_load(
    background: list[BackgroundTask],
) -> None:
    handler = Mock()
    app = _us_market_app()
    app.handlers = {"us_market": handler}

    app._load_us_market()

    app.us_market_status_var.set.assert_called_once_with("載入中…")
    app.us_market_refresh_button.configure.assert_called_once_with(state=tk.DISABLED)
    (task,) = background
    assert task.work is handler
    assert (task.success_kind, task.error_kind) == ("us_market", "us_market_error")


def test_us_market_banner_without_handler_shows_notice() -> None:
    app = _us_market_app()
    app.handlers = {}

    app._load_us_market()

    app.us_market_status_var.set.assert_called_once_with("未設定美股資料來源")


def test_show_us_market_colors_rises_red_and_falls_green(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import datetime

    from src.us_market import UsMarketMove

    labels: list[dict[str, object]] = []

    class LabelSpy:
        def __init__(self, parent: object, **kwargs: object) -> None:
            labels.append(kwargs)

        def pack(self, **_kwargs: object) -> None:
            pass

    monkeypatch.setattr(ttk, "Label", LabelSpy)
    old_label = Mock()
    app = _us_market_app()
    app.us_market_values.winfo_children.return_value = [old_label]
    session = datetime.date(2026, 10, 28)

    app._show_us_market(
        [
            UsMarketMove("^GSPC", "S&P 500", session, 103.0, 100.0),
            UsMarketMove("^SOX", "費城半導體", session, 95.0, 100.0),
            UsMarketMove("TSM", "台積電 ADR", session, 100.0, 100.0),
        ]
    )

    old_label.destroy.assert_called_once_with()
    app.us_market_status_var.set.assert_called_once_with("美股 2026-10-28：S&P 500 上漲 3.00%")
    assert [label["style"] for label in labels] == ["Rise.TLabel", "Fall.TLabel", "Body.TLabel"]
    assert labels[0]["text"] == "S&P 500 103.00 ▲ +3.00 (+3.00%)"
    app.us_market_refresh_button.configure.assert_called_once_with(state=tk.NORMAL)


def test_drain_messages_routes_us_market_results() -> None:
    app = _us_market_app()
    app.root = Mock()
    app._show_us_market = Mock()
    moves = [object()]
    app.messages.put(("us_market", moves))
    app.messages.put(("us_market_error", "offline"))

    app._drain_messages()

    app._show_us_market.assert_called_once_with(moves)
    app.us_market_status_var.set.assert_called_once_with("無法取得美股資料：offline")
    app.us_market_refresh_button.configure.assert_called_once_with(state=tk.NORMAL)


def test_indicator_history_defaults_to_300_days() -> None:
    (calculate_duration,) = [
        field
        for form in FORMS
        for field in form.fields
        if field.key == "calculate_duration"
    ]

    assert calculate_duration.default == "540"
    assert _field_validation_error(calculate_duration, calculate_duration.default) is None


# --- Buy/sell suggestion tab --------------------------------------------------

def _suggestion_app(path: str = "") -> StockAnalyzerGUI:
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.running = False
    app.root = Mock()
    app.messages = queue.Queue()
    app.suggestion_file_var = SimpleNamespace(get=lambda: path)
    return app


@pytest.mark.parametrize(
    ("path", "handlers", "title"),
    [("", {"trade_suggestions": Mock()}, "資料不完整"),
     ("missing.xlsx", {"trade_suggestions": Mock()}, "找不到檔案"),
     ("EXISTING", {}, "設定錯誤")],
    ids=["no-path", "missing-file", "no-handler"],
)
def test_load_suggestions_validates_before_starting(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    path: str,
    handlers: dict[str, object],
    title: str,
) -> None:
    if path == "EXISTING":
        path = str(tmp_path / "result.xlsx")
        Path(path).write_text("x", encoding="utf-8")
    showerror = Mock()
    monkeypatch.setattr(messagebox, "showerror", showerror)
    app = _suggestion_app(path)
    app.handlers = handlers
    app._set_running = Mock()

    app._load_suggestions()

    assert showerror.call_args.args[0] == title
    app._set_running.assert_not_called()


def test_load_suggestions_runs_handler_in_background(
    tmp_path: Path,
    background: list[BackgroundTask],
) -> None:
    path = tmp_path / "result.xlsx"
    path.write_text("x", encoding="utf-8")
    handler = Mock()
    app = _suggestion_app(str(path))
    app.handlers = {"trade_suggestions": handler}
    app._set_running = Mock()

    app._load_suggestions()

    app._set_running.assert_called_once_with("產生買賣建議…")
    (task,) = background
    assert task.success_kind == "suggestions_success"
    task.work()
    handler.assert_called_once_with(str(path))


def test_show_suggestions_fills_both_tables() -> None:
    import datetime

    from src.suggestions import BuySuggestion, SellSuggestion, TradeSuggestions

    class FakeTable:
        def __init__(self) -> None:
            self.rows: list[tuple[tuple[object, ...], tuple[str, ...]]] = [(("old",), ())]
            self.headings: dict[str, str] = {}

        def get_children(self) -> tuple[str, ...]:
            return ("old-row",)

        def heading(self, column: str, text: str) -> None:
            self.headings[column] = text

        def delete(self, *items: str) -> None:
            assert items == ("old-row",)
            self.rows.clear()

        def insert(self, parent: str, index: str, values: tuple[object, ...],
                   tags: tuple[str, ...] = ()) -> None:
            self.rows.append((values, tags))

    app = _suggestion_app()
    app.buy_suggestion_table = FakeTable()
    app.sell_suggestion_table = FakeTable()
    app._finish = Mock()
    app._append_log = Mock()
    day = datetime.date

    app._show_suggestions(
        TradeSuggestions(
            buys=[BuySuggestion("2330", "TSMC", day(2026, 10, 28), 1035.0, 2,
                                200 / 3, 3, 2, -1.234, "Bottom Rebound")],
            sells=[SellSuggestion("2317", "Hon Hai", day(2026, 10, 28), 220.0, 3,
                                  day(2026, 10, 20), day(2026, 10, 22), 200.0, 10.0, "",
                                  sessions_since=3, latest_close=209.0)],
        )
    )

    assert app.buy_suggestion_table.headings == {"volatility": "波動度"}
    assert app.buy_suggestion_table.rows == [(
        ("2330", "TSMC", "2026-10-28", 2, "1,035", "—", "66.7%（2/3）", "-1.23%",
         "—", "—", "Bottom Rebound"),
        ("negative",),
    )]
    assert app.sell_suggestion_table.rows == [(
        ("2317", "Hon Hai", "2026-10-28", "220", "-5.00%（3 個交易日前）", "3 次（2026-10-20～2026-10-22）",
         "200.00", "—", "+10.00%", "—"),
        ("positive",),
    )]
    app._finish.assert_called_once_with("買入建議 1 檔、賣出建議 1 檔（今天出現賣出訊號 1 檔）")


def test_drain_messages_routes_suggestions() -> None:
    from src.suggestions import TradeSuggestions

    app = _suggestion_app()
    app._show_suggestions = Mock()
    result = TradeSuggestions([], [])
    app.messages.put(("suggestions_success", result))

    app._drain_messages()

    app._show_suggestions.assert_called_once_with(result)


def test_drain_messages_rejects_malformed_suggestions_and_ignores_unknown_kinds() -> None:
    app = _suggestion_app()
    app._show_suggestions = Mock()
    app._fail = Mock()
    app.messages.put(("suggestions_success", object()))
    app.messages.put(("no_such_kind", None))

    app._drain_messages()

    app._show_suggestions.assert_not_called()
    app._fail.assert_called_once_with("買賣建議回傳格式不正確。")
    assert app.messages.empty()


def test_history_table_title_includes_stock_performance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.trade_report import StockPerformance

    frames: list[dict[str, object]] = []
    trees: list[dict[str, object]] = []
    monkeypatch.setattr(
        ttk, "LabelFrame",
        lambda *args, **kwargs: (frames.append(kwargs), Mock())[1],
    )
    monkeypatch.setattr(
        ttk, "Treeview",
        lambda *args, **kwargs: (trees.append(kwargs), Mock())[1],
    )
    signal = TradeSignal("2330", "TSMC", "BUY", "2026-10-28", 1000, 1.0)

    StockAnalyzerGUI._create_stock_history_table(Mock(), signal, StockPerformance(3, 3, 2, 4.21))
    StockAnalyzerGUI._create_stock_history_table(Mock(), signal, StockPerformance(0, 0, 0, 0.0))

    assert frames[0]["text"] == "2330｜TSMC｜已平倉勝率 66.7%（2/3）｜累計淨報酬 +4.21%"
    assert frames[1]["text"] == "2330｜TSMC"
    assert trees[0]["columns"][-2:] == ("strategies", "us_market")


def test_macd_strategy_is_disabled_by_default() -> None:
    from src.gui_forms import DEFAULT_DISABLED_TRACKERS, DEFAULT_ENABLED_TRACKERS

    assert DEFAULT_DISABLED_TRACKERS == {MACDTracker.NAME}
    assert DEFAULT_ENABLED_TRACKERS == (
        "Drawdown Refill",
        "Bottom Rebound",
        "Top Pullback",
        "Volume & Chip Oscillation",
    )


def test_show_suggestions_lists_target_prices() -> None:
    import datetime

    from src.suggestions import BuySuggestion, SellSuggestion, TradeSuggestions

    app = _suggestion_app()
    app.buy_suggestion_table = Mock()
    app.buy_suggestion_table.get_children.return_value = ()
    app.sell_suggestion_table = Mock()
    app.sell_suggestion_table.get_children.return_value = ()
    app._finish = Mock()
    app._append_log = Mock()
    day = datetime.date

    app._show_suggestions(
        TradeSuggestions(
            buys=[BuySuggestion("2330", "TSMC", day(2026, 10, 28), 1000.0, 2,
                                66.7, 3, 2, 1.0, "", target_price=1050.0)],
            sells=[SellSuggestion("2317", "Hon Hai", day(2026, 10, 28), 220.0, 3,
                                  day(2026, 10, 20), day(2026, 10, 22), 200.0, 10.0, "",
                                  target_price=215.5)],
        )
    )

    buy_values = app.buy_suggestion_table.insert.call_args.kwargs["values"]
    sell_values = app.sell_suggestion_table.insert.call_args.kwargs["values"]
    assert buy_values[5] == "1,050.00（+5.00%）"
    assert sell_values[4] == "—"  # unknown
    assert sell_values[7] == "215.50"


def test_calculate_form_has_a_target_price_strategy_dropdown(real_gui: StockAnalyzerGUI) -> None:
    field, variable = real_gui.fields["calculate"]["target_price_strategy"]

    assert field.kind == "choice"
    assert variable.get() == "布林通道上緣"
    variable.set("近期高點")
    try:
        assert _parse_field_value(field, variable.get()) == "recent_high"
    finally:
        variable.set(field.default)


def test_each_target_price_strategy_lists_its_own_parameters() -> None:
    from src.constants import TARGET_PRICE_STRATEGIES
    from src.gui_forms import (
        TARGET_PRICE_PARAMETER_KEYS,
        TARGET_PRICE_STRATEGY_PARAMETERS,
    )

    assert set(TARGET_PRICE_STRATEGY_PARAMETERS) == set(TARGET_PRICE_STRATEGIES)
    listed = [key for keys in TARGET_PRICE_STRATEGY_PARAMETERS.values() for key in keys]
    assert len(listed) == len(set(listed))
    assert set(listed) == set(TARGET_PRICE_PARAMETER_KEYS) - {"target_price_strategy"}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ATR 倍數", "atr"),
        (" atr ", "atr"),
        ("近期高點", "recent_high"),
        ("bollinger", "bollinger"),
        ("typo", None),
        ("", None),
    ],
)
def test_target_price_strategy_value_accepts_labels_and_values(
    raw: str, expected: str | None
) -> None:
    from src.gui_forms import target_price_strategy_value

    assert target_price_strategy_value(raw) == expected


@pytest.mark.parametrize(
    ("raw", "inactive"),
    [
        (
            "ATR 倍數",
            {"target_price_high_days", "target_price_bollinger_days",
             "target_price_bollinger_std"},
        ),
        (
            "近期高點",
            {"target_price_atr_days", "target_price_atr_multiple",
             "target_price_bollinger_days", "target_price_bollinger_std"},
        ),
        (
            "bollinger",
            {"target_price_atr_days", "target_price_atr_multiple",
             "target_price_high_days"},
        ),
        ("typo", set()),
    ],
)
def test_inactive_target_price_keys_are_the_other_strategies_parameters(
    raw: str, inactive: set[str]
) -> None:
    from src.gui_forms import inactive_target_price_keys

    assert inactive_target_price_keys(raw) == inactive


def _target_price_start_app(
    strategy: str, values: dict[str, str]
) -> tuple[StockAnalyzerGUI, Mock]:
    fields_by_key = {field.key: field for field in TARGET_PRICE_FIELDS}
    handler = Mock()
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.running = False
    app.fields = {
        "calculate": {
            "target_price_strategy": (
                fields_by_key["target_price_strategy"],
                SimpleNamespace(get=lambda: strategy),
            ),
            **{
                key: (fields_by_key[key], SimpleNamespace(get=lambda value=value: value))
                for key, value in values.items()
            },
        }
    }
    app.field_error_vars = {}
    app.strategy_vars = {}
    app.handlers = {"calculate": handler}
    app.status_var = Mock()
    app.progress_bar = Mock()
    app.run_buttons = [Mock()]
    app.messages = queue.Queue()
    app.root = Mock()
    return app, handler


def test_start_sends_only_the_selected_target_price_parameters(
    background: list[BackgroundTask],
) -> None:
    app, handler = _target_price_start_app(
        "近期高點",
        {
            "target_price_atr_days": "oops",
            "target_price_atr_multiple": "-1",
            "target_price_high_days": "30",
            "target_price_bollinger_days": "",
            "target_price_bollinger_std": "x",
        },
    )

    app._start("calculate")

    (task,) = background
    task.work()
    handler.assert_called_once_with(
        target_price_strategy="recent_high", target_price_high_days=30
    )


def test_start_still_validates_the_selected_target_price_parameters(
    monkeypatch: pytest.MonkeyPatch,
    background: list[BackgroundTask],
) -> None:
    showerror = Mock()
    monkeypatch.setattr(messagebox, "showerror", showerror)
    app, handler = _target_price_start_app(
        "ATR 倍數",
        {"target_price_atr_multiple": "0", "target_price_high_days": "bad"},
    )

    app._start("calculate")

    assert background == []
    assert "ATR 倍數" in showerror.call_args.args[1]
    handler.assert_not_called()


def test_start_validates_every_target_price_field_for_an_unknown_strategy(
    monkeypatch: pytest.MonkeyPatch,
    background: list[BackgroundTask],
) -> None:
    showerror = Mock()
    monkeypatch.setattr(messagebox, "showerror", showerror)
    app, _ = _target_price_start_app("typo", {"target_price_high_days": "30"})

    app._start("calculate")

    assert background == []
    assert "選項無效" in showerror.call_args.args[1]


def test_target_price_form_shows_only_the_selected_strategys_parameters(
    real_gui: StockAnalyzerGUI,
) -> None:
    frames = real_gui.target_price_parameter_frames
    _, variable = real_gui.fields["calculate"]["target_price_strategy"]

    def shown() -> dict[str, int]:
        return {
            key: int(frame.grid_info()["column"])
            for key, frame in frames.items()
            if frame.winfo_manager() == "grid"
        }

    bollinger = {"target_price_bollinger_days": 1, "target_price_bollinger_std": 2}
    try:
        assert shown() == bollinger
        variable.set("近期高點")
        assert shown() == {"target_price_high_days": 1}
        variable.set("ATR 倍數")
        assert shown() == {"target_price_atr_days": 1, "target_price_atr_multiple": 2}
    finally:
        variable.set("布林通道上緣")
    assert shown() == bollinger


def _full_analysis_form():  # noqa: ANN202
    (form,) = (form for form in FORMS if form.action == "full_analysis")
    return form


def test_full_analysis_sections_show_every_field_once() -> None:
    form = _full_analysis_form()
    keys = [key for section in form.sections for key in section.keys]

    assert len(keys) == len(set(keys))
    assert set(keys) == {field.key for field in form.fields}
    assert [section.title for section in form.sections] == [
        "共用設定", "下載設定", "計算設定", "分析設定",
    ]


def test_full_analysis_sections_hold_the_fields_of_their_step() -> None:
    form = _full_analysis_form()
    actions = {name: set(keys) for name, _, keys in form.actions}

    for section in form.sections:
        for key in section.keys:
            users = {name for name, keys in actions.items() if key in keys}
            if section.step:
                assert users == {section.step}, key
            else:
                assert users == set(actions), key


def test_real_gui_puts_each_top_field_in_its_step_box(
    real_gui: StockAnalyzerGUI,
) -> None:
    import tkinter as tk
    from tkinter import ttk

    form = _full_analysis_form()

    def widgets(widget: tk.Misc) -> list[tk.Misc]:
        return [widget, *(w for child in widget.winfo_children() for w in widgets(child))]

    all_widgets = widgets(real_gui.root)
    variables = {
        key: variable
        for action_fields in real_gui.fields.values()
        for key, (_, variable) in action_fields.items()
    }

    def box_of(key: str) -> ttk.LabelFrame:
        # The home tab also edits the date, outside any box.
        boxes = []
        for widget in all_widgets:
            if not (
                isinstance(widget, ttk.Entry)
                and str(widget.cget("textvariable")) == str(variables[key])
            ):
                continue
            parent = widget.master
            while parent is not None and not isinstance(parent, ttk.LabelFrame):
                parent = parent.master
            if parent is not None:
                boxes.append(parent)
        (box,) = boxes
        return box

    for section in form.sections:
        for key in section.keys:
            box = box_of(key)
            assert box.cget("text") == section.title, key
    # Two fields per row in the step boxes.
    columns = {
        int(child.grid_info()["column"])
        for child in box_of("from_list").winfo_children()
        if isinstance(child, ttk.Frame)
    }
    assert columns == {0, 1}

    titles = [
        widget.cget("text")
        for widget in all_widgets
        if isinstance(widget, ttk.LabelFrame)
        and widget.winfo_toplevel() is real_gui.root
        and widget.cget("text") in {
            "共用設定", "下載設定", "計算設定", "目標價策略（計算）", "分析設定", "分析策略",
        }
    ]
    assert titles == [
        "共用設定", "下載設定", "計算設定", "目標價策略（計算）", "分析設定", "分析策略",
    ]
