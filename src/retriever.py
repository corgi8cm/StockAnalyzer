import time
import logging
import datetime
import re
import sqlite3
import shioaji as sj
import pandas as pd

from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional
from shioaji.data import Kbars
from shioaji.contracts import Stock

from src.constants import SHEET_CLOSE_PRICES, STOCK_DATA_FILENAME_SUFFIX
from src.data_processor import DateCalculator

logger = logging.getLogger(__name__)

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
            Location for the persistent cache of first-seen daily close prices.
            
        Raises
        ------
        ValueError
            If stock contract not found.
        """
        self.api = api
        self.stocks = self.api.Contracts.Stocks
        if self.stocks is None:
            raise ValueError(f"Stock contract not found")
        self.kbars: Dict[str, Kbars] = {}
        self.price_cache_path = price_cache_path or (
            Path(__file__).resolve().parent.parent / self.CLOSE_CACHE_FILENAME
        )
        
    def get_stock(self, code: str) -> Stock:
        """Return the stock contract for a given stock code.
        
        Parameters
        ----------
        code : str
            Stock code.
            
        Returns
        -------
        Stock
            Stock contract object.
        """
        return self.stocks[code]
    
    def get_close_series_map(self, kbars: Dict[str, KbarsData]) -> Optional[Dict[str, pd.Series]]:
        """Return the close price series map for all stocks."""
        return self._get_series_map(kbars, "Close")

    def get_volume_series_map(self, kbars: Dict[str, KbarsData]) -> Optional[Dict[str, pd.Series]]:
        return self._get_series_map(kbars, "Volume")

    def get_open_series_map(
        self, kbars: Dict[str, KbarsData]
    ) -> Optional[Dict[str, pd.Series]]:
        return self._get_series_map(kbars, "Open")

    def get_high_series_map(
        self, kbars: Dict[str, KbarsData]
    ) -> Optional[Dict[str, pd.Series]]:
        return self._get_series_map(kbars, "High")

    def get_low_series_map(
        self, kbars: Dict[str, KbarsData]
    ) -> Optional[Dict[str, pd.Series]]:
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

        latest_date = datetime.datetime.fromtimestamp(kbars.ts[-1] / 1e9).strftime('%Y-%m-%d')
        if latest_date != str(end_dt):
            logger.warning(
                f"{code}: latest data point is {latest_date}, expected {end_dt}"
            )
            
        return self._preserve_first_seen_closes(code, kbars)

    @staticmethod
    def _normalize_stock_code(value: object) -> Optional[str]:
        if pd.isna(value):
            return None
        code = str(value).strip()
        if code.endswith(".0") and code[:-2].isdigit():
            code = code[:-2]
        return code.zfill(4) if code.isdigit() and len(code) < 4 else code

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

            rows = []
            for _, row in report.iterrows():
                code = self._normalize_stock_code(row["code"])
                if code is None:
                    continue
                for column, trade_date in date_columns:
                    value = row[column]
                    if not pd.isna(value):
                        rows.append((code, trade_date, float(value)))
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
            Close=[cached_close_by_date[trade_date] for trade_date in dates],
            Volume=kbars.Volume,
            ts=kbars.ts,
            Open=kbars.Open,
            High=kbars.High,
            Low=kbars.Low,
        )

    def retrieve_kbars(
        self, stocks: Stock, start: datetime.date, end: datetime.date
    ) -> KbarsData:
        """Return the kbars data for a given stock code and date range.
        
        Parameters
        ----------
        stocks : Stock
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
