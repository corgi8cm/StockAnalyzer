import time
import datetime
import shioaji as sj
import numpy as np
import logging

from typing import List, Dict
from shioaji.data import Ticks, Kbars
from abc import ABC
from enum import Enum, auto

from src.retriever import Retriever
from src import utils

logger = logging.getLogger(__name__)

class RSIParser(ABC):
    """A base class to parse stocks RSI information."""
    def __init__(self, retriever: Retriever):
        """
        Parameters
        ----------
        retriever: Retriever
            The retriever for the stocks.
        """
        self.retriever = retriever

    def update(self, code: str, kbar: Kbars, days: int):
        """Update the information for a stock code."""
        raise NotImplementedError
    

class GoldenCross(RSIParser):
    ...


class RSI(RSIParser):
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
    def __init__(self, retriever: Retriever):
        """
        Parameters
        ----------
        retriever: Retriever
            The retriever for the stocks.
        """
        super().__init__(retriever)
        self.long_rsi_dict: Dict[str, int] = {}
        self.short_rsi_dict: Dict[str, int] = {}

    def calculate_rsi(self, variations: List[float], days: int) -> float:
        """Calculate the RSI for a given stock code and date range."""
        if len(variations) < days:
            raise ValueError(
                f"Not enough data to calculate RSI: only {len(variations)} variations available, but {days} required"
            )
        variations = variations[-days:]
        gain_loss = [0, 0]
        for v in variations:
            if v > 0:
                gain_loss[0] += v
            else:
                gain_loss[1] += v
        gain_loss[0] = gain_loss[0] / days
        gain_loss[1] = gain_loss[1] / days
        if gain_loss[1] == 0:
            return 100

        rs = gain_loss[0] / (-1 * gain_loss[1])
        return 100 - (100 / (1 + rs))

    def update(self, code: str, long_term: int, short_term: int) -> bool:
        kbar = self.retriever.kbars.get(code, None)
        if kbar is None:
            raise ValueError(f"Kbar data for {code} not found")
        variations = self.retriever.get_variation(kbar)
        if len(variations) < long_term + 1:
            raise ValueError(
                f"Not enough data to calculate RSI for {code}: only {len(variations)} variations available, but {long_term} required"
            )
        long_rsi = self.calculate_rsi(variations, long_term)
        short_rsi = self.calculate_rsi(variations, short_term)
        self.long_rsi_dict[code] = long_rsi
        self.short_rsi_dict[code] = short_rsi
        return True

    def get_rsi(self, code: str, long_term: bool) -> float:
        if long_term:
            return self.long_rsi_dict.get(code, None)
        return self.short_rsi_dict.get(code, None)

    def near_golden_cross(self, code: str) -> bool:
        if self.get_rsi(code, False) is None or self.get_rsi(code, True) is None:
            raise ValueError(f"RSI for {code} not found")
        condition = []
        condition.append(self.short_rsi_dict[code] < self.long_rsi_dict[code])
        diff = self.short_rsi_dict[code] - self.long_rsi_dict[code] < 5
        c = True if diff > -2.5 and diff < 0 else False
        condition.append(c)
        return all(condition)

    def is_underestimated(self, code: str, long_term: bool) -> bool:
        if self.get_rsi(code, long_term) is None:
            raise ValueError(f"RSI for {code} not found")
        return self.get_rsi(code, long_term) < 30