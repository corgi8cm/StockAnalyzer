"""Price adjustment for ex-dividend days, splits and capital reductions.

On such a day a share opens at a lower (or higher) price without its holder
losing or gaining anything, but raw prices show a fall or a jump: 寶雅 went
from 720 to 79.2 on its 2026-08-10 par-value change. Indicators, signals and
backtested trades must not see those as moves.

The exchanges (TWSE for listed, TPEx for OTC stocks) publish, for every such
day, the close before it and the reference price trading restarts from. Their
ratio is the day's *factor*; prices before the day are multiplied by it
("backward adjustment"), so the latest prices stay the real ones and the
return between two adjusted prices includes the dividends.

Raw prices stay in the price cache. The published days are kept next to them
in the same file, and later runs only ask for new ones.
"""

from __future__ import annotations

import datetime
import logging
import math
import re
import sqlite3
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd
import requests

from src.clock import taipei_today
from src.retriever import KbarsData

logger = logging.getLogger(__name__)

_TWSE = "https://www.twse.com.tw/rwd/zh/"
_TPEX = "https://www.tpex.org.tw/www/zh-tw/bulletin/"
_REQUEST_HEADERS = {"User-Agent": "Mozilla/5.0"}
# The exchanges block clients that ask too often.
REQUEST_PAUSE_SECONDS = 2.0
REQUEST_ATTEMPTS = 2
# Longest period asked for at once.
_CHUNK_DAYS = 365
# Days asked for again by the next run, in case they were corrected.
_OVERLAP_DAYS = 7
# Taiwan stocks move at most 10% a day, so a larger gap that is left after
# the adjustment is probably an event the exchanges' lists do not have.
_MAX_DAILY_MOVE = 0.11

# Replaced in tests so no test touches the network.
_http_get: Callable[..., Any] = requests.get


@dataclass(frozen=True)
class Source:
    """One of the exchanges' lists and its column names."""

    key: str
    label: str
    url: str
    date: str
    code: str
    close_before: str
    reference: str
    # The number of shares changes, so volumes are adjusted too.
    changes_shares: bool = True


SOURCES = (
    Source("twse_dividend", "上市除權息", _TWSE + "exRight/TWT49U",
           "資料日期", "股票代號", "除權息前收盤價", "除權息參考價", changes_shares=False),
    # "reducation" is how the exchange spells it.
    Source("twse_reduction", "上市減資", _TWSE + "reducation/TWTAUU",
           "恢復買賣日期", "股票代號", "停止買賣前收盤價格", "恢復買賣參考價"),
    Source("twse_par_value", "上市面額變更", _TWSE + "change/TWTB8U",
           "恢復買賣日期", "股票代號", "停止買賣前收盤價格", "恢復買賣參考價"),
    Source("twse_etf_split", "上市 ETF 分割", _TWSE + "split/TWTCAU",
           "恢復買賣日期", "ETF代號", "停止買賣前收盤價格", "恢復買賣參考價"),
    Source("tpex_dividend", "上櫃除權息", _TPEX + "exDailyQ",
           "除權息日期", "代號", "除權息前收盤價", "除權息參考價", changes_shares=False),
    Source("tpex_reduction", "上櫃減資", _TPEX + "revivt",
           "恢復買賣日期", "股票代號", "最後交易日之收盤價格", "減資恢復買賣開始日參考價格"),
    Source("tpex_par_value", "上櫃面額變更", _TPEX + "pvChgRslt",
           "恢復買賣日期", "證券代號", "最後交易日之收盤價格", "恢復買賣開始參考價"),
    Source("tpex_etf_split", "上櫃 ETF 分割", _TPEX + "etfSplitRslt",
           "恢復買賣日期", "證券代號", "最後交易日之收盤價格", "恢復買賣開始參考價"),
)
_SOURCES_BY_KEY = {source.key: source for source in SOURCES}


@dataclass(frozen=True)
class Adjustment:
    """Prices before ``ex_date`` are multiplied by ``factor``."""

    code: str
    ex_date: datetime.date
    factor: float
    source: str

    @property
    def label(self) -> str:
        return _SOURCES_BY_KEY[self.source].label

    @property
    def changes_shares(self) -> bool:
        return _SOURCES_BY_KEY[self.source].changes_shares


