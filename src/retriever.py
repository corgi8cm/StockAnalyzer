from __future__ import annotations

import datetime
import logging
import math
import re
import sqlite3
import time
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, cast

import pandas as pd
import shioaji as sj

from src.api import stock_contract
from src.clock import taipei_now
from src.constants import SHEET_CLOSE_PRICES, STOCK_DATA_FILENAME_SUFFIX
from src.data_processor import DateCalculator, normalize_stock_code
from src.paths import data_dir

logger = logging.getLogger(__name__)


def default_price_cache_path() -> Path:
    """The close-price and daily-quote cache in the working folder."""
    return data_dir() / Retriever.CLOSE_CACHE_FILENAME


@dataclass
class KbarsData:
    Close: List[float]
    Volume: List[float]
    ts: List[float]
    Open: List[float] = field(default_factory=list)
    High: List[float] = field(default_factory=list)
    Low: List[float] = field(default_factory=list)


class Retriever:
    """A class to retrieve stock data using Shioaji API (Facade Pattern)."""

    KBAR_DAYS_LIMIT = 20  # Maximum number of workdays per API call
    CLOSE_CACHE_FILENAME = ".stock_close_cache.sqlite3"
    # Closes of the current session are not final until after-hours trading ends.
    SESSION_FINAL_TIME = datetime.time(14, 30)
    # daily_quotes can stay empty for a while after the close, which looks the
    # same as a holiday. Empty days this recent are requested again.
    DAILY_QUOTES_RECHECK_EMPTY_DAYS = 14
    # Below this share of requested weekdays served by daily_quotes, assume the
    # API cannot reach that far back and fall back to 1-minute kbars.
    DAILY_QUOTES_MIN_COVERAGE = 0.5
    # A whole-market daily_quotes reply can take several seconds; Shioaji
    # 1.3's default timeout is only 5 s.
    DAILY_QUOTES_TIMEOUT_MS = 30_000
    DAILY_QUOTES_ATTEMPTS = 2
    # Sessions are requested newest first; this many failures in a row means
    # older dates are out of the API's reach, so stop asking.
    DAILY_QUOTES_MAX_CONSECUTIVE_FAILURES = 10
    # Progress is logged, and the daily traffic budget checked, this often.
    DAILY_QUOTES_PROGRESS_EVERY = 10
    # Stop downloading below this much Shioaji traffic left for the day so the
    # account is not locked out; the cache lets the next run continue.
    DAILY_QUOTES_MIN_REMAINING_BYTES = 50 * 1024 * 1024

    def __init__(
        self,
        api: sj.Shioaji,
        price_cache_path: Optional[Path] = None,
    ):
        """Initialize Retriever with Shioaji API.

        Parameters
        ----------
        api : sj.Shioaji
            Shioaji API instance.
        price_cache_path : Optional[Path]
            Location for the persistent cache of first-seen daily close prices
            (default: in the working folder).
        """
        self.api = api
        self.price_cache_path = price_cache_path or default_price_cache_path()

    def get_stock(self, code: str) -> sj.Stock | None:
        """Return the stock contract for a given stock code.

        Parameters
        ----------
        code : str
            Stock code.

        Returns
        -------
        Stock | None
            Stock contract object, or ``None`` when Shioaji has no such stock.
        """
        return stock_contract(self.api, code)

    def get_close_series_map(self, kbars: Dict[str, KbarsData]) -> Dict[str, pd.Series]:
        """Return the close price series map for all stocks."""
        return self._get_series_map(kbars, "Close")

    def get_volume_series_map(self, kbars: Dict[str, KbarsData]) -> Dict[str, pd.Series]:
        return self._get_series_map(kbars, "Volume")

    def get_open_series_map(
        self, kbars: Dict[str, KbarsData]
    ) -> Dict[str, pd.Series]:
        return self._get_series_map(kbars, "Open")

    def get_high_series_map(
        self, kbars: Dict[str, KbarsData]
    ) -> Dict[str, pd.Series]:
        return self._get_series_map(kbars, "High")

    def get_low_series_map(
        self, kbars: Dict[str, KbarsData]
    ) -> Dict[str, pd.Series]:
        return self._get_series_map(kbars, "Low")

    @staticmethod
    def _get_series_map(
        kbars_by_code: Dict[str, KbarsData],
        attribute: str,
    ) -> Dict[str, pd.Series]:
        series_map: Dict[str, pd.Series] = {}
        for code_str, kbars in kbars_by_code.items():
            values = getattr(kbars, attribute)
            if not values and not kbars.ts:
                series_map[code_str] = pd.Series(dtype=float)
                continue
            if len(values) != len(kbars.ts):
                raise ValueError(
                    f"{attribute} and timestamp counts do not match for {code_str}."
                )
            dates = pd.to_datetime(kbars.ts, unit="ns").strftime("%Y%m%d")
            series_map[code_str] = pd.Series(
                data=values, index=dates
            ).sort_index()
        return series_map

    def get_daily_kbars_map(
        self,
        codes: Sequence[str],
        end_dt: datetime.date,
        n: int,
    ) -> Optional[Dict[str, KbarsData]]:
        """Fetch daily OHLCV for ``codes`` with one ``daily_quotes`` call per session.

        One request returns every stock for that date, so this needs about
        ``n`` calls instead of several 1-minute kbar requests per stock. Rows
        whose date differs from the requested session are ignored.

        Completed sessions (every stock, and also dates without data such as
        holidays) are cached in ``price_cache_path``, so later runs only
        request dates they have not seen. Recent dates without data are
        requested again (see ``DAILY_QUOTES_RECHECK_EMPTY_DAYS``). Missing
        sessions are requested newest first and requesting stops after
        ``DAILY_QUOTES_MAX_CONSECUTIVE_FAILURES`` failures in a row.

        Returns ``None`` when fewer than ``DAILY_QUOTES_MIN_COVERAGE`` of the
        requested weekdays are served, so the caller can fall back to
        :meth:`get_kbars`. Stocks without any quote are omitted.
        """
        wanted = set(codes)
        sessions = sorted(DateCalculator.get_workdays(end_dt, n))
        known, served, rows = self._load_cached_daily_quotes(sessions, wanted)
        missing = [session for session in reversed(sessions) if session not in known]
        logger.info(
            "daily_quotes: %s of %s sessions cached; requesting %s",
            len(sessions) - len(missing),
            len(sessions),
            len(missing),
        )

        started = time.monotonic()
        failures = 0
        for index, session in enumerate(missing, start=1):
            quotes = self._request_daily_quotes(session)
            if quotes is None:
                failures += 1
                if failures >= self.DAILY_QUOTES_MAX_CONSECUTIVE_FAILURES:
                    logger.warning(
                        "daily_quotes failed %s times in a row; not requesting "
                        "sessions before %s",
                        failures,
                        session,
                    )
                    break
                continue
            failures = 0
            session_rows = self._daily_quote_rows(quotes, session)
            if session_rows:
                served.add(session)
            for row in session_rows:
                if row[0] in wanted:
                    rows[row[0]].append((session, *row[1:]))
            if self._is_cacheable_session(session, bool(session_rows)):
                self._store_daily_quotes(session, session_rows)
            if index % self.DAILY_QUOTES_PROGRESS_EVERY == 0:
                remaining = self._remaining_usage_bytes()
                logger.info(
                    "daily_quotes progress: %s/%s sessions (%.0f s, %s MB traffic left)",
                    index,
                    len(missing),
                    time.monotonic() - started,
                    "?" if remaining is None else f"{remaining / 1024 / 1024:.1f}",
                )
                if remaining is not None and remaining < self.DAILY_QUOTES_MIN_REMAINING_BYTES:
                    logger.warning(
                        "Stopping daily_quotes with %.1f MB of Shioaji traffic left; "
                        "cached sessions are kept and the rest will be fetched next run.",
                        remaining / 1024 / 1024,
                    )
                    break

        if len(served) < len(sessions) * self.DAILY_QUOTES_MIN_COVERAGE:
            logger.warning(
                "daily_quotes served %s of %s requested weekdays; "
                "falling back to 1-minute kbars.",
                len(served),
                len(sessions),
            )
            return None

        kbars_by_code: Dict[str, KbarsData] = {}
        for code in codes:
            stock_rows = sorted(rows.get(code, []))
            if not stock_rows:
                logger.warning("No daily quotes found for %s; skipping series.", code)
                continue
            kbars = KbarsData(
                ts=[pd.Timestamp(row[0]).value for row in stock_rows],
                Open=[row[1] for row in stock_rows],
                High=[row[2] for row in stock_rows],
                Low=[row[3] for row in stock_rows],
                Close=[row[4] for row in stock_rows],
                Volume=[row[5] for row in stock_rows],
            )
            if stock_rows[-1][0] != end_dt:
                logger.warning(
                    f"{code}: latest data point is {stock_rows[-1][0]}, expected {end_dt}"
                )
            kbars_by_code[code] = self._preserve_first_seen_closes(code, kbars)
        return kbars_by_code

    def _request_daily_quotes(self, session: datetime.date) -> object | None:
        """Call ``daily_quotes`` with retries; ``None`` if every attempt fails."""
        for attempt in range(1, self.DAILY_QUOTES_ATTEMPTS + 1):
            try:
                return self.api.daily_quotes(
                    date=session, timeout=self.DAILY_QUOTES_TIMEOUT_MS
                )
            except Exception as exc:  # noqa: BLE001 - any API failure means "no data"
                logger.warning(
                    "daily_quotes failed for %s (attempt %s/%s): %s",
                    session,
                    attempt,
                    self.DAILY_QUOTES_ATTEMPTS,
                    exc,
                )
            finally:
                time.sleep(0.1)  # To avoid hitting API rate limits
        return None

    @staticmethod
    def _daily_quote_rows(
        quotes: object, session: datetime.date
    ) -> List[tuple[str, float, float, float, float, float]]:
        """``(code, open, high, low, close, volume)`` rows dated ``session``.

        Stocks without a complete quote that day (e.g. no trades, reported as
        NaN/None prices) are skipped.
        """
        rows: List[tuple[str, float, float, float, float, float]] = []
        for index, code in enumerate(getattr(quotes, "Code", None) or []):
            if pd.Timestamp(quotes.Date[index]).date() != session:  # type: ignore[attr-defined]
                continue
            try:
                values = tuple(
                    float(getattr(quotes, field)[index])
                    for field in ("Open", "High", "Low", "Close", "Volume")
                )
            except (TypeError, ValueError):
                continue
            if not all(math.isfinite(value) for value in values):
                continue
            if min(values[:4]) <= 0 or values[4] < 0:
                continue
            open_, high, low, close, volume = values
            rows.append((str(code).strip(), open_, high, low, close, volume))
        return rows

    def _remaining_usage_bytes(self) -> int | None:
        """Remaining Shioaji traffic for today, or ``None`` if unavailable."""
        try:
            return int(self.api.usage().remaining_bytes)
        except Exception:  # noqa: BLE001 - usage is advisory only
            return None

    def _daily_quotes_connection(self) -> sqlite3.Connection:
        self.price_cache_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.price_cache_path)
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS daily_quote_sessions (
                trade_date TEXT PRIMARY KEY,
                row_count INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS daily_quotes (
                trade_date TEXT NOT NULL,
                code TEXT NOT NULL,
                open REAL NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                close REAL NOT NULL,
                volume REAL NOT NULL,
                PRIMARY KEY (trade_date, code)
            )
            """
        )
        return connection

    def _load_cached_daily_quotes(
        self,
        sessions: List[datetime.date],
        wanted: set[str],
    ) -> tuple[
        set[datetime.date],
        set[datetime.date],
        Dict[str, List[tuple[datetime.date, float, float, float, float, float]]],
    ]:
        """Cached ``(known sessions, sessions with data, rows by code)``."""
        rows: Dict[str, List[tuple[datetime.date, float, float, float, float, float]]] = {
            code: [] for code in wanted
        }
        if not sessions:
            return set(), set(), rows
        first, last = sessions[0].isoformat(), sessions[-1].isoformat()
        session_set = set(sessions)
        with closing(self._daily_quotes_connection()) as connection, connection:
            counts = {
                datetime.date.fromisoformat(trade_date): row_count
                for trade_date, row_count in connection.execute(
                    "SELECT trade_date, row_count FROM daily_quote_sessions "
                    "WHERE trade_date BETWEEN ? AND ?",
                    (first, last),
                )
            }
            quotes = connection.execute(
                "SELECT trade_date, code, open, high, low, close, volume "
                "FROM daily_quotes WHERE trade_date BETWEEN ? AND ?",
                (first, last),
            ).fetchall()
        recheck_from = self._current_time().date() - datetime.timedelta(
            days=self.DAILY_QUOTES_RECHECK_EMPTY_DAYS
        )
        known = {
            session
            for session, row_count in counts.items()
            if session in session_set and (row_count > 0 or session < recheck_from)
        }
        served = {session for session in known if counts[session] > 0}
        for trade_date, code, *values in quotes:
            session = datetime.date.fromisoformat(trade_date)
            if code in wanted and session in served:
                rows[code].append((session, *values))
        return known, served, rows

    def _store_daily_quotes(
        self,
        session: datetime.date,
        rows: List[tuple[str, float, float, float, float, float]],
    ) -> None:
        trade_date = session.isoformat()
        with closing(self._daily_quotes_connection()) as connection, connection:
            connection.executemany(
                "INSERT OR REPLACE INTO daily_quotes "
                "(trade_date, code, open, high, low, close, volume) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(trade_date, *row) for row in rows],
            )
            connection.execute(
                "INSERT OR REPLACE INTO daily_quote_sessions (trade_date, row_count) "
                "VALUES (?, ?)",
                (trade_date, len(rows)),
            )

    def get_kbars(
        self,
        code: str,
        end_dt: datetime.date,
        n: int
    ) -> Optional[KbarsData]:
        """Update the kbars data for a given stock code and date range.

        Parameters
        ----------
        code : str
            Stock code.
        end_dt : datetime.date
            End date for data retrieval.
        n : int
            Number of workdays to retrieve.

        Returns
        -------
        Optional[KbarsData]
            Kbars data if update is successful, None otherwise.
        """
        stocks = self.get_stock(code)
        if stocks is None:
            logger.error(f"Stock contract for {code} not found")
            return None

        kbars_list = []

        if n > self.KBAR_DAYS_LIMIT:
            logger.warning(
                f"Requested {n} workdays, which exceeds the limit of {self.KBAR_DAYS_LIMIT}. "
                f"Retrieving data in chunks."
            )
            current_end = end_dt
            remaining_days = n

            while remaining_days > 0:
                chunk_size = min(remaining_days, self.KBAR_DAYS_LIMIT)
                current_start = DateCalculator.get_workdays_before(current_end, chunk_size)

                kbars_chunk = self.retrieve_kbars(stocks, current_start, current_end)
                if kbars_chunk is None or len(kbars_chunk.Close) == 0:
                    logger.warning(f"Failed to retrieve kbars chunk for {code} from {current_start} to {current_end}")
                    return None

                kbars_list.append(kbars_chunk)
                remaining_days -= chunk_size
                current_end = DateCalculator.get_workdays_before(current_start, 1)

            kbars_list = kbars_list[::-1]

            combined_kbars = KbarsData(
                Close=[item for chunk in kbars_list for item in chunk.Close],
                Volume=[item for chunk in kbars_list for item in chunk.Volume],
                ts=[item for chunk in kbars_list for item in chunk.ts],
                Open=[item for chunk in kbars_list for item in chunk.Open],
                High=[item for chunk in kbars_list for item in chunk.High],
                Low=[item for chunk in kbars_list for item in chunk.Low],
            )
            kbars = combined_kbars
        else:
            start_dt = DateCalculator.get_workdays_before(end_dt, n)
            kbars = self.retrieve_kbars(stocks, start_dt, end_dt)

        if kbars is None or len(kbars.Close) == 0:
            logger.error(f"No kbar data found for {code} up to {end_dt} (requested {n} days)")
            return None

        kbars = self._aggregate_daily(code, kbars)
        latest_date = pd.Timestamp(kbars.ts[-1], unit="ns").strftime("%Y-%m-%d")
        if latest_date != str(end_dt):
            logger.warning(
                f"{code}: latest data point is {latest_date}, expected {end_dt}"
            )

        return self._preserve_first_seen_closes(code, kbars)

    @staticmethod
    def _aggregate_daily(code: str, kbars: KbarsData) -> KbarsData:
        """Collapse Shioaji's 1-minute kbars into one OHLCV bar per session.

        Open is the first bar's open, High/Low the session extremes, Close the
        last bar's close, Volume the session total, and ts the last bar's time.
        Optional OHLC fields left empty stay empty.
        """
        series = {"Close": kbars.Close, "Volume": kbars.Volume}
        for attribute in ("Open", "High", "Low"):
            if getattr(kbars, attribute):
                series[attribute] = getattr(kbars, attribute)
        for attribute, values in series.items():
            if len(values) != len(kbars.ts):
                raise ValueError(
                    f"{attribute} and timestamp counts do not match for {code}: "
                    f"{len(values)} values, {len(kbars.ts)} timestamps"
                )

        frame = pd.DataFrame({"ts": kbars.ts, **series}).sort_values(
            "ts", kind="stable"
        )
        frame["session"] = pd.to_datetime(frame["ts"], unit="ns").dt.normalize()
        aggregations = {
            "ts": "last",
            "Close": "last",
            "Volume": "sum",
            "Open": "first",
            "High": "max",
            "Low": "min",
        }
        daily = frame.groupby("session", sort=True).agg(
            {
                column: function
                for column, function in aggregations.items()
                if column in frame.columns
            }
        )
        return KbarsData(
            Close=daily["Close"].tolist(),
            Volume=daily["Volume"].tolist(),
            ts=daily["ts"].tolist(),
            Open=daily["Open"].tolist() if "Open" in daily else [],
            High=daily["High"].tolist() if "High" in daily else [],
            Low=daily["Low"].tolist() if "Low" in daily else [],
        )

    @staticmethod
    def _current_time() -> datetime.datetime:
        """Naive Taiwan time, whatever the machine's zone (GitHub runners use UTC)."""
        return taipei_now()

    def _is_final_session(self, trade_date: str) -> bool:
        """Return whether a ``YYYYMMDD`` session's close can no longer change."""
        now = self._current_time()
        today = now.strftime("%Y%m%d")
        return trade_date < today or (
            trade_date == today and now.time() >= self.SESSION_FINAL_TIME
        )

    def _is_cacheable_session(self, session: datetime.date, has_rows: bool) -> bool:
        """Whether a ``daily_quotes`` reply for ``session`` can be cached.

        The current day's reply can stay empty for a while after
        :attr:`SESSION_FINAL_TIME`, so only an earlier day's empty reply is a
        holiday.
        """
        if has_rows:
            return self._is_final_session(session.strftime("%Y%m%d"))
        return session < self._current_time().date()

    def _seed_close_cache_from_reports(
        self, connection: sqlite3.Connection
    ) -> None:
        seeded = connection.execute(
            "SELECT 1 FROM cache_metadata WHERE key = ?",
            ("legacy_reports_seeded",),
        ).fetchone()
        if seeded:
            return

        report_pattern = re.compile(
            rf"\d{{4}}-\d{{2}}-\d{{2}}{re.escape(STOCK_DATA_FILENAME_SUFFIX)}"
        )
        report_paths = sorted(
            path
            for path in self.price_cache_path.parent.glob(
                f"*{STOCK_DATA_FILENAME_SUFFIX}"
            )
            if report_pattern.fullmatch(path.name)
        )
        for report_path in report_paths:
            report = pd.read_excel(report_path, sheet_name=SHEET_CLOSE_PRICES)
            date_columns = []
            for column in report.columns:
                parsed_date = DateCalculator.parse_date(str(column))
                if parsed_date is not None:
                    date_columns.append(
                        (column, parsed_date.strftime("%Y%m%d"))
                    )
            if "code" not in report.columns or not date_columns:
                logger.warning(
                    "Skipping legacy close-price report with unexpected columns: %s",
                    report_path,
                )
                continue

            codes = [normalize_stock_code(code) for code in report["code"].tolist()]
            closes = report[[column for column, _ in date_columns]].set_axis(
                [trade_date for _, trade_date in date_columns], axis=1
            )
            closes = closes.set_axis(pd.Index(codes), axis=0)
            closes = closes[closes.index.notna()]
            # Row by row, as the report lists them, skipping blank cells.
            stacked = cast(pd.Series, closes.stack(future_stack=True)).dropna()
            rows = [
                (code, trade_date, float(value))
                for code, trade_date, value in zip(
                    stacked.index.get_level_values(0),
                    stacked.index.get_level_values(1),
                    stacked.tolist(),
                )
            ]
            connection.executemany(
                """
                INSERT OR IGNORE INTO close_prices (code, trade_date, close)
                VALUES (?, ?, ?)
                """,
                rows,
            )

        connection.execute(
            "INSERT INTO cache_metadata (key, value) VALUES (?, ?)",
            ("legacy_reports_seeded", "1"),
        )

    def _preserve_first_seen_closes(
        self, code: str, kbars: KbarsData
    ) -> KbarsData:
        if len(kbars.Close) != len(kbars.ts):
            raise ValueError(
                f"Close and timestamp counts do not match for {code}: "
                f"{len(kbars.Close)} closes, {len(kbars.ts)} timestamps"
            )

        dates = pd.to_datetime(kbars.ts, unit="ns").strftime("%Y%m%d")
        latest_close_by_date = {
            trade_date: float(close)
            for trade_date, close in zip(dates, kbars.Close)
        }
        self.price_cache_path.parent.mkdir(parents=True, exist_ok=True)

        with closing(sqlite3.connect(self.price_cache_path)) as connection:
            with connection:
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS close_prices (
                        code TEXT NOT NULL,
                        trade_date TEXT NOT NULL,
                        close REAL NOT NULL,
                        PRIMARY KEY (code, trade_date)
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS cache_metadata (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    )
                    """
                )
                self._seed_close_cache_from_reports(connection)
                connection.executemany(
                    """
                    INSERT OR IGNORE INTO close_prices (code, trade_date, close)
                    VALUES (?, ?, ?)
                    """,
                    [
                        (code, trade_date, close)
                        for trade_date, close in latest_close_by_date.items()
                        if self._is_final_session(trade_date)
                    ],
                )
                cached_rows = connection.execute(
                    """
                    SELECT trade_date, close
                    FROM close_prices
                    WHERE code = ? AND trade_date BETWEEN ? AND ?
                    """,
                    (code, min(dates), max(dates)),
                ).fetchall()

        cached_close_by_date = {
            trade_date: close for trade_date, close in cached_rows
        }
        return KbarsData(
            Close=[
                cached_close_by_date.get(
                    trade_date, latest_close_by_date[trade_date]
                )
                for trade_date in dates
            ],
            Volume=kbars.Volume,
            ts=kbars.ts,
            Open=kbars.Open,
            High=kbars.High,
            Low=kbars.Low,
        )

    def retrieve_kbars(
        self, stocks: sj.Stock, start: datetime.date, end: datetime.date
    ) -> KbarsData:
        """Return the kbars data for a given stock code and date range.

        Parameters
        ----------
        stocks : sj.Stock
            Stock contract.
        start : datetime.date
            Start date.
        end : datetime.date
            End date.

        Returns
        -------
        KbarsData
            Kbars data.
        """
        kbars = self.api.kbars(
            stocks,
            start=start.strftime("%Y-%m-%d"),
            end=end.strftime("%Y-%m-%d")
        )
        time.sleep(0.1)  # To avoid hitting API rate limits
        return KbarsData(
            Open=kbars.Open,
            High=kbars.High,
            Low=kbars.Low,
            Close=kbars.Close,
            Volume=kbars.Volume,
            ts=kbars.ts
        )
