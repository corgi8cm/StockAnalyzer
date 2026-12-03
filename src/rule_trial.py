"""Try a rule on an analysis result before writing it into ``rules.yaml``.

A trial replays the analysis period's signals with the rule added and
reports each version of the trades over the whole period and over its two
halves, so a rule that only fits one stretch of the market shows up. Each
version is also compared with random picks: the same signals applied to
randomly swapped stocks (stock A's signal dates on stock B's prices), which
keeps when and how often it trades but not which stocks it picks.
"""

from __future__ import annotations

import dataclasses
import datetime
import functools
import logging
import random
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from src import backtest as backtest_module
from src.analyze_result import (
    _report_to_stock_rows,
    _StockRows,
    _weekday_prices,
    weekday_open_prices,
)
from src.backtest import (
    effective_backtest,
    net_return_percent,
    read_backtest_config,
    simulate_long_trades,
)
from src.constants import (
    ANALYZE_RESULT_FILENAME_SUFFIX,
    SHEET_ANALYZE_RESULT,
    STOCK_DATA_FILENAME_SUFFIX,
)
from src.data_processor import DateCalculator, normalize_stock_code
from src.models import BacktestConfig, TradeSummary
from src.rules import (
    MarketData,
    RuleError,
    RuleStrategy,
    _missing_prices,
    compile_exit_rule,
    compile_formula,
    read_market_data,
    rule_votes,
)
from src.tracker import MACDTracker

DEFAULT_DRAWS = 50
PERIOD_NAMES = ("全期間", "前半段", "後半段")


@dataclass(frozen=True)
class TrialRules:
    """The formulas to try; an empty one is not used."""

    buy: str = ""
    sell: str = ""
    exit: str = ""


@dataclass(frozen=True)
class PeriodStats:
    """Trades entered in one period: ``buys`` counts every BUY fill (add-ons
    included); returns are net percent after trading costs, ``per_day`` is
    the closed trades' total net return per holding session and
    ``all_average`` averages every trade, open ones marked at the latest
    close (holding losers does not hide them there)."""

    buys: int
    closed: int
    wins: int
    average_net: float | None
    per_day: float | None
    open_count: int
    open_average: float | None
    all_average: float | None

    @property
    def win_rate(self) -> float | None:
        return self.wins / self.closed * 100 if self.closed else None


@dataclass(frozen=True)
class RandomComparison:
    """How the average net return of all trades (``all_average``) compares
    with ``draws`` random swaps of the stocks."""

    draws: int
    all_average: float | None  # mean over the draws
    beaten_share: float | None  # share of draws with a lower average, 0-1


@dataclass(frozen=True)
class TrialRow:
    name: str
    description: str
    periods: dict[str, PeriodStats]
    random: dict[str, RandomComparison]


@dataclass(frozen=True)
class TrialResult:
    rows: list[TrialRow]
    periods: dict[str, tuple[datetime.date, datetime.date]]
    backtest: BacktestConfig
    stocks: int
    notes: list[str]


def stock_data_path_for(analyze_file: str | Path) -> Path:
    """The stock-data workbook saved next to an analysis result.

    Raises:
        RuleError: When the file is not named like an analysis result.
    """
    path = Path(analyze_file)
    if not path.name.endswith(ANALYZE_RESULT_FILENAME_SUFFIX):
        raise RuleError(f"分析結果檔名必須以 {ANALYZE_RESULT_FILENAME_SUFFIX} 結尾：{path.name}")
    return path.with_name(
        path.name[: -len(ANALYZE_RESULT_FILENAME_SUFFIX)] + STOCK_DATA_FILENAME_SUFFIX
    )


def compile_trial_rules(rules: TrialRules) -> tuple[RuleStrategy | None, str]:
    """The strategy (``None`` without buy and sell) and the exit rule text.

    Raises:
        RuleError: When a formula cannot be used or none is given.
    """
    buy, sell, exit_text = rules.buy.strip(), rules.sell.strip(), rules.exit.strip()
    if not (buy or sell or exit_text):
        raise RuleError("請至少輸入買入條件、賣出條件或出場條件其中一個。")
    strategy = None
    if buy or sell:
        strategy = RuleStrategy(
            "試算策略",
            compile_formula(buy, "買入條件") if buy else None,
            compile_formula(sell, "賣出條件") if sell else None,
        )
    if exit_text:
        compile_exit_rule(exit_text)
    return strategy, exit_text


