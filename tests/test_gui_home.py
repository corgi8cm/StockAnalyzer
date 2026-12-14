"""The home tab and the shared analysis-result picker."""

import datetime
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.gui import StockAnalyzerGUI
from src.gui import analysis_picker as picker_module
from src.gui import home_tab as home_module
from src.gui import stock_list_picker as list_module
from src.gui.analysis_picker import (
    NO_RESULT,
    analysis_results,
    latest_analysis_result,
    result_label,
)
from src.gui.home_tab import (
    DONE,
    PENDING,
    STALE,
    STEPS,
    HomeSummary,
    StepState,
    home_summary,
    pending_actions,
    run_steps,
    step_states,
)
from src.suggestions import TradeSuggestions

RESULT = "_analyze_result.xlsx"


class Var:
    def __init__(self, value: str = "") -> None:
        self.value = value
        self.traces: list[object] = []

    def get(self) -> str:
        return self.value

    def set(self, value: str) -> None:
        self.value = value


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """The saved settings, kept in memory."""
    saved: dict[str, object] = {}
    monkeypatch.setattr(list_module, "load_settings", lambda: dict(saved))
    monkeypatch.setattr(list_module, "update_settings", lambda **values: saved.update(values))
    return saved


@pytest.fixture
def output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, settings: dict[str, object]
) -> Path:
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "output"
    folder.mkdir()
    return folder


def _touch(path: Path, mtime: float) -> Path:
    path.write_bytes(b"x")
    os.utime(path, (mtime, mtime))
    return path


# --- analysis picker -------------------------------------------------------


def test_analysis_results_are_newest_first(output: Path) -> None:
    for date in ("2026-11-01", "2026-11-08", "2026-10-30"):
        _touch(output / f"{date}{RESULT}", 1_000)
    (output / "2026-11-09_stock_data.xlsx").write_bytes(b"x")

    assert [path.name[:10] for path in analysis_results(output)] == [
        "2026-11-08", "2026-11-01", "2026-10-30",
    ]
    assert latest_analysis_result(output) == output / f"2026-11-08{RESULT}"
    assert latest_analysis_result(output / "missing") is None


def test_result_label_is_the_date_inside_the_folder(output: Path, tmp_path: Path) -> None:
    assert result_label(output / f"2026-11-08{RESULT}", output) == "2026-11-08"
    elsewhere = tmp_path / f"2026-11-08{RESULT}"
    assert result_label(elsewhere, output) == str(elsewhere)
    assert result_label(output / "mine.xlsx", output) == str(output / "mine.xlsx")


def _picker() -> StockAnalyzerGUI:
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.analysis_file_var = Var()  # type: ignore[assignment]
    app.analysis_choice_var = Var()  # type: ignore[assignment]
    app.analysis_combo = Mock()
    app._analysis_auto_file = None
    return app


def test_picker_follows_the_newest_result(output: Path) -> None:
    older = _touch(output / f"2026-11-01{RESULT}", 1_000)
    app = _picker()

    app._refresh_analysis_results()
    assert app.analysis_file_var.get() == str(older.resolve())
    assert app.analysis_choice_var.get() == "2026-11-01"

    newer = _touch(output / f"2026-11-08{RESULT}", 2_000)
    app._refresh_analysis_results()
    assert app.analysis_file_var.get() == str(newer.resolve())
    app.analysis_combo.configure.assert_called_with(values=["2026-11-08", "2026-11-01"])


def test_picker_keeps_a_chosen_result_while_it_exists(output: Path) -> None:
    older = _touch(output / f"2026-11-01{RESULT}", 1_000)
    _touch(output / f"2026-11-08{RESULT}", 2_000)
    app = _picker()
    app._refresh_analysis_results()

    app.analysis_choice_var.set("2026-11-01")
    app._choose_analysis()
    _touch(output / f"2026-11-09{RESULT}", 3_000)
    app._refresh_analysis_results()
    assert app.analysis_file_var.get() == str(older.resolve())
    assert app.analysis_choice_var.get() == "2026-11-01"

    older.unlink()
    app._refresh_analysis_results()
    assert app.analysis_choice_var.get() == "2026-11-09"


