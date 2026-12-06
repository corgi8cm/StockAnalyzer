"""Trying a rule on an analysis result: versions, halves and random picks."""

import datetime
import queue
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest

from src import rule_trial, workflow
from src.analyze_result import _report_to_stock_rows
from src.backtest import net_return_percent
from src.constants import SHEET_ANALYZE_RESULT, SHEET_CLOSE_PRICES
from src.gui import StockAnalyzerGUI
from src.gui import base as gui_base
from src.gui.rule_trial_tab import latest_analysis_result, trial_row_values
from src.models import TradeSummary
from src.rule_trial import (
    PeriodStats,
    RandomComparison,
    TrialResult,
    TrialRow,
    TrialRules,
    combined_evaluation,
    compile_trial_rules,
    period_stats,
    run_rule_trial,
    stock_data_path_for,
)
from src.rules import RuleError
from src.tracker import MACDTracker
from src.trade_report import load_stock_analyses

D = datetime.date
DATES = [day.strftime("%Y%m%d") for day in pd.bdate_range("2026-10-01", periods=8)]
HISTORY = [day.strftime("%Y%m%d") for day in pd.bdate_range("2026-09-24", periods=5)]
CLOSES = {
    "1101": [10.0, 9.0, 8.0, 9.0, 11.0, 12.0, 11.0, 13.0],
    "2330": [100.0, 101.0, 102.0, 103.0, 104.0, 105.0, 106.0, 107.0],
    "2317": [50.0, 48.0, 46.0, 50.0, 52.0, 49.0, 47.0, 45.0],
}
# Two strategies per stock; Evaluation is their vote.
VOTES = {
    "1101": (["--", "--", "buy", "--", "--", "--", "--", "--"],
             ["--", "--", "--", "--", "--", "sell", "--", "--"]),
    "2330": (["buy", "--", "--", "--", "buy", "--", "--", "--"],
             ["--", "--", "sell", "--", "--", "--", "--", "--"]),
    "2317": (["--", "buy", "--", "--", "--", "--", "--", "--"],
             ["--", "--", "--", "--", "sell", "--", "--", "--"]),
}


def _evaluation(first: list[str], second: list[str]) -> list[str]:
    return [a if a != "--" else b for a, b in zip(first, second)]


def _write_analysis(folder: Path, votes: dict = VOTES, closes: dict = CLOSES) -> Path:
    rows = []
    for code, (drawdown, top) in votes.items():
        name = f"股票{code}"
        rows += [
            [code, name, "Drawdown Refill", *drawdown],
            [code, name, "Top Pullback", *top],
            [code, name, "Evaluation", *_evaluation(drawdown, top)],
            [code, name, "Close", *closes[code]],
        ]
    path = folder / "2026-10-12_analyze_result.xlsx"
    pd.DataFrame(rows, columns=["Code", "Name", "Description", *DATES]).to_excel(
        path, sheet_name=SHEET_ANALYZE_RESULT, index=False
    )
    prices = pd.DataFrame(
        [[code, f"股票{code}", *([values[0]] * len(HISTORY)), *values] for code, values in closes.items()],
        columns=["code", "name", *HISTORY, *DATES],
    )
    prices.to_excel(folder / "2026-10-12_stock_data.xlsx", sheet_name=SHEET_CLOSE_PRICES, index=False)
    return path


@pytest.fixture
def analysis_file(tmp_path: Path) -> Path:
    return _write_analysis(tmp_path)


def _row(result: TrialResult, name: str) -> TrialRow:
    (row,) = [row for row in result.rows if row.name == name]
    return row


# --- Rules and votes -------------------------------------------------------------


