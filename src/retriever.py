import time
import logging
import datetime
import shioaji as sj
import pdb

from dataclasses import dataclass
from typing import List, Dict, Tuple
# from tqdm import tqdm
from shioaji.data import Ticks, Kbars
from shioaji.contracts import StreamStockContracts, Stock

from src import utils

logger = logging.getLogger(__name__)

@dataclass
class RetrieveOrder:
    max_update_range: int
    long_term_range: int
    short_term_range: int


class Retriever:
    """A class to retrieve stock data using Shioaji API."""
    def __init__(self, api: sj.Shioaji):
        self.api = api
        self.contracts = self.api.Contracts.Stocks
        if self.contracts is None:
            raise ValueError(f"Stock contract not found")
        self.kbars: Dict[str, Kbars] = {}

    def get_contract(self) -> StreamStockContracts:
        """Return the stock contract for a given stock code."""
        return self.contracts
    
    def get_stock(self, code: str) -> Stock:
        """Return the stock contract for a given stock code."""
        return self.contracts[code]
    
    def update_kbars(
        self, 
        code: str, 
        end_dt: datetime.date, 
        n: int
    ) -> None:
        """Update the kbars data for a given stock code and date range."""
        start_dt = utils.get_date_n_workdays_before(end_dt, n)
        kbars = self.retrieve_kbars(code, start_dt, end_dt)
        latest_date = datetime.datetime.fromtimestamp(kbars.ts[-1] / 1e9).strftime('%Y-%m-%d')
        if latest_date == str(end_dt):
            self.kbars[code] = kbars
            return True
        logger.error(
            f"Failed to update kbars for {code}: latest data point is {latest_date}, expected {end_dt}"
        )
        return False
            

    def retrieve_kbars(
        self, code: str, start: datetime.date, end: datetime.date
    ) -> Kbars:
        """Return the kbars data for a given stock code and date range."""
        contract = self.get_stock(code)
        if contract is None:
            raise ValueError(f"Stock contract for {code} not found")
        kbars = self.api.kbars(
            contract, 
            start=start.strftime("%Y-%m-%d"), 
            end=end.strftime("%Y-%m-%d")
        )
        time.sleep(0.1)  # To avoid hitting API rate limits
        if len(kbars.Close) == 0:
            raise ValueError(f"No kbar data found for {code} from {start} to {end}")
        return kbars
    
    def get_close(
        self, 
        days: int, 
        ts: List[int], 
        closes: List[float]
    ) -> Tuple[str, float]:
        """Return a dictionary mapping date strings to close prices."""
        daily_closings = {}
        for t, close in zip(ts, closes):
            date_key = datetime.datetime.fromtimestamp(t / 1e9).strftime('%Y-%m-%d')
            daily_closings[date_key] = close
        return sorted(daily_closings.items())[-days:]
    
    def get_day_ma(self, kbar: Kbars, n: int) -> float:
        """Return the n-day moving average of close price for a stock code."""
        closes = self.get_close(n, kbar.ts, kbar.Close)
        return sum([c[1] for c in closes]) / n 
    
    def get_variation(
        self, 
        kbar: Kbars,  
    ) -> float:
        """Return the variation in close price from n days ago to end_dt."""
        d = len(kbar.Close)
        if d < 2:
            raise ValueError(
                f"Not enough data to calculate variation: only {d} data points available"
            )
        closes = self.get_close(d, kbar.ts, kbar.Close)
        variations = [
            closes[i + 1][1] - closes[i][1] 
            for i in range(len(closes) - 1)
        ]
        return variations

