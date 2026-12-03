"""Custom buy/sell strategies written as formulas in ``rules.yaml``.

Example::

    strategies:
      - name: 超跌量增
        buy: rsi(14) < 30 and volume > ma(volume, 20) * 1.5 and close > open
        sell: rsi(14) > 70 and close < prev(close)

Each enabled strategy votes BUY on the sessions where ``buy`` is true and
SELL where ``sell`` is true (HOLD when both or neither are), alongside the
built-in strategies.

The buy suggestions can be narrowed and ordered on the latest session::

    buy_suggestions:
      filter: volume > 1000000
      rank: stdev(log(close / prev(close)), 20)
      label: 波動度

``filter`` drops the stocks where it does not hold; ``rank`` replaces the
recent volatility as the order on the same signal date (highest first).

Formulas are parsed with :mod:`ast` and only the names, functions and
operators listed in :data:`VARIABLES` and :data:`FUNCTIONS` are accepted, so a
rule cannot run arbitrary code. Every function only looks at the current and
earlier sessions, so a rule cannot peek at the future. They are evaluated for
all stocks and the whole downloaded history at once, so a 20-day average
already has values on the first analysed session.

Missing values (a suspended day, too little history) make a comparison
false.
"""

from __future__ import annotations

import ast
import difflib
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

import numpy as np
import pandas as pd
import yaml

from src.constants import (
    SHEET_CLOSE_PRICES,
    SHEET_HIGH_PRICES,
    SHEET_LOW_PRICES,
    SHEET_OPEN_PRICES,
    SHEET_VOLUME,
)
from src.data_processor import in_date_order, normalize_stock_code
from src.parser import _rsi_values, _window_sums
from src.tracker import DailyBar, Vote

logger = logging.getLogger(__name__)

RULES_FILENAME = "rules.yaml"

# Variable name -> description; ``ret`` is the daily change in percent.
VARIABLES = {
    "open": "開盤價",
    "high": "最高價",
    "low": "最低價",
    "close": "收盤價",
    "volume": "成交量",
    "ret": "當日漲跌幅（%）",
}

NUM, BOOL, WINDOW = "數值", "條件", "天數"
_PRICE_NAMES = {name: NUM for name in VARIABLES}

# What an exit rule reads besides ``close`` and ``ret``: the open position on
# the session (``profit`` is the net return in percent after trading costs if
# sold at the close, like an open position in the report) and the signal.
POSITION_VARIABLES = {
    "profit": "以當天收盤賣出的淨報酬（%，已扣手續費、交易稅與滑價）",
    "held_days": "持有交易日數（含買進當天）",
    "buy_count": "目前部位的買進次數（含加碼）",
    "entry_price": "平均買進價",
}
EXIT_VARIABLES = {**POSITION_VARIABLES, "sell_signal": "當天出現賣出訊號（條件）"}
_EXIT_NAMES = {
    "close": NUM,
    "ret": NUM,
    "sell_signal": BOOL,
    **{name: NUM for name in POSITION_VARIABLES},
}


@dataclass(frozen=True)
class _Function:
    args: tuple[str, ...]  # NUM or WINDOW per argument
    result: str  # NUM or BOOL
    optional: int  # trailing WINDOW arguments that default to 1
    usage: str


FUNCTIONS: dict[str, _Function] = {
    "ma": _Function((NUM, WINDOW), NUM, 0, "ma(x, n)：近 n 日簡單平均"),
    "ema": _Function((NUM, WINDOW), NUM, 0, "ema(x, n)：n 日指數平均"),
    "stdev": _Function((NUM, WINDOW), NUM, 0, "stdev(x, n)：近 n 日標準差"),
    "highest": _Function((NUM, WINDOW), NUM, 0, "highest(x, n)：近 n 日最高（含當日）"),
    "lowest": _Function((NUM, WINDOW), NUM, 0, "lowest(x, n)：近 n 日最低（含當日）"),
    "prev": _Function((NUM, WINDOW), NUM, 1, "prev(x, n=1)：n 個交易日前的值"),
    "rsi": _Function((WINDOW,), NUM, 0, "rsi(n)：收盤價 n 日 RSI（與計算報表相同）"),
    "bias": _Function((WINDOW,), NUM, 0, "bias(n)：收盤價相對 n 日均線的乖離率 %"),
    "atr": _Function((WINDOW,), NUM, 0, "atr(n)：n 日平均真實波幅"),
    "abs": _Function((NUM,), NUM, 0, "abs(x)：絕對值"),
    "log": _Function((NUM,), NUM, 0, "log(x)：自然對數"),
    "sqrt": _Function((NUM,), NUM, 0, "sqrt(x)：平方根"),
    "max": _Function((NUM, NUM), NUM, 0, "max(a, b)：較大者"),
    "min": _Function((NUM, NUM), NUM, 0, "min(a, b)：較小者"),
    "cross_above": _Function((NUM, NUM), BOOL, 0, "cross_above(a, b)：a 由下往上穿越 b"),
    "cross_below": _Function((NUM, NUM), BOOL, 0, "cross_below(a, b)：a 由上往下穿越 b"),
}