def test_compile_trial_rules() -> None:
    strategy, exit_text = compile_trial_rules(TrialRules(" close > 1 ", "", " profit > 0 "))
    assert strategy is not None and strategy.buy is not None and strategy.sell is None
    assert exit_text == "profit > 0"
    assert compile_trial_rules(TrialRules(exit="sell_signal")) == (None, "sell_signal")
    with pytest.raises(RuleError, match="請至少輸入"):
        compile_trial_rules(TrialRules(" ", "", ""))
    with pytest.raises(RuleError, match="賣出條件"):
        compile_trial_rules(TrialRules(sell="rsl(14) > 70"))
    with pytest.raises(RuleError, match="出場條件"):
        compile_trial_rules(TrialRules(exit="volume > 1"))


def test_stock_data_path_for(tmp_path: Path) -> None:
    assert stock_data_path_for(tmp_path / "2026-10-12_analyze_result.xlsx") == (
        tmp_path / "2026-10-12_stock_data.xlsx"
    )
    with pytest.raises(RuleError, match="_analyze_result.xlsx"):
        stock_data_path_for(tmp_path / "result.xlsx")


def test_combined_evaluation_votes_like_the_analysis() -> None:
    columns = ["d1", "d2", "d3", "d4", "d5"]
    strategies = pd.DataFrame(
        [
            ["Drawdown Refill", "buy", "buy", "--", "sell", "buy"],
            ["Top Pullback", "--", "sell", "sell", "--", "--"],
            [MACDTracker.NAME, "--", "--", "--", "--", "sell"],
        ],
        columns=["Description", *columns],
    )
    stock = SimpleNamespace(strategies=strategies)

    assert list(combined_evaluation(stock, columns)) == ["buy", "hold", "sell", "sell", "sell"]
    assert list(combined_evaluation(stock, columns, np.array([0, 1, 1, 1, -1]))) == [
        "buy", "buy", "hold", "hold", "sell"
    ]


# --- Statistics ------------------------------------------------------------------


def _trade(entry: str, net_end: float, status: str = "已平倉", days: int = 2, buys: int = 1) -> TradeSummary:
    return TradeSummary("2330", "TSMC", status, entry, 100.0, entry, net_end, 0.0, days, buys)


def test_period_stats_counts_trades_entered_in_the_period() -> None:
    trades = [
        _trade("2026-10-01", 110.0, days=4, buys=2),
        _trade("2026-10-02", 95.0, days=2),
        _trade("2026-10-05", 120.0, "持倉中"),
        _trade("2026-10-20", 200.0),
    ]
    stats = period_stats(trades, D(2026, 10, 1), D(2026, 10, 9))
    nets = [net_return_percent(trade) for trade in trades[:3]]

    assert (stats.buys, stats.closed, stats.wins, stats.open_count) == (4, 2, 1, 1)
    assert stats.win_rate == 50
    assert stats.average_net == pytest.approx((nets[0] + nets[1]) / 2)
    assert stats.per_day == pytest.approx((nets[0] + nets[1]) / 6)
    assert stats.open_average == pytest.approx(nets[2])
    assert stats.all_average == pytest.approx(sum(nets) / 3)
    empty = period_stats([], D(2026, 10, 1), D(2026, 10, 9))
    assert (empty.win_rate, empty.average_net, empty.per_day, empty.all_average) == (None,) * 4


# --- Trials ----------------------------------------------------------------------


def test_the_saved_signals_match_the_report(analysis_file: Path) -> None:
    result = run_rule_trial(analysis_file, TrialRules(exit="sell_signal"), draws=3)

    assert [row.name for row in result.rows] == ["目前的訊號", "目前的訊號＋出場條件"]
    assert result.periods == {
        "全期間": (D(2026, 10, 1), D(2026, 10, 12)),
        "前半段": (D(2026, 10, 1), D(2026, 10, 6)),
        "後半段": (D(2026, 10, 7), D(2026, 10, 12)),
    }
    trades = [trade for analysis in load_stock_analyses(analysis_file) for trade in analysis.trades]
    expected = period_stats(trades, D(2026, 10, 1), D(2026, 10, 12))
    current, with_exit = result.rows
    assert current.periods["全期間"] == expected
    assert with_exit.periods == current.periods  # sell_signal sells like no rule
    assert current.periods["全期間"].closed == 3
    assert result.stocks == 3 and result.notes == []
    assert result.backtest.exit_rule == "sell_signal"