def test_picker_lists_a_browsed_file_outside_output(
    monkeypatch: pytest.MonkeyPatch, output: Path, tmp_path: Path
) -> None:
    _touch(output / f"2026-11-08{RESULT}", 1_000)
    outside = _touch(tmp_path / "mine.xlsx", 1_000)
    monkeypatch.setattr(
        picker_module.filedialog, "askopenfilename", Mock(return_value=str(outside))
    )
    app = _picker()
    app._refresh_analysis_results()

    app._browse_analysis_file()

    assert app.analysis_file_var.get() == str(outside.resolve())
    assert app.analysis_choice_var.get() == str(outside.resolve())
    assert app._analysis_choices[str(outside.resolve())] == str(outside.resolve())


def test_picker_cancelled_browse_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, output: Path
) -> None:
    monkeypatch.setattr(picker_module.filedialog, "askopenfilename", Mock(return_value=""))
    app = _picker()
    app._refresh_analysis_results()
    app._browse_analysis_file()
    assert app.analysis_file_var.get() == ""


def test_picker_without_results(output: Path) -> None:
    app = _picker()
    app._refresh_analysis_results()
    assert app.analysis_file_var.get() == ""
    assert app.analysis_choice_var.get() == NO_RESULT
    app.analysis_combo.configure.assert_called_with(values=[NO_RESULT])
    app.analysis_choice_var.set(NO_RESULT)
    app._choose_analysis()
    assert app.analysis_file_var.get() == ""


# --- today's steps ---------------------------------------------------------


def _write_steps(folder: Path, date: str, *mtimes: float) -> None:
    for step, mtime in zip(STEPS, mtimes):
        _touch(folder / f"{date}{step.suffix}", mtime)


def test_step_states(output: Path) -> None:
    date = "2026-12-05"
    assert [s.state for s in step_states(date, output)] == [PENDING] * 3

    _write_steps(output, date, 1_000)
    states = step_states(date, output)
    assert [s.state for s in states] == [DONE, PENDING, PENDING]
    assert pending_actions(states) == ["calculate", "analyze"]

    _write_steps(output, date, 1_000, 2_000, 3_000)
    states = step_states(date, output)
    assert [s.state for s in states] == [DONE] * 3
    assert pending_actions(states) == []

    # Downloading again makes the later steps out of date.
    _touch(output / f"{date}{STEPS[0].suffix}", 4_000)
    states = step_states(date, output)
    assert [s.state for s in states] == [DONE, STALE, STALE]
    assert pending_actions(states) == ["calculate", "analyze"]


def test_a_later_step_without_the_one_before_is_stale(output: Path) -> None:
    date = "2026-12-05"
    _touch(output / f"{date}{STEPS[2].suffix}", 1_000)
    states = step_states(date, output)
    assert [s.state for s in states] == [PENDING, PENDING, STALE]
    assert pending_actions(states) == ["download_data", "calculate", "analyze"]


def test_step_status_text() -> None:
    when = datetime.datetime(2026, 12, 5, 14, 3)
    assert StepState(STEPS[0], PENDING).status == "尚未執行"
    assert StepState(STEPS[0], DONE, when).status == "已完成 12/05 14:03"
    assert StepState(STEPS[1], STALE, when).status.startswith("需重新執行（12/05 14:03")


def test_run_steps_runs_in_order() -> None:
    calls: list[tuple[str, dict[str, object]]] = []
    handlers = {
        action: (lambda action=action, **values: calls.append((action, values)))
        for action in ("calculate", "analyze")
    }
    done = run_steps(handlers, [("calculate", {"date": "d"}), ("analyze", {"date": "d"})])
    assert done == ["calculate", "analyze"]
    assert calls == [("calculate", {"date": "d"}), ("analyze", {"date": "d"})]


