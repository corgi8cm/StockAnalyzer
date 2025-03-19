import time
import shioaji as sj
import numpy as np
from typing import List, Dict
from shioaji.data import Ticks
from abc import ABC
from enum import Enum, auto

from src import utils, retriever


class Parser(ABC):
    """A base class to parse stocks information."""

    def __init__(self, reg: retriever.Register):
        """
        Parameters
        ----------
        reg: retriever.Register
            The register for the stocks
        """
        self.register = reg


class GoldenCross(Parser):
    """A parser to assert the golden cross."""

    def __init__(self, reg: retriever.LastCount):
        """
        Parameters
        ----------
        reg: retriever.LastCount
            The last count register.
        """
        self.register = reg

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
        assert (
            long > short
        ), f"long({long}) has to be larger than short({short})"
        all_ticks = self.register.get_ticks(code)[:long]
        short_today_avg = utils.get_average(all_ticks[:short])
        short_last_avg = utils.get_average(all_ticks[1 : short + 1])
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

    def __init__(self, reg: retriever.AllDay):
        self.register = reg

    def get_rsi(self, code: str, period: int) -> int:
        ticks = np.array(
            [t[0] - t[-1] for t in self.register.get_ticks(code)[:period]]
        )

        gain = ticks[ticks > 0].mean() if np.any(ticks > 0) else 0
        loss = -1 * ticks[ticks < 0].mean() if np.any(ticks < 0) else 0

        rs = gain / loss if loss != 0 else np.inf
        rsi = 100 - (100 / (1 + rs))
        return int(rsi)

    def momentum_strength_confirmation(
        self, code: str, period: int
    ) -> MomentumStrengthConfirmation:
        rsi = self.get_rsi(code, period)
        if rsi > 50:
            return MomentumStrengthConfirmation.POTENTIAL_BUYING_OPPORTUNITY
        else:
            return MomentumStrengthConfirmation.BUYING_MAYBE_AVOIDED

    def overbought_oversold_strategy(
        self, code: str, period: int
    ) -> OverboughtOversoldStrategy:
        rsi = self.get_rsi(code, period)
        if rsi > 70:
            return OverboughtOversoldStrategy.POTENTIAL_PULLBACK
        if rsi < 30:
            return OverboughtOversoldStrategy.REBOUND_MAYBE_APPROACHING
        return OverboughtOversoldStrategy.OTHERS

    def combination_with_ma_strategy(self, code: str, period: int) -> bool: ...


class StochasticOscillator(Parser):
    """
    KD indicator.
    """
