"""Reading the Analyze Result sheet: each stock's Evaluation, Close, Open and
Target Price rows, its strategy rows and the signals on each date."""

from __future__ import annotations

import datetime
import logging
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from src.constants import (
    SHEET_ANALYZE_RESULT,
)
from src.data_processor import DateCalculator

logger = logging.getLogger(__name__)


# Analysis-result rows that are not a strategy's votes.
TARGET_PRICE_DESCRIPTION = "Target Price"


_NON_STRATEGY_ROWS = ("Evaluation", "Close", "Open", TARGET_PRICE_DESCRIPTION)


def target_price_value(row: pd.Series | None, column: str) -> float | None:
    """``row``'s finite, positive target price on ``column``, if any."""
    if row is None or column not in row.index:
        return None
    value = pd.to_numeric(row[column], errors="coerce")
    if pd.isna(value) or not math.isfinite(float(value)) or float(value) <= 0:
        return None
    return float(value)


def _target_price_row(stock_rows: pd.DataFrame) -> pd.Series | None:
    rows = stock_rows.loc[stock_rows["Description"].eq(TARGET_PRICE_DESCRIPTION)]
    return None if rows.empty else rows.iloc[0]


def _strategies_voting(
    strategy_rows: pd.DataFrame,
    column: str,
    signal: str,
) -> list[str]:
    """Return the strategies whose own vote on ``column`` matches ``signal``."""
    # Plain lists: there are only a few strategy rows, and per-call pandas
    # overhead dominated report generation for long histories.
    names = strategy_rows["Description"].tolist()
    votes = strategy_rows[column].tolist()
    return [
        str(name)
        for name, vote in zip(names, votes)
        if str(vote).strip().lower() == signal
    ]


@dataclass(frozen=True)
class _StockRows:
    """One stock's Evaluation, Close and (when saved) Open and Target Price
    rows from an analysis report."""

    code: object
    name: object
    evaluation: pd.Series
    close: pd.Series
    strategies: pd.DataFrame
    target: pd.Series | None = None
    open: pd.Series | None = None


def _signal_label(value: object) -> str:
    """Return ``BUY``/``SELL`` (or another upper-cased label) for a cell."""
    return str(value).strip().upper()


def _read_analyze_report(
    analyze_data_file: str | Path,
    purpose: str,
) -> tuple[list[tuple[datetime.date, str]], list[_StockRows]]:
    """Load sorted date columns and per-stock rows from an analysis workbook."""
    report = pd.read_excel(analyze_data_file, sheet_name=SHEET_ANALYZE_RESULT)
    return _report_to_stock_rows(report, purpose)


def _report_to_stock_rows(
    report: pd.DataFrame,
    purpose: str,
) -> tuple[list[tuple[datetime.date, str]], list[_StockRows]]:
    """Split a flat analysis report (Code/Name/Description + date columns, as
    read from Excel or ``reset_index()`` of the results) into stocks."""
    required_columns = {"Code", "Name", "Description"}
    missing_columns = required_columns.difference(report.columns)
    if missing_columns:
        raise ValueError(
            "分析報表缺少必要欄位：" + "、".join(sorted(missing_columns))
        )

    date_columns: list[tuple[datetime.date, str]] = []
    for column in report.columns:
        if column in required_columns:
            continue
        parsed_date = DateCalculator.parse_date(str(column))
        if parsed_date is not None:
            date_columns.append((parsed_date, column))
    if not date_columns:
        raise ValueError("分析報表中找不到有效的日期欄位。")
    date_columns.sort(key=lambda item: item[0])
    if len({event_date for event_date, _ in date_columns}) != len(date_columns):
        raise ValueError(f"分析報表包含重複的日期欄位，無法{purpose}。")

    report = report.copy()
    report[["Code", "Name"]] = report[["Code", "Name"]].ffill()
    report = report.dropna(subset=["Code", "Name", "Description"])
    stocks: list[_StockRows] = []
    for (code, name), stock_rows in report.groupby(
        ["Code", "Name"], sort=False, dropna=True
    ):
        evaluations = stock_rows.loc[stock_rows["Description"].eq("Evaluation")]
        closes = stock_rows.loc[stock_rows["Description"].eq("Close")]
        if evaluations.empty or closes.empty:
            raise ValueError(f"股票 {code} 缺少 Evaluation 或 Close 資料列。")
        opens = stock_rows.loc[stock_rows["Description"].eq("Open")]
        strategies = stock_rows.loc[~stock_rows["Description"].isin(_NON_STRATEGY_ROWS)]
        stocks.append(
            _StockRows(
                code,
                name,
                evaluations.iloc[0],
                closes.iloc[0],
                strategies,
                _target_price_row(stock_rows),
                None if opens.empty else opens.iloc[0],
            )
        )
    return date_columns, stocks


def _positive_price(value: Any) -> float | None:
    """``value`` as a finite, positive float, else ``None``."""
    price = pd.to_numeric(value, errors="coerce")
    if pd.isna(price) or not math.isfinite(float(price)) or float(price) <= 0:
        return None
    return float(price)


def _weekday_prices(
    close: pd.Series,
    date_columns: list[tuple[datetime.date, str]],
) -> dict[str, float]:
    """Return each weekday column's finite, positive close price."""
    prices: dict[str, float] = {}
    for event_date, column in date_columns:
        price = _positive_price(close[column])
        if event_date.weekday() < 5 and price is not None:
            prices[column] = price
    return prices


def weekday_open_prices(
    stock: _StockRows,
    date_columns: list[tuple[datetime.date, str]],
) -> dict[datetime.date, float] | None:
    """Each weekday's valid open price, or ``None`` without an Open row."""
    if stock.open is None:
        return None
    prices = _weekday_prices(stock.open, date_columns)
    return {
        event_date: prices[column]
        for event_date, column in date_columns
        if column in prices
    }


def _has_signals(
    stock: _StockRows,
    date_columns: list[tuple[datetime.date, str]],
) -> bool:
    return any(
        _signal_label(stock.evaluation[column]) in {"BUY", "SELL"}
        for _, column in date_columns
    )


def _require_signal_price(
    code: object,
    event_date: datetime.date,
    signal: str,
    prices: dict[str, float],
    column: str,
) -> float:
    price = prices.get(column)
    if price is None:
        raise ValueError(
            f"股票 {code} 在 {event_date.isoformat()} 有"
            f"{'買入' if signal == 'BUY' else '賣出'}訊號，"
            "但沒有有效收盤價。"
        )
    return price
