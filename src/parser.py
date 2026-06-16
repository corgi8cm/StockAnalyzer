"""Stock analysis parsers using Strategy Pattern."""

import logging
import pdb
import pandas as pd

from abc import ABC, abstractmethod
from typing import List, Dict, Optional, Tuple
from datetime import datetime

from shioaji.data import Kbars
from src.retriever import Retriever
from src.data_processor import DateCalculator

logger = logging.getLogger(__name__)


class RSIAnalyzer:
    """
    RSI (Relative Strength Index) Analyzer.
    
    Analysis Strategies:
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
    
    def __init__(self, close_prices: pd.DataFrame):
        """Initialize RSI Analyzer.
        
        Parameters
        ----------
        close_prices : pd.DataFrame
            DataFrame containing close price data (rows: stock codes, columns: dates).
        """
        self.close_prices: pd.DataFrame = close_prices
        self.rsi_history: Dict[str, List[Dict[str, float]]] = {}
        self.short_rsi_dict: Dict[str, List[float]] = {}
        self.long_rsi_dict: Dict[str, List[float]] = {}

    def update(
        self,
        long_term_range: int,
        short_term_range: int,
        duration: int,
    ) -> None:
        for c in self.close_prices.index:
            self.calculate(
                str(c),
                long_term_range,
                short_term_range,
                duration,
            )

    def calculate(
        self,
        code: str,
        long_term_range: int,
        short_term_range: int,
        duration: int,
    ) -> None:
        """Update RSI analysis for a stock code.
        
        Parameters
        ----------
        code : str
            Stock code.
        long_term_range : int
            Long-term RSI range in days.
        short_term_range : int
            Short-term RSI range in days.
        duration : int
            Duration for history tracking in days.
        """
        self._calculate_rsi(code, long_term_range, short_term_range, duration)

    def _calculate_rsi(
        self,
        code: str,
        long_term_range: int,
        short_term_range: int,
        duration: int,
    ) -> None:
        """Calculate RSI metrics for a stock.
        
        Parameters
        ----------
        code : str
            Stock code.
        long_term_range : int
            Long-term RSI range in days.
        short_term_range : int
            Short-term RSI range in days.
        duration : int
            Duration for history tracking in days.
        """
        # Get close prices for the stock from DataFrame (code is the index)
        if int(code) not in self.close_prices.index:
            logger.warning(f"No close price data found for {code}")
            return
        
        closes_series = self.close_prices.loc[int(code)]
        # Drop non-numeric columns (e.g., "name") to keep only price data
        closes_series = closes_series.drop("name", errors="ignore")
        # Filter out NaN values and convert to sorted list of (date, close) tuples
        closes_dict = closes_series[closes_series.notna()].to_dict()
        closes_list = sorted(closes_dict.items())
        
        if len(closes_list) < max(long_term_range, short_term_range):
            logger.warning(f"Insufficient data for {code}: {len(closes_list)} records")
            return
        
        # Calculate short-term and long-term RSI
        short_rsi_values = []
        long_rsi_values = []
        
        for i in range(len(closes_list) - max(long_term_range, short_term_range) + 1):
            # Short-term RSI
            short_closes = [c[1] for c in closes_list[i:i + short_term_range]]
            short_rsi = self._compute_rsi(short_closes)
            short_rsi_values.append(short_rsi)
            
            # Long-term RSI
            long_closes = [c[1] for c in closes_list[i:i + long_term_range]]
            long_rsi = self._compute_rsi(long_closes)
            long_rsi_values.append(long_rsi)
        
        # Store results
        self.short_rsi_dict[code] = short_rsi_values
        self.long_rsi_dict[code] = long_rsi_values
        
        # Store history for the specified duration
        history_window = min(duration, len(closes_list))
        for i, (date, close) in enumerate(closes_list[-history_window:]):
            if code not in self.rsi_history:
                self.rsi_history[code] = []
            
            # Calculate the index in the RSI values list
            rsi_list_idx = len(closes_list) - history_window + i - (len(closes_list) - len(short_rsi_values))
            
            short_rsi = short_rsi_values[rsi_list_idx] if 0 <= rsi_list_idx < len(short_rsi_values) else None
            long_rsi = long_rsi_values[rsi_list_idx] if 0 <= rsi_list_idx < len(long_rsi_values) else None
            
            self.rsi_history[code].append({
                "date": date,
                "short_rsi": short_rsi,
                "long_rsi": long_rsi,
            })

    def get_latest_rsi(self, code: str, is_long_term: bool = False) -> Optional[float]:
        """Get the latest RSI value for a stock.
        
        Parameters
        ----------
        code : str
            Stock code.
        is_long_term : bool
            If True, return long-term RSI; otherwise return short-term RSI.
            
        Returns
        -------
        Optional[float]
            Latest RSI value or None if not available.
        """
        if is_long_term:
            values = self.long_rsi_dict.get(code, [])
        else:
            values = self.short_rsi_dict.get(code, [])
        
        return values[-1] if values else None

    @staticmethod
    def _compute_rsi(closes: List[float]) -> float:
        """Compute RSI from a list of closing prices.
        
        Parameters
        ----------
        closes : List[float]
            List of closing prices.
            
        Returns
        -------
        float
            RSI value (0-100).
        """
        if len(closes) < 2:
            return 0.0
        
        changes = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
        gains = sum(max(c, 0) for c in changes)
        losses = abs(sum(min(c, 0) for c in changes))
        
        avg_gain = gains / (len(changes) - 1) if len(changes) > 1 else 0
        avg_loss = losses / (len(changes) - 1) if len(changes) > 1 else 0
        
        if avg_loss == 0:
            return 100.0 if avg_gain > 0 else 0.0
        
        rs = avg_gain / avg_loss
        rsi = 100 - (100 / (1 + rs))
        return rsi


class BiasAnalyzer:
    """BIAS (Bias Ratio) Analyzer."""
    
    def __init__(
        self, 
        close_prices: pd.DataFrame,
        short_ma: pd.DataFrame,
        long_ma: pd.DataFrame
    ):
        """Initialize BIAS Analyzer."""
        self.close_prices: pd.DataFrame = close_prices
        self.short_ma: pd.DataFrame = short_ma
        self.long_ma: pd.DataFrame = long_ma
        self.short_bias_ratios: Dict[str, float] = {}
        self.long_bias_ratios: Dict[str, float] = {}

    def calculate_bias(self, close_price: float, ma: float) -> float:
        """Calculate BIAS ratios for a stock."""
        if ma == 0:
            return 0.0
        bias_ratio = (close_price - ma) / ma * 100
        return bias_ratio.round(2)

    def get_short_bias_ratio(self) -> Dict[str, float]:
        """Get the short-term BIAS ratios for all stocks."""
        for code in self.close_prices.index:
            if int(code) not in self.close_prices.index or int(code) not in self.short_ma.index:
                logger.warning(f"Missing data for {code} in close prices or short MA")
                continue
            
            recent_close = self.close_prices.loc[int(code)].drop("name", errors="ignore").dropna().iloc[-1]
            recent_short_ma = self.short_ma.loc[int(code)].drop("name", errors="ignore").dropna().iloc[-1]
            bias_ratio = self.calculate_bias(recent_close, recent_short_ma)
            self.short_bias_ratios[code] = bias_ratio
        
        return self.short_bias_ratios

    def get_long_bias_ratio(self) -> Dict[str, float]:
        """Get the long-term BIAS ratios for all stocks."""
        for code in self.close_prices.index:
            if int(code) not in self.close_prices.index or int(code) not in self.long_ma.index:
                logger.warning(f"Missing data for {code} in close prices or long MA")
                continue
            
            recent_close = self.close_prices.loc[int(code)].drop("name", errors="ignore").dropna().iloc[-1]
            recent_long_ma = self.long_ma.loc[int(code)].drop("name", errors="ignore").dropna().iloc[-1]
            bias_ratio = self.calculate_bias(recent_close, recent_long_ma)
            self.long_bias_ratios[code] = bias_ratio
        
        return self.long_bias_ratios


class VolumeAnalyzer:
    """Volume trend analyzer."""
    
    def __init__(self, retriever: Retriever):
        """Initialize Volume Analyzer."""
        super().__init__(retriever)
        self.volume_ratios: Dict[str, float] = {}

    def analyze(self, code: str, long_term_range: int, short_term_range: int) -> Optional[float]:
        """Analyze volume trend.
        
        Parameters
        ----------
        code : str
            Stock code.
        long_term_range : int
            Long-term range in days.
        short_term_range : int
            Short-term range in days.
            
        Returns
        -------
        Optional[float]
            Volume ratio or None if not available.
        """
        kbar = self.retriever.get_kbars(code)
        if kbar is None or len(kbar.Volume) < long_term_range:
            return None
        
        recent_volume = sum(kbar.Volume[-short_term_range:]) / short_term_range
        historical_volume = sum(kbar.Volume[-long_term_range:]) / long_term_range
        
        if historical_volume == 0:
            return None
        
        ratio = recent_volume / historical_volume
        self.volume_ratios[code] = ratio
        return ratio

    def update(self, code: str, long_term_range: int) -> None:
        """Update volume analysis for a stock."""
        self.analyze(code, long_term_range, 1)