# --- summary ----------------------------------------------------------------


def test_home_summary_counts_the_last_sessions_suggestions() -> None:
    today, earlier = datetime.date(2026, 11, 6), datetime.date(2026, 11, 5)
    plan = SimpleNamespace(
        report_date=today,
        buys=[object(), object()],
        total_cost=88_923.0,
        config=SimpleNamespace(cash=100_000.0),
    )
    suggestions = TradeSuggestions(
        buys=[SimpleNamespace(signal_date=d) for d in (today, today, earlier)],  # type: ignore[misc]
        sells=[SimpleNamespace(sell_date=d) for d in (earlier, today)],  # type: ignore[misc]
        allocation=plan,  # type: ignore[arg-type]
    )
    assert home_summary(suggestions) == HomeSummary(today, 2, 1, 2, 88_923.0, 100_000.0)
    assert home_summary(TradeSuggestions([], [])) == HomeSummary(None, 0, 0, 0, 0.0, None)


def test_summary_of_rejects_other_results() -> None:
    with pytest.raises(TypeError):
        home_module._summary_of(lambda _path: "nope", "x.xlsx")
    path, summary = home_module._summary_of(lambda _path: TradeSuggestions([], []), "x.xlsx")
    assert (path, summary.buys) == ("x.xlsx", 0)


# --- the tab's behaviour ----------------------------------------------------


def _home(output: Path, date: str = "2026-12-05") -> StockAnalyzerGUI:
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.root = Mock()
    app.running = False
    app.messages = Mock()
    app.handlers = {step.action: Mock() for step in STEPS}
    stocks = _touch(output.parent / "stocks.xlsx", 500)
    app.fields = {  # type: ignore[dict-item]
        "download_data": {"date": (None, Var(date)), "from_list": (None, Var(str(stocks)))}
    }
    app.analysis_file_var = Var()  # type: ignore[assignment]
    app.home_run_button = Mock()
    app.home_hint_var = Var()  # type: ignore[assignment]
    app.home_summary_title_var = Var()  # type: ignore[assignment]
    app.home_metrics = {
        key: home_module._Metric(Var(), Var())  # type: ignore[arg-type]
        for key in ("buys", "sells", "allocation")
    }
    labels = [Mock() for _ in range(4)]
    app.home_cards = {
        step.action: home_module._Card(Mock(), labels, labels[1]) for step in STEPS
    }
    app._run_in_background = Mock()  # type: ignore[method-assign]
    app._set_running = Mock()  # type: ignore[method-assign]
    app._collect_values = Mock(side_effect=lambda action: {"action": action})  # type: ignore[method-assign]
    app._select_tab = Mock()  # type: ignore[method-assign]
    return app


def test_steps_label_the_button_with_what_is_left(output: Path) -> None:
    app = _home(output)
    app._refresh_home_steps()
    app.home_run_button.configure.assert_called_with(text="一鍵執行（剩 3 步）")

    _write_steps(output, "2026-12-05", 1_000, 2_000, 3_000)
    app._refresh_home_steps()
    app.home_run_button.configure.assert_called_with(text="重新執行全部")
    assert "都完成了" in app.home_hint_var.get()

    app.fields["download_data"]["date"][1].set("12/05")
    app._refresh_home_steps()
    app.home_run_button.configure.assert_called_with(text="一鍵執行")
    assert "格式不正確" in app.home_hint_var.get()


def test_run_today_runs_only_what_is_left(output: Path) -> None:
    _write_steps(output, "2026-12-05", 1_000)
    app = _home(output)

    app._run_today()

    assert [call.args[0] for call in app._collect_values.call_args_list] == ["calculate", "analyze"]
    app._set_running.assert_called_once()
    work, kind = app._run_in_background.call_args.args[:2]
    assert kind == "home_run_success"
    assert work() == ["calculate", "analyze"]
    app.handlers["calculate"].assert_called_once_with(action="calculate")
    app.handlers["download_data"].assert_not_called()


