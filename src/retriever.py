import time
import logging
import shioaji as sj

from typing import List, Dict
from tqdm import tqdm
from shioaji.data import Ticks, Kbars

from src import utils

FORMAT = "%(asctime)s %(levelname)s: %(message)s"
logging.basicConfig(
    filename="main.log",
    encoding="utf-8",
    filemode="w",
    level=logging.INFO,
    format=FORMAT,
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

class DataRetriever:
    def __init__(self, api: sj.Shioaji):
        self.api = api

    def get_all_day(self, code: str, date: str) -> Ticks:
        """
        Get the all trade value during the specific date.

        Parameters
        ----------
        code: str
            The stock code.
        date: str
            The date.
        """
        ticks = self.api.ticks(
            contract=self.api.Contracts.Stocks[code],
            date=date,
        )
        return ticks

    def get_kbar(self, code: str, start: str, end: str) -> Kbars:
        kbar = self.api.kbars(
            contract=self.api.Contracts.Stocks[code], 
            start=start, 
            end=end, 
        )
        return kbar
    

class Tracer:
    """
    A tracer to trace the stock data.
    """
    def __init__(self, api: sj.Shioaji, sleep: float = 0.1):
        """
        Parameters
        ----------
        api: sj.Shioaji
            The shioaji api.
        sleep: float
            The sleep time after retrieving data from shioaji api.
        """
        self.retri = DataRetriever(api)
        self.sleep = sleep

    def set_sleep_time(self, sleep: float):
        self.sleep = sleep


class DateTracer(Tracer):
    """
    A tracer to trace the stock data for a specific date or a range of date.
    """
    def __init__(self, api: sj.Shioaji, sleep: float = 0.1):
        """
        Parameters
        ----------
        api: sj.Shioaji
            The shioaji api.
        sleep: float
            The sleep time after retrieving data from shioaji api.
        """
        self.retri = DataRetriever(api)
        self.sleep = sleep
        self.codes: List[utils.CodeInfo] = []
        self.days: Dict[str, List[float]] = {}

    def set_sleep_time(self, sleep: float):
        self.sleep = sleep

    def add(self, codes: List[utils.CodeInfo]):
        """
        Add stock codes to the tracer.

        Parameters
        ----------
        codes: List[utils.CodeInfo]
            The stock information. 
        """
        self.codes = codes
        for code in codes:
            self.days[code.code] = []

    def clear(self):
        self.codes.clear()
        self.days.clear()

    def update(self, date: str, period: int):
        """
        Update the a period of all day data of the code.

        Parameters
        ----------
        date: str
            The final date.
        period: int
            The day period before the final date.
        """
        dates = utils.generate_dates(date, period, False)
        for code in tqdm(self.codes):
            for d in dates:
                try:
                    t = self.retri.get_all_day(code.code, d)
                    time.sleep(self.sleep)
                    if t.close:
                        self.days[code.code].append(t.close)
                except AttributeError:
                    logger.warning(f"AttributeError occur while updating {code.code} {code.name} date {d}. Abortion")
                    continue

    def get_days(self, code: str) -> List[float]:
        """
        Get the days data of the code.

        Parameters
        ----------
        code: str
            The stock code.

        Returns
        -------
        List[float]
            The list of data of the code.
        """
        return self.days[code]
    
    def get_last_count(self, code: str, count: int) -> List[float]:
        """
        Get the last count of each day data of the code.

        Parameters
        ----------
        code: str
            The stock code.
        count: int
            The number of last count.

        Returns
        -------
        List[float]
            The list of data of the code.
        """
        last_count = [day[len(day) - count:] for day in self.days[code]]
        return last_count
    

class KBarTracer(Tracer):
    """
    The tracer to trace the stock data.
    """
    def __init__(self, api: sj.Shioaji, sleep: float = 0.1):
        """
        Parameters
        ----------
        api: sj.Shioaji
            The shioaji api.
        sleep: float
            The sleep time after retrieving data from shioaji api.
        """
        self.retri = DataRetriever(api)
        self.sleep = sleep
        self.codes: List[utils.CodeInfo] = []
        self.kbars: Dict[str, List[Ticks]] = {}

    def set_sleep_time(self, sleep: float):
        self.sleep = sleep

    def add(self, codes: List[utils.CodeInfo]):
        self.codes = codes
        for code in codes:
            self.kbars[code.code] = []

    def clear(self):
        self.codes.clear()
        self.kbars.clear()

    def update(self, date: str, period: int):
        """
        Update the a period of all day data of the code.

        Parameters
        ----------
        date: str
            The final date.
        period: int
            The day period before the final date.
        """
        dates = utils.generate_dates(date, period, False)
        for code in tqdm(self.codes):
            for d in dates:
                k = self.retri.get_kbar(code.code, d[0], d[-1])
                time.sleep(self.sleep)
                self.kbars[code.code].append(k)
                
    def get_kbar(self, code: str) -> List[Kbars]:
        """
        Get the kbar data of the code.

        Parameters
        ----------
        code: str
            The stock code.

        Returns
        -------
        List[float]
            The list of data of the code.
        """
        return self.kbars[code]