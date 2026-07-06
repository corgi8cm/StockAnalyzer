"""Data processing utilities for stock analysis."""

import logging
import numpy as np
import pandas as pd
import requests
from pathlib import Path
from typing import List, Callable
from datetime import date, timedelta

from src.models import StockCode

logger = logging.getLogger(__name__)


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
        return pd.read_csv(path, encoding="latin1", engine="python", errors="replace")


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
        return pd.to_numeric(
            series.astype(str)
            .str.replace(",", "", regex=False)
            .str.replace("--", "0", regex=False),
            errors="coerce",
        ).fillna(0)


class StockCodeFetcher:
    """Fetches stock codes from online sources."""
    
    @staticmethod
    def fetch_from_url(url: str) -> List[StockCode]:
        """Fetch stock codes from URL.
        
        Parameters
        ----------
        url : str
            URL to fetch data from.
            
        Returns
        -------
        List[StockCode]
            List of stock codes.
        """
        response = requests.get(url)
        datas = response.json()
        return [
            StockCode(code=data[0], name=data[1])
            for data in datas["tables"][8]["data"]
        ]


class DateCalculator:
    """Utility for date calculations."""
    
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
        current = start_date
        while n > 0:
            current -= timedelta(days=1)
            if current.weekday() < 5:  # Monday to Friday
                n -= 1
        return current
    
    @staticmethod
    def get_workdays(start_date: date, n: int) -> List[date]:
        days = [start_date]
        for d in range(n):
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
        from datetime import datetime
        return datetime.fromtimestamp(timestamp / 1e9).strftime('%Y-%m-%d')


class StockFilter:
    """Filter stocks based on criteria (Strategy Pattern)."""

    def __init__(self):
        self.logics: List[Callable[[StockCode], bool]] = []

    def register_logic(self, logic: Callable[[StockCode], bool]) -> None:
        """Register a filtering logic.
        
        Parameters
        ----------
        logic : Callable
            Function that takes StockCode and returns bool.
        """
        self.logics.append(logic)

    def filter(self, codes: List[StockCode]) -> List[StockCode]:
        """Filter codes based on registered logics.
        
        Parameters
        ----------
        codes : List[StockCode]
            The list of StockCode objects to filter.
        
        Returns
        -------
        List[StockCode]
            The filtered list of StockCode objects.
        """
        filtered = []
        for logic in self.logics:
            for c in codes:
                if logic(c):
                    filtered.append(c)
        return filtered