def test_run_today_asks_before_running_everything_again(
    monkeypatch: pytest.MonkeyPatch, output: Path
) -> None:
    _write_steps(output, "2026-12-05", 1_000, 2_000, 3_000)
    ask = Mock(return_value=False)
    monkeypatch.setattr(home_module.messagebox, "askyesno", ask)
    app = _home(output)

    app._run_today()
    ask.assert_called_once()
    app._run_in_background.assert_not_called()

    ask.return_value = True
    app._run_today()
    assert [call.args[0] for call in app._collect_values.call_args_list] == [
        "download_data", "calculate", "analyze",
    ]


def test_run_today_stops_on_bad_input(monkeypatch: pytest.MonkeyPatch, output: Path) -> None:
    error = Mock()
    monkeypatch.setattr(home_module.messagebox, "showerror", error)
    app = _home(output, date="bad")
    app._run_today()
    assert "資料日期" in error.call_args.args[0]

    app = _home(output)
    del app.handlers["analyze"]
    app._run_today()
    assert "analyze" in error.call_args.args[1]

    app = _home(output)
    app._collect_values = Mock(return_value=None)  # type: ignore[method-assign]
    app._run_today()
    app._select_tab.assert_called_once_with(home_module.WORKFLOW_TAB)
    app._run_in_background.assert_not_called()

    app = _home(output)
    app.running = True
    app._run_today()
    app._collect_values.assert_not_called()


# --- the stock list ---------------------------------------------------------


def _with_picker(output: Path) -> StockAnalyzerGUI:
    app = _home(output)
    app.stock_list_choice_var = Var()  # type: ignore[assignment]
    app.stock_list_combo = Mock()
    return app


def _pick(monkeypatch: pytest.MonkeyPatch, path: str) -> Mock:
    dialog = Mock(return_value=path)
    monkeypatch.setattr(list_module.filedialog, "askopenfilename", dialog)
    return dialog


def test_run_without_a_list_asks_for_it_on_the_home_tab(
    monkeypatch: pytest.MonkeyPatch, output: Path, settings: dict[str, object]
) -> None:
    app = _home(output)
    variable = app.fields["download_data"]["from_list"][1]
    stocks = variable.get()
    variable.set("")
    dialog = _pick(monkeypatch, "")

    app._run_today()  # cancelled
    dialog.assert_called_once()
    app._run_in_background.assert_not_called()

    _pick(monkeypatch, stocks)
    app._run_today()
    assert variable.get() == stocks
    assert settings["stock_list"] == stocks
    app._run_in_background.assert_called_once()
    app._select_tab.assert_not_called()


def test_a_deleted_list_is_explained_before_asking(
    monkeypatch: pytest.MonkeyPatch, output: Path
) -> None:
    warning = Mock()
    monkeypatch.setattr(list_module.messagebox, "showwarning", warning)
    dialog = _pick(monkeypatch, "")
    app = _home(output)
    app._start = Mock()  # type: ignore[method-assign]
    Path(app.fields["download_data"]["from_list"][1].get()).unlink()

    app._run_step("download_data")
    warning.assert_called_once()
    dialog.assert_called_once()
    app._start.assert_not_called()

    app._run_step("calculate")  # needs no list
    app._start.assert_called_once_with("calculate")


