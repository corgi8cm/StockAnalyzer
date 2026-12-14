"""Buy and sell suggestions filtered from an analysis-result workbook.

* Buy: the stock's latest consecutive signal run is BUY and its closed-trade
  win rate (judged by net return, as in the signal charts) is above
  ``BUY_WIN_RATE_THRESHOLD`` over at least ``BUY_MIN_CLOSED_TRADES`` closed
  trades, so a lucky 2/2 record does not qualify.
* Sell: the latest run is SELL and the gross return from the average close of
  the BUY run right before it to the latest SELL close is above
  ``SELL_GROSS_RETURN_THRESHOLD``.

Runs ignore HOLD days, so BUY, --, BUY is one run of two BUYs. A buy
suggestion's target price is the latest BUY's, and a sell suggestion's is the
last BUY's of the run before the SELL; both are ``None`` without target prices.

Buys are ranked newest signal first and, on the same date, by recent
volatility, highest first: the order to buy in (see ``src.allocation``).
The ``buy_suggestions`` rules of ``rules.yaml`` (see ``src.rules``), saved
with the analysis, can drop buys (``filter``) and replace the volatility with
their own value (``rank``).

Both lists also hold stocks whose latest signal is days old. Reports show the
report date's signals as what to do today and the others apart, so each stock
appears once (``today_sells``, ``earlier_sells``, ...).
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field, replace
from pathlib import Path

from src.allocation import (
    VOLATILITY_SESSIONS,
    AllocationPlan,
    plan_allocation,
    read_allocation_config,
    volatility_rank_key,
)
from src.data_processor import normalize_stock_code
from src.models import AllocationConfig
from src.rules import BuyRuleResults, read_buy_rule_results
from src.trade_report import StockAnalysis, load_stock_analyses

BUY_WIN_RATE_THRESHOLD = 60.0
# With the default strategies a stock closes a median of 6 trades in the 540
# calculated sessions, so 8 keeps about the most-traded sixth of the stocks
# with a BUY run (19 of 110 on 2026-11-02).
BUY_MIN_CLOSED_TRADES = 8
SELL_GROSS_RETURN_THRESHOLD = 0.0


@dataclass(frozen=True)
class BuySuggestion:
    code: str
    name: str
    signal_date: datetime.date
    close_price: float
    buy_count: int
    win_rate: float
    closed_trades: int
    wins: int
    cumulative_net_return: float
    strategies: str
    target_price: float | None = None
    volatility: float | None = None
    # The custom rank (``buy_suggestions.rank`` in rules.yaml), when set.
    rank_value: float | None = None

    @property
    def target_upside_percent(self) -> float | None:
        """How far the target price is above the close, in percent."""
        if self.target_price is None:
            return None
        return (self.target_price / self.close_price - 1) * 100


@dataclass(frozen=True)
class SellSuggestion:
    code: str
    name: str
    sell_date: datetime.date
    sell_price: float
    buy_count: int
    buy_start_date: datetime.date
    buy_end_date: datetime.date
    average_buy_price: float
    gross_return_percent: float
    strategies: str
    target_price: float | None = None
    # How many sessions ago the SELL was, and the latest close.
    sessions_since: int | None = None
    latest_close: float | None = None

    @property
    def change_since_percent(self) -> float | None:
        """How far the price moved since the SELL, in percent; ``None`` for a
        SELL on the latest session."""
        if not self.sessions_since or self.latest_close is None:
            return None
        return (self.latest_close / self.sell_price - 1) * 100


@dataclass(frozen=True)
class RankDisplay:
    """How reports name and show the value buys are ranked by."""

    column: str
    description: str
    custom: bool

    def value(self, buy: BuySuggestion) -> str:
        if not self.custom:
            return "—" if buy.volatility is None else f"{buy.volatility:.2f}%"
        if buy.rank_value is None:
            return "—"
        value = buy.rank_value
        return f"{value:,.2f}" if abs(value) >= 1 else f"{value:.4g}"


VOLATILITY_RANK = RankDisplay("波動度", f"近 {VOLATILITY_SESSIONS} 日波動度", custom=False)


@dataclass(frozen=True)
class TradeSuggestions:
    buys: list[BuySuggestion]
    sells: list[SellSuggestion]
    allocation: AllocationPlan | None = None
    # The custom buy-suggestion rules and the buys their filter dropped.
    buy_rules: BuyRuleResults | None = None
    filtered_out: list[BuySuggestion] = field(default_factory=list)

    @property
    def report_date(self) -> datetime.date | None:
        """The analysis's last session; without an allocation, the date of
        the newest signal."""
        if self.allocation is not None:
            return self.allocation.report_date
        dates = [s.signal_date for s in self.buys] + [s.sell_date for s in self.sells]
        return max(dates, default=None)

    @property
    def plan(self) -> AllocationPlan:
        """``allocation``, or one with the default settings."""
        return self.allocation or plan_allocation(self.buys, self.report_date, AllocationConfig())

    @property
    def earlier_buys(self) -> list[BuySuggestion]:
        return [s for s in self.buys if s.signal_date != self.report_date]

    @property
    def today_sells(self) -> list[SellSuggestion]:
        return [s for s in self.sells if s.sell_date == self.report_date]

    @property
    def earlier_sells(self) -> list[SellSuggestion]:
        return [s for s in self.sells if s.sell_date != self.report_date]

    @property
    def rank(self) -> RankDisplay:
        """The value buys on the same date are ranked by."""
        rules = self.buy_rules
        if rules is None or rules.rank_text is None:
            return VOLATILITY_RANK
        return RankDisplay(rules.label, f"{rules.label}（{rules.rank_text}）", custom=True)

    @property
    def filter_text(self) -> str | None:
        """The custom filter the buys passed, if any."""
        return None if self.buy_rules is None else self.buy_rules.filter_text


def buy_suggestion(
    analysis: StockAnalysis, min_closed_trades: int = BUY_MIN_CLOSED_TRADES
) -> BuySuggestion | None:
    """Suggest ``analysis``'s stock when its latest run is BUY and its win rate
    over at least ``min_closed_trades`` closed trades exceeds the threshold."""
    runs = analysis.runs()
    if not runs or runs[-1][0].signal != "BUY":
        return None
    stats = analysis.performance
    if stats.closed < min_closed_trades:
        return None
    if stats.win_rate is None or stats.win_rate <= BUY_WIN_RATE_THRESHOLD:
        return None
    latest = runs[-1][-1]
    return BuySuggestion(
        code=analysis.code,
        name=analysis.name,
        signal_date=latest.signal_date,
        close_price=latest.close_price,
        buy_count=len(runs[-1]),
        win_rate=stats.win_rate,
        closed_trades=stats.closed,
        wins=stats.wins,
        cumulative_net_return=stats.cumulative_net_return,
        strategies="、".join(latest.strategies),
        target_price=latest.target_price,
        volatility=analysis.volatility,
    )


def rank_buys(buys: list[BuySuggestion], custom_rank: bool = False) -> list[BuySuggestion]:
    """Newest signal first; on the same date, the most volatile first, or the
    highest ``rank_value`` first with ``custom_rank`` (unknown values last)."""
    return sorted(
        buys,
        key=lambda s: (
            s.signal_date,
            volatility_rank_key(s.rank_value if custom_rank else s.volatility),
        ),
        reverse=True,
    )


def apply_buy_rules(
    buys: list[BuySuggestion], rules: BuyRuleResults
) -> tuple[list[BuySuggestion], list[BuySuggestion]]:
    """``buys`` that pass ``rules``' filter, with their rank values, and the
    buys the filter dropped (a stock without a value does not pass)."""
    kept: list[BuySuggestion] = []
    dropped: list[BuySuggestion] = []
    for buy in buys:
        code = normalize_stock_code(buy.code) or buy.code
        if rules.filter_text is not None and not rules.passes.get(code, False):
            dropped.append(buy)
        else:
            kept.append(replace(buy, rank_value=rules.ranks.get(code)))
    return kept, dropped


def sell_suggestion(analysis: StockAnalysis) -> SellSuggestion | None:
    """Suggest ``analysis``'s stock when its latest run is SELL and the latest
    SELL close is above the average close of the preceding BUY run."""
    runs = analysis.runs()
    if len(runs) < 2 or runs[-1][0].signal != "SELL":
        return None
    buy_run, latest_sell = runs[-2], runs[-1][-1]
    average_buy_price = sum(signal.close_price for signal in buy_run) / len(buy_run)
    gross_return = (latest_sell.close_price / average_buy_price - 1) * 100
    if gross_return <= SELL_GROSS_RETURN_THRESHOLD:
        return None
    return SellSuggestion(
        code=analysis.code,
        name=analysis.name,
        sell_date=latest_sell.signal_date,
        sell_price=latest_sell.close_price,
        buy_count=len(buy_run),
        buy_start_date=buy_run[0].signal_date,
        buy_end_date=buy_run[-1].signal_date,
        average_buy_price=average_buy_price,
        gross_return_percent=gross_return,
        strategies="、".join(latest_sell.strategies),
        target_price=buy_run[-1].target_price,
        sessions_since=sum(1 for day, _ in analysis.closes if day > latest_sell.signal_date),
        latest_close=analysis.closes[-1][1] if analysis.closes else None,
    )


def build_trade_suggestions(
    analyze_data_file: str | Path,
    min_closed_trades: int = BUY_MIN_CLOSED_TRADES,
    allocation: AllocationConfig | None = None,
) -> TradeSuggestions:
    """Buy and sell suggestions, newest signal date first, with today's
    allocation of ``allocation`` (by default the settings saved in the
    workbook).

    Buys are ranked by :func:`rank_buys`; sells on the same date by gross
    return, highest first."""
    analyses = load_stock_analyses(analyze_data_file)
    buys = [
        s
        for s in (buy_suggestion(analysis, min_closed_trades) for analysis in analyses)
        if s is not None
    ]
    buy_rules = read_buy_rule_results(analyze_data_file)
    filtered_out: list[BuySuggestion] = []
    if buy_rules is not None:
        buys, filtered_out = apply_buy_rules(buys, buy_rules)
    buys = rank_buys(buys, custom_rank=buy_rules is not None and buy_rules.rank_text is not None)
    sells = [s for s in map(sell_suggestion, analyses) if s is not None]
    sells.sort(key=lambda s: (s.sell_date, s.gross_return_percent), reverse=True)
    report_date = max((a.as_of for a in analyses if a.as_of is not None), default=None)
    plan = plan_allocation(
        buys, report_date, allocation or read_allocation_config(analyze_data_file)
    )
    return TradeSuggestions(buys, sells, plan, buy_rules, filtered_out)
