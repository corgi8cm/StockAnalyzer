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
    load_rule_strategies,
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

    strategies, errors = load_rule_strategies(path, reserved_names=["Top Pullback"])

    assert [s.name for s in strategies] == ["好策略"]
    assert strategies[0].buy is not None and strategies[0].buy.text == "rsi(14) < 30"
    assert len(errors) == 6
    assert "是不是要寫 close" in errors[0]
    assert all("重複" in e for e in errors[1:3])
    assert "至少要有 buy 或 sell" in errors[3]
    assert "note" in errors[4]
    assert "第 8 個策略" in errors[5]


def test_load_rule_strategies_without_a_file(tmp_path: Path) -> None:
    assert load_rule_strategies(tmp_path / "rules.yaml") == ([], [])


@pytest.mark.parametrize("content", ["strategies: [", "- a", "strategies: 3"])
def test_load_rule_strategies_rejects_a_broken_file(tmp_path: Path, content: str) -> None:
    path = tmp_path / "rules.yaml"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(RuleError):
        load_rule_strategies(path)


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
    assert workflow._custom_rule_votes(str(stock_data), dates) == {}

    (tmp_path / "rules.yaml").write_text(
        "strategies:\n"
        "  - name: 量增\n    buy: volume > prev(volume)\n    sell: close < prev(close)\n"
        "  - name: 壞\n    buy: high > 1\n",
        encoding="utf-8",
    )
    votes = workflow._custom_rule_votes(str(stock_data), dates[1:])

    assert votes["量增"][dates[1:]].to_numpy().tolist() == [[1, 0]]
    assert "用到股票資料沒有的 high" in caplog.text

    (tmp_path / "rules.yaml").write_text("strategies: 3", encoding="utf-8")
    assert workflow._custom_rule_votes(str(stock_data), dates) == {}
    (tmp_path / "rules.yaml").write_text("strategies:\n  - name: a\n    buy: close > 0\n", encoding="utf-8")
    assert workflow._custom_rule_votes(str(stock_data), ["20261201"]) == {}
