import time
import shioaji as sj
import numpy as np
from typing import List, Dict
from shioaji.data import Ticks
from abc import ABC
from enum import Enum, auto

from src import utils, retriever

class Register:
    def __init__(self, api: sj.Shioaji, sleep: float = 0.1):
        """
        Parameters
        ----------
        api: sj.Shioaji
            The shioaji api.
        sleep: float
            The sleep time after retrieving data from shioaji api.
        """
        self.api = api
        self.retri = retriever.DataRetriever(api)
        self.sleep = sleep
        self.codes: Dict[str, List[float]] = {}
    
    def set_sleep_time(self, sleep: float):
        self.sleep = sleep

    def update_all_day(self, code: str, date: str, period: int):
        """
        Update the code data to all day.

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

    def update_last_count(self, code: str, date: str, period: int, count: int):
        """
        Update the code data to last count.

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
    

class Parser(ABC):
    """A base class to parse stocks information."""
    def __init__(self, api: sj.Shioaji, sleep: float = 0.1):
        """
        Parameters
        ----------
        api: sj.Shioaji
            The shioaji api.
        sleep: float
            The sleep time after retrieving data from shioaji api.
        """
        self.register = Register(api, sleep)

    def set_sleep_time(self, sleep: float):
        self.register.set_sleep_time(sleep)


class GoldenCross(Parser):
    """A parser to assert the golden cross."""
    def update_ticks(self, code: str, date: str, short: int, long: int):
        """
        Get the list of necessary ticks.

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
        """
        assert long > short, f"long({long}) has to be larger than short({short})"
        self.register.update_last_count(code, date, long + 1)

    def is_cross(self, code: str, short: int, long: int) -> bool:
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
        all_ticks = self.register.get_ticks(code)[:long]
        short_today_avg = utils.get_average(all_ticks[:short])
        short_last_avg = utils.get_average(all_ticks[1:short + 1])
        long_today_avg = utils.get_average(all_ticks[:-1])
        long_last_avg = utils.get_average(all_ticks[1:])
        if short_today_avg > long_today_avg and short_last_avg <= long_last_avg:
            return True
        return False
    

class MomentumStrengthConfirmation(Enum):
    POTENTIAL_BUYING_OPPORTUNITY = auto()
    BUYING_MAYBE_AVOIDED = auto()


class OverboughtOversoldStrategy(Enum):
    POTENTIAL_PULLBACK = auto()
    REBOUND_MAYBE_APPROACHING = auto()
    OTHERS = auto()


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
    def update_ticks(self, code: str, date: str, period: int):
        self.register.update_all_day(code, date, period)

    def get_rsi(self, code: str) -> int:
        ticks = np.array([t[0] - t[-1] for t in self.register.get_ticks(code)])
        
        gain = ticks[ticks > 0].mean() if np.any(ticks > 0) else 0
        loss = -1 * ticks[ticks < 0].mean() if np.any(ticks < 0) else 0
        
        rs = gain / loss if loss != 0 else np.inf
        rsi = 100 - (100 / (1 + rs))
        return int(rsi)

    def momentum_strength_confirmation(self, code: str) -> MomentumStrengthConfirmation:
        rsi = self.get_rsi(code)
        if rsi > 50:
            return MomentumStrengthConfirmation.POTENTIAL_BUYING_OPPORTUNITY
        else:
            return MomentumStrengthConfirmation.BUYING_MAYBE_AVOIDED
    
    def overbought_oversold_strategy(self, code: str) -> OverboughtOversoldStrategy:
        rsi = self.get_rsi(code)
        if rsi > 70:
            return OverboughtOversoldStrategy.POTENTIAL_PULLBACK
        if rsi < 30:
            return OverboughtOversoldStrategy.REBOUND_MAYBE_APPROACHING
        return OverboughtOversoldStrategy.OTHERS

    def combination_with_ma_strategy(self, code: str) -> bool:
        ...

    