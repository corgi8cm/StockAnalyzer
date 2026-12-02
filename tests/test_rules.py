from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src import rules
from src.parser import _rsi_values
from src.rules import (
    MarketData,
    RuleError,
    compile_formula,
    evaluate,
    load_rules,
    rule_votes,
)


def _data(**rows: list[float]) -> MarketData:
    """One stock; missing fields default to the close."""
    close = np.array([rows["close"]], dtype=float)
    values = {name: np.array([rows.get(name, rows["close"])], dtype=float) for name in rules.VARIABLES if name != "ret"}
    values["close"] = close
    return MarketData(["1101"], ["台泥"], list(range(close.shape[1])), values)


def _eval(text: str, data: MarketData) -> list[bool]:
    return evaluate(compile_formula(text, "測試"), data)[0].tolist()


CLOSES = [10.0, 11.0, 12.0, 11.0, 13.0, 14.0]


# --- Parsing ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("close >", "語法錯誤"),
        ("close + 1", "必須是條件"),
        ("clsoe > 1", "是不是要寫 close"),
        ("mx(close, 5) > 1", "是不是要寫 ma"),
        ("ma(close) > 1", "參數數量不對"),
        ("ma(close, 0) > 1", "正整數"),
        ("ma(close, 2.5) > 1", "正整數"),
        ("ma(close, close) > 1", "正整數"),
        ("ma(close > 1, 5) > 1", "必須是數值"),
        ("__import__('os') > 1", "未知的函式"),
        ("close.real > 1", "不支援的寫法"),
        ("close ** 2 > 1", "四則運算"),
        ("close > 1 and 2", "and / or"),
        ("close in [1]", "比較"),
        ("ma > 1", "是函式"),
        ("ma(close, n=5) > 1", "只能呼叫內建函式"),
        ("'a' > 1", "不支援的常數"),
    ],
)
def test_compile_formula_rejects_with_a_chinese_message(text: str, message: str) -> None:
    with pytest.raises(RuleError, match=message):
        compile_formula(text, "測試")


# --- Evaluation ------------------------------------------------------------------


def test_arithmetic_comparison_and_boolean_operators() -> None:
    data = _data(close=CLOSES, open=[9.0, 12.0, 11.0, 11.0, 12.0, 15.0])

    assert _eval("close > open", data) == [True, False, True, False, True, False]
    assert _eval("close - open >= 1 or not close > 11", data) == [True, True, True, True, True, False]
    assert _eval("11 <= close < 13", data) == [False, True, True, True, False, False]
    assert _eval("-close < -12 and close / 2 * 2 == close", data) == [False, False, False, False, True, True]


def test_moving_averages_need_a_full_window() -> None:
    data = _data(close=CLOSES)

    assert _eval("close > ma(close, 3)", data) == [False, False, True, False, True, True]
    average = rules._Evaluator(data)(compile_formula("ma(close, 3) > 0", "t").tree.left)  # type: ignore[attr-defined]
    assert np.isnan(average[0, :2]).all()
    assert average[0, 2] == pytest.approx(11.0)
    assert _eval("ma(close, 10) > 0", data) == [False] * 6


def test_prev_highest_lowest_and_ret() -> None:
    data = _data(close=CLOSES)

    assert _eval("close > prev(close)", data) == [False, True, True, False, True, True]
    assert _eval("close == prev(close, 3) + 1", data) == [False, False, False, True, False, False]
    assert _eval("close >= highest(close, 3)", data) == [False, False, True, False, True, True]
    assert _eval("close <= lowest(close, 2)", data) == [False, False, False, True, False, False]
    assert _eval("ret > 9.5", data) == [False, True, False, False, True, False]


def test_cross_above_and_below() -> None:
    data = _data(close=CLOSES)

    assert _eval("cross_above(close, 11.5)", data) == [False, False, True, False, True, False]
    assert _eval("cross_below(close, 11.5)", data) == [False, False, False, True, False, False]


def test_rsi_matches_the_calculation_report() -> None:
    closes = np.array([[10.0, 11.0, 10.5, 12.0, 11.0, 13.0, 12.5]])
    data = _data(close=closes[0].tolist())
    rsi = rules._Evaluator(data)(compile_formula("rsi(3) > 0", "t").tree.left)  # type: ignore[attr-defined]

    assert np.isnan(rsi[0, :3]).all()
    np.testing.assert_array_equal(rsi[0, 3:], _rsi_values(closes, 3)[0])


def test_bias_matches_the_calculation_report() -> None:
    data = _data(close=CLOSES)
    bias = rules._Evaluator(data)(compile_formula("bias(3) > 0", "t").tree.left)  # type: ignore[attr-defined]

    expected = round((12 - 11) / 11 * 100, 2)
    assert bias[0, 2] == expected
    assert np.isnan(bias[0, 1])


