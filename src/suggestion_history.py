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

import argparse
import csv
import datetime
import logging
import sqlite3
import sys
from collections.abc import Iterable, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from src.price_adjustment import Adjustments, load_price_adjustments, price_factor
from src.suggestions import TradeSuggestions

logger = logging.getLogger(__name__)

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
        adjustments = load_price_adjustments(connection, codes)
    return _tracking(recorded, quotes, sessions, horizons, recent_days, adjustments)


def _tracking(
    recorded: Sequence[_Recorded],
    quotes: dict[tuple[str, str], tuple[float, float]],
    sessions: Sequence[str],
    horizons: Sequence[int],
    recent_days: int,
    adjustments: Adjustments,
) -> SuggestionTracking:
    """``quotes`` maps (date, code) to (high, close); ``sessions`` are
    ISO trading dates in order. Later prices are compared as if no dividend
    or split (``adjustments``) had happened since the suggestion."""

    def since(code: str, report_date: str, day: str) -> float:
        return price_factor(
            adjustments, code, datetime.date.fromisoformat(report_date),
            datetime.date.fromisoformat(day),
        )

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
                exit_close = exit_[1] / since(item.code, report_date, later[-1])
                change = (exit_close / entry[1] - 1) * 100
                returns.setdefault((item.side, horizon), []).append(change)
                day_returns.setdefault((item.side, horizon), []).append(change)
                if item.side == BUY and item.target_price is not None:
                    peak = max(
                        (
                            quotes[(day, item.code)][0] / since(item.code, report_date, day)
                            for day in later
                            if (day, item.code) in quotes
                        ),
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


# --- backup -----------------------------------------------------------------------
# The price cache lives in GitHub's Actions cache, which drops entries unused
# for a week. Quotes can be downloaded again but the recorded suggestions
# cannot, so the daily workflow keeps them as a CSV on the ``data`` branch.

BACKUP_COLUMNS = ("report_date", "side", "code", "name", "target_price")


class BackupError(Exception):
    """The cache is missing days the backup has; overwriting would lose them."""


def _read_backup(csv_path: Path) -> list[tuple[str, str, str, str, float | None]]:
    with csv_path.open(newline="", encoding="utf-8") as file:
        return [
            (
                row["report_date"], row["side"], row["code"], row["name"],
                float(row["target_price"]) if row["target_price"] else None,
            )
            for row in csv.DictReader(file)
        ]


def import_suggestions(cache_path: Path, csv_path: Path) -> int:
    """Add backed-up days the cache lacks; days it already has are kept as
    they are. Returns the number of days added."""
    if not csv_path.is_file():
        return 0
    backup = _read_backup(csv_path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(cache_path)) as connection, connection:
        _history_table(connection)
        cached = {row[0] for row in connection.execute(
            "SELECT DISTINCT report_date FROM suggestion_history"
        )}
        missing = [row for row in backup if row[0] not in cached]
        connection.executemany(
            "INSERT INTO suggestion_history "
            "(report_date, side, code, name, target_price) VALUES (?, ?, ?, ?, ?)",
            missing,
        )
    return len({row[0] for row in missing})


def export_suggestions(cache_path: Path, csv_path: Path) -> int:
    """Write every recorded suggestion to ``csv_path``, oldest day first, and
    return the number of rows.

    Raises :class:`BackupError` instead of shrinking an existing backup: a day
    in ``csv_path`` but not in the cache means the restore did not happen.
    """
    rows: list[tuple[str, str, str, str, float | None]] = []
    if cache_path.is_file():
        with closing(sqlite3.connect(cache_path)) as connection:
            _history_table(connection)
            rows = connection.execute(
                "SELECT report_date, side, code, name, target_price FROM suggestion_history "
                "ORDER BY report_date, side, code"
            ).fetchall()
    if csv_path.is_file():
        lost = {row[0] for row in _read_backup(csv_path)} - {row[0] for row in rows}
        if lost:
            raise BackupError(f"the cache is missing backed-up days: {', '.join(sorted(lost))}")
    with csv_path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(BACKUP_COLUMNS)
        writer.writerows(("" if value is None else value for value in row) for row in rows)
    return len(rows)


def main(argv: Sequence[str] | None = None) -> int:
    from src.retriever import default_price_cache_path

    parser = argparse.ArgumentParser(
        description="Back up or restore the recorded suggestions in the price cache."
    )
    parser.add_argument("action", choices=("import", "export"))
    parser.add_argument("csv", type=Path)
    args = parser.parse_args(argv)
    cache_path = default_price_cache_path()
    if args.action == "import":
        logger.info("Restored %d day(s) from %s", import_suggestions(cache_path, args.csv), args.csv)
        return 0
    try:
        logger.info("Backed up %d row(s) to %s", export_suggestions(cache_path, args.csv), args.csv)
    except BackupError as error:
        logger.error("Backup not written: %s", error)
        return 1
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.exit(main())


def _mean(values: Sequence[float] | None) -> float | None:
    return sum(values) / len(values) if values else None