# Functions of the current value only, which may read position values.
_POINTWISE = frozenset({"abs", "max", "min", "log", "sqrt"})

_COMPARISONS: dict[type[ast.cmpop], Callable[[np.ndarray, np.ndarray], np.ndarray]] = {
    ast.Lt: np.less,
    ast.LtE: np.less_equal,
    ast.Gt: np.greater,
    ast.GtE: np.greater_equal,
    ast.Eq: np.equal,
    ast.NotEq: np.not_equal,
}
_ARITHMETIC: dict[type[ast.operator], Callable[[np.ndarray, np.ndarray], np.ndarray]] = {
    ast.Add: np.add,
    ast.Sub: np.subtract,
    ast.Mult: np.multiply,
    ast.Div: np.divide,
}


class RuleError(ValueError):
    """A rule file or formula that cannot be used."""


@dataclass(frozen=True)
class Formula:
    """A checked formula; evaluate it with :func:`evaluate`."""

    text: str
    tree: ast.expr

    @property
    def variables(self) -> set[str]:
        """The price names the formula reads."""
        names = {node.id for node in ast.walk(self.tree) if isinstance(node, ast.Name)}
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                names |= {"rsi": {"close"}, "bias": {"close"}, "atr": {"high", "low", "close"}}.get(
                    node.func.id, set()
                )
        return names & set(VARIABLES)


@dataclass(frozen=True)
class RuleStrategy:
    name: str
    buy: Formula | None
    sell: Formula | None


@dataclass(frozen=True)
class MarketData:
    """Date-ordered prices of every stock: each array is stocks x sessions."""

    codes: list[str]
    names: list[str]
    dates: Sequence[object]
    values: Mapping[str, np.ndarray]


# --- Parsing ---------------------------------------------------------------------


def compile_formula(
    text: str, where: str, result: str = BOOL, names: Mapping[str, str] | None = None
) -> Formula:
    """Check ``text`` and return it as a formula whose result is ``result``
    (:data:`BOOL` for a condition, :data:`NUM` for a value) that reads
    ``names`` (name -> NUM or BOOL; by default the prices).

    Raises:
        RuleError: Naming ``where`` and what is wrong.
    """
    names = _PRICE_NAMES if names is None else names
    try:
        tree = ast.parse(text.strip(), mode="eval").body
    except SyntaxError as exc:
        raise RuleError(f"{where}：公式語法錯誤（第 {exc.offset or '?'} 個字附近）：{text}") from exc
    if _kind(tree, where, names) != result:
        if result == BOOL:
            raise RuleError(f"{where}：公式的結果必須是條件（例如 close > ma(close, 20)），不能只是數值。")
        raise RuleError(f"{where}：公式的結果必須是數值（例如 stdev(ret, 20)），不能是條件。")
    return Formula(text.strip(), tree)


def _names_in(node: ast.AST) -> set[str]:
    return {item.id for item in ast.walk(node) if isinstance(item, ast.Name)}


def _suggest(name: str, choices: Sequence[str]) -> str:
    close = difflib.get_close_matches(name, choices, n=1)
    return f"，是不是要寫 {close[0]}？" if close else "。"


