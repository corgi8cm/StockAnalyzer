import time
import logging
import datetime
import shioaji as sj
import pandas as pd
import pdb

from dataclasses import asdict, dataclass
from typing import Dict, List, Optional
from shioaji.data import Kbars
from shioaji.contracts import Stock

from src.data_processor import DateCalculator

logger = logging.getLogger(__name__)

@dataclass
class KbarsData:
    Close: List[float]
    Volume: List[float]
    ts: List[float]


class Retriever:
    """A class to retrieve stock data using Shioaji API (Facade Pattern)."""
    def __init__(self, api: sj.Shioaji):
        """Initialize Retriever with Shioaji API.
        
        Parameters
        ----------
        api : sj.Shioaji
            Shioaji API instance.
            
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
        close_series_map: Dict[str, pd.Series] = {}
        for code_str, kbars in kbars.items():
            # Convert nanosecond timestamps to date strings
            dates = pd.to_datetime(kbars.ts, unit="ns").strftime("%Y%m%d")
            close_series_map[code_str] = pd.Series(
                data=kbars.Close, index=dates
            ).sort_index()
        return close_series_map

    def get_volume_series_map(self, kbars: Dict[str, KbarsData]) -> Optional[Dict[str, pd.Series]]:
        """Return the volume series map for all stocks."""
        volume_series_map: Dict[str, pd.Series] = {}
        for code_str, kbars in kbars.items():
            # Convert nanosecond timestamps to date strings
            dates = pd.to_datetime(kbars.ts, unit="ns").strftime("%Y%m%d")
            volume_series_map[code_str] = pd.Series(
                data=kbars.Volume, index=dates
            ).sort_index()
        return volume_series_map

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
        start_dt = DateCalculator.get_workdays_before(end_dt, n)
        stocks = self.get_stock(code)
        if stocks is None:
            logger.error(f"Stock contract for {code} not found")
            return None

        kbars = self.retrieve_kbars(stocks, start_dt, end_dt)
        if len(kbars.Close) == 0:
            logger.error(
                f"No kbar data found for {code} from {start_dt} to {end_dt}"
            )
            return None
        latest_date = datetime.datetime.fromtimestamp(kbars.ts[-1] / 1e9).strftime('%Y-%m-%d')
        if latest_date != str(end_dt):
            logger.warning(
                f"{code}: latest data point is {latest_date}, expected {end_dt}"
            )
        return kbars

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
            Close=kbars.Close, 
            Volume=kbars.Volume,
            ts=kbars.ts
        )
