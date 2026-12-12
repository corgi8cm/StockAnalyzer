"""Where the market's money went: turnover and price change per TWSE industry.

The download step caches every stock's daily quote (see ``src.retriever``)
and, here, each stock's industry from its Shioaji contract. For a period of
the latest *N* sessions each industry gets:

* ``amount`` - its turnover, estimated as close x volume (Shioaji volumes are
  in shares; this matches the reported turnover within about 1%);
* ``share_percent`` - that turnover as a share of all included stocks';
* ``flow_points`` - the share minus its share over the ``BASELINE_SESSIONS``
  sessions before the period: above 0 means money moved into the industry;
* ``change_percent`` - its stocks' price change over the period, weighted by
  their turnover.

ETFs (industry ``00``) and stocks without a known industry are left out.
"""

from __future__ import annotations

import datetime
import logging
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from src.api import stock_contract
from src.price_adjustment import Adjustments, load_price_adjustments, price_factor

logger = logging.getLogger(__name__)

# TWSE / TPEx industry codes of Shioaji's ``StockInfo.category``.
INDUSTRY_NAMES = {
    "01": "水泥工業",
    "02": "食品工業",
    "03": "塑膠工業",
    "04": "紡織纖維",
    "05": "電機機械",
    "06": "電器電纜",
    "08": "玻璃陶瓷",
    "09": "造紙工業",
    "10": "鋼鐵工業",
    "11": "橡膠工業",
    "12": "汽車工業",
    "14": "建材營造",
    "15": "航運業",
    "16": "觀光餐旅",
    "17": "金融保險",
    "18": "貿易百貨",
    "19": "綜合",
    "20": "其他",
    "21": "化學工業",
    "22": "生技醫療",
    "23": "油電燃氣",
    "24": "半導體",
    "25": "電腦及週邊設備",
    "26": "光電",
    "27": "通信網路",
    "28": "電子零組件",
    "29": "電子通路",
    "30": "資訊服務",
    "31": "其他電子",
    "32": "文化創意",
    "33": "農業科技",
    "34": "電子商務",
    "35": "綠能環保",
    "36": "數位雲端",
    "37": "運動休閒",
    "38": "居家生活",
    "80": "管理股票",
    "91": "存託憑證",
}
EXCLUDED_CATEGORIES = frozenset({"00"})  # ETFs and ETNs
PERIODS = (1, 5, 20)
BASELINE_SESSIONS = 20
TOP_STOCKS = 3


def industry_name(category: str) -> str:
    return INDUSTRY_NAMES.get(category, f"產業 {category}")


@dataclass(frozen=True)
class StockTurnover:
    code: str
    name: str
    amount: float
    change_percent: float | None


@dataclass(frozen=True)
class SectorFlow:
    category: str
    name: str
    stock_count: int
    amount: float
    share_percent: float
    baseline_share_percent: float
    change_percent: float | None
    top_stocks: tuple[StockTurnover, ...]

    @property
    def flow_points(self) -> float:
        """Share of market turnover gained (+) or lost (-), in percentage points."""
        return self.share_percent - self.baseline_share_percent


@dataclass(frozen=True)
class SectorFlowReport:
    """Industries over the ``sessions`` latest sessions ending ``end_date``."""

    sessions: int
    start_date: datetime.date
    end_date: datetime.date
    baseline_sessions: int
    market_amount: float
    flows: tuple[SectorFlow, ...]


def sector_flow_report(
    quotes: pd.DataFrame,
    industries: Mapping[str, tuple[str, str]],
    sessions: Sequence[datetime.date],
    period: int,
    baseline_sessions: int = BASELINE_SESSIONS,
    adjustments: Adjustments | None = None,
) -> SectorFlowReport | None:
    """Industry flows over the latest ``period`` of ``sessions``.

    ``quotes`` has ``trade_date`` (``datetime.date``), ``code``, ``close``
    and ``volume`` columns; ``industries`` maps a code to its
    ``(category, name)``; ``sessions`` lists trading dates newest first. The
    session before the period gives the starting close and the sessions
    before that the baseline. ``adjustments`` keep dividends and splits out
    of the price change. Returns ``None`` without a starting session, a
    baseline session or any included turnover.
    """
    if len(sessions) < period + 2:
        return None
    period_sessions = set(sessions[:period])
    start_session = sessions[period]
    baseline = set(sessions[period : period + baseline_sessions])

    known = quotes[quotes["code"].isin(industries.keys())].copy()
    known["category"] = known["code"].map(lambda code: industries[code][0])
    known = known[~known["category"].isin(EXCLUDED_CATEGORIES)]
    known["amount"] = known["close"] * known["volume"]

    in_period = known[known["trade_date"].isin(period_sessions)]
    in_baseline = known[known["trade_date"].isin(baseline)]
    market_amount = float(in_period["amount"].sum())
    baseline_amount = float(in_baseline["amount"].sum())
    if market_amount <= 0 or baseline_amount <= 0:
        return None

    latest_close = known[known["trade_date"] == sessions[0]].set_index("code")["close"]
    start_close = known[known["trade_date"] == start_session].set_index("code")["close"]
    if adjustments:
        start_close = start_close * [
            price_factor(adjustments, str(code), start_session, sessions[0])
            for code in start_close.index
        ]
    stock_change = (latest_close / start_close.reindex(latest_close.index) - 1) * 100
    stock_amount = in_period.groupby("code")["amount"].sum()
    baseline_by_category = in_baseline.groupby("category")["amount"].sum()

    flows: list[SectorFlow] = []
    for category, codes in in_period.groupby("category")["code"]:
        amounts = stock_amount.reindex(sorted(set(codes)))
        changes = stock_change.reindex(amounts.index)
        priced = changes.notna() & (amounts > 0)
        weighted = (
            float((changes[priced] * amounts[priced]).sum() / amounts[priced].sum())
            if priced.any()
            else None
        )
        top = amounts.sort_values(ascending=False).head(TOP_STOCKS)
        flows.append(
            SectorFlow(
                category=str(category),
                name=industry_name(str(category)),
                stock_count=len(amounts),
                amount=float(amounts.sum()),
                share_percent=float(amounts.sum()) / market_amount * 100,
                baseline_share_percent=(
                    float(baseline_by_category.get(category, 0.0)) / baseline_amount * 100
                ),
                change_percent=weighted,
                top_stocks=tuple(
                    StockTurnover(
                        str(code),
                        industries[str(code)][1],
                        float(amount),
                        None if pd.isna(change) else float(change),
                    )
                    for code, amount, change in zip(
                        top.index, top, changes.reindex(top.index)
                    )
                ),
            )
        )
    flows.sort(key=lambda flow: flow.amount, reverse=True)
    return SectorFlowReport(
        sessions=period,
        start_date=min(period_sessions),
        end_date=sessions[0],
        baseline_sessions=len(baseline),
        market_amount=market_amount,
        flows=tuple(flows),
    )


