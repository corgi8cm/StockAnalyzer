"""Order-tab flows against a real Tk window (skipped without a display)."""

import logging
import tkinter as tk
from collections.abc import Iterator
from dataclasses import dataclass
from tkinter import messagebox
from types import SimpleNamespace
from typing import Callable
from unittest.mock import Mock

import pytest

from src.gui import (
    OrderSubmission,
    OrderSubmissionOutcome,
    StockAnalyzerGUI,
    submit_orders,
)
from src.gui import base as gui_base
from src.trading import OrderRecommendation, OrderSession, OrderSetup

RECOMMENDATIONS = [
    OrderRecommendation("2330", "TSMC", "BUY", 100.0, 2),
    OrderRecommendation("2317", "Hon Hai", "SELL", 200.0, 1),
]


@dataclass
class Dialogs:
    showinfo: Mock
    showerror: Mock
    showwarning: Mock
    askyesno: Mock


@dataclass(frozen=True)
class BackgroundTask:
    work: Callable[[], object]
    success_kind: str


@pytest.fixture
def dialogs(monkeypatch: pytest.MonkeyPatch) -> Dialogs:
    patched = Dialogs(Mock(), Mock(), Mock(), Mock(return_value=True))
    for name in ("showinfo", "showerror", "showwarning", "askyesno"):
        monkeypatch.setattr(messagebox, name, getattr(patched, name))
    return patched


@pytest.fixture
def background(monkeypatch: pytest.MonkeyPatch) -> list[BackgroundTask]:
    tasks: list[BackgroundTask] = []
    monkeypatch.setattr(
        gui_base,
        "run_in_background",
        lambda _messages, work, kind, _failure, _error_kind="error": tasks.append(
            BackgroundTask(work, kind)
        ),
    )
    return tasks


@pytest.fixture(scope="module")
def shared_gui() -> Iterator[StockAnalyzerGUI]:
    # One window for the module: creating many Tk interpreters in one
    # process intermittently fails on Windows.
    try:
        window = StockAnalyzerGUI({}, "test")
    except tk.TclError as error:
        pytest.skip(f"No display available for Tk: {error}")
    window.root.withdraw()
    try:
        yield window
    finally:
        logging.getLogger().removeHandler(window.log_handler)
        window.root.destroy()


@pytest.fixture
def gui(shared_gui: StockAnalyzerGUI, dialogs: Dialogs) -> StockAnalyzerGUI:
    """The shared window with a logged-out order tab and fresh handlers."""
    window = shared_gui
    if window.order_review is not None:
        window.order_review.window.destroy()
        window.order_review = None
    window.handlers = {
        "place_order": Mock(),
        "logout_order_session": Mock(),
        "order_setup": Mock(),
    }
    window.running = False
    window.order_session = None
    window.order_recommendations = []
    window.order_accounts.clear()
    window.order_account_combo.configure(values=())
    window.order_account_var.set("")
    window.order_simulation_var.set(True)
    window.order_mode_label_var.set("尚未登入")
    window._populate_order_recommendations([])
    window._finish("就緒")
    return window


def _session(accounts: list[object] | None = None) -> OrderSession:
    if accounts is None:
        accounts = [
            SimpleNamespace(username="Amy", broker_id="9A00", account_id="123"),
            SimpleNamespace(username="Amy", broker_id="9A00", account_id="123"),
        ]
    return OrderSession(Mock(), Mock(), accounts, simulation=True)  # type: ignore[arg-type]


def _logged_in(gui: StockAnalyzerGUI) -> OrderSession:
    session = _session()
    gui._set_running("登入")
    gui._on_order_setup_success(OrderSetup(session, list(RECOMMENDATIONS)))
    return session


def _rows(table: tk.ttk.Treeview) -> list[tuple[str, ...]]:
    return [tuple(map(str, table.item(item, "values"))) for item in table.get_children()]


