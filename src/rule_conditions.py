"""Ready-made conditions for the rule trial: each is a formula of
``src.rules`` with adjustable parameters, so the GUI can list them with
checkboxes instead of asking for formulas.

A condition's ``text`` is the sentence the GUI shows, with ``{key}`` where a
parameter's input goes; its ``formula`` uses the same keys. A choice
parameter shows labels and puts the matching formula fragment in.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from src.rules import RuleError

WINDOW, NUMBER, CHOICE = "window", "number", "choice"
ALL, ANY = "and", "or"
COMBINE_LABELS = ((ALL, "全部成立"), (ANY, "任一成立"))
_PLACEHOLDER = re.compile(r"\{(\w+)\}")

_ABOVE_BELOW = (("低於", "<"), ("高於", ">"))
_RED_BLACK = (("收紅（收盤高於開盤）", ">"), ("收黑（收盤低於開盤）", "<"))


@dataclass(frozen=True)
class Param:
    key: str
    kind: str  # WINDOW (whole days, at least 1), NUMBER or CHOICE
    default: str
    # ``(label, formula fragment)`` pairs of a CHOICE parameter.
    choices: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Condition:
    key: str
    text: str
    formula: str
    params: tuple[Param, ...] = ()

    def param(self, key: str) -> Param:
        return next(param for param in self.params if param.key == key)

    def with_defaults(self, **defaults: str) -> Condition:
        """The same condition with other default values."""
        return replace(
            self,
            params=tuple(
                replace(param, default=defaults.get(param.key, param.default))
                for param in self.params
            ),
        )


def _choice(key: str, choices: tuple[tuple[str, str], ...], default: str = "") -> Param:
    return Param(key, CHOICE, default or choices[0][0], choices)


_RSI = Condition(
    "rsi",
    "RSI（{n} 日）{op} {x}",
    "rsi({n}) {op} {x}",
    (Param("n", WINDOW, "14"), _choice("op", _ABOVE_BELOW), Param("x", NUMBER, "30")),
)
_MA = Condition(
    "ma",
    "收盤價 {op} {n} 日均線",
    "close {op} ma(close, {n})",
    (_choice("op", _ABOVE_BELOW, "高於"), Param("n", WINDOW, "60")),
)
_CROSS = Condition(
    "cross",
    "{a} 日均線 {cross} {b} 日均線",
    "{cross}(ma(close, {a}), ma(close, {b}))",
    (
        Param("a", WINDOW, "5"),
        _choice("cross", (("向上穿越", "cross_above"), ("向下穿越", "cross_below"))),
        Param("b", WINDOW, "20"),
    ),
)
_BIAS = Condition(
    "bias",
    "{n} 日乖離率 {op} {x}%",
    "bias({n}) {op} {x}",
    (Param("n", WINDOW, "20"), _choice("op", _ABOVE_BELOW), Param("x", NUMBER, "-5")),
)
_VOLUME = Condition(
    "volume",
    "成交量 ≥ {n} 日均量的 {k} 倍",
    "volume >= ma(volume, {n}) * {k}",
    (Param("n", WINDOW, "20"), Param("k", NUMBER, "1.5")),
)
_CANDLE = Condition("candle", "當日 {op}", "close {op} open", (_choice("op", _RED_BLACK),))
_RETURN = Condition(
    "ret",
    "當日漲跌幅 {op} {x}%",
    "ret {op} {x}",
    (_choice("op", _ABOVE_BELOW, "高於"), Param("x", NUMBER, "3")),
)
_EXTREME = Condition(
    "extreme",
    "收盤價 {side}（近 {n} 日，含當日）",
    "{side}(close, {n})",
    (
        _choice("side", (("創新高", "close >= highest"), ("創新低", "close <= lowest"))),
        Param("n", WINDOW, "20"),
    ),
)
_SHADOW = Condition(
    "shadow",
    "下影線 ≥ 當日振幅的 {k} 倍",
    "min(open, close) - low >= (high - low) * {k}",
    (Param("k", NUMBER, "0.5"),),
)
_VOLATILITY = Condition(
    "atr",
    "{n} 日平均真實波幅 {op} 收盤價的 {x}%",
    "atr({n}) / close * 100 {op} {x}",
    (Param("n", WINDOW, "14"), _choice("op", _ABOVE_BELOW, "高於"), Param("x", NUMBER, "3")),
)

_SIGNAL_CONDITIONS = (
    _RSI, _MA, _CROSS, _BIAS, _VOLUME, _CANDLE, _RETURN, _EXTREME, _SHADOW, _VOLATILITY,
)
BUY_CONDITIONS: tuple[Condition, ...] = _SIGNAL_CONDITIONS
SELL_CONDITIONS: tuple[Condition, ...] = (
    _RSI.with_defaults(op="高於", x="70"),
    _MA.with_defaults(op="低於", n="20"),
    _CROSS.with_defaults(cross="向下穿越"),
    _BIAS.with_defaults(op="高於", x="5"),
    _VOLUME,
    _CANDLE.with_defaults(op="收黑（收盤低於開盤）"),
    _RETURN.with_defaults(op="低於", x="-3"),
    _EXTREME.with_defaults(side="創新低"),
    _SHADOW,
    _VOLATILITY,
)
EXIT_CONDITIONS: tuple[Condition, ...] = (
    Condition("sell_signal", "出現賣出訊號", "sell_signal"),
    Condition(
        "profit",
        "以當天收盤賣出的淨報酬 {op} {x}%",
        "profit {op} {x}",
        (_choice("op", _ABOVE_BELOW, "高於"), Param("x", NUMBER, "0")),
    ),
    Condition(
        "held_days", "持有 ≥ {n} 個交易日", "held_days >= {n}", (Param("n", WINDOW, "60"),)
    ),
    _MA.with_defaults(op="低於", n="20"),
    Condition(
        "buy_count", "買進次數（含加碼）≥ {n} 次", "buy_count >= {n}", (Param("n", WINDOW, "3"),)
    ),
)
CONDITIONS = {"buy": BUY_CONDITIONS, "sell": SELL_CONDITIONS, "exit": EXIT_CONDITIONS}


def text_parts(condition: Condition) -> list[tuple[str, Param | None]]:
    """The condition's sentence as ``(text, None)`` and ``("", param)``
    pieces, in order, for the GUI to lay out."""
    parts: list[tuple[str, Param | None]] = []
    position = 0
    for match in _PLACEHOLDER.finditer(condition.text):
        if match.start() > position:
            parts.append((condition.text[position : match.start()], None))
        parts.append(("", condition.param(match.group(1))))
        position = match.end()
    if position < len(condition.text):
        parts.append((condition.text[position:], None))
    return parts


def _value(condition: Condition, param: Param, raw: str) -> str:
    raw = raw.strip()
    if param.kind == CHOICE:
        fragments = dict(param.choices)
        if raw not in fragments:
            raise RuleError(f"「{condition.text}」的選項不正確：{raw}")
        return fragments[raw]
    try:
        number = float(raw)
    except ValueError:
        number = math.nan
    if not math.isfinite(number):
        raise RuleError(f"「{condition.text}」請輸入數字：{raw or '（空白）'}")
    if param.kind == WINDOW:
        if number < 1 or number != int(number):
            raise RuleError(f"「{condition.text}」的天數或次數須為正整數：{raw}")
        return str(int(number))
    return f"{number:g}"


def formula_of(condition: Condition, values: Mapping[str, str]) -> str:
    """The condition's formula with ``values`` (raw input by parameter key;
    missing ones use the default)."""
    filled = {
        param.key: _value(condition, param, values.get(param.key, param.default))
        for param in condition.params
    }
    return _PLACEHOLDER.sub(lambda match: filled[match.group(1)], condition.formula)


def combine(formulas: Sequence[str], how: str) -> str:
    """Join formulas with ``and`` (ALL) or ``or`` (ANY); empty when none."""
    if how not in (ALL, ANY):
        raise RuleError(f"組合方式不正確：{how}")
    if len(formulas) <= 1:
        return "".join(formulas)
    return f" {how} ".join(f"({formula})" if " or " in formula else formula for formula in formulas)


def side_formula(checked: Sequence[tuple[Condition, Mapping[str, str]]], how: str) -> str:
    """The formula of one side (buy, sell or exit) from its checked
    conditions and their raw parameter values."""
    return combine([formula_of(condition, values) for condition, values in checked], how)