# --- Signals -------------------------------------------------------------------------


def _vote_texts(frame: pd.DataFrame, columns: list[str]) -> np.ndarray:
    """buy / sell / hold for each cell (the report writes HOLD as ``--``)."""
    texts = np.char.lower(np.char.strip(frame[columns].to_numpy(dtype=str)))
    return np.where((texts == "buy") | (texts == "sell"), texts, "hold")


def combined_evaluation(
    stock: _StockRows, columns: list[str], extra_votes: np.ndarray | None = None
) -> np.ndarray:
    """The stock's Evaluation (buy / sell / hold per column) from its strategy
    rows, voted like the analysis does (more BUY than SELL votes buys and
    the reverse sells; MACD's SELL overrides), with ``extra_votes`` (1 / -1 /
    0 per column) voting as one more strategy.

    The strategy rows are the saved votes, so this does not redo Drawdown
    Refill, whose reference price follows the combined BUYs: with an extra
    vote, a rerun of the analysis can differ on a few sessions."""
    texts = _vote_texts(stock.strategies, columns)
    buys = (texts == "buy").sum(axis=0)
    sells = (texts == "sell").sum(axis=0)
    if extra_votes is not None:
        buys = buys + (extra_votes == 1)
        sells = sells + (extra_votes == -1)
    result = np.where(buys > sells, "buy", np.where(sells > buys, "sell", "hold"))
    names = stock.strategies["Description"].to_numpy()
    overriding = texts[names == MACDTracker.NAME]
    if overriding.size:
        result = np.where((overriding == "sell").any(axis=0), "sell", result)
    return result


def _votes_alone(votes: np.ndarray) -> np.ndarray:
    return np.where(votes == 1, "buy", np.where(votes == -1, "sell", "hold"))


def _strategy_votes(
    strategy: RuleStrategy,
    data: MarketData,
    stocks: Sequence[_StockRows],
    date_columns: Sequence[tuple[datetime.date, str]],
) -> list[np.ndarray]:
    """Each stock's votes (1 / -1 / 0) on the report's dates; a stock missing
    from the stock data holds."""
    missing = _missing_prices([strategy.buy, strategy.sell], data)
    if missing:
        raise RuleError(f"條件用到股票資料沒有的 {'、'.join(missing)}。")
    positions = {
        DateCalculator.parse_date(str(value)): index for index, value in enumerate(data.dates)
    }
    absent = [day for day, _ in date_columns if day not in positions]
    if absent:
        raise RuleError(
            "股票資料缺少分析期間日期：" + "、".join(day.isoformat() for day in absent[:5])
        )
    columns = [positions[day] for day, _ in date_columns]
    votes = rule_votes([strategy], data)[strategy.name][:, columns]
    rows = {normalize_stock_code(code): row for row, code in enumerate(data.codes)}
    hold = np.zeros(len(columns), dtype=int)
    result = []
    for stock in stocks:
        row = rows.get(normalize_stock_code(stock.code))
        result.append(hold if row is None else votes[row])
    return result


# --- Trades --------------------------------------------------------------------------


@dataclass(frozen=True)
class _Prices:
    """A stock's valid weekday prices, as the report's trades use them."""

    code: str
    name: str
    days: list[datetime.date]
    closes: np.ndarray  # per report date; NaN when not tradable
    close_list: list[tuple[datetime.date, float]]
    opens: Mapping[datetime.date, float] | None

    @classmethod
    def of(cls, stock: _StockRows, date_columns: list[tuple[datetime.date, str]]) -> _Prices:
        prices = _weekday_prices(stock.close, date_columns)
        return cls(
            normalize_stock_code(stock.code) or str(stock.code),
            str(stock.name),
            [day for day, _ in date_columns],
            np.array([prices.get(column, np.nan) for _, column in date_columns], dtype=float),
            [(day, prices[column]) for day, column in date_columns if column in prices],
            weekday_open_prices(stock, date_columns),
        )

    def trades(self, evaluation: np.ndarray, backtest: BacktestConfig) -> list[TradeSummary]:
        """The long trades of ``evaluation`` (buy / sell / hold per date)
        filled at these prices, like the report's trades."""
        signals = [
            (self.days[index], float(self.closes[index]), str(evaluation[index]).upper())
            for index in np.flatnonzero((evaluation != "hold") & np.isfinite(self.closes))
        ]
        return simulate_long_trades(
            self.code, self.name, signals, self.close_list, self.opens, backtest
        )