def test_order_setup_success_lists_accounts_and_recommendations(
    gui: StockAnalyzerGUI, dialogs: Dialogs
) -> None:
    session = _logged_in(gui)

    assert gui.order_session is session
    labels = list(gui.order_account_combo.cget("values"))
    assert labels == ["Amy | 9A00 | 123", "Amy | 9A00 | 123 "]
    assert gui.order_account_var.get() == labels[0]
    assert _rows(gui.order_buy_table) == [("2330", "TSMC", "100", "2")]
    assert _rows(gui.order_sell_table) == [("2317", "Hon Hai", "200", "1")]
    assert gui.status_var.get() == "模擬帳戶已連線；買入建議 1 檔、賣出建議 1 檔"
    assert str(gui.order_submit_button.cget("state")) == tk.NORMAL
    assert str(gui.order_connect_button.cget("state")) == tk.DISABLED
    assert gui.order_mode_label_var.get() == "模擬帳戶已登入"
    dialogs.showinfo.assert_called_once()


@pytest.mark.parametrize(
    ("setup", "title", "logged_out"),
    [
        (object(), "資料格式錯誤", False),
        (OrderSetup(_session(), [object()]), "資料格式錯誤", True),  # type: ignore[list-item]
        (OrderSetup(_session([]), list(RECOMMENDATIONS)), "帳戶錯誤", True),
    ],
    ids=["not-a-setup", "bad-recommendation", "no-accounts"],
)
def test_order_setup_success_rejects_malformed_results(
    gui: StockAnalyzerGUI,
    dialogs: Dialogs,
    setup: object,
    title: str,
    logged_out: bool,
) -> None:
    gui._set_running("登入")

    gui._on_order_setup_success(setup)

    assert gui.order_session is None
    assert gui.running is False
    assert gui.status_var.get() == "執行失敗"
    assert dialogs.showerror.call_args.args[0] == title
    if logged_out:
        assert isinstance(setup, OrderSetup)
        setup.session.api_manager.logout.assert_called_once_with()


def test_order_review_submits_selected_rows_and_reports_outcomes(
    gui: StockAnalyzerGUI,
    dialogs: Dialogs,
    background: list[BackgroundTask],
) -> None:
    session = _logged_in(gui)

    gui._start_order_review()
    review = gui.order_review
    assert review is not None and len(review.rows) == 2
    gui._set_order_review_selection(review.rows, True)
    review.rows[0].quantity_var.set("3")
    review.rows[1].lot_var.set("IntradayOdd")
    gui._submit_reviewed_orders()

    (task,) = background
    assert task.success_kind == "order_batch_submit_complete"
    assert gui.running is True
    assert "即將送出 2 筆模擬限價 ROD 委託" in dialogs.askyesno.call_args.args[1]
    handler = gui.handlers["place_order"]
    assert isinstance(handler, Mock)
    handler.side_effect = [SimpleNamespace(status=SimpleNamespace(id="A1")), RuntimeError("rejected")]
    outcomes = task.work()
    assert handler.call_args_list[0].kwargs == {
        "session": session,
        "account": review.account,
        "recommendation": RECOMMENDATIONS[0],
        "quantity": 3,
        "order_lot": "Common",
    }

    gui._on_order_batch_submit_complete(outcomes)

    assert gui.order_review is None
    assert gui.status_var.get() == "批次委託完成：成功 1 筆、失敗 1 筆"
    assert "2317：失敗 - rejected" in dialogs.showwarning.call_args.args[1]


def test_order_batch_result_must_be_a_list_of_outcomes(
    gui: StockAnalyzerGUI, dialogs: Dialogs
) -> None:
    gui._on_order_batch_submit_complete("oops")

    assert gui.status_var.get() == "委託結果格式錯誤"
    dialogs.showerror.assert_called_once()


def test_order_review_can_be_cancelled(gui: StockAnalyzerGUI) -> None:
    _logged_in(gui)
    gui._start_order_review()
    assert gui.order_review is not None

    gui._cancel_order_review()

    assert gui.order_review is None


