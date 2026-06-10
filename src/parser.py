"""Stock analysis parsers using Strategy Pattern."""

import logging
from abc import ABC, abstractmethod
from typing import List, Dict, Optional, Tuple
from datetime import datetime

from shioaji.data import Kbars
from src.retriever import Retriever
from src.data_processor import DateCalculator

logger = logging.getLogger(__name__)


class StockAnalyzer(ABC):
    """Base class for stock analyzers (Strategy Pattern)."""
    
    def __init__(self, retriever: Retriever):
        """Initialize analyzer with data retriever.
        
        Parameters
        ----------
        retriever : Retriever
            The retriever for the stocks.
        """
        self.retriever = retriever

    @abstractmethod
    def analyze(self, code: str, *args, **kwargs) -> Optional[float]:
        """Analyze a stock and return result."""
        raise NotImplementedError


class RSIAnalyzer(StockAnalyzer):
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
    
    def __init__(self, retriever: Retriever):
        """Initialize RSI Analyzer.
        
        Parameters
        ----------
        retriever : Retriever
            The retriever for the stocks.
        """
        super().__init__(retriever)
        self.rsi_history: Dict[str, List[Dict[str, float]]] = {}
        self.short_rsi_dict: Dict[str, List[float]] = {}
        self.long_rsi_dict: Dict[str, List[float]] = {}

    def update(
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
        kbar = self.retriever.kbars.get(code)
        if kbar is None or len(kbar.Close) == 0:
            logger.warning(f"No kbar data found for {code}")
            return
        
        self._calculate_rsi(
            code, kbar, long_term_range, short_term_range, duration
        )

    def _calculate_rsi(
        self,
        code: str,
        kbar: Kbars,
        long_term_range: int,
        short_term_range: int,
        duration: int,
    ) -> None:
        """Calculate RSI metrics for a stock."""
        daily_closings = self._get_daily_closings(kbar)
        closes_list = sorted(daily_closings.items())
        
        # Calculate short-term and long-term RSI
        short_rsi_values = []
        long_rsi_values = []
        
        for i in range(len(closes_list) - max(long_term_range, short_term_range)):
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
        for i, (date, close) in enumerate(closes_list[-duration:]):
            if code not in self.rsi_history:
                self.rsi_history[code] = []
            
            short_idx = (
                len(closes_list) - 
                duration + i - 
                (len(closes_list) - len(short_rsi_values))
            )
            long_idx = (
                len(closes_list) - 
                duration + i - 
                (len(closes_list) - len(long_rsi_values))
            )
            
            short_rsi = short_rsi_values[short_idx] if 0 <= short_idx < len(short_rsi_values) else None
            long_rsi = long_rsi_values[long_idx] if 0 <= long_idx < len(long_rsi_values) else None
            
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

    def analyze(self, code: str, *args, **kwargs) -> Optional[float]:
        """Analyze stock RSI (returns latest short-term RSI).
        
        Parameters
        ----------
        code : str
            Stock code.
        *args, **kwargs
            Additional arguments (for interface compatibility).
            
        Returns
        -------
        Optional[float]
            Latest short-term RSI value or None if not available.
        """
        return self.get_latest_rsi(code, is_long_term=False)

    @staticmethod
    def _get_daily_closings(kbar: Kbars) -> Dict[str, float]:
        """Extract daily closing prices from kbar data."""
        daily_closings = {}
        for t, close in zip(kbar.ts, kbar.Close):
            date_key = DateCalculator.timestamp_to_date(t)
            if date_key not in daily_closings:
                daily_closings[date_key] = close
            else:
                daily_closings[date_key] = close  # Keep latest
        return daily_closings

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


class VolumeAnalyzer(StockAnalyzer):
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
        kbar = self.retriever.kbars.get(code)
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