def test_picker_offers_the_lists_used_before(
    monkeypatch: pytest.MonkeyPatch, output: Path, tmp_path: Path, settings: dict[str, object]
) -> None:
    app = _with_picker(output)
    first = app._stock_list_path()
    second = str(_touch(tmp_path / "other.xlsx", 1_000))
    screened = _touch(tmp_path / "filtered.xlsx", 1_000)
    app.fields["fundamentals"] = {"stock_list_output": (None, Var(str(screened)))}  # type: ignore[dict-item]
    _pick(monkeypatch, second)

    app._browse_stock_list()
    app._refresh_stock_lists()

    assert app._stock_list_path() == second
    assert app.stock_list_choice_var.get() == "other.xlsx"
    assert settings["recent_stock_lists"] == [second, first]
    app.stock_list_combo.configure.assert_called_with(
        values=["other.xlsx", "stocks.xlsx", "filtered.xlsx"]
    )

    app.stock_list_choice_var.set("stocks.xlsx")
    app._choose_stock_list()
    assert app._stock_list_path() == first
    assert settings["recent_stock_lists"] == [first, second]

    app.fields["download_data"]["from_list"][1].set("")
    app._refresh_stock_lists()
    assert app.stock_list_choice_var.get() == list_module.NO_LIST


def test_lists_with_the_same_name_show_their_folder(tmp_path: Path) -> None:
    paths = []
    for folder in ("a", "b"):
        (tmp_path / folder).mkdir()
        paths.append(str(_touch(tmp_path / folder / "stocks.xlsx", 1_000)))

    choices = list_module.list_choices([*paths, paths[0], str(tmp_path / "gone.xlsx")])

    assert list(choices.values()) == paths
    assert all(str(Path(path).parent) in text for text, path in choices.items())


def test_another_list_makes_every_step_stale(
    output: Path, tmp_path: Path, settings: dict[str, object]
) -> None:
    date = "2026-12-05"
    _write_steps(output, date, 1_000, 2_000, 3_000)
    used = str(_touch(tmp_path / "used.xlsx", 500))
    other = str(_touch(tmp_path / "other.xlsx", 500))
    assert pending_actions(step_states(date, output, other)) == []  # nothing recorded

    download = list_module.recording_download(Mock(return_value="done"))
    assert download(date=date, from_list=used) == "done"

    assert pending_actions(step_states(date, output, used)) == []
    states = step_states(date, output, other)
    assert [s.state for s in states] == [STALE] * 3
    assert "股票清單" in states[0].status
    # The same list, written again after the download.
    os.utime(used, (1_500, 1_500))
    assert [s.state for s in step_states(date, output, used)] == [STALE] * 3