Adjustments = Mapping[str, Sequence[Adjustment]]


def price_factor(
    adjustments: Adjustments, code: str, after: datetime.date, until: datetime.date
) -> float:
    """What a price of ``code`` on ``after`` is multiplied by to compare it
    with a price on ``until``."""
    return math.prod(
        item.factor for item in adjustments.get(code, ()) if after < item.ex_date <= until
    )


# --- the exchanges' lists -----------------------------------------------------------

def _roc_date(text: object) -> datetime.date:
    """``115年07月01日``, ``115/07/01`` or ``1150701`` as a date."""
    match = re.fullmatch(r"\s*(\d{2,3})\D?(\d{2})\D?(\d{2})\D?\s*", str(text))
    if match is None:
        raise ValueError(f"unexpected date {text!r}")
    year, month, day = map(int, match.groups())
    return datetime.date(year + 1911, month, day)


def _price(text: object) -> float | None:
    try:
        value = float(str(text).replace(",", ""))
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def parse_adjustments(source: Source, payload: Mapping[str, Any]) -> list[Adjustment]:
    """The adjustments in one reply; days with an unchanged price are left out.

    Raises:
        ValueError: If the reply is an error or has unexpected columns.
    """
    status = str(payload.get("stat", ""))
    if "沒有符合條件" in status:
        return []
    if status.lower() != "ok":
        raise ValueError(f"unexpected status {status!r}")
    table = payload["tables"][0] if "tables" in payload else payload
    rows = table.get("data") or []
    if not rows:
        return []
    fields = list(table.get("fields") or [])
    columns = (source.date, source.code, source.close_before, source.reference)
    missing = [column for column in columns if column not in fields]
    if missing:
        raise ValueError(f"missing columns {missing}")
    positions = [fields.index(column) for column in columns]
    adjustments = []
    for row in rows:
        ex_date, code, close_before, reference = (row[position] for position in positions)
        before, after = _price(close_before), _price(reference)
        if before is None or after is None or before == after:
            continue
        adjustments.append(
            Adjustment(str(code).strip(), _roc_date(ex_date), after / before, source.key)
        )
    return adjustments


def _fetch(source: Source, start: datetime.date, end: datetime.date) -> list[Adjustment]:
    """``source``'s adjustments between two dates, both included."""
    date_format = "%Y%m%d" if source.url.startswith(_TWSE) else "%Y/%m/%d"
    adjustments: list[Adjustment] = []
    while start <= end:
        last = min(end, start + datetime.timedelta(days=_CHUNK_DAYS - 1))
        params = {
            "startDate": start.strftime(date_format),
            "endDate": last.strftime(date_format),
            "response": "json",
        }
        for attempt in range(1, REQUEST_ATTEMPTS + 1):
            try:
                response = _http_get(
                    source.url, params=params, headers=_REQUEST_HEADERS, timeout=30
                )
                response.raise_for_status()
                adjustments += parse_adjustments(source, response.json())
                break
            except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
                if attempt == REQUEST_ATTEMPTS:
                    raise
            finally:
                time.sleep(REQUEST_PAUSE_SECONDS)
        start = last + datetime.timedelta(days=1)
    return adjustments


# --- cache --------------------------------------------------------------------------

def _tables(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS price_adjustments (
            source TEXT NOT NULL,
            code TEXT NOT NULL,
            ex_date TEXT NOT NULL,
            factor REAL NOT NULL,
            PRIMARY KEY (source, code, ex_date)
        )
        """
    )
    # The period each list has been read for.
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS price_adjustment_periods (
            source TEXT PRIMARY KEY,
            first_date TEXT NOT NULL,
            last_date TEXT NOT NULL
        )
        """
    )


