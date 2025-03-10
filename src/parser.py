import time
import shioaji as sj
import numpy as np
from typing import List, Optional
from shioaji.data import Ticks
from abc import ABC

from src import utils, retriever

class Parser(ABC):
    """A base class to parse stocks information."""
    def __init__(self, api: sj.Shioaji, sleep: float = 0.1):
        """
        Parameters
        ----------
        api: sj.Shioaji
            The shioaji api.
        """
        self.api = api
        self.retri = retriever.DataRetriever(api)
        self.sleep = sleep


class GoldenCross(Parser):
    """A parser to assert the golden cross."""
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
    

class RSI(Parser):
    """
    1. Momentum Strength Confirmation
        * RSI > 50: Bullish momentum is strong, a potential buying opportunity.
        * RSI < 50: Bearish momentum is strong, buying may be avoided.
    2. Overbought / Oversold Strategy
        * RSI > 70: Be cautious of a potential pullback.
        * RSI < 30: A rebound may be approaching.
    3. Combination with Moving Averages Strategy
        * If the 50-day moving average crosses above the 200-day moving average 
        (Golden Cross) + RSI > 50, it may indicate a strong uptrend.
    """
    def get_rsi(self, code: str, date: str, period: int) -> int:
        dates = utils.generate_dates(date, period, False)
        ticks = []
        for d in dates:
            t = self.retri.get_all_day(code, d)
            time.sleep(self.sleep)
            if t.close:
                ticks.append(t.close[0] - t.close[-1])
        ticks = np.array(ticks)
        
        gain = ticks[ticks > 0].mean() if np.any(ticks > 0) else 0
        loss = -1 * ticks[ticks < 0].mean() if np.any(ticks < 0) else 0
        
        rs = gain / loss if loss != 0 else np.inf
        rsi = 100 - (100 / (1 + rs))
        return int(rsi)

    def momentum_strength_confirmation(self, code: str, date: str, period: int) -> bool:
        rsi = self.get_rsi(code, date, period)
        return True if rsi > 50 else False
    
    def overbought_oversold_strategy(self, period: int) -> bool:
        rsi = self.get_rsi(period)
        if rsi > 70:
            return True
        if rsi < 30:
            return False

    def combination_with_ma_strategy(self, period: int) -> bool:
        ...

    