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
    
    def __init__(self):
        """Initialize RSI Analyzer."""
        self.close_prices: pd.DataFrame = None
        self.rsi_history: Dict[str, List[Dict[str, float]]] = {}

    def set_close_prices(self, close_prices: pd.DataFrame) -> None:
        """Set close price data for RSI analysis."""
        self.close_prices = close_prices

    def build(
        self,
        long_term_range: int,
        short_term_range: int,
        duration: int,
    ) -> pd.DataFrame:
        """Update RSI analysis for all stocks and return the history as a DataFrame.
        
        Returns
        -------
        pd.DataFrame
            Flattened RSI history records including code and name.
        """
        self.rsi_history = {}

        for c in self.close_prices.index:
            self.calculate_rsi(
                str(c),
                long_term_range,
                short_term_range,
                duration,
            )
            
        # Transform the RSI history into a DataFrame for easier analysis and visualization
        records = []
        name_map = self.close_prices["name"].to_dict() if "name" in self.close_prices.columns else {}
        
        for code_str, history in self.rsi_history.items():
            idx = int(code_str) if code_str.isdigit() else code_str
            name = name_map.get(idx, "")
            for item in history:
                record = {"code": code_str, "name": name}
                record.update(item)
                records.append(record)
                
        return pd.DataFrame(records)

    def calculate_rsi(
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
    
    def __init__(self):
        """Initialize BIAS Analyzer."""
        self.close_prices: pd.DataFrame = None

    def set_close_prices(self, close_prices: pd.DataFrame) -> None:
        """Set close price data for BIAS analysis."""
        self.close_prices = close_prices

    def get_bias_ratio(self, df_ma: pd.DataFrame) -> pd.DataFrame:
        """Calculate bias ratios for all overlapping dates and return as a DataFrame.
        
        Parameters
        ----------
        df_ma : pd.DataFrame
            DataFrame containing moving average values, indexed by stock code,
            with dates as columns.
            
        Returns
        -------
        pd.DataFrame
            DataFrame of bias ratios, indexed by stock code, with dates as columns.
        """
        all_bias_data = []

        for code in self.close_prices.index:
            code_str = str(code) # Ensure code is string for df_ma lookup
            if code_str not in df_ma.index:
                logger.warning(f"Missing MA data for {code_str}")
                continue
            
            # Extract series and drop non-numeric column 'name' if present
            # Ensure the series are numeric and indexed by date
            prices_series = self.close_prices.loc[code].drop("name", errors="ignore").dropna()
            ma_series = df_ma.loc[code_str].drop("name", errors="ignore").dropna()
            
            # Convert index to datetime for proper comparison and intersection
            # Assuming date columns are in YYYYMMDD format string
            prices_dates = pd.to_datetime(prices_series.index, format="%Y%m%d", errors="coerce")
            ma_dates = pd.to_datetime(ma_series.index, format="%Y%m%d", errors="coerce")

            # Filter out invalid dates (NaT) and reindex with datetime objects
            prices_series = prices_series[prices_dates.notna()]
            prices_series.index = prices_dates[prices_dates.notna()]
            
            ma_series = ma_series[ma_dates.notna()]
            ma_series.index = ma_dates[ma_dates.notna()]

            # Find common dates
            common_dates = prices_series.index.intersection(ma_series.index)
            
            if common_dates.empty:
                logger.warning(f"No common dates for {code_str} between close prices and MA.")
                continue
            
            # Sort common dates to ensure chronological order
            common_dates = sorted(common_dates)

            for date_obj in common_dates:
                date_str = date_obj.strftime("%Y%m%d")
                close_price = prices_series.loc[date_obj]
                ma_value = ma_series.loc[date_obj]
                
                if ma_value != 0:
                    bias = ((close_price - ma_value) / ma_value) * 100
                    all_bias_data.append({"code": code_str, "date": date_str, "bias_ratio": round(float(bias), 2)})
                else:
                    all_bias_data.append({"code": code_str, "date": date_str, "bias_ratio": 0.0}) # Handle zero MA case
        
        if not all_bias_data:
            return pd.DataFrame(columns=["code", "name"]) # Return empty DataFrame if no data

        df_raw_bias = pd.DataFrame(all_bias_data)
        df_pivoted = df_raw_bias.pivot(index="code", columns="date", values="bias_ratio").reset_index()
        df_pivoted.columns.name = None # Remove the 'date' name from columns

        # Add 'name' column from self.close_prices
        if "name" in self.close_prices.columns:
            name_map = self.close_prices["name"].to_dict()
            # Ensure name_map keys are strings if df_pivoted index is string
            name_map_str_keys = {str(k): v for k, v in name_map.items()}
            df_pivoted.insert(1, "name", df_pivoted["code"].map(lambda k: name_map_str_keys.get(k, "")))
        
        # Sort date columns chronologically, keeping 'code' and 'name' first
        date_columns = [col for col in df_pivoted.columns if col not in ["code", "name"]]
        sorted_date_columns = sorted(date_columns, key=lambda x: datetime.strptime(x, "%Y%m%d"))
        df_result = df_pivoted[["code", "name"] + sorted_date_columns]

        return df_result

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