def _missing_period(
    known: tuple[datetime.date, datetime.date] | None,
    start: datetime.date,
    end: datetime.date,
) -> tuple[datetime.date, datetime.date] | None:
    """The period to ask for so that ``start`` to ``end`` is known, joined to
    what is known already; ``None`` when nothing is missing."""
    if known is None:
        return start, end
    first, last = known
    if start < first:
        return start, max(end, last)
    if end <= last:
        return None
    return max(first, last - datetime.timedelta(days=_OVERLAP_DAYS)), end


def update_price_adjustments(
    cache_path: Path, start: datetime.date, end: datetime.date
) -> list[str]:
    """Read the days from ``start`` to ``end`` that the cache lacks from the
    exchanges. Returns the labels of the lists that could not be read; what
    the cache already has of them is kept."""
    end = min(end, taipei_today())
    failed: list[str] = []
    with closing(sqlite3.connect(cache_path)) as connection:
        with connection:
            _tables(connection)
        periods = {
            source: (datetime.date.fromisoformat(first), datetime.date.fromisoformat(last))
            for source, first, last in connection.execute(
                "SELECT source, first_date, last_date FROM price_adjustment_periods"
            )
        }
        for source in SOURCES:
            known = periods.get(source.key)
            period = _missing_period(known, start, end)
            if period is None:
                continue
            try:
                adjustments = _fetch(source, *period)
            except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
                logger.warning("無法取得%s資料：%s", source.label, exc)
                failed.append(source.label)
                continue
            first = min(period[0], known[0]) if known else period[0]
            with connection:
                connection.execute(
                    "DELETE FROM price_adjustments WHERE source = ? AND ex_date BETWEEN ? AND ?",
                    (source.key, period[0].isoformat(), period[1].isoformat()),
                )
                connection.executemany(
                    "INSERT OR REPLACE INTO price_adjustments (source, code, ex_date, factor) "
                    "VALUES (?, ?, ?, ?)",
                    [
                        (item.source, item.code, item.ex_date.isoformat(), item.factor)
                        for item in adjustments
                    ],
                )
                connection.execute(
                    "INSERT OR REPLACE INTO price_adjustment_periods "
                    "(source, first_date, last_date) VALUES (?, ?, ?)",
                    (source.key, first.isoformat(), period[1].isoformat()),
                )
    return failed


def load_price_adjustments(
    connection: sqlite3.Connection, codes: Iterable[str] | None = None
) -> dict[str, list[Adjustment]]:
    """The cached adjustments by stock, oldest first; empty without any."""
    if connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'price_adjustments'"
    ).fetchone() is None:
        return {}
    wanted = None if codes is None else set(codes)
    adjustments: dict[str, list[Adjustment]] = {}
    for source, code, ex_date, factor in connection.execute(
        "SELECT source, code, ex_date, factor FROM price_adjustments ORDER BY ex_date, source"
    ):
        if source in _SOURCES_BY_KEY and (wanted is None or code in wanted):
            adjustments.setdefault(code, []).append(
                Adjustment(code, datetime.date.fromisoformat(ex_date), factor, source)
            )
    return adjustments


# --- applying -----------------------------------------------------------------------

def adjust_kbars(
    kbars: KbarsData, adjustments: Sequence[Adjustment], end: datetime.date
) -> KbarsData:
    """``kbars`` with the prices before each adjustment up to ``end`` made
    comparable with the prices after it (and volumes, when the number of
    shares changed)."""
    applied = [item for item in adjustments if item.ex_date <= end]
    if not applied or not kbars.ts:
        return kbars
    dates = [timestamp.date() for timestamp in pd.to_datetime(kbars.ts, unit="ns")]
    prices = [
        math.prod(item.factor for item in applied if day < item.ex_date) for day in dates
    ]
    shares = [
        math.prod(item.factor for item in applied if item.changes_shares and day < item.ex_date)
        for day in dates
    ]

    def scaled(values: list[float]) -> list[float]:
        # Untouched prices stay exactly as traded.
        return [
            value if factor == 1 else round(value * factor, 4)
            for value, factor in zip(values, prices)
        ]

    return KbarsData(
        Close=scaled(kbars.Close),
        Volume=[
            volume if factor == 1 else round(volume / factor)
            for volume, factor in zip(kbars.Volume, shares)
        ],
        ts=kbars.ts,
        Open=scaled(kbars.Open),
        High=scaled(kbars.High),
        Low=scaled(kbars.Low),
    )


