import itertools

import pytest

from src.rule_conditions import (
    ALL,
    ANY,
    BUY_CONDITIONS,
    CHOICE,
    CONDITIONS,
    EXIT_CONDITIONS,
    SELL_CONDITIONS,
    Condition,
    combine,
    formula_of,
    side_formula,
    text_parts,
)
from src.rule_trial import TrialRules, compile_trial_rules
from src.rules import RuleError


def _variants(condition: Condition) -> list[dict[str, str]]:
    choices = [param for param in condition.params if param.kind == CHOICE]
    return [
        dict(zip((param.key for param in choices), labels))
        for labels in itertools.product(*([label for label, _ in p.choices] for p in choices))
    ]


@pytest.mark.parametrize("side", list(CONDITIONS))
def test_every_condition_compiles_with_every_choice(side: str) -> None:
    for condition in CONDITIONS[side]:
        for values in _variants(condition):
            compile_trial_rules(TrialRules(**{side: formula_of(condition, values)}))


def test_every_placeholder_is_a_parameter_and_every_parameter_is_shown() -> None:
    for condition in BUY_CONDITIONS + SELL_CONDITIONS + EXIT_CONDITIONS:
        shown = [param.key for _, param in text_parts(condition) if param]
        assert sorted(shown) == sorted(param.key for param in condition.params), condition.key
        for param in condition.params:
            assert f"{{{param.key}}}" in condition.formula


def test_defaults_point_buy_and_sell_opposite_ways() -> None:
    buy = {condition.key: formula_of(condition, {}) for condition in BUY_CONDITIONS}
    sell = {condition.key: formula_of(condition, {}) for condition in SELL_CONDITIONS}
    assert buy["rsi"] == "rsi(14) < 30"
    assert sell["rsi"] == "rsi(14) > 70"
    assert buy["cross"] == "cross_above(ma(close, 5), ma(close, 20))"
    assert sell["cross"] == "cross_below(ma(close, 5), ma(close, 20))"
    assert buy["extreme"] == "close >= highest(close, 20)"
    assert sell["extreme"] == "close <= lowest(close, 20)"


def test_text_parts() -> None:
    rsi = BUY_CONDITIONS[0]
    parts = text_parts(rsi)
    assert [text for text, _ in parts] == ["RSI（", "", " 日）", "", " ", ""]
    assert [param.key for _, param in parts if param] == ["n", "op", "x"]
    assert text_parts(EXIT_CONDITIONS[0]) == [("出現賣出訊號", None)]


def test_formula_values_are_normalised() -> None:
    rsi = BUY_CONDITIONS[0]
    assert formula_of(rsi, {"n": " 10.0 ", "op": "高於", "x": "65.50"}) == "rsi(10) > 65.5"
    assert formula_of(rsi, {"x": "-1e1"}) == "rsi(14) < -10"


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"n": "0"}, "正整數"),
        ({"n": "2.5"}, "正整數"),
        ({"x": "abc"}, "請輸入數字"),
        ({"x": ""}, "（空白）"),
        ({"x": "inf"}, "請輸入數字"),
        ({"op": "等於"}, "選項不正確"),
    ],
)
def test_bad_values_are_rejected(values: dict[str, str], message: str) -> None:
    with pytest.raises(RuleError, match=message):
        formula_of(BUY_CONDITIONS[0], values)


def test_combine() -> None:
    assert combine([], ALL) == ""
    assert combine(["a > 1"], ANY) == "a > 1"
    assert combine(["a > 1", "b < 2"], ALL) == "a > 1 and b < 2"
    assert combine(["a > 1", "b < 2"], ANY) == "a > 1 or b < 2"
    assert combine(["a > 1 or c", "b < 2"], ALL) == "(a > 1 or c) and b < 2"
    with pytest.raises(RuleError, match="組合方式"):
        combine(["a"], "xor")


def test_side_formula() -> None:
    sell_signal, profit = EXIT_CONDITIONS[:2]
    assert side_formula([(sell_signal, {}), (profit, {"x": "5"})], ALL) == (
        "sell_signal and profit > 5"
    )
    assert side_formula([], ANY) == ""