def test_a_strategy_votes_and_is_tried_alone(analysis_file: Path) -> None:
    result = run_rule_trial(analysis_file, TrialRules("close < 9", "close >= 12"), draws=3)

    assert [row.name for row in result.rows] == ["目前的訊號", "加入投票", "只用這條策略"]
    alone = _row(result, "只用這條策略").periods["全期間"]
    # 1101 buys at 8 (10/05) and sells at 12 (10/08); 2317 never closes below 9.
    assert (alone.buys, alone.closed, alone.open_count) == (1, 1, 0)
    # close >= 12 holds every day for 2330 and 2317, so the rule's SELL ties
    # their BUY votes; only 1101 still trades.
    joined = _row(result, "加入投票").periods["全期間"]
    assert (joined.buys, joined.closed, joined.open_count) == (1, 1, 0)
    assert result.backtest.exit_rule == ""


def test_random_picks_swap_the_stocks_with_a_fixed_seed(analysis_file: Path) -> None:
    first = run_rule_trial(analysis_file, TrialRules(buy="close < 9"), draws=20, seed=4)
    again = run_rule_trial(analysis_file, TrialRules(buy="close < 9"), draws=20, seed=4)

    assert first == again
    comparison = _row(first, "目前的訊號").random["全期間"]
    assert comparison.draws == 20
    assert comparison.all_average is not None and 0 <= comparison.beaten_share <= 1


def test_identical_stocks_never_beat_random(tmp_path: Path) -> None:
    path = _write_analysis(
        tmp_path, {code: VOTES["1101"] for code in CLOSES}, {code: CLOSES["1101"] for code in CLOSES}
    )
    result = run_rule_trial(path, TrialRules(exit="profit > 100"), draws=5)

    for row in result.rows:
        for period, comparison in row.random.items():
            assert comparison.all_average == pytest.approx(row.periods[period].all_average)
            assert comparison.beaten_share in {0, None}


def test_trial_errors(tmp_path: Path, analysis_file: Path) -> None:
    with pytest.raises(RuleError, match="volume"):
        run_rule_trial(analysis_file, TrialRules(buy="volume > 1"), draws=1)
    (tmp_path / "2026-10-12_stock_data.xlsx").unlink()
    with pytest.raises(RuleError, match="找不到分析結果旁的股票資料檔"):
        run_rule_trial(analysis_file, TrialRules(buy="close > 1"), draws=1)
    # An exit rule alone does not need the stock data.
    assert run_rule_trial(analysis_file, TrialRules(exit="profit > 1"), draws=1).rows


def test_missing_dates_and_stocks(tmp_path: Path) -> None:
    path = _write_analysis(tmp_path)
    prices = pd.read_excel(tmp_path / "2026-10-12_stock_data.xlsx", sheet_name=SHEET_CLOSE_PRICES)
    prices = prices[prices["code"] != 2317]
    prices.to_excel(tmp_path / "2026-10-12_stock_data.xlsx", sheet_name=SHEET_CLOSE_PRICES, index=False)
    result = run_rule_trial(path, TrialRules(buy="close > 0"), draws=1)
    alone = _row(result, "只用這條策略").periods["全期間"]
    assert (alone.buys, alone.open_count) == (16, 2)  # 2317 is not in the stock data

    prices.drop(columns=[prices.columns[-1]]).to_excel(
        tmp_path / "2026-10-12_stock_data.xlsx", sheet_name=SHEET_CLOSE_PRICES, index=False
    )
    with pytest.raises(RuleError, match="缺少分析期間日期：2026-10-12"):
        run_rule_trial(path, TrialRules(buy="close > 1"), draws=1)