def _industry_table(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS stock_industries (
            code TEXT PRIMARY KEY,
            category TEXT NOT NULL,
            name TEXT NOT NULL
        )
        """
    )


def update_stock_industries(api: Any, cache_path: Path) -> int:
    """Save the industry and name of every stock in the latest cached
    session's quotes; returns how many were saved."""
    with closing(sqlite3.connect(cache_path)) as connection, connection:
        _industry_table(connection)
        latest = connection.execute(
            "SELECT MAX(trade_date) FROM daily_quote_sessions WHERE row_count > 0"
        ).fetchone()[0]
        if latest is None:
            return 0
        codes = [
            row[0]
            for row in connection.execute(
                "SELECT code FROM daily_quotes WHERE trade_date = ?", (latest,)
            )
        ]
        rows = []
        for code in codes:
            contract = stock_contract(api, code)
            category = getattr(contract, "category", None)
            if category:
                rows.append((code, str(category), str(getattr(contract, "name", code))))
        connection.executemany(
            "INSERT OR REPLACE INTO stock_industries (code, category, name) VALUES (?, ?, ?)",
            rows,
        )
    return len(rows)


def load_sector_flows(
    cache_path: Path,
    end_date: datetime.date,
    periods: Iterable[int] = PERIODS,
    baseline_sessions: int = BASELINE_SESSIONS,
) -> list[SectorFlowReport]:
    """Industry flows for each period ending at the latest cached session on
    or before ``end_date``; empty without the cache, industries or enough
    sessions."""
    periods = tuple(periods)
    if not cache_path.is_file():
        return []
    with closing(sqlite3.connect(cache_path)) as connection:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if not {"daily_quotes", "daily_quote_sessions", "stock_industries"} <= tables:
            return []
        sessions = [
            datetime.date.fromisoformat(row[0])
            for row in connection.execute(
                "SELECT trade_date FROM daily_quote_sessions "
                "WHERE row_count > 0 AND trade_date <= ? ORDER BY trade_date DESC LIMIT ?",
                (end_date.isoformat(), max(periods) + baseline_sessions + 1),
            )
        ]
        if not sessions:
            return []
        quotes = pd.read_sql_query(
            "SELECT trade_date, code, close, volume FROM daily_quotes "
            "WHERE trade_date BETWEEN ? AND ?",
            connection,
            params=(sessions[-1].isoformat(), sessions[0].isoformat()),
        )
        industries = {
            code: (category, name)
            for code, category, name in connection.execute(
                "SELECT code, category, name FROM stock_industries"
            )
        }
        adjustments = load_price_adjustments(connection)
    quotes["trade_date"] = pd.to_datetime(quotes["trade_date"]).dt.date
    reports = [
        report
        for period in periods
        if (report := sector_flow_report(
            quotes, industries, sessions, period, baseline_sessions, adjustments
        ))
        is not None
    ]
    if not reports:
        logger.info("收盤價快取的交易日或產業資料不足，略過產業資金流向。")
    return reports


SECTOR_FLOW_COLUMNS = [
    "期間(交易日)", "起始日", "結束日", "產業代碼", "產業", "股票數",
    "成交金額(億)", "成交比重(%)", "前期比重(%)", "資金流向(百分點)", "漲跌幅(%)",
    "成交金額前三名",
]


def sector_flow_sheet(reports: Sequence[SectorFlowReport]) -> pd.DataFrame:
    """One row per industry and period, for the analysis-result workbook."""
    return pd.DataFrame(
        [
            {
                "期間(交易日)": report.sessions,
                "起始日": report.start_date.isoformat(),
                "結束日": report.end_date.isoformat(),
                "產業代碼": flow.category,
                "產業": flow.name,
                "股票數": flow.stock_count,
                "成交金額(億)": round(flow.amount / 1e8, 2),
                "成交比重(%)": round(flow.share_percent, 2),
                "前期比重(%)": round(flow.baseline_share_percent, 2),
                "資金流向(百分點)": round(flow.flow_points, 2),
                "漲跌幅(%)": (
                    None if flow.change_percent is None else round(flow.change_percent, 2)
                ),
                "成交金額前三名": "、".join(
                    f"{stock.code} {stock.name}" for stock in flow.top_stocks
                ),
            }
            for report in reports
            for flow in report.flows
        ],
        columns=SECTOR_FLOW_COLUMNS,
    )