@pytest.mark.parametrize(
    ("prepare", "dialog", "title"),
    [
        (lambda gui: None, "showerror", "尚未登入"),
        (lambda gui: gui.order_recommendations.clear(), "showinfo", "沒有委託建議"),
        (lambda gui: gui.order_account_var.set("missing"), "showerror", "未選擇帳戶"),
    ],
    ids=["not-logged-in", "no-recommendations", "no-account"],
)
def test_order_review_requires_session_recommendations_and_account(
    gui: StockAnalyzerGUI,
    dialogs: Dialogs,
    prepare: Callable[[StockAnalyzerGUI], object],
    dialog: str,
    title: str,
) -> None:
    if title != "尚未登入":
        _logged_in(gui)
        dialogs.showinfo.reset_mock()
    prepare(gui)

    gui._start_order_review()

    assert gui.order_review is None
    assert getattr(dialogs, dialog).call_args.args[0] == title


def test_logout_runs_in_background_and_resets_the_tab(
    gui: StockAnalyzerGUI,
    background: list[BackgroundTask],
) -> None:
    session = _logged_in(gui)

    gui._logout_order_session()
    (task,) = background
    assert task.success_kind == "order_logout_success"
    task.work()
    handler = gui.handlers["logout_order_session"]
    assert isinstance(handler, Mock)
    handler.assert_called_once_with(session=session)

    gui._on_order_logout_success(None)

    assert gui.order_session is None
    assert gui.order_recommendations == []
    assert _rows(gui.order_buy_table) == []
    assert list(gui.order_account_combo.cget("values") or ()) == []
    assert gui.order_mode_label_var.get() == "尚未登入"
    assert str(gui.order_connect_button.cget("state")) == tk.NORMAL


def test_live_mode_requires_ca_password_before_logging_in(
    gui: StockAnalyzerGUI,
    dialogs: Dialogs,
    background: list[BackgroundTask],
    tmp_path: object,
) -> None:
    from pathlib import Path

    folder = Path(str(tmp_path))
    for name in ("api.yaml", "result.xlsx", "ca.pfx"):
        (folder / name).touch()
    gui.order_api_key_var.set(str(folder / "api.yaml"))
    gui.order_report_var.set(str(folder / "result.xlsx"))
    gui.order_ca_path_var.set(str(folder / "ca.pfx"))
    gui.order_simulation_var.set(False)

    gui._load_order_setup()

    assert background == []
    dialogs.showerror.assert_called_once_with(
        "輸入無效", "請填寫「CA 憑證密碼」。", parent=gui.root
    )


def test_declining_live_mode_restores_simulation(
    gui: StockAnalyzerGUI, dialogs: Dialogs
) -> None:
    dialogs.askyesno.return_value = False
    gui.order_simulation_var.set(False)

    gui._confirm_live_order_mode()

    assert gui.order_simulation_var.get() is True


def test_close_keeps_window_when_logout_fails_and_user_declines(
    gui: StockAnalyzerGUI, dialogs: Dialogs
) -> None:
    session = _session()
    session.api_manager.logout.side_effect = RuntimeError("network")
    gui.order_session = session
    dialogs.askyesno.return_value = False

    gui._close()

    assert gui.root.winfo_exists()
    assert "network" in dialogs.askyesno.call_args.args[1]


def test_close_waits_for_a_running_workflow(
    gui: StockAnalyzerGUI, dialogs: Dialogs
) -> None:
    gui.running = True

    gui._close()

    dialogs.showwarning.assert_called_once()
    assert gui.root.winfo_exists()
    gui.running = False


def test_submit_orders_returns_one_outcome_per_submission() -> None:
    submission = OrderSubmission(RECOMMENDATIONS[0], 1, "Common")
    handler = Mock(return_value="ok")

    assert submit_orders(handler, _session(), Mock(), [submission]) == [
        OrderSubmissionOutcome(submission, result="ok")
    ]
