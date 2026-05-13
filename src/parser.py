import time
import datetime
import shioaji as sj
import numpy as np
from typing import List, Dict
from shioaji.data import Ticks
from abc import ABC
from enum import Enum, auto

from src.retriever import Retriever
from src import utils


class Parser(ABC):
    """A base class to parse stocks information."""
    def __init__(self, retriever: Retriever):
        """
        Parameters
        ----------
        retriever: Retriever
            The retriever for the stocks.
        """
        self.retriever = retriever

    def update(self, code: str):
        """Update the information for a stock code."""
        raise NotImplementedError
    

class GoldenCross(Parser):
    ...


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
    def __init__(self, retriever: Retriever):
        """
        Parameters
        ----------
        retriever: Retriever
            The retriever for the stocks.
        """
        super().__init__(retriever)
        self.rsi_dict: Dict[str, int] = {}

    def update(self, code: str, end_dt: datetime.date, days: int) -> int:
        variations = self.retriever.get_variation(code, end_dt, days)
        gain_loss = [0, 0]
        for v in variations:
            if v > 0:
                gain_loss[0] += v
            else:
                gain_loss[1] += v
        gain_loss[0] = gain_loss[0] / days
        gain_loss[1] = gain_loss[1] / days
        if gain_loss[1] == 0:
            self.rsi_dict[code] = 100
            return 100

        rs = gain_loss[0] / (-1 * gain_loss[1])
        rsi = 100 - (100 / (1 + rs))
        self.rsi_dict[code] = rsi
        return rsi
    
    def get_rsi(self, code: str):
        return self.rsi_dict.get(code, None)

    def is_underestimated(self, code: str) -> bool:
        rsi = self.get_rsi(code)
        return rsi < 30