def test_a_revote_that_differs_from_the_report_is_noted(tmp_path: Path) -> None:
    path = _write_analysis(tmp_path)
    report = pd.read_excel(path, sheet_name=SHEET_ANALYZE_RESULT)
    report.loc[report["Description"].eq("Evaluation") & report["Code"].eq(1101), DATES[0]] = "sell"
    report.to_excel(path, sheet_name=SHEET_ANALYZE_RESULT, index=False)

    result = run_rule_trial(path, TrialRules(buy="close > 1"), draws=1)

    assert result.notes == ["依策略列重新投票與分析結果有 1 格不同，「加入投票」的結果可能有誤差。"]


def test_the_analysis_is_read_once_while_unchanged(
    analysis_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rule_trial._load_analysis.cache_clear()
    reads = Mock(side_effect=pd.read_excel)
    monkeypatch.setattr(rule_trial.pd, "read_excel", reads)
    run_rule_trial(analysis_file, TrialRules(exit="profit > 1"), draws=1)
    count = reads.call_count
    run_rule_trial(analysis_file, TrialRules(exit="profit > 2"), draws=1)
    assert reads.call_count == count


def test_progress_and_the_workflow_handler(
    analysis_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    messages: list[str] = []
    run_rule_trial(analysis_file, TrialRules(buy="close > 1"), draws=1, progress=messages.append)
    assert messages[0] == "讀取分析結果…" and "回測「只用這條策略」並和 1 次隨機挑選比較…" in messages

    calls = []
    monkeypatch.setattr(workflow, "run_rule_trial", lambda *args, **kwargs: calls.append((args, kwargs)))
    workflow.build_handlers()["rule_trial"]("result.xlsx", "a", "b", "c")
    (args, kwargs), = calls
    assert args == ("result.xlsx", TrialRules("a", "b", "c")) and "progress" in kwargs


def test_report_rows_are_grouped_by_stock(analysis_file: Path) -> None:
    report = pd.read_excel(analysis_file, sheet_name=SHEET_ANALYZE_RESULT)
    _, stocks = _report_to_stock_rows(report, "x")
    assert [str(stock.code) for stock in stocks] == list(CLOSES)


# --- GUI -------------------------------------------------------------------------


def _value(value: object) -> SimpleNamespace:
    return SimpleNamespace(get=lambda: value)


Checked = dict[str, dict[str, dict[str, str]]]


def _trial_app(
    path: str = "", checked: Checked | None = None, how: dict[str, str] | None = None
) -> StockAnalyzerGUI:
    """A GUI without Tk whose condition lists have ``checked`` (side ->
    condition key -> parameter values that differ from the defaults)."""
    from src.gui.rule_trial_tab import ConditionInput
    from src.rule_conditions import CONDITIONS

    checked = checked or {}
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.running = False
    app.root = Mock()
    app.messages = queue.Queue()
    app.trial_file_var = SimpleNamespace(get=lambda: path)
    app.trial_conditions = {
        side: [
            ConditionInput(
                condition,
                _value(condition.key in checked.get(side, {})),
                {
                    param.key: _value(
                        checked.get(side, {}).get(condition.key, {}).get(param.key, param.default)
                    )
                    for param in condition.params
                },
            )
            for condition in conditions
        ]
        for side, conditions in CONDITIONS.items()
    }
    app.trial_combine_vars = {side: _value((how or {}).get(side, "and")) for side in CONDITIONS}
    app._set_running = Mock()
    return app


@pytest.mark.parametrize(
    ("exists", "checked", "handlers", "title"),
    [
        (False, {"buy": {"rsi": {}}}, {"rule_trial": Mock()}, "找不到檔案"),
        (True, {}, {"rule_trial": Mock()}, "條件有誤"),
        (True, {"buy": {"rsi": {"n": "14.5"}}}, {"rule_trial": Mock()}, "條件有誤"),
        (True, {"buy": {"rsi": {}}}, {}, "設定錯誤"),
    ],
    ids=["missing-file", "nothing-checked", "bad-parameter", "no-handler"],
)
def test_start_rule_trial_validates_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    exists: bool, checked: Checked, handlers: dict[str, object], title: str,
) -> None:
    path = tmp_path / "2026-10-12_analyze_result.xlsx"
    if exists:
        path.write_text("x", encoding="utf-8")
    showerror = Mock()
    monkeypatch.setattr(rule_trial_tab_module().messagebox, "showerror", showerror)
    app = _trial_app(str(path), checked)
    app.handlers = handlers

    app._start_rule_trial()

    assert showerror.call_args.args[0] == title
    app._set_running.assert_not_called()


def rule_trial_tab_module():  # type: ignore[no-untyped-def]
    from src.gui import rule_trial_tab

    return rule_trial_tab


def test_start_rule_trial_runs_in_background(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tasks = []
    monkeypatch.setattr(gui_base, "run_in_background", lambda *args: tasks.append(args))
    path = tmp_path / "2026-10-12_analyze_result.xlsx"
    path.write_text("x", encoding="utf-8")
    handler = Mock()
    app = _trial_app(
        str(path),
        {
            "buy": {"rsi": {"n": "10", "x": "25"}, "ma": {}},
            "exit": {"sell_signal": {}, "profit": {"x": "-10", "op": "低於"}},
        },
        how={"exit": "or"},
    )
    app.handlers = {"rule_trial": handler}

    app._start_rule_trial()

    app._set_running.assert_called_once_with("試算規則…")
    ((_, work, kind, _failure, _error),) = tasks
    assert kind == "rule_trial_success"
    work()
    handler.assert_called_once_with(
        str(path),
        "rsi(10) < 25 and close > ma(close, 60)",
        "",
        "sell_signal or profit < -10",
    )


def test_formulas_are_shown_as_conditions_are_checked() -> None:
    app = _trial_app(checked={"sell": {"rsi": {}}, "exit": {"held_days": {"n": "0"}}})
    app.trial_formula_texts = {side: SimpleNamespace(set=Mock()) for side in app.trial_conditions}

    app._update_trial_formulas()

    shown = {side: text.set.call_args.args[0] for side, text in app.trial_formula_texts.items()}
    assert shown["buy"] == "（未勾選）"
    assert shown["sell"] == "公式：rsi(14) > 70"
    assert shown["exit"].startswith("參數有誤：")


def test_formulas_wait_for_the_lists() -> None:
    app = _trial_app()
    app._update_trial_formulas()  # before the tab is built: nothing to update


def _stats(average: float | None = 5.0) -> PeriodStats:
    return PeriodStats(1234, 10, 7, average, 0.12345, 2, -3.0, 4.0)


def test_trial_row_values() -> None:
    assert trial_row_values("目前", "全期間", _stats(), RandomComparison(50, 2.5, 0.96)) == (
        "目前", "全期間", "1,234", "10", "70.0%", "+5.00%", "+0.123%", "2（-3.00%）",
        "+4.00%", "+2.50%", "96%",
    )
    empty = PeriodStats(0, 0, 0, None, None, 0, None, None)
    assert trial_row_values("", "前半段", empty, RandomComparison(50, None, None))[2:] == (
        "0", "0", "—", "—", "—", "0", "—", "—", "—",
    )


def test_show_rule_trial_fills_the_table_and_summary() -> None:
    class FakeTable:
        def __init__(self) -> None:
            self.rows: list[tuple[tuple[object, ...], tuple[str, ...]]] = []

        def get_children(self) -> tuple[str, ...]:
            return ()

        def delete(self, *items: str) -> None:
            self.rows.clear()

        def insert(self, parent: str, index: str, values: tuple[object, ...],
                   tags: tuple[str, ...] = ()) -> None:
            self.rows.append((values, tags))

    app = _trial_app()
    app.trial_table = FakeTable()
    app.trial_summary_var = SimpleNamespace(set=Mock())
    app._finish = Mock()
    app._append_log = Mock()
    periods = {"全期間": (D(2026, 10, 1), D(2026, 10, 12)), "前半段": (D(2026, 10, 1), D(2026, 10, 6))}
    row = TrialRow(
        "加入投票",
        "這條策略和分析結果的策略一起投票",
        {"全期間": _stats(), "前半段": _stats(None)},
        {"全期間": RandomComparison(50, 1.0, 0.95), "前半段": RandomComparison(50, 1.0, 0.3)},
    )
    from src.models import BacktestConfig

    app._show_rule_trial(TrialResult([row], periods, BacktestConfig("next_open", 0.1), 200, ["注意"]))

    assert [(values[:2], tags) for values, tags in app.trial_table.rows] == [
        (("加入投票", "全期間"), ("better",)),
        (("", "前半段"), ("worse",)),
    ]
    summary = app.trial_summary_var.set.call_args.args[0]
    assert summary.startswith(
        "200 檔股票，全期間 2026-10-01～2026-10-12、前半段 2026-10-01～2026-10-06（依進場日）；隔日開盤價成交"
    )
    assert "（50 次，時間和次數不變）" in summary and summary.endswith("注意")
    app._finish.assert_called_once_with("試算完成：1 個版本")


def test_drain_messages_routes_rule_trials() -> None:
    app = _trial_app()
    app._show_rule_trial = Mock()
    app._fail = Mock()
    result = TrialResult([], {}, None, 0, [])  # type: ignore[arg-type]
    app.messages.put(("rule_trial_success", result))
    app.messages.put(("rule_trial_success", "bad"))

    app._drain_messages()

    app._show_rule_trial.assert_called_once_with(result)
    app._fail.assert_called_once()


def test_latest_analysis_result(tmp_path: Path) -> None:
    assert latest_analysis_result(tmp_path) is None
    for name in ("2026-11-02_analyze_result.xlsx", "2026-11-08_analyze_result.xlsx", "2026-11-09_stock_data.xlsx"):
        (tmp_path / name).write_text("x", encoding="utf-8")
    assert latest_analysis_result(tmp_path) == tmp_path / "2026-11-08_analyze_result.xlsx"


class _Var:
    def __init__(self, value: str = "") -> None:
        self.value = value

    def get(self) -> str:
        return self.value

    def set(self, value: str) -> None:
        self.value = value


def test_trial_file_follows_the_newest_result_until_one_is_chosen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.gui import rule_trial_tab

    monkeypatch.chdir(tmp_path)
    app = _trial_app()
    app.trial_file_var = _Var()
    app.trial_file_hint_var = _Var()

    app._refresh_trial_file()  # no output folder yet
    assert app.trial_file_var.get() == ""
    assert app.trial_file_hint_var.get() == rule_trial_tab._NO_RESULT_HINT

    output = tmp_path / "output"
    output.mkdir()
    older = output / "2026-11-06_analyze_result.xlsx"
    older.write_text("x", encoding="utf-8")
    app._refresh_trial_file()
    assert app.trial_file_var.get() == str(older.resolve())
    assert app.trial_file_hint_var.get() == rule_trial_tab._RESULT_HINT

    newer = output / "2026-11-08_analyze_result.xlsx"
    newer.write_text("x", encoding="utf-8")
    app._refresh_trial_file()  # still the automatic choice: moves to the newest
    assert app.trial_file_var.get() == str(newer.resolve())

    chosen = tmp_path / "elsewhere_analyze_result.xlsx"
    chosen.write_text("x", encoding="utf-8")
    app.trial_file_var.set(str(chosen))
    app._refresh_trial_file()  # a file the user chose stays
    assert app.trial_file_var.get() == str(chosen)

    chosen.unlink()
    app._refresh_trial_file()  # unless it is gone
    assert app.trial_file_var.get() == str(newer.resolve())


def test_trial_file_waits_for_the_tab() -> None:
    app = _trial_app()
    app._refresh_trial_file()  # before the tab is built: nothing to fill