def _kind(node: ast.expr, where: str, names: Mapping[str, str]) -> str:
    """NUM or BOOL for a valid ``node``; raises :class:`RuleError` otherwise."""
    if isinstance(node, ast.BoolOp):
        for value in node.values:
            if _kind(value, where, names) != BOOL:
                raise RuleError(f"{where}：and / or 兩邊都必須是條件。")
        return BOOL
    if isinstance(node, ast.UnaryOp):
        if isinstance(node.op, ast.Not):
            if _kind(node.operand, where, names) != BOOL:
                raise RuleError(f"{where}：not 後面必須是條件。")
            return BOOL
        if isinstance(node.op, ast.USub) and _kind(node.operand, where, names) == NUM:
            return NUM
        raise RuleError(f"{where}：不支援的運算。")
    if isinstance(node, ast.BinOp):
        if type(node.op) not in _ARITHMETIC:
            raise RuleError(f"{where}：只支援 + - * / 四則運算。")
        if _kind(node.left, where, names) != NUM or _kind(node.right, where, names) != NUM:
            raise RuleError(f"{where}：四則運算的兩邊都必須是數值。")
        return NUM
    if isinstance(node, ast.Compare):
        if any(type(op) not in _COMPARISONS for op in node.ops):
            raise RuleError(f"{where}：只支援 < <= > >= == != 比較。")
        for operand in (node.left, *node.comparators):
            if _kind(operand, where, names) != NUM:
                raise RuleError(f"{where}：比較的兩邊都必須是數值。")
        return BOOL
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool):
            return BOOL
        if isinstance(node.value, (int, float)):
            return NUM
        raise RuleError(f"{where}：不支援的常數 {node.value!r}。")
    if isinstance(node, ast.Name):
        if node.id not in names:
            if node.id in FUNCTIONS:
                raise RuleError(f"{where}：{node.id} 是函式，請寫成 {FUNCTIONS[node.id].usage.split('：')[0]}。")
            if node.id in VARIABLES:
                raise RuleError(f"{where}：這裡不能用 {node.id}，出場條件只能用收盤價（close、ret）。")
            if node.id in EXIT_VARIABLES:
                raise RuleError(f"{where}：這裡不能用 {node.id}，它只能用在出場條件（exit）。")
            raise RuleError(f"{where}：未知的名稱 {node.id}{_suggest(node.id, [*names, *FUNCTIONS])}")
        return names[node.id]
    if isinstance(node, ast.Call):
        return _call_kind(node, where, names)
    raise RuleError(f"{where}：不支援的寫法：{ast.unparse(node)}")


def _call_kind(node: ast.Call, where: str, names: Mapping[str, str]) -> str:
    if not isinstance(node.func, ast.Name) or node.keywords:
        raise RuleError(f"{where}：只能呼叫內建函式，參數依序填寫：{ast.unparse(node)}")
    name = node.func.id
    spec = FUNCTIONS.get(name)
    if spec is None:
        raise RuleError(f"{where}：未知的函式 {name}{_suggest(name, list(FUNCTIONS))}")
    if not len(spec.args) - spec.optional <= len(node.args) <= len(spec.args):
        raise RuleError(f"{where}：參數數量不對，用法是 {spec.usage}")
    for arg, expected in zip(node.args, spec.args):
        if expected == WINDOW:
            if not (
                isinstance(arg, ast.Constant)
                and isinstance(arg.value, int)
                and not isinstance(arg.value, bool)
                and arg.value > 0
            ):
                raise RuleError(f"{where}：{name} 的天數必須是正整數，用法是 {spec.usage}")
        elif _kind(arg, where, names) != NUM:
            raise RuleError(f"{where}：{name} 的參數必須是數值，用法是 {spec.usage}")
        elif name not in _POINTWISE and _names_in(arg) & set(POSITION_VARIABLES):
            raise RuleError(f"{where}：持有部位的數值（profit 等）不能放進 {name}，它們沒有過去的值。")
    return spec.result


# --- Evaluation ------------------------------------------------------------------


def _pad(values: np.ndarray, width: int) -> np.ndarray:
    """Right-align ``values`` in ``width`` columns, NaN in front."""
    out = np.full((values.shape[0], width), np.nan)
    if values.shape[1]:
        out[:, width - values.shape[1]:] = values
    return out


def _rolling(values: np.ndarray, n: int, method: str) -> np.ndarray:
    rolled = getattr(pd.DataFrame(values.T).rolling(n, min_periods=n), method)()
    return rolled.to_numpy().T


