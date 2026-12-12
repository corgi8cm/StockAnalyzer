"""The three financial statements of every listed and OTC company.

The Market Observation Post System (公開資訊觀測站) has one summary page per
statement, market and quarter; its tables have the same columns as the CSV
files it lets people download by hand. Only the market, year and quarter are
sent.
"""

from __future__ import annotations

import datetime
import html
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pandas as pd
import requests

from src.clock import taipei_today

logger = logging.getLogger(__name__)

_URL = "https://mopsov.twse.com.tw/mops/web/"
_REQUEST_HEADERS = {"User-Agent": "Mozilla/5.0"}
# The site blocks clients that ask too often.
REQUEST_PAUSE_SECONDS = 4.0
REQUEST_ATTEMPTS = 3

CODE = "公司代號"
MARKETS = {"sii": "上市", "otc": "上櫃"}
# Statement -> (page, a column only the tables of general industries have).
# Banks, insurers and brokers file other columns and are left out, as they
# are in the CSV files of general industries.
INCOME, BALANCE, CASH = "損益表", "資產負債表", "現金流量表"
_PAGES = {
    INCOME: ("ajax_t163sb04", "營業毛利（毛損）"),
    BALANCE: ("ajax_t163sb05", "歸屬於母公司業主之權益合計"),
    CASH: ("ajax_t163sb20", "營業活動之淨現金流入（流出）"),
}
# (month, day) by which general industries must file, and the quarter filed.
_DEADLINES = (((11, 14), 0, 3), ((8, 14), 0, 2), ((5, 15), 0, 1), ((3, 31), -1, 4))
# A deadline on a weekend moves to the next working day.
_DEADLINE_SLACK = datetime.timedelta(days=3)

# Replaced in tests so no test touches the network.
_http_post: Callable[..., Any] = requests.post


@dataclass(frozen=True)
class Quarter:
    year: int
    season: int

    @property
    def label(self) -> str:
        """e.g. ``115Q3`` (ROC year)."""
        return f"{self.year - 1911}Q{self.season}"


@dataclass(frozen=True)
class Statements:
    """One quarter's statements; ``markets`` is each company's market."""

    quarter: Quarter
    income: pd.DataFrame
    balance: pd.DataFrame
    cash: pd.DataFrame
    markets: dict[str, str]


def latest_quarter(today: datetime.date) -> Quarter:
    """The newest quarter every company should have filed by ``today``."""
    for year in (today.year, today.year - 1):
        for (month, day), year_offset, season in _DEADLINES:
            if today >= datetime.date(year, month, day) + _DEADLINE_SLACK:
                return Quarter(year + year_offset, season)
    raise AssertionError("last year's deadlines are always past")


def _cells(row: str) -> list[str]:
    return [
        re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", cell))).strip()
        for cell in re.findall(r"<t[hd]\b[^>]*>(.*?)</t[hd]>", row, re.S | re.I)
    ]


def parse_statement(page: str, marker: str) -> pd.DataFrame:
    """The companies of the page's tables that have a ``marker`` column."""
    tables: list[tuple[list[str], list[list[str]]]] = []
    for row in re.findall(r"<tr\b.*?</tr>", page, re.S | re.I):
        cells = _cells(row)
        if cells and cells[0].replace(" ", "") == CODE:
            tables.append(([cell.replace(" ", "") for cell in cells], []))
        elif tables and len(cells) == len(tables[-1][0]) and cells[0]:
            tables[-1][1].append(cells)
    frames = [pd.DataFrame(rows, columns=columns) for columns, rows in tables
              if marker in columns and rows]
    if not frames:
        raise ValueError("網頁中沒有財報資料，可能是查詢太頻繁或網站改版")
    return pd.concat(frames, ignore_index=True)


def _fetch(statement: str, market: str, quarter: Quarter) -> pd.DataFrame:
    page, marker = _PAGES[statement]
    data = {
        "encodeURIComponent": "1", "step": "1", "firstin": "1", "off": "1", "isQuery": "Y",
        "TYPEK": market, "year": str(quarter.year - 1911), "season": f"{quarter.season:02d}",
    }
    name = f"{quarter.label} {MARKETS[market]}{statement}"
    for attempt in range(1, REQUEST_ATTEMPTS + 1):
        try:
            response = _http_post(_URL + page, data=data, headers=_REQUEST_HEADERS, timeout=60)
            response.raise_for_status()
            frame = parse_statement(response.content.decode("utf-8", "replace"), marker)
            logger.info("已下載 %s：%s 家", name, len(frame))
            return frame
        except (requests.RequestException, ValueError) as exc:
            if attempt == REQUEST_ATTEMPTS:
                raise RuntimeError(
                    f"無法從公開資訊觀測站下載 {name}：{exc}。"
                    "請稍後再試，或改用自己下載的 CSV。"
                ) from exc
            logger.warning("下載 %s 失敗，稍後重試：%s", name, exc)
        finally:
            time.sleep(REQUEST_PAUSE_SECONDS)
    raise AssertionError("unreachable")


def download_statements(quarter: Quarter | None = None) -> Statements:
    """``quarter``'s statements (default: the newest one all companies have
    filed) of both markets. Raises when any of them cannot be read: a list
    made from part of the companies would look complete."""
    quarter = quarter or latest_quarter(taipei_today())
    frames: dict[str, pd.DataFrame] = {}
    markets: dict[str, str] = {}
    for statement in _PAGES:
        parts = []
        for market, label in MARKETS.items():
            frame = _fetch(statement, market, quarter)
            parts.append(frame)
            markets.update(dict.fromkeys(frame[CODE], label))
        frames[statement] = pd.concat(parts, ignore_index=True)
    return Statements(quarter, frames[INCOME], frames[BALANCE], frames[CASH], markets)