@contextmanager
def _quiet_backtest() -> Iterator[None]:
    """Random swaps and a rule's own signals leave many SELLs without a
    position; do not log each of them."""
    logger = logging.getLogger(backtest_module.__name__)
    level = logger.level
    logger.setLevel(logging.ERROR)
    try:
        yield
    finally:
        logger.setLevel(level)


def _trades(
    prices: Sequence[_Prices],
    evaluations: Sequence[np.ndarray],
    backtest: BacktestConfig,
    prices_of: Sequence[int] | None = None,
) -> list[TradeSummary]:
    """Trades of each stock's ``evaluations``, traded at the prices of stock
    ``prices_of[i]`` (itself by default)."""
    result: list[TradeSummary] = []
    for index, evaluation in enumerate(evaluations):
        priced = prices[index if prices_of is None else prices_of[index]]
        result += priced.trades(evaluation, backtest)
    return result


# --- Statistics ----------------------------------------------------------------------


def _periods(days: Sequence[datetime.date]) -> dict[str, tuple[datetime.date, datetime.date]]:
    """The whole span of ``days`` and, with two or more, its two halves."""
    middle = len(days) // 2
    if middle == 0:
        return {PERIOD_NAMES[0]: (days[0], days[-1])}
    return {
        PERIOD_NAMES[0]: (days[0], days[-1]),
        PERIOD_NAMES[1]: (days[0], days[middle - 1]),
        PERIOD_NAMES[2]: (days[middle], days[-1]),
    }


def _mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def period_stats(
    trades: Sequence[TradeSummary], start: datetime.date, end: datetime.date
) -> PeriodStats:
    """:class:`PeriodStats` of the trades entered from ``start`` to ``end``."""
    entered = [
        trade for trade in trades
        if start <= datetime.date.fromisoformat(trade.entry_date) <= end
    ]
    closed = [trade for trade in entered if trade.status == "已平倉"]
    held = [trade for trade in entered if trade.status != "已平倉"]
    nets = [net_return_percent(trade) for trade in closed]
    open_nets = [net_return_percent(trade) for trade in held]
    days = sum(trade.holding_sessions for trade in closed)
    return PeriodStats(
        buys=sum(trade.buy_count for trade in entered),
        closed=len(closed),
        wins=sum(net > 0 for net in nets),
        average_net=_mean(nets),
        per_day=sum(nets) / days if days else None,
        open_count=len(held),
        open_average=_mean(open_nets),
        all_average=_mean(nets + open_nets),
    )


def _random_comparisons(
    prices: Sequence[_Prices],
    evaluations: Sequence[np.ndarray],
    backtest: BacktestConfig,
    periods: dict[str, tuple[datetime.date, datetime.date]],
    actual: dict[str, PeriodStats],
    draws: int,
    seed: int,
) -> dict[str, RandomComparison]:
    generator = random.Random(seed)
    samples: dict[str, list[PeriodStats]] = {name: [] for name in periods}
    order = list(range(len(prices)))
    for _ in range(draws):
        generator.shuffle(order)
        trades = _trades(prices, evaluations, backtest, order)
        for name, (start, end) in periods.items():
            samples[name].append(period_stats(trades, start, end))
    comparisons = {}
    for name, stats in samples.items():
        averages = [item.all_average for item in stats if item.all_average is not None]
        own = actual[name].all_average
        comparisons[name] = RandomComparison(
            draws=draws,
            all_average=_mean(averages),
            beaten_share=(
                sum(own > value for value in averages) / len(averages)
                if own is not None and averages else None
            ),
        )
    return comparisons


@dataclass(frozen=True)
class _Analysis:
    date_columns: list[tuple[datetime.date, str]]
    stocks: list[_StockRows]
    prices: list[_Prices]
    backtest: BacktestConfig


def _modified(path: str | Path) -> tuple[str, int]:
    resolved = Path(path).resolve()
    return str(resolved), resolved.stat().st_mtime_ns