def _ma(values: np.ndarray, n: int) -> np.ndarray:
    if values.shape[1] < n:
        return np.full(values.shape, np.nan)
    return _pad(_window_sums(values, n) / n, values.shape[1])


def _prev(values: np.ndarray, n: int) -> np.ndarray:
    out = np.full(values.shape, np.nan)
    if n < values.shape[1]:
        out[:, n:] = values[:, :-n]
    return out


def _window(node: ast.expr) -> int:
    assert isinstance(node, ast.Constant) and isinstance(node.value, int)
    return node.value


class _Evaluator:
    def __init__(self, data: MarketData) -> None:
        self.data = data
        self.width = len(data.dates)
        self.cache: dict[str, np.ndarray] = {}

    def __call__(self, node: ast.expr) -> np.ndarray:
        key = ast.dump(node)
        if key not in self.cache:
            with np.errstate(divide="ignore", invalid="ignore"):
                self.cache[key] = self._evaluate(node)
        return self.cache[key]

    def _evaluate(self, node: ast.expr) -> np.ndarray:
        if isinstance(node, ast.BoolOp):
            values = [self(value) for value in node.values]
            combine = np.logical_and if isinstance(node.op, ast.And) else np.logical_or
            result = values[0]
            for value in values[1:]:
                result = combine(result, value)
            return result
        if isinstance(node, ast.UnaryOp):
            operand = self(node.operand)
            return np.logical_not(operand) if isinstance(node.op, ast.Not) else -operand
        if isinstance(node, ast.BinOp):
            return _ARITHMETIC[type(node.op)](self(node.left), self(node.right))
        if isinstance(node, ast.Compare):
            result = np.ones((len(self.data.codes), self.width), dtype=bool)
            left = self(node.left)
            for op, comparator in zip(node.ops, node.comparators):
                right = self(comparator)
                result &= _COMPARISONS[type(op)](left, right)
                left = right
            return result
        if isinstance(node, ast.Constant):
            dtype = bool if isinstance(node.value, bool) else float
            return np.full((len(self.data.codes), self.width), node.value, dtype=dtype)
        if isinstance(node, ast.Name):
            if node.id == "ret":
                close = self.data.values["close"]
                return (close / _prev(close, 1) - 1) * 100
            return self.data.values[node.id]
        assert isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        return self._call(node.func.id, node.args)

    def _call(self, name: str, args: list[ast.expr]) -> np.ndarray:
        values = self.data.values
        if name == "ma":
            return _ma(self(args[0]), _window(args[1]))
        if name == "ema":
            n = _window(args[1])
            frame = pd.DataFrame(self(args[0]).T)
            return frame.ewm(span=n, adjust=False, min_periods=n).mean().to_numpy().T
        if name in {"stdev", "highest", "lowest"}:
            method = {"stdev": "std", "highest": "max", "lowest": "min"}[name]
            return _rolling(self(args[0]), _window(args[1]), method)
        if name == "prev":
            return _prev(self(args[0]), _window(args[1]) if len(args) > 1 else 1)
        if name == "rsi":
            n = _window(args[0])
            close = values["close"]
            if close.shape[1] <= n:
                return np.full(close.shape, np.nan)
            return _pad(_rsi_values(close, n), self.width)
        if name == "bias":
            close = values["close"]
            average = _ma(close, _window(args[0]))
            bias = np.round((close - average) / average * 100, 2)
            return np.where(average == 0, 0.0, bias)
        if name == "atr":
            high, low, close = values["high"], values["low"], values["close"]
            previous = _prev(close, 1)
            true_range = np.fmax(
                high - low, np.fmax(np.abs(high - previous), np.abs(low - previous))
            )
            true_range[:, 0] = np.nan
            return _rolling(true_range, _window(args[0]), "mean")
        if name == "abs":
            return np.abs(self(args[0]))
        if name in {"log", "sqrt"}:
            return (np.log if name == "log" else np.sqrt)(self(args[0]))
        if name in {"max", "min"}:
            return (np.fmax if name == "max" else np.fmin)(self(args[0]), self(args[1]))
        a, b = self(args[0]), self(args[1])
        before_a, before_b = _prev(a, 1), _prev(b, 1)
        if name == "cross_above":
            return (a > b) & (before_a <= before_b)
        return (a < b) & (before_a >= before_b)


