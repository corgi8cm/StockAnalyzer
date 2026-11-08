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
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from pathlib import Path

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


@dataclass(frozen=True)
class TradeSuggestions:
    buys: list[BuySuggestion]
    sells: list[SellSuggestion]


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
    )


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
    )


def build_trade_suggestions(
    analyze_data_file: str | Path, min_closed_trades: int = BUY_MIN_CLOSED_TRADES
) -> TradeSuggestions:
    """Buy and sell suggestions, newest signal date first.

    Buys on the same date are ordered by win rate then cumulative net return,
    and sells by gross return, highest first."""
    analyses = load_stock_analyses(analyze_data_file)
    buys = [
        s
        for s in (buy_suggestion(analysis, min_closed_trades) for analysis in analyses)
        if s is not None
    ]
    sells = [s for s in map(sell_suggestion, analyses) if s is not None]
    buys.sort(
        key=lambda s: (s.signal_date, s.win_rate, s.cumulative_net_return), reverse=True
    )
    sells.sort(key=lambda s: (s.sell_date, s.gross_return_percent), reverse=True)
    return TradeSuggestions(buys, sells)
