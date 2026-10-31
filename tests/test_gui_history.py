"""Edge cases of the trade-history tab (the happy paths are in test_gui)."""

import queue
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.gui import HistoryPanel, StockAnalyzerGUI, history_tab
from src.models import TradeSignal
from src.trade_report import StockPerformance, TradeHistory


class Var:
    def __init__(self, value: str = "") -> None:
        self.value = value

    def get(self) -> str:
        return self.value

    def set(self, value: str) -> None:
        self.value = value


@pytest.fixture
def dialogs(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    found = SimpleNamespace(
        showerror=Mock(),
        showinfo=Mock(),
        askopenfilename=Mock(return_value=""),
        asksaveasfilename=Mock(return_value=""),
    )
    for name in ("showerror", "showinfo"):
        monkeypatch.setattr(history_tab.messagebox, name, getattr(found, name))
    for name in ("askopenfilename", "asksaveasfilename"):
        monkeypatch.setattr(history_tab.filedialog, name, getattr(found, name))
    return found


@pytest.fixture
def background(monkeypatch: pytest.MonkeyPatch) -> Mock:
    run = Mock()
    monkeypatch.setattr(StockAnalyzerGUI, "_run_in_background", run)
    return run


def _app(path: str = "") -> StockAnalyzerGUI:
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.running = False
    app.root = Mock()
    app.history_file_var = Var(path)  # type: ignore[assignment]
    app.history_signals = None
    app.handlers = {"trade_history": Mock()}
    app.status_var = Mock()
    app.run_buttons = []
    app.messages = queue.Queue()
    app._append_log = Mock()  # type: ignore[method-assign]
    app._refresh_controls = Mock()  # type: ignore[method-assign]
    return app


@pytest.mark.parametrize("chosen", ["", "C:/data/result.xlsx"])
def test_browse_history_file_keeps_the_choice(dialogs: SimpleNamespace, chosen: str) -> None:
    dialogs.askopenfilename.return_value = chosen
    app = _app("before.xlsx")

    app._browse_history_file()

    assert app.history_file_var.get() == (chosen or "before.xlsx")


def test_load_history_needs_a_file(dialogs: SimpleNamespace, background: Mock) -> None:
    _app()._load_history()

    assert dialogs.showerror.call_args.args[:2] == ("資料不完整", "請選擇分析結果檔案。")
    background.assert_not_called()


def test_load_history_needs_an_existing_file(
    dialogs: SimpleNamespace, background: Mock, tmp_path: Path
) -> None:
    _app(str(tmp_path / "missing.xlsx"))._load_history()

    assert dialogs.showerror.call_args.args[0] == "找不到檔案"
    background.assert_not_called()


def test_load_history_needs_a_handler(
    dialogs: SimpleNamespace, background: Mock, tmp_path: Path
) -> None:
    report = tmp_path / "result.xlsx"
    report.touch()
    app = _app(str(report))
    app.handlers = {}

    app._load_history()

    assert dialogs.showerror.call_args.args[:2] == ("設定錯誤", "未設定買賣紀錄整理功能。")
    background.assert_not_called()


def test_load_history_does_nothing_while_running(
    dialogs: SimpleNamespace, background: Mock
) -> None:
    app = _app()
    app.running = True

    app._load_history()

    dialogs.showerror.assert_not_called()
    background.assert_not_called()


@pytest.mark.parametrize("running, signals", [(True, []), (False, None)])
def test_export_history_needs_loaded_signals_and_an_idle_window(
    dialogs: SimpleNamespace,
    background: Mock,
    running: bool,
    signals: list[TradeSignal] | None,
) -> None:
    app = _app()
    app.running = running
    app.history_signals = signals

    app._export_history()

    dialogs.asksaveasfilename.assert_not_called()
    background.assert_not_called()


def test_cancelled_export_does_nothing(dialogs: SimpleNamespace, background: Mock) -> None:
    app = _app()
    app.history_signals = []

    app._export_history()

    dialogs.asksaveasfilename.assert_called_once()
    background.assert_not_called()


@pytest.mark.parametrize(
    ("message", "log"),
    [
        ("not a list", "分析結果整理器回傳格式不正確。"),
        (["not a signal"], "分析結果整理器回傳的訊號資料格式不正確。"),
    ],
)
def test_history_success_rejects_malformed_results(
    dialogs: SimpleNamespace, message: object, log: str
) -> None:
    app = _app()

    app._on_history_success(message)

    app._append_log.assert_called_with(f"錯誤：{log}")
    assert app.history_signals is None


def test_history_success_reports_unknown_signals(
    dialogs: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _app()
    signal = TradeSignal("2330", "TSMC", "HOLD", "2026-10-13", 100, 0)
    app.closed_history = HistoryPanel(Mock(), Mock(), {})
    app.open_history = HistoryPanel(Mock(), Mock(), {})

    app._on_history_success([signal])

    assert dialogs.showerror.call_args.args[:2] == ("資料格式錯誤", "未知的買賣訊號「HOLD」。")
    assert app.history_signals is None


def test_history_success_uses_trade_history_performance(
    dialogs: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    populate = Mock()
    monkeypatch.setattr(StockAnalyzerGUI, "_populate_trade_history", populate)
    app = _app()
    app.closed_history = HistoryPanel(Mock(), Mock(), {})
    app.open_history = HistoryPanel(Mock(), Mock(), {})
    signals = [TradeSignal("2330", "TSMC", "SELL", "2026-10-13", 100, -1)]
    performance = {"2330": StockPerformance(1, 1, 1, 2.0)}

    app._on_history_success(TradeHistory(signals, performance))

    assert populate.call_args.args[2:] == (signals, performance)
    assert app.history_signals == signals
    assert dialogs.showinfo.call_args.args[1].startswith("買入訊號 0 筆、賣出訊號 1 筆")


def test_empty_history_reports_no_signals(
    dialogs: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(StockAnalyzerGUI, "_populate_trade_history", Mock())
    app = _app()
    app.closed_history = HistoryPanel(Mock(), Mock(), {})
    app.open_history = HistoryPanel(Mock(), Mock(), {})

    app._on_history_success([])

    app.status_var.set.assert_called_with("查無買賣訊號")


def test_history_export_success_notifies(dialogs: SimpleNamespace) -> None:
    app = _app()

    app._on_history_export_success("C:/out.xlsx")

    app._append_log.assert_called_with("買賣紀錄整理結果已輸出：C:/out.xlsx")
    dialogs.showinfo.assert_called_once()