def evaluate(formula: Formula, data: MarketData) -> np.ndarray:
    """Boolean stocks x sessions array of where ``formula`` holds."""
    return np.asarray(_Evaluator(data)(formula.tree), dtype=bool)


def evaluate_values(formula: Formula, data: MarketData) -> np.ndarray:
    """Float stocks x sessions array of a value formula; NaN where unknown."""
    result = np.asarray(_Evaluator(data)(formula.tree), dtype=float)
    return np.where(np.isfinite(result), result, np.nan)


def rule_votes(strategies: Sequence[RuleStrategy], data: MarketData) -> dict[str, np.ndarray]:
    """Each strategy's votes as stocks x sessions arrays of 1 (BUY), -1
    (SELL) and 0 (HOLD, also when BUY and SELL both hold)."""
    evaluator = _Evaluator(data)
    shape = (len(data.codes), len(data.dates))
    votes = {}
    for strategy in strategies:
        buy = (
            np.asarray(evaluator(strategy.buy.tree), dtype=bool)
            if strategy.buy else np.zeros(shape, bool)
        )
        sell = (
            np.asarray(evaluator(strategy.sell.tree), dtype=bool)
            if strategy.sell else np.zeros(shape, bool)
        )
        votes[strategy.name] = np.where(buy & ~sell, 1, np.where(sell & ~buy, -1, 0))
    return votes


# --- Rule file -------------------------------------------------------------------


@dataclass(frozen=True)
class BuySuggestionRules:
    """How to narrow (``filter``) and order (``rank``, highest first) the buy
    suggestions; ``label`` names the rank in reports."""

    filter: Formula | None
    rank: Formula | None
    label: str


@dataclass(frozen=True)
class RuleSet:
    strategies: list[RuleStrategy]
    buy_suggestions: BuySuggestionRules | None
    errors: list[str]
    exit_rule: Formula | None = None


DEFAULT_RANK_LABEL = "自訂排序"


def load_rules(path: Path, reserved_names: Sequence[str] = ()) -> RuleSet:
    """The enabled strategies and buy-suggestion rules in ``path``, with an
    error message for each part that cannot be used (it is left out).

    A missing file means no custom rules.

    Raises:
        RuleError: When the file itself cannot be read.
    """
    if not path.exists():
        return RuleSet([], None, [])
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise RuleError(f"{path.name} 不是有效的 YAML：{exc}") from exc
    if not isinstance(document, dict):
        raise RuleError(f"{path.name} 的最上層必須是 strategies:、buy_suggestions: 或 exit: 欄位。")
    entries = document.get("strategies") or []
    if not isinstance(entries, list):
        raise RuleError(f"{path.name} 的 strategies 必須是清單。")
    strategies: list[RuleStrategy] = []
    errors: list[str] = []
    unknown = set(document) - {"strategies", "buy_suggestions", "exit"}
    if unknown:
        errors.append(
            f"{path.name} 有不認得的欄位：{'、'.join(sorted(map(str, unknown)))}"
            "（只能寫 strategies、buy_suggestions 與 exit）。"
        )
    taken = set(reserved_names)
    for index, entry in enumerate(entries, start=1):
        try:
            strategy = _parse_strategy(entry, index, taken)
        except RuleError as exc:
            errors.append(str(exc))
            continue
        if strategy is not None:
            taken.add(strategy.name)
            strategies.append(strategy)
    buy_rules = None
    if document.get("buy_suggestions") is not None:
        try:
            buy_rules = _parse_buy_suggestions(document["buy_suggestions"])
        except RuleError as exc:
            errors.append(str(exc))
    exit_rule = None
    exit_text = document.get("exit")
    if exit_text is not None and str(exit_text).strip():
        try:
            exit_rule = compile_exit_rule(str(exit_text))
        except RuleError as exc:
            errors.append(str(exc))
    return RuleSet(strategies, buy_rules, errors, exit_rule)


