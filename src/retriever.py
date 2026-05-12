import time
import logging
import datetime
import shioaji as sj
import pdb

from typing import List, Dict
# from tqdm import tqdm
from shioaji.data import Ticks, Kbars
from shioaji.contracts import StreamStockContracts, Stock

from src import utils

logger = logging.getLogger(__name__)

class Retriever:
    """A class to retrieve stock data using Shioaji API."""
    def __init__(self, api: sj.Shioaji):
        self.api = api
        self.contracts = self.api.Contracts.Stocks
        if self.contracts is None:
            raise ValueError(f"Stock contract not found")

    def get_contract(self) -> StreamStockContracts:
        """Return the stock contract for a given stock code."""
        return self.contracts
    
    def get_stock(self, code: str) -> Stock:
        """Return the stock contract for a given stock code."""
        return self.contracts[code]
    
    def get_kbars(
        self, code: str, start: datetime.date, end: datetime.date
    ) -> Kbars:
        """Return the kbars data for a given stock code and date range."""
        contract = self.get_stock(code)
        if contract is None:
            raise ValueError(f"Stock contract for {code} not found")
        return self.api.kbars(
            contract, 
            start=start.strftime("%Y-%m-%d"), 
            end=end.strftime("%Y-%m-%d")
        )
    
    def get_close(self, days: int, ts: List[int], closes: List[float]) -> Dict[str, float]:
        """Return a dictionary mapping date strings to close prices."""
        daily_closings = {}
        for ts, close in zip(ts, closes):
            date_key = datetime.datetime.fromtimestamp(ts / 1e9).strftime('%Y-%m-%d')
            daily_closings[date_key] = close
        return sorted(daily_closings.items())[-days:]
    
    def get_day_ma(self, code: str, end_dt: datetime.date, n: int) -> float:
        """Return the n-day moving average of close price for a stock code."""
        start_dt = utils.get_date_n_workdays_before(end_dt, n)
        kbars = self.get_kbars(
            code,
            start_dt,
            end_dt
        )
        
        closes = self.get_close(n, kbars.ts, kbars.Close)
        return sum([c[1] for c in closes]) / n 