@functools.lru_cache(maxsize=2)
def _load_analysis(path: str, modified: int) -> _Analysis:
    """An analysis result, kept while unchanged: trying one formula after
    another reads the workbook once."""
    report = pd.read_excel(path, sheet_name=SHEET_ANALYZE_RESULT)
    date_columns, stocks = _report_to_stock_rows(report, "試算規則")
    return _Analysis(
        date_columns,
        stocks,
        [_Prices.of(stock, date_columns) for stock in stocks],
        effective_backtest(
            read_backtest_config(path), any(stock.open is not None for stock in stocks)
        ),
    )


@functools.lru_cache(maxsize=2)
def _load_market_data(path: str, modified: int) -> MarketData:
    return read_market_data(path)


def run_rule_trial(
    analyze_file: str | Path,
    rules: TrialRules,
    draws: int = DEFAULT_DRAWS,
    seed: int = 0,
    progress: Callable[[str], None] | None = None,
) -> TrialResult:
    """Try ``rules`` on the signals of an analysis result.

    The rows are the analysis as saved; with an exit rule, the same signals
    sold by it; with a buy or sell condition, the signals with the rule voting
    alongside the analysis's strategies; and with a buy condition, the rule's
    own signals alone. The trial's rows use the exit rule when one is given,
    otherwise the analysis's backtest settings.

    Raises:
        RuleError: When a formula cannot be used or the files do not match.
    """
    strategy, exit_text = compile_trial_rules(rules)
    stock_data = stock_data_path_for(analyze_file) if strategy is not None else None
    if stock_data is not None and not stock_data.is_file():
        raise RuleError(f"找不到分析結果旁的股票資料檔：{stock_data.name}")
    if progress:
        progress("讀取分析結果…")
    analysis = _load_analysis(*_modified(analyze_file))
    date_columns, stocks, prices = analysis.date_columns, analysis.stocks, analysis.prices
    columns = [column for _, column in date_columns]
    saved = analysis.backtest
    trial = dataclasses.replace(saved, exit_rule=exit_text) if exit_text else saved
    periods = _periods([day for day, _ in date_columns])
    notes: list[str] = []

    saved_evaluations = [
        _vote_texts(stock.evaluation.to_frame().T, columns)[0] for stock in stocks
    ]
    versions: list[tuple[str, str, list[np.ndarray], BacktestConfig]] = [
        ("目前的訊號", f"分析結果的訊號，{saved.describe()}", saved_evaluations, saved),
    ]
    if exit_text and exit_text != saved.exit_rule:
        versions.append(
            ("目前的訊號＋出場條件", f"分析結果的訊號，{trial.describe()}", saved_evaluations, trial)
        )
    if strategy is not None and stock_data is not None:
        differences = sum(
            int((saved_evaluation != combined_evaluation(stock, columns)).sum())
            for saved_evaluation, stock in zip(saved_evaluations, stocks)
        )
        if differences:
            notes.append(
                f"依策略列重新投票與分析結果有 {differences} 格不同，「加入投票」的結果可能有誤差。"
            )
        if progress:
            progress("計算條件…")
        votes = _strategy_votes(
            strategy, _load_market_data(*_modified(stock_data)), stocks, date_columns
        )
        versions.append((
            "加入投票",
            "這條策略和分析結果的策略一起投票",
            [combined_evaluation(stock, columns, vote) for stock, vote in zip(stocks, votes)],
            trial,
        ))
        if strategy.buy is not None:
            versions.append((
                "只用這條策略",
                "買入條件成立就買、賣出條件成立就賣"
                if strategy.sell else "買入條件成立就買，沒有賣出條件",
                [_votes_alone(vote) for vote in votes],
                trial,
            ))

    rows = []
    for name, description, evaluations, backtest in versions:
        if progress:
            progress(f"回測「{name}」並和 {draws} 次隨機挑選比較…")
        with _quiet_backtest():
            trades = _trades(prices, evaluations, backtest)
            stats = {period: period_stats(trades, *span) for period, span in periods.items()}
            random_stats = _random_comparisons(
                prices, evaluations, backtest, periods, stats, draws, seed
            )
        rows.append(TrialRow(name, description, stats, random_stats))
    return TrialResult(rows, periods, trial, len(stocks), notes)