def _parse_buy_suggestions(entry: object) -> BuySuggestionRules | None:
    if not isinstance(entry, dict):
        raise RuleError("buy_suggestions 必須是 filter / rank / label 欄位。")
    unknown = set(entry) - {"filter", "rank", "label", "enabled"}
    if unknown:
        raise RuleError(f"buy_suggestions 有不認得的欄位：{'、'.join(sorted(map(str, unknown)))}。")
    if entry.get("enabled", True) is False:
        return None
    formulas: dict[str, Formula | None] = {}
    for key, label, kind in (("filter", "篩選條件", BOOL), ("rank", "排序公式", NUM)):
        text = entry.get(key)
        formulas[key] = (
            None
            if text is None or str(text).strip() == ""
            else compile_formula(str(text), f"買入建議的{label}", kind)
        )
    if formulas["filter"] is None and formulas["rank"] is None:
        raise RuleError("buy_suggestions 至少要有 filter 或 rank。")
    label = str(entry.get("label") or "").strip() or DEFAULT_RANK_LABEL
    return BuySuggestionRules(formulas["filter"], formulas["rank"], label)


def _parse_strategy(entry: object, index: int, taken: set[str]) -> RuleStrategy | None:
    if not isinstance(entry, dict):
        raise RuleError(f"第 {index} 個策略必須是 name / buy / sell 欄位。")
    name = str(entry.get("name") or "").strip()
    if not name:
        raise RuleError(f"第 {index} 個策略沒有 name。")
    unknown = set(entry) - {"name", "buy", "sell", "enabled"}
    if unknown:
        raise RuleError(f"策略「{name}」有不認得的欄位：{'、'.join(sorted(map(str, unknown)))}。")
    if name in taken:
        raise RuleError(f"策略名稱「{name}」重複或與內建策略、報表欄位同名。")
    if entry.get("enabled", True) is False:
        return None
    formulas: dict[str, Formula | None] = {}
    for side, label in (("buy", "買入"), ("sell", "賣出")):
        text = entry.get(side)
        if text is None or str(text).strip() == "":
            formulas[side] = None
            continue
        formulas[side] = compile_formula(str(text), f"策略「{name}」的{label}條件")
    if formulas["buy"] is None and formulas["sell"] is None:
        raise RuleError(f"策略「{name}」至少要有 buy 或 sell 條件。")
    return RuleStrategy(name, formulas["buy"], formulas["sell"])


# --- Analysis --------------------------------------------------------------------


class RuleTracker:
    """A custom strategy's precomputed votes, one per session in order."""

    REQUIRED_FIELDS: ClassVar[frozenset[str]] = frozenset()
    SELL_OVERRIDES_VOTE: ClassVar[bool] = False

    def __init__(self, name: str, votes: Sequence[Vote]) -> None:
        self.NAME = name
        self._votes = list(votes)
        self._index = -1

    def update(self, bar: DailyBar) -> None:
        self._index += 1

    def evaluate(self) -> Vote:
        if 0 <= self._index < len(self._votes):
            return self._votes[self._index]
        return Vote.HOLD

    def record_evaluation(self, evaluation: Vote, bar: DailyBar) -> None:
        return None


_VOTES = {1: Vote.BUY, -1: Vote.SELL}


def vote_of(value: object) -> Vote:
    """The :class:`Vote` for a cell of :func:`rule_vote_frames`."""
    try:
        return _VOTES.get(int(value), Vote.HOLD)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return Vote.HOLD


def market_data(sheets: Mapping[str, pd.DataFrame]) -> MarketData:
    """Prices from the stock-data sheets (``code``, ``name`` and one column per
    session), keyed by :data:`VARIABLES` name; ``close`` is required and
    decides the stocks and sessions."""
    close = sheets["close"]
    dates = in_date_order(column for column in close.columns if column not in {"code", "name"})
    codes = [normalize_stock_code(code) for code in close["code"]]
    values = {}
    for field, sheet in sheets.items():
        frame = sheet.set_index(sheet["code"].map(normalize_stock_code))
        frame = frame.reindex(index=codes, columns=dates)
        values[field] = frame.apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
    return MarketData(list(close["code"]), list(close["name"]), dates, values)


def read_market_data(stock_data: str | Path) -> MarketData:
    """:func:`market_data` of a stock-data workbook; the open, high, low and
    volume sheets are used when present."""
    sheets = {"close": pd.read_excel(stock_data, sheet_name=SHEET_CLOSE_PRICES)}
    for field, sheet_name in (
        ("open", SHEET_OPEN_PRICES),
        ("high", SHEET_HIGH_PRICES),
        ("low", SHEET_LOW_PRICES),
        ("volume", SHEET_VOLUME),
    ):
        try:
            sheets[field] = pd.read_excel(stock_data, sheet_name=sheet_name)
        except ValueError:
            continue
    return market_data(sheets)