def test_atr_stdev_ema_abs_max_min() -> None:
    data = _data(close=CLOSES, high=[c + 1 for c in CLOSES], low=[c - 1 for c in CLOSES])

    assert _eval("atr(2) > 2.4", data) == [False, False, False, False, True, True]
    assert _eval("stdev(close, 2) > 1", data) == [False, False, False, False, True, False]
    assert _eval("ema(close, 2) > 12", data) == [False, False, False, False, True, True]
    assert _eval("abs(close - 12) == 1", data) == [False, True, False, True, True, False]
    assert _eval("max(close, 12) == 12 and min(close, 11) == 11", data) == [False, True, True, True, False, False]


def test_missing_values_make_comparisons_false() -> None:
    data = _data(close=[10.0, np.nan, 12.0])

    assert _eval("close > 0", data) == [True, False, True]
    assert _eval("not close > 0", data) == [False, True, False]


def test_rule_votes_hold_when_buy_and_sell_both_hold() -> None:
    data = _data(close=CLOSES)
    strategy = rules.RuleStrategy(
        "test", compile_formula("close >= 12", "b"), compile_formula("close <= 12", "s")
    )
    sell_only = rules.RuleStrategy("sell", None, compile_formula("close > 13", "s"))

    votes = rule_votes([strategy, sell_only], data)

    assert votes["test"][0].tolist() == [-1, -1, 0, -1, 1, 1]
    assert votes["sell"][0].tolist() == [0, 0, 0, 0, 0, -1]


# --- Rule file -------------------------------------------------------------------


def test_load_rule_strategies_skips_broken_and_disabled_entries(tmp_path: Path) -> None:
    path = tmp_path / "rules.yaml"
    path.write_text(
        """
strategies:
  - name: 好策略
    buy: rsi(14) < 30
    sell: rsi(14) > 70
  - name: 停用
    buy: close > 0
    enabled: false
  - name: 壞掉
    buy: clsoe > 0
  - name: Top Pullback
    sell: close > 0
  - name: 好策略
    sell: close > 0
  - name: 空的
  - name: 多欄位
    buy: close > 0
    note: x
  - just text
""",
        encoding="utf-8",
    )

    rule_set = load_rules(path, reserved_names=["Top Pullback"])
    strategies, errors = rule_set.strategies, rule_set.errors

    assert [s.name for s in strategies] == ["好策略"]
    assert strategies[0].buy is not None and strategies[0].buy.text == "rsi(14) < 30"
    assert len(errors) == 6
    assert "是不是要寫 close" in errors[0]
    assert all("重複" in e for e in errors[1:3])
    assert "至少要有 buy 或 sell" in errors[3]
    assert "note" in errors[4]
    assert "第 8 個策略" in errors[5]


def test_load_rule_strategies_without_a_file(tmp_path: Path) -> None:
    assert load_rules(tmp_path / "rules.yaml") == rules.RuleSet([], None, [])


@pytest.mark.parametrize("content", ["strategies: [", "- a", "strategies: 3"])
def test_load_rule_strategies_rejects_a_broken_file(tmp_path: Path, content: str) -> None:
    path = tmp_path / "rules.yaml"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(RuleError):
        load_rules(path)


def test_formulas_cover_many_stocks_at_once() -> None:
    close = np.array([[1.0, 2.0, 3.0], [3.0, 2.0, 1.0]])
    data = MarketData(["a", "b"], ["A", "B"], [0, 1, 2], {"close": close})

    result = evaluate(compile_formula("close > prev(close)", "t"), data)

    assert result.tolist() == [[False, True, True], [False, False, False]]


# --- Analysis --------------------------------------------------------------------


def _sheet(code: object, values: list[float], dates: list[str]) -> pd.DataFrame:
    return pd.DataFrame([[code, "台泥", *values]], columns=["code", "name", *dates])


def test_rule_vote_frames_reads_the_whole_history_and_keeps_the_analysis_dates() -> None:
    dates = ["20261103", "20261102", "20261104", "20261105"]  # one out of order
    sheets = {"close": _sheet(1101, [11.0, 10.0, 12.0, 11.0], dates)}
    strategy = rules.RuleStrategy("漲", compile_formula("close > prev(close)", "b"), None)
    needs_volume = rules.RuleStrategy("量", compile_formula("volume > ma(volume, 2)", "b"), None)

    frames, errors = rules.rule_vote_frames(
        [strategy, needs_volume], rules.market_data(sheets), ["20261104", "20261105"]
    )

    assert list(frames) == ["漲"]
    assert frames["漲"].to_dict("records") == [
        {"code": 1101, "name": "台泥", "20261104": 1, "20261105": 0}
    ]
    assert errors == ["策略「量」用到股票資料沒有的 volume。"]
    with pytest.raises(RuleError, match="缺少分析期間日期"):
        rules.rule_vote_frames([strategy], rules.market_data(sheets), ["20261106"])


