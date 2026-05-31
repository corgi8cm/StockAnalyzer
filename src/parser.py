import time
import datetime
import shioaji as sj
import numpy as np
import logging
import pdb

from typing import List, Dict, Tuple
from shioaji.data import Ticks, Kbars
from abc import ABC
from enum import Enum, auto

from src.retriever import Retriever
from src import utils

logger = logging.getLogger(__name__)

class Parser(ABC):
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
        self.long_rsi_dict: Dict[str, int] = {}
        self.short_rsi_dict: Dict[str, int] = {}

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
            logger.error(f"Kbar data for {code} not found")
            return False
        
        try:
            variations = self.get_variation(kbar)
        except ValueError as e:
            logger.error(f"Error occurred while retrieving variation for {code}: {e}")
            return False
        
        if len(variations) < long_term + 1:
            logger.error(
                f"Not enough data to calculate RSI for {code}: only {len(variations)} variations available, but {long_term} required"
            )
            return False
        
        try:
            long_rsi = self.calculate_rsi(variations, long_term)
            short_rsi = self.calculate_rsi(variations, short_term)
        except ValueError as e:
            logger.error(f"Error occurred while calculating RSI for {code}: {e}")
            return False

        self.long_rsi_dict[code] = round(long_rsi, 2)
        self.short_rsi_dict[code] = round(short_rsi, 2)
        return True

    def get_rsi(self, code: str, long_term: bool) -> float | None:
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
    

class Volume(Parser):
    def __init__(self, retriever: Retriever):
        """
        Parameters
        ----------
        retriever: Retriever
            The retriever for the stocks.
        """
        super().__init__(retriever)
        self.avg_volume_dict: Dict[str, List[int]] = {}
        
    def get_volume(
        self,
        ts: List[int],
        volumes: List[int]
    ) -> List[Tuple[str, int]]:
        """Return a dictionary mapping date strings to volumes."""
        daily_volumes = []
        for t, volume in zip(ts, volumes):
            date_key = datetime.datetime.fromtimestamp(t / 1e9).strftime('%Y-%m-%d')
            daily_volumes.append((date_key, volume))
        return daily_volumes
    
    def calculate_avg_volume(self, volumes: List[Tuple[str, int]]) -> List[int]:
        """Calculate the average volume for a given stock code and date range."""
        avg_volume: Dict[str, int] = {}
        day_counter: Dict[str, int] = {}
        for vol in volumes:
            avg_volume[vol[0]] = avg_volume.get(vol[0], 0) + vol[1]
            day_counter[vol[0]] = day_counter.get(vol[0], 0) + 1
        for date in avg_volume:
            avg_volume[date] = avg_volume[date] / day_counter[date]        
        return list(avg_volume.values())
    
    def calculate_volume_ratio(
        self, 
        code: str, 
        long_term: int, 
        short_term: int
    ) -> float:
        """Calculate the volume ratio for a given stock code and date range."""
        avg_volumes = self.avg_volume_dict.get(code, [])
        if len(avg_volumes) < long_term:
            raise ValueError(
                f"Not enough data to calculate volume ratio: only {len(avg_volumes)} average volumes available, but {long_term} required"
            )
        return round(avg_volumes[-short_term] / avg_volumes[-long_term], 2)
    
    def update(self, code: str, long_term: int, short_term: int) -> bool:
        kbar = self.retriever.kbars.get(code, None)
        if kbar is None:
            logger.error(f"Kbar data for {code} not found")
            return False
        
        try:            
            volumes = self.get_volume(kbar.ts, kbar.Volume)
        except ValueError as e:
            logger.error(f"Error occurred while retrieving volume for {code}: {e}")
            return False
        
        avg_volumes = self.calculate_avg_volume(volumes)
        if len(avg_volumes) < long_term:
            logger.error(
                f"Not enough data to calculate average volume for {code}: only {len(avg_volumes)} days available, but {long_term} required"
            )
            return False
        
        self.avg_volume_dict[code] = avg_volumes
        return True