def _missing_prices(formulas: Sequence[Formula | None], data: MarketData) -> list[str]:
    return sorted({
        name
        for formula in formulas if formula
        for name in formula.variables
        if (name if name != "ret" else "close") not in data.values
    })


def buy_rule_values(rules: BuySuggestionRules, data: MarketData, date: object) -> pd.DataFrame:
    """``code``, ``name``, ``filter`` (True / False; blank without a filter)
    and ``rank`` (blank without a rank or a value) of every stock on session
    ``date``.

    Raises:
        RuleError: When the stock data lacks a price the rules read or
            ``date``.
    """
    missing = _missing_prices([rules.filter, rules.rank], data)
    if missing:
        raise RuleError(f"買入建議的篩選或排序用到股票資料沒有的 {'、'.join(missing)}。")
    if date not in data.dates:
        raise RuleError(f"股票資料缺少 {date} 的資料。")
    column = list(data.dates).index(date)
    frame = pd.DataFrame({"code": data.codes, "name": data.names})
    frame["filter"] = evaluate(rules.filter, data)[:, column] if rules.filter else None
    frame["rank"] = evaluate_values(rules.rank, data)[:, column] if rules.rank else np.nan
    return frame


def rule_vote_frames(
    strategies: Sequence[RuleStrategy],
    data: MarketData,
    analysis_dates: Sequence[object],
) -> tuple[dict[str, pd.DataFrame], list[str]]:
    """Each usable strategy's votes on ``analysis_dates`` (``code``, ``name``
    and 1 / -1 / 0 per date), and an error for each strategy that needs a
    price the stock data does not have."""
    usable, errors = [], []
    for strategy in strategies:
        missing = _missing_prices([strategy.buy, strategy.sell], data)
        if missing:
            errors.append(f"策略「{strategy.name}」用到股票資料沒有的 {'、'.join(missing)}。")
        else:
            usable.append(strategy)
    positions = {date: index for index, date in enumerate(data.dates)}
    absent = [date for date in analysis_dates if date not in positions]
    if absent:
        raise RuleError("股票資料缺少分析期間日期：" + "、".join(map(str, absent[:5])))
    columns = [positions[date] for date in analysis_dates]
    frames = {}
    for name, votes in rule_votes(usable, data).items():
        frame = pd.DataFrame(votes[:, columns], columns=list(analysis_dates))
        frame.insert(0, "name", data.names)
        frame.insert(0, "code", data.codes)
        frames[name] = frame
    return frames, errors


# --- Buy suggestions in the analysis workbook -------------------------------------

SHEET_BUY_RULE_SETTINGS = "自訂買入建議設定"
SHEET_BUY_RULE_VALUES = "自訂買入建議"


@dataclass(frozen=True)
class BuyRuleResults:
    """The buy-suggestion rules saved with an analysis and their values on
    its latest session, by normalized stock code."""

    label: str
    filter_text: str | None
    rank_text: str | None
    passes: Mapping[str, bool]
    ranks: Mapping[str, float]