def test_formula_variables_include_what_functions_read() -> None:
    assert compile_formula("atr(14) > ret", "t").variables == {"high", "low", "close", "ret"}


def test_custom_strategies_vote_with_the_built_in_ones() -> None:
    from src.analysis import build_stock_analysis_series

    dates = ["20261102", "20261103", "20261104"]

    def row(values: list[float]) -> pd.Series:
        return pd.Series({"code": "1101", "name": "台泥", **dict(zip(dates, values))})

    votes = pd.Series({"code": "1101", "name": "台泥", "20261102": 1, "20261103": -1, "20261104": 0})
    series = build_stock_analysis_series(
        {"long_rsi": row([50.0] * 3), "bias": row([0.0] * 3), "close": row([10.0] * 3)},
        enabled_trackers=[],
        rule_votes={"自訂": votes},
    )

    by_name = {s.name[2]: s for s in series}  # type: ignore[index]
    assert by_name["自訂"].tolist() == ["buy", "sell", "--"]
    assert by_name["Evaluation"].tolist() == ["buy", "sell", "--"]
    with pytest.raises(ValueError, match="同名"):
        build_stock_analysis_series(
            {"long_rsi": row([50.0] * 3), "bias": row([0.0] * 3), "close": row([10.0] * 3)},
            enabled_trackers=["Top Pullback"],
            rule_votes={"Top Pullback": votes},
        )


def test_workflow_reads_rules_from_the_working_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from src import workflow

    monkeypatch.setattr(workflow, "data_dir", lambda: tmp_path)
    dates = ["20261102", "20261103", "20261104"]
    stock_data = tmp_path / "stock.xlsx"
    with pd.ExcelWriter(stock_data) as writer:
        _sheet("1101", [10.0, 11.0, 10.0], dates).to_excel(writer, sheet_name="Close Prices", index=False)
        _sheet("1101", [5.0, 6.0, 9.0], dates).to_excel(writer, sheet_name="Volume", index=False)
    assert workflow._custom_rules(str(stock_data), dates).votes == {}

    (tmp_path / "rules.yaml").write_text(
        "strategies:\n"
        "  - name: 量增\n    buy: volume > prev(volume)\n    sell: close < prev(close)\n"
        "  - name: 壞\n    buy: high > 1\n",
        encoding="utf-8",
    )
    votes = workflow._custom_rules(str(stock_data), dates[1:]).votes

    assert votes["量增"][dates[1:]].to_numpy().tolist() == [[1, 0]]
    assert "用到股票資料沒有的 high" in caplog.text

    (tmp_path / "rules.yaml").write_text("strategies: 3", encoding="utf-8")
    assert workflow._custom_rules(str(stock_data), dates).votes == {}
    (tmp_path / "rules.yaml").write_text("strategies:\n  - name: a\n    buy: close > 0\n", encoding="utf-8")
    assert workflow._custom_rules(str(stock_data), ["20261201"]).votes == {}


# --- Buy suggestions -------------------------------------------------------------


def test_value_formulas_and_their_checks() -> None:
    data = _data(close=[10.0, 11.0, 0.0])

    values = rules.evaluate_values(
        compile_formula("log(close / prev(close)) * 100 + sqrt(4)", "t", rules.NUM), data
    )

    assert np.isnan(values[0, 0]) and np.isnan(values[0, 2])  # no previous, log(0)
    assert values[0, 1] == pytest.approx(np.log(1.1) * 100 + 2)
    with pytest.raises(RuleError, match="必須是數值"):
        compile_formula("close > 1", "t", rules.NUM)


def test_load_rules_reads_buy_suggestion_rules(tmp_path: Path) -> None:
    path = tmp_path / "rules.yaml"
    path.write_text(
        "buy_suggestions:\n  filter: volume > 1000\n  rank: stdev(ret, 20)\n  label: 波動\n"
        "extra: 1\n",
        encoding="utf-8",
    )

    rule_set = load_rules(path)

    assert rule_set.buy_suggestions is not None
    assert rule_set.buy_suggestions.filter is not None
    assert rule_set.buy_suggestions.filter.text == "volume > 1000"
    assert rule_set.buy_suggestions.label == "波動"
    assert rule_set.errors == ["rules.yaml 有不認得的欄位：extra（只能寫 strategies、buy_suggestions 與 exit）。"]


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("buy_suggestions: 3", "filter / rank / label"),
        ("buy_suggestions:\n  sort: close", "不認得的欄位：sort"),
        ("buy_suggestions:\n  label: x", "至少要有 filter 或 rank"),
        ("buy_suggestions:\n  rank: close > 1", "排序公式：公式的結果必須是數值"),
        ("buy_suggestions:\n  filter: close", "篩選條件：公式的結果必須是條件"),
    ],
)
def test_load_rules_reports_broken_buy_suggestion_rules(
    tmp_path: Path, content: str, message: str
) -> None:
    path = tmp_path / "rules.yaml"
    path.write_text(content, encoding="utf-8")

    rule_set = load_rules(path)

    assert rule_set.buy_suggestions is None
    assert message in rule_set.errors[0]


