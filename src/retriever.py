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
        self.stocks = self.api.Contracts.Stocks
        if self.stocks is None:
            raise ValueError(f"Stock contract not found")
        self.kbars: Dict[str, Kbars] = {}

    def get_stock(self, code: str) -> Stock:
        """Return the stock contract for a given stock code."""
        return self.stocks[code]
    
    def update_kbars(
        self, 
        code: str, 
        end_dt: datetime.date, 
        n: int
    ) -> bool:
        """Update the kbars data for a given stock code and date range. Return True if update is successful, False otherwise."""
        start_dt = utils.get_date_n_workdays_before(end_dt, n)
        stocks = self.get_stock(code)
        if stocks is None:
            logger.error(f"Stock contract for {code} not found")
            return False

        kbars = self.retrieve_kbars(stocks, start_dt, end_dt)
        if len(kbars.Close) == 0:
            logger.error(
                f"No kbar data found for {code} from {start_dt} to {end_dt}"
            )
            return False
        latest_date = datetime.datetime.fromtimestamp(kbars.ts[-1] / 1e9).strftime('%Y-%m-%d')
        if latest_date == str(end_dt):
            self.kbars[code] = kbars
            return True
        logger.error(
            f"Failed to update kbars for {code}: latest data point is {latest_date}, expected {end_dt}"
        )
        return False

    def retrieve_kbars(
        self, stocks: Stock, start: datetime.date, end: datetime.date
    ) -> Kbars:
        """Return the kbars data for a given stock code and date range."""
        kbars = self.api.kbars(
            stocks, 
            start=start.strftime("%Y-%m-%d"), 
            end=end.strftime("%Y-%m-%d")
        )
        time.sleep(0.1)  # To avoid hitting API rate limits
        return kbars
    
    # def get_day_ma(self, kbar: Kbars, n: int) -> float:
    #     """Return the n-day moving average of close price for a stock code."""
    #     closes = self.get_close(n, kbar.ts, kbar.Close)
    #     return sum([c[1] for c in closes]) / n 