def buy_rule_sheets(rules: BuySuggestionRules, values: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """The worksheets :func:`read_buy_rule_results` reads."""
    settings = pd.DataFrame(
        [
            {"項目": "篩選條件", "key": "filter", "value": rules.filter.text if rules.filter else ""},
            {"項目": "排序公式", "key": "rank", "value": rules.rank.text if rules.rank else ""},
            {"項目": "排序名稱", "key": "label", "value": rules.label},
        ],
        columns=["項目", "key", "value"],
    )
    return {SHEET_BUY_RULE_SETTINGS: settings, SHEET_BUY_RULE_VALUES: values}


def read_buy_rule_results(analyze_data_file: str | Path) -> BuyRuleResults | None:
    """The saved buy-suggestion rules, or ``None`` when the analysis had
    none."""
    try:
        settings = pd.read_excel(analyze_data_file, sheet_name=SHEET_BUY_RULE_SETTINGS)
        values = pd.read_excel(analyze_data_file, sheet_name=SHEET_BUY_RULE_VALUES)
    except ValueError:
        return None
    texts = {
        str(key): ("" if pd.isna(value) else str(value).strip())
        for key, value in zip(settings["key"], settings["value"])
    }
    codes = [normalize_stock_code(code) or "" for code in values["code"]]
    passes = {
        code: bool(value) for code, value in zip(codes, values["filter"]) if not pd.isna(value)
    }
    ranks = {
        code: float(value) for code, value in zip(codes, values["rank"]) if not pd.isna(value)
    }
    return BuyRuleResults(
        texts.get("label") or DEFAULT_RANK_LABEL,
        texts.get("filter") or None,
        texts.get("rank") or None,
        passes,
        ranks,
    )


# --- Exit rule ---------------------------------------------------------------------


def compile_exit_rule(text: str) -> Formula:
    """Check an exit rule: a condition on ``close``, ``ret``, ``sell_signal``
    and :data:`POSITION_VARIABLES`.

    Raises:
        RuleError: When it cannot be used.
    """
    formula = compile_formula(text, "出場條件", BOOL, _EXIT_NAMES)
    other_prices = formula.variables - {"close", "ret"}
    if other_prices:
        raise RuleError(
            f"出場條件只能用收盤價（close、ret 與以收盤價計算的函式），不能用 {'、'.join(sorted(other_prices))}。"
        )
    return formula


class ExitRule:
    """An exit rule for one stock's date-ordered sessions: whether to sell
    the open position on a session."""

    def __init__(self, formula: Formula, closes: Sequence[float], sell_signals: Sequence[bool]) -> None:
        self.formula = formula
        self._market = _Evaluator(
            MarketData(
                [""],
                [""],
                list(range(len(closes))),
                {
                    "close": np.array([closes], dtype=float),
                    "sell_signal": np.array([sell_signals], dtype=bool),
                },
            )
        )
        # Checked on every held session: decide once which parts read the
        # position, and keep each other part's values by node.
        self._positional = {
            id(node) for node in ast.walk(formula.tree)
            if isinstance(node, ast.expr) and _names_in(node) & set(POSITION_VARIABLES)
        }
        self._rows: dict[int, np.ndarray] = {}

    def __call__(self, session: int, position: Mapping[str, float]) -> bool:
        """Whether to exit on session index ``session`` holding ``position``
        (:data:`POSITION_VARIABLES` values)."""
        with np.errstate(divide="ignore", invalid="ignore"):
            return bool(self._scalar(self.formula.tree, session, position))

    def _scalar(self, node: ast.expr, session: int, position: Mapping[str, float]) -> object:
        if id(node) not in self._positional:
            row = self._rows.get(id(node))
            if row is None:
                row = self._rows[id(node)] = self._market(node)[0]
            return row[session]
        if isinstance(node, ast.BoolOp):
            values = (bool(self._scalar(value, session, position)) for value in node.values)
            return all(values) if isinstance(node.op, ast.And) else any(values)
        if isinstance(node, ast.UnaryOp):
            operand = self._scalar(node.operand, session, position)
            return not bool(operand) if isinstance(node.op, ast.Not) else -np.float64(operand)  # type: ignore[arg-type]
        if isinstance(node, ast.BinOp):
            return _ARITHMETIC[type(node.op)](
                np.float64(self._scalar(node.left, session, position)),  # type: ignore[arg-type]
                np.float64(self._scalar(node.right, session, position)),  # type: ignore[arg-type]
            )
        if isinstance(node, ast.Compare):
            left = np.float64(self._scalar(node.left, session, position))  # type: ignore[arg-type]
            for op, comparator in zip(node.ops, node.comparators):
                right = np.float64(self._scalar(comparator, session, position))  # type: ignore[arg-type]
                if not _COMPARISONS[type(op)](left, right):  # type: ignore[arg-type]
                    return False
                left = right
            return True
        if isinstance(node, ast.Name):
            return np.float64(position[node.id])
        assert isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        args = [np.float64(self._scalar(arg, session, position)) for arg in node.args]  # type: ignore[arg-type]
        name = node.func.id
        if name == "abs":
            return np.abs(args[0])
        if name in {"log", "sqrt"}:
            return (np.log if name == "log" else np.sqrt)(args[0])
        return (np.fmax if name == "max" else np.fmin)(args[0], args[1])
