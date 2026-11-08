"""Data processing utilities for stock analysis."""

import logging
import math
from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TypeVar, cast

import pandas as pd
import requests

from src.models import StockCode

logger: logging.Logger = logging.getLogger(__name__)
T = TypeVar("T")


def in_date_order(columns: Iterable[T]) -> list[T]:
    """Session labels (``20250813``, ``"2025-08-13"``, dates) oldest first.

    The order is kept when any label is not a date.
    """
    labels = list(columns)
    keys = [_session_date(label) for label in labels]
    if any(key is None for key in keys):
        return labels
    order = sorted(range(len(labels)), key=lambda index: cast(date, keys[index]))
    return [labels[index] for index in order]


def _session_date(label: object) -> date | None:
    if isinstance(label, datetime):
        return label.date()
    if isinstance(label, date):
        return label
    return DateCalculator.parse_date(str(label))


def normalize_stock_code(value: object) -> str | None:
    """Return a canonical Taiwan stock code, or ``None`` for a blank value.

    Excel often stores codes as numbers, turning ``0050`` into ``50`` or
    ``2330`` into ``2330.0``; numeric codes are restored to at least four
    digits so they match Shioaji contract keys.
    """
    if value is None or value is pd.NA or (
        isinstance(value, float) and math.isnan(value)
    ):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    code = str(value).strip()
    if not code:
        return None
    if code.endswith(".0") and code[:-2].isdigit():
        code = code[:-2]
    return code.zfill(4) if code.isdigit() and len(code) < 4 else code


class CSVReader:
    """Handles CSV reading with auto-encoding detection."""

    @staticmethod
    def read_auto_encoding(path: Path) -> pd.DataFrame:
        """Read CSV file with automatic encoding detection.

        Parameters
        ----------
        path : Path
            Path to the CSV file.

        Returns
        -------
        pd.DataFrame
            The loaded dataframe.
        """
        for enc in ["utf-8", "cp950", "big5", "latin1"]:
            try:
                return pd.read_csv(path, encoding=enc)
            except UnicodeDecodeError:
                continue
        return pd.read_csv(
            path, encoding="latin1", engine="python", encoding_errors="replace"
        )


class NumericConverter:
    """Converts string values to numeric values."""

    @staticmethod
    def to_num(series: pd.Series) -> pd.Series:
        """Convert series to numeric, handling commas and dashes.

        Parameters
        ----------
        series : pd.Series
            Input series with string values.

        Returns
        -------
        pd.Series
            Numeric series.
        """
        numeric = pd.to_numeric(
            series.astype(str)
            .str.replace(",", "", regex=False)
            .str.replace("--", "0", regex=False),
            errors="coerce",
        )
        return numeric.replace([float("inf"), float("-inf")], 0).fillna(0)


class StockCodeFetcher:
    """Fetches stock codes from online sources."""

    MAX_RESPONSE_LOG_LENGTH = 2000

    @staticmethod
    def fetch_from_url(url: str) -> list[StockCode]:
        """Fetch and parse stock codes from the exchange's JSON endpoint."""
        response = requests.get(url, timeout=15)
        response.raise_for_status()
        try:
            rows = response.json()["tables"][8]["data"]
            return [
                StockCode(code=str(row[0]), name=str(row[1]))
                for row in rows
                if len(row) >= 2
            ]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            response_content = response.text
            truncated = (
                len(response_content)
                > StockCodeFetcher.MAX_RESPONSE_LOG_LENGTH
            )
            logger.error(
                "Stock-code response has an unexpected format "
                "(%s: %s). Response content%s: %r",
                type(exc).__name__,
                exc,
                " (truncated)" if truncated else "",
                response_content[: StockCodeFetcher.MAX_RESPONSE_LOG_LENGTH],
            )
            raise ValueError(
                f"Stock-code response from {url} has an unexpected format."
            ) from exc


class DateCalculator:
    """Utility for date calculations."""

    _DATE_FORMATS = ("%Y%m%d", "%Y-%m-%d")

    @staticmethod
    def parse_date(date_string: str) -> date | None:
        """Parse a date string in a supported format, or return ``None``."""
        for date_format in DateCalculator._DATE_FORMATS:
            try:
                return datetime.strptime(date_string.strip(), date_format).date()
            except ValueError:
                continue
        return None

    @staticmethod
    def get_workdays_before(start_date: date, n: int) -> date:
        """Calculate the date n workdays before the start_date.

        Parameters
        ----------
        start_date : date
            The starting date.
        n : int
            Number of workdays to go back.

        Returns
        -------
        date
            The date n workdays before start_date.
        """
        if n < 0:
            raise ValueError("Number of workdays must be non-negative.")
        current = start_date
        while n > 0:
            current -= timedelta(days=1)
            if current.weekday() < 5:  # Monday to Friday
                n -= 1
        return current

    @staticmethod
    def get_workdays(start_date: date, n: int) -> list[date]:
        """Return ``start_date`` followed by the preceding ``n`` weekdays."""
        if n < 0:
            raise ValueError("Number of workdays must be non-negative.")
        days = [start_date]
        for _ in range(n):
            days.append(DateCalculator.get_workdays_before(days[-1], 1))
        return days

    @staticmethod
    def timestamp_to_date(timestamp: int) -> str:
        """Convert timestamp to date string.

        Parameters
        ----------
        timestamp : int
            Unix timestamp in nanoseconds.

        Returns
        -------
        str
            Date string in format YYYY-MM-DD.
        """
        return datetime.fromtimestamp(timestamp / 1e9).strftime('%Y-%m-%d')


class StockFilter:
    """Filter stocks based on criteria (Strategy Pattern)."""

    def __init__(self) -> None:
        self.logics: list[Callable[[StockCode], bool]] = []

    def register_logic(self, logic: Callable[[StockCode], bool]) -> None:
        """Register a filtering logic.

        Parameters
        ----------
        logic : Callable
            Function that takes StockCode and returns bool.
        """
        self.logics.append(logic)

    def filter(self, codes: Sequence[StockCode]) -> list[StockCode]:
        """Keep each stock matching at least one registered predicate once."""
        return [
            code
            for code in codes
            if self.logics and any(logic(code) for logic in self.logics)
        ]
