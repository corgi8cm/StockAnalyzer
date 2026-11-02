"""Past buy and sell suggestions, and how those stocks moved afterwards.

Every analysis records its suggestions in the price cache, keyed by the
analysis date, so re-running a date replaces that day's rows. Later reports
use the cached daily quotes to see what happened ``HORIZONS`` sessions after
each recorded day:

* the return from that day's close to the close ``n`` sessions later;
* for a buy with a target price, whether any high in those sessions reached
  it.

A buy works out when the stock rose and a sell when it fell. Every day's
suggestions count once, so a stock suggested five days in a row is five
samples. Days whose later sessions are not cached yet are left out of that
horizon until they are.
"""

from __future__ import annotations

import datetime
import sqlite3
from collections.abc import Iterable, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from src.suggestions import TradeSuggestions

HORIZONS = (5, 20)
# Recorded days listed one by one, newest first.
RECENT_DAYS = 20
BUY = "buy"
SELL = "sell"


@dataclass(frozen=True)
class HorizonStats:
    """How one side's suggestions did ``sessions`` sessions later."""

    side: str
    sessions: int
    samples: int
    average_return: float | None
    # Rose for buys, fell for sells.
    favorable: int
    target_samples: int = 0
    target_hits: int = 0


@dataclass(frozen=True)
class DayOutcome:
    """One recorded day: suggestion counts and average later returns."""

    report_date: datetime.date
    buys: int
    sells: int
    # Horizon -> average return, None until those sessions are cached.
    buy_returns: dict[int, float | None]
    sell_returns: dict[int, float | None]


@dataclass(frozen=True)
class SuggestionTracking:
    horizons: list[HorizonStats]
    days: list[DayOutcome]
    recorded_days: int


def _history_table(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS suggestion_history (
            report_date TEXT NOT NULL,
            side TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            target_price REAL,
            PRIMARY KEY (report_date, side, code)
        )
        """
    )


def record_suggestions(
    cache_path: Path, report_date: datetime.date, suggestions: TradeSuggestions
) -> None:
    """Store ``report_date``'s suggestions, replacing any earlier run's."""
    rows = [
        (report_date.isoformat(), BUY, item.code, item.name, item.target_price)
        for item in suggestions.buys
    ] + [
        (report_date.isoformat(), SELL, item.code, item.name, None)
        for item in suggestions.sells
    ]
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(cache_path)) as connection, connection:
        _history_table(connection)
        connection.execute(
            "DELETE FROM suggestion_history WHERE report_date = ?", (report_date.isoformat(),)
        )
        connection.executemany(
            "INSERT INTO suggestion_history "
            "(report_date, side, code, name, target_price) VALUES (?, ?, ?, ?, ?)",
            rows,
        )


@dataclass(frozen=True)
class _Recorded:
    report_date: str
    side: str
    code: str
    target_price: float | None


def load_suggestion_tracking(
    cache_path: Path,
    end_date: datetime.date,
    horizons: Iterable[int] = HORIZONS,
    recent_days: int = RECENT_DAYS,
) -> SuggestionTracking | None:
    """Outcomes of the suggestions recorded before ``end_date``, using quotes
    up to ``end_date``; ``None`` without the cache or its daily quotes."""
    horizons = tuple(horizons)
    if not cache_path.is_file():
        return None
    with closing(sqlite3.connect(cache_path)) as connection:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if not {"daily_quotes", "daily_quote_sessions"} <= tables:
            return None
        if "suggestion_history" not in tables:
            return SuggestionTracking(horizons=[], days=[], recorded_days=0)
        recorded = [
            _Recorded(*row)
            for row in connection.execute(
                "SELECT report_date, side, code, target_price FROM suggestion_history "
                "WHERE report_date < ? ORDER BY report_date",
                (end_date.isoformat(),),
            )
        ]
        if not recorded:
            return SuggestionTracking(horizons=[], days=[], recorded_days=0)
        first = recorded[0].report_date
        sessions = [
            str(row[0])
            for row in connection.execute(
                "SELECT trade_date FROM daily_quote_sessions "
                "WHERE row_count > 0 AND trade_date BETWEEN ? AND ? ORDER BY trade_date",
                (first, end_date.isoformat()),
            )
        ]
        codes = sorted({item.code for item in recorded})
        quotes: dict[tuple[str, str], tuple[float, float]] = {
            (str(trade_date), str(code)): (float(high), float(close))
            for trade_date, code, high, close in connection.execute(
                "SELECT trade_date, code, high, close FROM daily_quotes "
                f"WHERE trade_date BETWEEN ? AND ? AND code IN ({','.join('?' * len(codes))})",
                (first, end_date.isoformat(), *codes),
            )
        }
    return _tracking(recorded, quotes, sessions, horizons, recent_days)


def _tracking(
    recorded: Sequence[_Recorded],
    quotes: dict[tuple[str, str], tuple[float, float]],
    sessions: Sequence[str],
    horizons: Sequence[int],
    recent_days: int,
) -> SuggestionTracking:
    """``quotes`` maps (date, code) to (high, close); ``sessions`` are
    ISO trading dates in order."""
    position = {session: index for index, session in enumerate(sessions)}
    by_day: dict[str, list[_Recorded]] = {}
    for item in recorded:
        by_day.setdefault(item.report_date, []).append(item)

    returns: dict[tuple[str, int], list[float]] = {}
    target_hits: dict[int, list[bool]] = {}
    days: list[DayOutcome] = []
    for report_date, items in sorted(by_day.items()):
        start = position.get(report_date)
        day_returns: dict[tuple[str, int], list[float]] = {}
        for horizon in horizons:
            if start is None or start + horizon >= len(sessions):
                continue
            later = sessions[start + 1:start + horizon + 1]
            for item in items:
                entry = quotes.get((report_date, item.code))
                exit_ = quotes.get((later[-1], item.code))
                if entry is None or exit_ is None or entry[1] <= 0:
                    continue
                change = (exit_[1] / entry[1] - 1) * 100
                returns.setdefault((item.side, horizon), []).append(change)
                day_returns.setdefault((item.side, horizon), []).append(change)
                if item.side == BUY and item.target_price is not None:
                    peak = max(
                        (quotes[(day, item.code)][0] for day in later if (day, item.code) in quotes),
                        default=None,
                    )
                    if peak is not None:
                        target_hits.setdefault(horizon, []).append(peak >= item.target_price)
        days.append(
            DayOutcome(
                report_date=datetime.date.fromisoformat(report_date),
                buys=sum(1 for item in items if item.side == BUY),
                sells=sum(1 for item in items if item.side == SELL),
                buy_returns={h: _mean(day_returns.get((BUY, h))) for h in horizons},
                sell_returns={h: _mean(day_returns.get((SELL, h))) for h in horizons},
            )
        )

    stats = []
    for side in (BUY, SELL):
        for horizon in horizons:
            values = returns.get((side, horizon), [])
            hits = target_hits.get(horizon, []) if side == BUY else []
            stats.append(
                HorizonStats(
                    side=side,
                    sessions=horizon,
                    samples=len(values),
                    average_return=_mean(values),
                    favorable=sum(1 for v in values if (v > 0 if side == BUY else v < 0)),
                    target_samples=len(hits),
                    target_hits=sum(hits),
                )
            )
    days.reverse()
    return SuggestionTracking(horizons=stats, days=days[:recent_days], recorded_days=len(days))


def _mean(values: Sequence[float] | None) -> float | None:
    return sum(values) / len(values) if values else None
