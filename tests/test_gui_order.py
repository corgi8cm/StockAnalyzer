"""Order-tab flows against a real Tk window (skipped without a display)."""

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
    # The main window's error dialog reports through showerror here too.
    monkeypatch.setattr(
        "src.gui.app.ErrorDialog",
        lambda _root, title, message, _show_log: patched.showerror(title, message),
    )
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


@pytest.fixture
def gui(real_gui: StockAnalyzerGUI, dialogs: Dialogs) -> Iterator[StockAnalyzerGUI]:
    """The shared window with a logged-out order tab and fake handlers."""
    window = real_gui
    original_handlers = window.handlers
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
    try:
        yield window
    finally:
        if window.order_review is not None:
            window.order_review.window.destroy()
            window.order_review = None
        window.order_session = None
        window.running = False
        window.handlers = original_handlers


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


@pytest.fixture
def order_files(gui: StockAnalyzerGUI, tmp_path: object) -> Iterator[dict[str, str]]:
    """Existing key, report and CA files in the order form; restored after."""
    from pathlib import Path

    folder = Path(str(tmp_path))
    files = {name: str(folder / name) for name in ("api.yaml", "result.xlsx", "ca.pfx")}
    for path in files.values():
        Path(path).touch()
    variables = (
        gui.order_api_key_var, gui.order_report_var, gui.order_ca_path_var,
        gui.order_ca_password_var, gui.order_person_id_var,
    )
    saved = [variable.get() for variable in variables]
    gui.order_api_key_var.set(files["api.yaml"])
    gui.order_report_var.set(files["result.xlsx"])
    gui.order_ca_path_var.set(files["ca.pfx"])
    try:
        yield files
    finally:
        for variable, value in zip(variables, saved):
            variable.set(value)


@pytest.mark.parametrize("chosen", ["", "C:/keys/api.yaml"])
def test_browse_order_file_keeps_the_choice(
    gui: StockAnalyzerGUI, monkeypatch: pytest.MonkeyPatch, chosen: str
) -> None:
    from src.gui import order_tab

    monkeypatch.setattr(order_tab.filedialog, "askopenfilename", Mock(return_value=chosen))
    variable = tk.StringVar(master=gui.root, value="before")

    gui._browse_order_file(variable, "選擇", (("YAML", "*.yaml"),))

    assert variable.get() == (chosen or "before")


def test_confirm_live_mode_asks_only_for_live_mode(
    gui: StockAnalyzerGUI, dialogs: Dialogs
) -> None:
    gui._confirm_live_order_mode()
    dialogs.askyesno.assert_not_called()

    gui.order_simulation_var.set(False)
    gui._confirm_live_order_mode()

    dialogs.askyesno.assert_called_once()
    assert gui.order_simulation_var.get() is False


def test_simulation_setup_logs_in_in_background(
    gui: StockAnalyzerGUI,
    background: list[BackgroundTask],
    order_files: dict[str, str],
) -> None:
    gui._load_order_setup()

    (task,) = background
    assert task.success_kind == "order_setup_success"
    task.work()
    handler = gui.handlers["order_setup"]
    assert isinstance(handler, Mock)
    handler.assert_called_once_with(
        api_key=order_files["api.yaml"],
        api_key_name=gui.order_api_key_name_var.get(),
        analyze_report=order_files["result.xlsx"],
        simulation=True,
    )


def test_live_setup_sends_ca_details_and_clears_the_password(
    gui: StockAnalyzerGUI,
    dialogs: Dialogs,
    background: list[BackgroundTask],
    order_files: dict[str, str],
) -> None:
    gui.order_simulation_var.set(False)
    gui.order_ca_password_var.set("secret")
    gui.order_person_id_var.set(" A123456789 ")

    gui._load_order_setup()

    dialogs.askyesno.assert_called_once()
    (task,) = background
    task.work()
    handler = gui.handlers["order_setup"]
    assert isinstance(handler, Mock)
    kwargs = handler.call_args.kwargs
    assert (kwargs["simulation"], kwargs["ca_path"]) == (False, order_files["ca.pfx"])
    assert (kwargs["ca_password"], kwargs["person_id"]) == ("secret", "A123456789")
    assert gui.order_ca_password_var.get() == ""


def test_declining_the_live_confirmation_does_not_log_in(
    gui: StockAnalyzerGUI,
    dialogs: Dialogs,
    background: list[BackgroundTask],
    order_files: dict[str, str],
) -> None:
    dialogs.askyesno.return_value = False
    gui.order_simulation_var.set(False)
    gui.order_ca_password_var.set("secret")
    gui.order_person_id_var.set("A123456789")

    gui._load_order_setup()

    assert background == []
    assert gui.order_ca_password_var.get() == "secret"


def test_live_setup_requires_a_person_id(
    gui: StockAnalyzerGUI,
    dialogs: Dialogs,
    background: list[BackgroundTask],
    order_files: dict[str, str],
) -> None:
    gui.order_simulation_var.set(False)
    gui.order_ca_password_var.set("secret")

    gui._load_order_setup()

    assert background == []
    dialogs.showerror.assert_called_once_with(
        "輸入無效", "請填寫「身分證字號」。", parent=gui.root
    )


def test_setup_needs_a_handler_and_a_logged_out_tab(
    gui: StockAnalyzerGUI,
    dialogs: Dialogs,
    background: list[BackgroundTask],
    order_files: dict[str, str],
) -> None:
    gui.handlers.pop("order_setup")
    gui._load_order_setup()
    assert dialogs.showerror.call_args.args[0] == "設定錯誤"

    gui.order_session = _session()
    gui._load_order_setup()
    assert dialogs.showerror.call_args.args[0] == "帳戶已登入"

    gui.running = True
    gui._load_order_setup()
    assert dialogs.showerror.call_count == 2
    assert background == []


def test_logout_needs_a_session_and_a_handler(
    gui: StockAnalyzerGUI,
    dialogs: Dialogs,
    background: list[BackgroundTask],
) -> None:
    gui._logout_order_session()
    dialogs.showerror.assert_not_called()

    gui.order_session = _session()
    gui.handlers.pop("logout_order_session")
    gui._logout_order_session()

    assert dialogs.showerror.call_args.args[:2] == ("設定錯誤", "未設定下單帳戶登出功能。")
    assert background == []