def test_a_failed_download_is_not_recorded(settings: dict[str, object]) -> None:
    download = list_module.recording_download(Mock(side_effect=RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        download(date="2026-12-05", from_list="x.xlsx")
    assert settings == {}


def test_load_summary_once_per_file_version(output: Path) -> None:
    result = _touch(output / f"2026-11-08{RESULT}", 1_000)
    app = _home(output)
    app.handlers["trade_suggestions"] = Mock()
    app.analysis_file_var.set(str(result))

    app._load_home_summary()
    app._load_home_summary()
    assert app._run_in_background.call_count == 1
    assert "讀取中" in app.home_summary_title_var.get()
    assert app._run_in_background.call_args.kwargs["error_kind"] == "home_summary_error"

    _touch(result, 2_000)  # analysed again
    app._load_home_summary()
    assert app._run_in_background.call_count == 2


def test_summary_without_a_result(output: Path) -> None:
    app = _home(output)
    app._load_home_summary()
    assert "還沒有分析結果" in app.home_summary_title_var.get()
    assert app.home_metrics["buys"].value.get() == "—"
    app._run_in_background.assert_not_called()


def test_summary_messages(output: Path) -> None:
    app = _home(output)
    app._append_log = Mock()  # type: ignore[method-assign]
    app._home_summary_path = "new.xlsx"
    summary = HomeSummary(datetime.date(2026, 11, 6), 23, 0, 10, 88_923.0, 100_000.0)

    app._on_home_summary(("old.xlsx", summary))
    assert app.home_metrics["buys"].value.get() == ""

    app._on_home_summary(("new.xlsx", summary))
    assert app.home_summary_title_var.get() == "今日重點（2026-11-06 的分析結果）"
    assert app.home_metrics["buys"].value.get() == "23 檔"
    assert app.home_metrics["sells"].value.get() == "0 檔"
    assert app.home_metrics["allocation"].note.get() == "用 88,923／100,000 元"

    app._on_home_summary_error("boom")
    assert "無法讀取" in app.home_summary_title_var.get()
    assert "boom" in app._append_log.call_args.args[0]


def test_remembered_inputs(monkeypatch: pytest.MonkeyPatch, output: Path, tmp_path: Path) -> None:
    saved: dict[str, object] = {}
    monkeypatch.setattr(home_module, "load_settings", lambda: dict(saved))
    monkeypatch.setattr(home_module, "save_settings", lambda settings: saved.update(settings))
    stocks = _touch(tmp_path / "stocks.xlsx", 1_000)
    app = _home(output)
    app.fields = {"download_data": {"from_list": (None, Var(str(stocks)))}}  # type: ignore[dict-item]

    app._remember_inputs()
    assert saved == {"stock_list": str(stocks)}

    app.fields["download_data"]["from_list"][1].set("")
    app._restore_inputs()
    assert app.fields["download_data"]["from_list"][1].get() == str(stocks)

    stocks.unlink()
    app.fields["download_data"]["from_list"][1].set("")
    app._restore_inputs()
    assert app.fields["download_data"]["from_list"][1].get() == ""


def test_remember_inputs_survives_a_read_only_folder(
    monkeypatch: pytest.MonkeyPatch, output: Path
) -> None:
    monkeypatch.setattr(home_module, "load_settings", dict)
    monkeypatch.setattr(home_module, "save_settings", Mock(side_effect=OSError("denied")))
    app = _home(output)
    app.fields = {"download_data": {"vip": (None, Var("vip.xlsx"))}}  # type: ignore[dict-item]
    app._remember_inputs()  # logs, does not raise


def test_open_report_and_output(monkeypatch: pytest.MonkeyPatch, output: Path) -> None:
    opened = Mock()
    info = Mock()
    monkeypatch.setattr(home_module, "_open_path", opened)
    monkeypatch.setattr(home_module.messagebox, "showinfo", info)
    app = _home(output)
    result = _touch(output / f"2026-11-08{RESULT}", 1_000)
    app.analysis_file_var.set(str(result))

    app._open_report()
    info.assert_called_once()

    report = _touch(output / "2026-11-08_analysis_report.html", 1_000)
    app._open_report()
    opened.assert_called_with(report)

    app._open_output()
    opened.assert_called_with(output.resolve())


def test_show_suggestions_tab_loads_them(output: Path) -> None:
    app = _home(output)
    app._load_suggestions = Mock()  # type: ignore[method-assign]
    app._show_suggestions_tab()
    app._select_tab.assert_called_with(home_module.SUGGESTION_TAB)
    app._load_suggestions.assert_not_called()

    app.analysis_file_var.set("x.xlsx")
    app._show_suggestions_tab()
    app._load_suggestions.assert_called_once()


# --- the real window ---------------------------------------------------------


def test_real_gui_opens_on_the_home_tab_with_the_log_hidden(
    real_gui: StockAnalyzerGUI,
) -> None:
    notebook = real_gui.notebook
    first = notebook.tabs()[0]
    assert notebook.tab(first, "text") == "首頁"
    assert set(real_gui.home_cards) == {step.action for step in STEPS}
    assert str(real_gui.log_pane) not in real_gui.panes.panes()

    real_gui._toggle_log()
    assert str(real_gui.log_pane) in real_gui.panes.panes()
    real_gui._toggle_log()
    assert str(real_gui.log_pane) not in real_gui.panes.panes()

    assert real_gui.stock_list_combo.winfo_exists()

    real_gui._select_tab("買賣建議")
    assert notebook.tab(notebook.select(), "text") == "買賣建議"
    real_gui._select_tab("首頁")
    assert notebook.select() == first
