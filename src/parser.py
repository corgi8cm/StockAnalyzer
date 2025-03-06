import time
import shioaji as sj
from typing import List, Optional
from shioaji.data import Ticks
from abc import ABC

from src import utils, retriever

class Parser(ABC):
    """A base class to parse stocks information."""
    def __init__(self, api: sj.Shioaji):
        """
        Parameters
        ----------
        api: sj.Shioaji
            The shioaji api.
        """
        self.api = api
        self.retri = retriever.DataRetriever(api)


class GoldenCross(Parser):
    """A parser to assert the golden cross."""
    def __init__(self, api: sj.Shioaji, sleep: Optional[float] = None):
        super().__init__(api)
        self.sleep = sleep if sleep else 0.1
    
    def set_sleep_time(self, sleep: float):
        self.sleep = sleep

    def get_ticks(self, code: str, date: str, days: int) -> List[Ticks]:
        """
        Get the list of necessary ticks.

        Parameters
        ----------
        code: str
            The stock code.
        date: str
            The final date.
        days: int
            The days before the final date. 

        Returns
        -------
        List[Ticks]
            The list of the necessary ticks.
        """
        dates = utils.generate_dates(date, days, False)
        ticks = []
        for d in dates:
            ticks.append(self.retri.get_last_count(code, d, 1))
            time.sleep(self.sleep)
        return ticks

    def is_cross(self, code: str, date: str, short: int, long: int) -> bool:
        """
        Assert the stock has golden cross.

        Parameters
        ----------
        code: str
            The stock code.
        date: str
            The final date.
        short: int
            The number of days for the short average.
        long: str
            The number of days for the long average.

        Returns
        -------
        bool:
            Return True if golden cross, otherwise return False.
        """
        assert long > short, f"long({long}) has to be larger than short({short})"
        ticks = self.get_ticks(code, date, long + 1)
        short_today_avg = utils.get_average(ticks[:short])
        short_last_avg = utils.get_average(ticks[1:short + 1])
        long_today_avg = utils.get_average(ticks[:-1])
        long_last_avg = utils.get_average(ticks[1:])
        if short_today_avg > long_today_avg and short_last_avg <= long_last_avg:
            return True
        return False