def test_disabled_buy_suggestion_rules(tmp_path: Path) -> None:
    path = tmp_path / "rules.yaml"
    path.write_text("buy_suggestions:\n  rank: close\n  enabled: false\n", encoding="utf-8")

    assert load_rules(path) == rules.RuleSet([], None, [])


def test_buy_rule_values_round_trip_through_the_workbook(tmp_path: Path) -> None:
    dates = ["20261102", "20261103"]
    close = pd.concat([_sheet("0050", [10.0, 12.0], dates), _sheet(2330, [10.0, 9.0], dates)])
    data = rules.market_data({"close": close})
    buy_rules = rules.BuySuggestionRules(
        compile_formula("close > prev(close)", "f"),
        compile_formula("close / prev(close)", "r", rules.NUM),
        "漲幅",
    )

    values = rules.buy_rule_values(buy_rules, data, "20261103")
    workbook = tmp_path / "result.xlsx"
    with pd.ExcelWriter(workbook) as writer:
        for name, sheet in rules.buy_rule_sheets(buy_rules, values).items():
            sheet.to_excel(writer, sheet_name=name, index=False)
    results = rules.read_buy_rule_results(workbook)

    assert results == rules.BuyRuleResults(
        "漲幅", "close > prev(close)", "close / prev(close)",
        {"0050": True, "2330": False}, {"0050": pytest.approx(1.2), "2330": pytest.approx(0.9)},
    )
    with pytest.raises(RuleError, match="沒有的 volume"):
        rules.buy_rule_values(
            rules.BuySuggestionRules(compile_formula("volume > 1", "f"), None, "x"), data, "20261103"
        )
    with pytest.raises(RuleError, match="缺少 20261104"):
        rules.buy_rule_values(buy_rules, data, "20261104")


def test_buy_rule_values_without_a_filter_or_rank(tmp_path: Path) -> None:
    data = rules.market_data({"close": _sheet("1101", [10.0], ["20261102"])})
    rank_only = rules.BuySuggestionRules(None, compile_formula("close", "r", rules.NUM), "x")
    filter_only = rules.BuySuggestionRules(compile_formula("close > 1", "f"), None, "x")
    workbook = tmp_path / "result.xlsx"
    with pd.ExcelWriter(workbook) as writer:
        sheets = rules.buy_rule_sheets(rank_only, rules.buy_rule_values(rank_only, data, "20261102"))
        for name, sheet in sheets.items():
            sheet.to_excel(writer, sheet_name=name, index=False)

    results = rules.read_buy_rule_results(workbook)

    assert results is not None
    assert (results.filter_text, results.passes, results.ranks) == (None, {}, {"1101": 10.0})
    assert rules.buy_rule_values(filter_only, data, "20261102")["rank"].isna().all()
    plain = tmp_path / "plain.xlsx"
    pd.DataFrame({"a": [1]}).to_excel(plain, index=False)
    assert rules.read_buy_rule_results(plain) is None


def test_workflow_saves_buy_suggestion_rules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from src import workflow

    monkeypatch.setattr(workflow, "data_dir", lambda: tmp_path)
    caplog.set_level("INFO")
    dates = ["20261102", "20261103"]
    stock_data = tmp_path / "stock.xlsx"
    _sheet("1101", [10.0, 11.0], dates).to_excel(stock_data, sheet_name="Close Prices", index=False)
    (tmp_path / "rules.yaml").write_text(
        "buy_suggestions:\n  filter: close > 10\n  rank: ret\n", encoding="utf-8"
    )

    custom = workflow._custom_rules(str(stock_data), dates)

    assert list(custom.sheets) == [rules.SHEET_BUY_RULE_SETTINGS, rules.SHEET_BUY_RULE_VALUES]
    assert custom.sheets[rules.SHEET_BUY_RULE_VALUES]["filter"].tolist() == [True]
    assert "篩選=close > 10；排序=ret" in caplog.text

    (tmp_path / "rules.yaml").write_text("buy_suggestions:\n  filter: volume > 1\n", encoding="utf-8")
    assert workflow._custom_rules(str(stock_data), dates).sheets == {}
    assert "沒有的 volume" in caplog.text
