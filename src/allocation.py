"""Today's capital allocation: which buy suggestions to buy first and how many
shares each.

Ranking: highest recent volatility first. Simulating the way the suggestions
are traded (every BUY signal buys the same amount, including add-ons; a SELL
signal sells only when the position is profitable, otherwise it is held), a
fixed amount of cash was spent on the day's BUY signals in different orders
over 2024-08 to 2026-11 for 200 stocks. Buying the most volatile stocks first
beat random picks in 11 of 12 overlapping one-year windows (by about 10
percentage points on average, with a 2-3 points deeper drawdown) with
500,000 cash in 25,000 buys, and by about 5 points (7 of 12 windows) with the
default 100,000 in 10,000 buys; the least volatile first lost to random in
11 and 12 of 12; each stock's own past win
rate or return per holding day did no better than random. Volatile stocks
reach the overbought SELL signal (and a profit) sooner, so the cash comes back
to buy the next suggestions.

Only suggestions whose latest BUY signal is on the report date are allocated:
a BUY run's latest signal weeks ago is not a signal to buy today.
"""

from __future__ import annotations

import datetime
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd

from src.backtest import BROKER_FEE_RATE
from src.constants import SHEET_ALLOCATION_SETTINGS
from src.models import AllocationConfig

if TYPE_CHECKING:
    from src.suggestions import BuySuggestion

VOLATILITY_SESSIONS = 20


def recent_volatility(closes: Sequence[float]) -> float | None:
    """Standard deviation (in percent) of the daily log returns over the last
    :data:`VOLATILITY_SESSIONS` sessions of date-ordered ``closes``, or
    ``None`` with fewer than that many returns."""
    recent = [float(close) for close in closes[-(VOLATILITY_SESSIONS + 1):]]
    if len(recent) <= VOLATILITY_SESSIONS or any(
        not math.isfinite(close) or close <= 0 for close in recent
    ):
        return None
    returns = [math.log(later / earlier) for earlier, later in zip(recent, recent[1:])]
    mean = sum(returns) / len(returns)
    variance = sum((value - mean) ** 2 for value in returns) / (len(returns) - 1)
    return math.sqrt(variance) * 100


def volatility_rank_key(volatility: float | None) -> float:
    """Sort key that puts higher volatility first and unknown volatility last
    (use with ``reverse=True``)."""
    return -math.inf if volatility is None else volatility


@dataclass(frozen=True)
class AllocatedBuy:
    """``shares`` (odd lots allowed) of a suggestion at about ``estimated_cost``
    (the close plus the broker fee)."""

    suggestion: BuySuggestion
    shares: int
    estimated_cost: float


@dataclass(frozen=True)
class AllocationPlan:
    """Today's buys in order, then the suggestions left over.

    ``waiting`` are today's suggestions beyond the cash, in rank order;
    ``unaffordable`` cost more per share than one buy's amount.
    """

    config: AllocationConfig
    report_date: datetime.date | None
    buys: list[AllocatedBuy]
    waiting: list[BuySuggestion]
    unaffordable: list[BuySuggestion]

    @property
    def total_cost(self) -> float:
        return sum(item.estimated_cost for item in self.buys)


def plan_allocation(
    ranked_buys: Sequence[BuySuggestion],
    report_date: datetime.date | None,
    config: AllocationConfig,
) -> AllocationPlan:
    """Spend ``config.amount_per_buy`` on each of today's suggestions in
    ``ranked_buys`` order until the cash runs out."""
    buys: list[AllocatedBuy] = []
    waiting: list[BuySuggestion] = []
    unaffordable: list[BuySuggestion] = []
    for suggestion in ranked_buys:
        if report_date is None or suggestion.signal_date != report_date:
            continue
        price = suggestion.close_price * (1 + BROKER_FEE_RATE)
        shares = math.floor(config.amount_per_buy / price)
        if shares <= 0:
            unaffordable.append(suggestion)
        elif len(buys) < config.buy_slots:
            buys.append(AllocatedBuy(suggestion, shares, shares * price))
        else:
            waiting.append(suggestion)
    return AllocationPlan(config, report_date, buys, waiting, unaffordable)


def allocation_settings_sheet(config: AllocationConfig) -> pd.DataFrame:
    """The worksheet :func:`read_allocation_config` reads ``config`` from."""
    return pd.DataFrame(
        [
            {"項目": "可用資金", "key": "cash", "value": config.cash},
            {"項目": "每筆買進金額", "key": "amount_per_buy", "value": config.amount_per_buy},
        ],
        columns=["項目", "key", "value"],
    )


def read_allocation_config(analyze_data_file: str | Path) -> AllocationConfig:
    """The allocation settings saved in an analysis workbook; workbooks saved
    before they existed get the defaults.

    Raises:
        ValueError: If the saved settings are invalid.
    """
    try:
        sheet = pd.read_excel(analyze_data_file, sheet_name=SHEET_ALLOCATION_SETTINGS)
    except ValueError:
        return AllocationConfig()
    if not {"key", "value"}.issubset(sheet.columns):
        raise ValueError(f"{SHEET_ALLOCATION_SETTINGS} 工作表缺少 key 或 value 欄位。")
    values = dict(zip(sheet["key"].astype(str), sheet["value"]))
    default = AllocationConfig()
    try:
        return AllocationConfig(
            float(values.get("cash", default.cash)),
            float(values.get("amount_per_buy", default.amount_per_buy)),
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{SHEET_ALLOCATION_SETTINGS} 的設定無效：{exc}") from exc
