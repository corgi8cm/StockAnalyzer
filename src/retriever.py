import time
import shioaji as sj

from typing import List, Dict
from abc import ABC, abstractmethod
from enum import Enum, auto
from shioaji.data import Ticks
from shioaji.data import Ticks

from src import utils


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

    def get_last_count(self, code: str, date: str, count: int) -> Ticks:
        """
        Get the last trade value of the code in the specific date.

        Parameters
        ----------
        code: str
            The stock code.
        date: str
            The date.
        count: int
            The number of last trade value.

        Returns
        -------
        Ticks:
            The data.
        """
        ticks = self.api.ticks(
            contract=self.api.Contracts.Stocks[code],
            date=date,
            query_type=sj.constant.TicksQueryType.LastCount,
            last_cnt=count,
        )
        return ticks


class RegisterType(Enum):
    ALL_DAY = auto()
    LAST_COUNT = auto()


class Register(ABC):
    """
    The base class for the register to store the stock data.
    """
    reg_type: RegisterType = None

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
        self.codes: Dict[str, List[float]] = {}

    def set_sleep_time(self, sleep: float):
        self.sleep = sleep

    @abstractmethod
    def update(self, code: str):
        """
        Update the data of the code.
        """
        ...

    def get_ticks(self, code: str) -> List[float]:
        """
        Get the ticks of the code.

        Parameters
        ----------
        code: str
            The stock code.

        Returns
        -------
        List[float]
            The list of data of the code.
        """
        return self.codes[code]


class AllDay(Register):
    """
    The register to store the all day stock data.
    """
    reg_type = RegisterType.ALL_DAY

    def update(self, code: str, date: str, period: int):
        """
        Update the all day data of the code.

        Parameters
        ----------
        code: str
            The stock code.
        date: str
            The final date.
        period: int
            The day period before the final date.
        """
        dates = utils.generate_dates(date, period, False)
        self.codes[code] = []
        for d in dates:
            t = self.retri.get_all_day(code, d)
            time.sleep(self.sleep)
            if t.close:
                self.codes[code].append(t.close)


class LastCount(Register):
    """
    The register to store the last count stock data.
    """
    reg_type = RegisterType.LAST_COUNT

    def update(self, code: str, date: str, period: int, count: int):
        """
        Update the last count data of the code .

        Parameters
        ----------
        code: str
            The stock code.
        date: str
            The final date.
        period: int
            The days before the final date.
        count: int
            The number of the last data.
        """
        dates = utils.generate_dates(date, period, False)
        self.codes[code] = []
        for d in dates:
            t = self.retri.get_last_count(code, d, count)
            time.sleep(self.sleep)
            if t.close:
                self.codes[code].append(t.close)