def unexplained_gaps(code: str, kbars: KbarsData) -> list[datetime.date]:
    """Sessions whose open is further from the previous close than the daily
    limit allows. ETFs (codes starting with ``00``) can have wider limits."""
    if code.startswith("00"):
        return []
    dates = pd.to_datetime(kbars.ts, unit="ns")
    return [
        dates[index].date()
        for index in range(1, min(len(kbars.Open), len(kbars.Close)))
        if kbars.Close[index - 1] > 0
        and abs(kbars.Open[index] / kbars.Close[index - 1] - 1) > _MAX_DAILY_MOVE
    ]


@dataclass(frozen=True)
class AdjustedPrices:
    kbars: dict[str, KbarsData]
    applied: list[Adjustment]
    # Labels of the lists that could not be brought up to date.
    failed: list[str]


def adjust_prices(
    kbars_by_code: Mapping[str, KbarsData], cache_path: Path, end: datetime.date
) -> AdjustedPrices:
    """Adjust every stock's bars up to ``end``, reading new adjustments first."""
    starts = [min(kbars.ts) for kbars in kbars_by_code.values() if kbars.ts]
    if not starts:
        return AdjustedPrices(dict(kbars_by_code), [], [])
    start = pd.Timestamp(min(starts), unit="ns").date()
    failed = update_price_adjustments(cache_path, start, end)
    with closing(sqlite3.connect(cache_path)) as connection:
        adjustments = load_price_adjustments(connection, kbars_by_code)
    adjusted = {
        code: adjust_kbars(kbars, adjustments.get(code, ()), end)
        for code, kbars in kbars_by_code.items()
    }
    for code, kbars in adjusted.items():
        gaps = unexplained_gaps(code, kbars)
        if gaps:
            logger.warning(
                "%s 在 %s 的開盤價與前一日收盤價相差超過漲跌幅限制，"
                "可能有未還原的分割或減資（新上市股票除外）",
                code,
                "、".join(day.isoformat() for day in gaps),
            )
    applied = [
        item
        for code in kbars_by_code
        for item in adjustments.get(code, ())
        if start < item.ex_date <= end
    ]
    logger.info("已還原 %s 檔股票的 %s 次除權息、分割與減資",
                len({item.code for item in applied}), len(applied))
    return AdjustedPrices(adjusted, applied, failed)


# --- the stock-data workbook ---------------------------------------------------------

ADJUSTMENT_COLUMNS = ["股票代號", "股票名稱", "日期", "類型", "還原係數"]
_FAILED_FACTOR = "無法取得"


def adjustment_sheet(prices: AdjustedPrices, names: Mapping[str, str]) -> pd.DataFrame:
    """The applied adjustments, after one row per list that failed."""
    return pd.DataFrame(
        [["", "", "", label, _FAILED_FACTOR] for label in prices.failed]
        + [
            [item.code, names.get(item.code, ""), item.ex_date.isoformat(), item.label,
             round(item.factor, 6)]
            for item in prices.applied
        ],
        columns=ADJUSTMENT_COLUMNS,
    )


def describe_adjustments(sheet: pd.DataFrame | None) -> str:
    """What a report says about its prices, from the workbook's sheet
    (``None`` in workbooks written before prices were adjusted)."""
    if sheet is None or not {"類型", "還原係數"} <= set(sheet.columns):
        return "股價未還原除權息與分割，除權息日與分割日的價格落差會被當成漲跌。"
    failed = sheet.loc[sheet["還原係數"].eq(_FAILED_FACTOR), "類型"].astype(str).tolist()
    note = (
        "股價與成交價已還原除權息、分割與減資：最近的價格就是實際價格，"
        "較早的價格已依參考價換算，會和當時的成交價不同，報酬也因此包含股利。"
    )
    if failed:
        note += f"這次無法更新{'、'.join(failed)}資料，近期的除權息或分割可能沒有還原。"
    return note
