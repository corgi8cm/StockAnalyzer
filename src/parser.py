"""Stock analysis parsers using Strategy Pattern."""

import datetime as dt
from collections.abc import Sequence

import pandas as pd

from src.retriever import Retriever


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
    
    def __init__(self) -> None:
        """Initialize RSI Analyzer."""
        self.close_prices: pd.DataFrame | None = None

    def set_close_prices(self, close_prices: pd.DataFrame) -> None:
        """Set close price data for RSI analysis."""
        self.close_prices = close_prices

    def build(
        self,
        long_term_range: int,
        short_term_range: int,
        duration: int,
    ) -> tuple[pd.DataFrame, pd.DataFrame]:
        """Update RSI analysis for all stocks and return the history as a DataFrame.
        
        Returns
        -------
        tuple[pd.DataFrame, pd.DataFrame]
            Long and short flattened RSI history records including code and name.
        """
        if self.close_prices is None:
            raise ValueError("Close prices must be set before building RSI.")
        if min(long_term_range, short_term_range, duration) <= 0:
            raise ValueError("RSI periods and history duration must be positive.")

        close_frame = self.close_prices
        header = close_frame.columns.tolist()
        short_rsis: list[pd.Series] = []
        long_rsis: list[pd.Series] = []
        for close_prices in close_frame.values:
            short_rsis.append(
                self.calculate_rsi(
                    header,
                    close_prices,
                    short_term_range,
                    duration,
                )
            )
            long_rsis.append(
                self.calculate_rsi(
                    header,
                    close_prices,
                    long_term_range,
                    duration,
                )
            )
            
        df_short_rsi = pd.DataFrame(short_rsis, index=close_frame.index)
        df_long_rsi = pd.DataFrame(long_rsis, index=close_frame.index)
        return df_long_rsi, df_short_rsi

    def calculate_rsi(
        self,
        header: Sequence[str],
        close_prices: Sequence[float],
        term_range: int,
        duration: int,
    ) -> pd.Series:
        """
        Calculate RSI for a given stock and update the history.

        Parameters
        ----------
        header : Sequence[str]
            List of column headers corresponding to close_prices.
        close_prices : Sequence[float]
            List of closing prices for the stock.
        term_range : int
            The term range for RSI calculation (e.g., 14 days).
        duration : int
            The number of days to keep in the history.
        """
        closes = close_prices[-(term_range + duration - 1):]  # Get the last (term_range + duration) closes
        headers = header[-duration:]  # Get the last (term_range + duration) closes
        rsi_dict = {}
        rsi_dict["code"] = str(close_prices[0])  # Assuming the first header is the stock code
        rsi_dict["name"] = str(close_prices[1])  # Assuming the first header is the stock code
        for i in range(duration):
            window = closes[i:term_range + i]
            rsi_value = self._compute_rsi(window)
            date_str = headers[i]  # Corresponding date for the RSI value
            rsi_dict[date_str] = rsi_value
        rsi_series = pd.Series(rsi_dict)
        return rsi_series

    @staticmethod
    def _compute_rsi(closes: Sequence[float]) -> float:
        """Compute RSI from a list of closing prices.
        
        Parameters
        ----------
        closes : Sequence[float]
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
        return round(rsi, 2)


class MACDAnalyzer:
    """Calculate MACD indicators for each stock from close-price history."""

    FAST_PERIOD = 5
    SLOW_PERIOD = 13
    SIGNAL_PERIOD = 4

    def __init__(self) -> None:
        self.close_prices: pd.DataFrame | None = None

    def set_close_prices(self, close_prices: pd.DataFrame) -> None:
        self.close_prices = close_prices

    def build(
        self,
        history_days: int,
        fast_period: int = FAST_PERIOD,
        slow_period: int = SLOW_PERIOD,
        signal_period: int = SIGNAL_PERIOD,
        calculation_days: int = 60,
    ) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
        if self.close_prices is None:
            raise ValueError("Close prices must be set before building MACD.")
        if history_days <= 0:
            raise ValueError("MACD history duration must be positive.")
        if min(fast_period, slow_period, signal_period, calculation_days) <= 0:
            raise ValueError("MACD periods and calculation duration must be positive.")
        if fast_period >= slow_period:
            raise ValueError("MACD fast period must be shorter than slow period.")
        required_columns = {"code", "name"}
        missing_columns = required_columns.difference(self.close_prices.columns)
        if missing_columns:
            raise ValueError(
                "Close prices are missing required columns: "
                + ", ".join(sorted(missing_columns))
            )
        date_columns = [
            column
            for column in self.close_prices.columns
            if column not in required_columns
        ]
        if not date_columns:
            raise ValueError("Close prices contain no date columns for MACD.")

        selected_dates = date_columns[-history_days:]
        calculation_dates = date_columns[-min(len(date_columns), calculation_days):]
        records: list[list[list[object]]] = [[], [], []]
        for _, row in self.close_prices.iterrows():
            closes = pd.to_numeric(
                row[calculation_dates], errors="coerce"
            ).astype(float)
            fast_ema = closes.ewm(
                span=fast_period, adjust=False
            ).mean()
            slow_ema = closes.ewm(
                span=slow_period, adjust=False
            ).mean()
            dif = fast_ema - slow_ema
            signal = dif.ewm(
                span=signal_period, adjust=False
            ).mean()
            histogram = (dif - signal) * 2
            for output, values in zip(
                records, (dif, signal, histogram)
            ):
                output.append(
                    [row["code"], row["name"], *values[selected_dates].tolist()]
                )

        columns = ["code", "name", *selected_dates]
        return (
            pd.DataFrame(records[0], columns=columns),
            pd.DataFrame(records[1], columns=columns),
            pd.DataFrame(records[2], columns=columns),
        )


class MovingAverageAnalyzer:
    """
    Moving Average Analyzer.
    """
    
    def __init__(self) -> None:
        """Initialize Moving Average Analyzer."""
        self.close_prices: pd.DataFrame | None = None

    def set_close_prices(self, close_prices: pd.DataFrame) -> None:
        """Set close price data for Moving Average analysis."""
        self.close_prices = close_prices

    def build(
        self,
        window_days: int,
        history_days: int = 14,
    ) -> pd.DataFrame:
        """Calculate moving averages for all stocks and return the history as a DataFrame.
        
        Parameters
        ----------
        window_days : int
            The window size for moving average calculation (e.g., 5 days).
        history_days : int, optional
            The number of days to keep in the history, by default 14.
            
        Returns
        -------
        pd.DataFrame
            DataFrame of moving averages, indexed by stock code, with dates as columns.
        """
        if self.close_prices is None:
            raise ValueError("Close prices must be set before building averages.")
        if window_days <= 0 or history_days <= 0:
            raise ValueError("Moving-average periods must be positive.")

        close_frame = self.close_prices
        header = close_frame.columns.tolist()
        ma_data: list[pd.Series] = []
        for close_prices in close_frame.values:
            ma_series = self.calculate_moving_average(
                header,
                close_prices,
                window_days,
                history_days,
            )
            ma_data.append(ma_series)
        
        df_ma = pd.DataFrame(ma_data, index=close_frame.index)
        return df_ma
    
    def calculate_moving_average(
        self,
        header: Sequence[str],
        close_prices: Sequence[float],
        window_days: int,
        history_days: int = 14
    ) -> pd.Series:
        """Calculate moving average for a single stock.
        
        Parameters
        ----------
        header : Sequence[str]
            Column names for the DataFrame.
        close_prices : Sequence[float]
            List of closing prices.
        window_days : int
            The window size for moving average calculation.
        history_days : int, optional
            The number of days to keep in the history, by default 14.
            
        Returns
        -------
        pd.Series
            Series of moving averages, indexed by date.
        """
        closes = close_prices[-(window_days + history_days - 1):]  # Get the last (window_days + history_days) closes
        headers = header[-history_days:]  # Get the last (window_days + history_days) closes
        ma_dict = {}
        ma_dict["code"] = str(close_prices[0])  # Assuming the first header is the stock code
        ma_dict["name"] = str(close_prices[1])  # Assuming the first header is the stock name
        for i in range(history_days):
            window = closes[i:window_days + i]
            ma_value = sum(window) / len(window)
            date_str = headers[i]  # Corresponding date for the MA value
            ma_dict[date_str] = ma_value
        ma_series = pd.Series(ma_dict)
        return ma_series


class VolumeMovingAverageAnalyzer:
    """Calculate rolling volume averages for each stock."""

    def __init__(self) -> None:
        self.volume: pd.DataFrame | None = None

    def set_volume(self, volume: pd.DataFrame) -> "VolumeMovingAverageAnalyzer":
        self.volume = volume
        return self

    def build(self, window_days: int, history_days: int) -> pd.DataFrame:
        if self.volume is None:
            raise ValueError("Volume data must be set before building averages.")
        if window_days <= 0 or history_days <= 0:
            raise ValueError("Volume moving-average periods must be positive.")
        if not {"code", "name"}.issubset(self.volume.columns):
            raise ValueError("Volume data must contain code and name columns.")

        date_columns = [
            column for column in self.volume.columns
            if column not in {"code", "name"}
        ]
        if not date_columns:
            raise ValueError("Volume data contains no date columns.")

        output_dates = date_columns[-history_days:]
        records: list[dict[str, object]] = []
        for _, row in self.volume.iterrows():
            volumes = pd.to_numeric(
                row[date_columns], errors="coerce"
            )
            averages = volumes.rolling(
                window=window_days,
                min_periods=window_days,
            ).mean()
            record: dict[str, object] = {
                "code": row["code"],
                "name": row["name"],
            }
            record.update(averages.loc[output_dates].to_dict())
            records.append(record)
        return pd.DataFrame(
            records, columns=["code", "name", *output_dates]
        )


class BiasAnalyzer:
    """BIAS (Bias Ratio) Analyzer."""
    
    def __init__(self) -> None:
        """Initialize BIAS Analyzer."""
        self.close_prices: pd.DataFrame | None = None
        self.day_avg: pd.DataFrame | None = None

    def set_close_prices(self, close_prices: pd.DataFrame) -> "BiasAnalyzer":
        """Set close price data for BIAS analysis."""
        self.close_prices = close_prices
        return self

    def set_day_avg(self, day_avg: pd.DataFrame) -> "BiasAnalyzer":
        """Set the daily average DataFrame for BIAS analysis."""
        self.day_avg = day_avg
        return self

    def build(self) -> pd.DataFrame:
        """Calculate BIAS ratios for all stocks and return the history as a DataFrame.
        
        Returns
        -------
        pd.DataFrame
            DataFrame of BIAS ratios, indexed by stock code, with dates as columns.
        """
        if self.close_prices is None or self.day_avg is None:
            raise ValueError("Close prices and day averages must be set before building BIAS ratios.")
        close_frame = self.close_prices
        average_frame = self.day_avg
        if not close_frame.index.equals(average_frame.index):
            raise ValueError("Close prices and day-average stock indexes differ.")
        if not average_frame.columns.isin(close_frame.columns).all():
            raise ValueError(
                "Day-average columns must be present in close-price columns."
            )

        bias_data: list[pd.Series] = []
        aligned_close_frame = close_frame.loc[:, average_frame.columns]
        header = aligned_close_frame.columns.tolist()
        for close_prices, day_avg in zip(
            aligned_close_frame.values, average_frame.values
        ):
            bias_series = self.calculate_bias_ratio(close_prices, day_avg, header)
            bias_data.append(bias_series)
        
        df_bias = pd.DataFrame(bias_data, index=close_frame.index)
        return df_bias
    
    def calculate_bias_ratio(
        self,
        close_prices: Sequence[float],
        day_avg: Sequence[float],
        header: Sequence[str],
    ) -> pd.Series:
        """Calculate BIAS ratio for a single stock.
        
        Parameters
        ----------
        close_prices : Sequence[float]
            List of closing prices.
        day_avg : Sequence[float]
            List of daily averages.
        header : Sequence[str]
            Column names for the DataFrame.

        Returns
        -------
        pd.Series
            Series of BIAS ratios, indexed by date.
        """
        bias_dict = {}
        bias_dict["code"] = str(close_prices[0])  # Assuming the first header is the stock code
        bias_dict["name"] = str(close_prices[1])  # Assuming the first header is the stock name
        close_prices = close_prices[-len(day_avg[2:]):]  # Align close prices with day averages
        day_avg = day_avg[2:]  # Skip the first two elements (code and name)
        headers = header[-len(day_avg):]  # Align headers with day averages
        for i, (close, avg) in enumerate(zip(close_prices, day_avg)):
            date_str = headers[i]
            if avg == 0:
                bias_dict[date_str] = 0
            else:
                bias_dict[date_str] = round((close - avg) / avg * 100, 2)
        return pd.Series(bias_dict)


class VolumeAnalyzer:
    """Volume trend analyzer."""
    
    def __init__(self, retriever: Retriever) -> None:
        """Initialize Volume Analyzer."""
        self.retriever = retriever
        self.volume_ratios: dict[str, float] = {}

    def analyze(
        self,
        code: str,
        long_term_range: int,
        short_term_range: int,
        end_date: dt.date | None = None,
    ) -> float | None:
        """Analyze volume trend.
        
        Parameters
        ----------
        code : str
            Stock code.
        long_term_range : int
            Long-term range in days.
        short_term_range : int
            Short-term range in days.
        end_date : datetime.date, optional
            End date for retrieving volume history. Defaults to today.
            
        Returns
        -------
        float | None
            Volume ratio or None if not available.
        """
        end_date = end_date or dt.date.today()
        kbar = self.retriever.get_kbars(code, end_date, long_term_range)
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


class IncreaseRateAnalyzer:
    """Increase Rate Analyzer."""
    
    def __init__(self) -> None:
        """Initialize Increase Rate Analyzer."""
        self.close_prices: pd.DataFrame | None = None

    def set_close_prices(self, close_prices: pd.DataFrame) -> "IncreaseRateAnalyzer":
        """Set close price data for increase rate analysis."""
        self.close_prices = close_prices
        return self

    def build(self, duration: int) -> pd.DataFrame:
        """Calculate increase rates for all stocks and return the history as a DataFrame.
        
        Parameters
        ----------
        duration : int
            The number of days to calculate the increase rate over.
            
        Returns
        -------
        pd.DataFrame
            DataFrame of increase rates, indexed by stock code, with dates as columns.
        """
        if self.close_prices is None:
            raise ValueError("Close prices must be set before building increase rates.")
        
        if duration <= 0:
            raise ValueError("Increase-rate duration must be positive.")
        close_frame = self.close_prices
        increase_rate_data: list[pd.Series] = []
        header = close_frame.columns.tolist()
        for close_prices in close_frame.values:
            increase_rate_series = self.calculate_increase_rate(close_prices, header, duration)
            increase_rate_data.append(increase_rate_series)
        
        df_increase_rate = pd.DataFrame(increase_rate_data, index=close_frame.index)
        return df_increase_rate

    def calculate_increase_rate(
        self,
        close_prices: Sequence[float],
        header: Sequence[str],
        duration: int
    ) -> pd.Series:
        """Calculate increase rate for a single stock.
        
        Parameters
        ----------
        close_prices : Sequence[float]
            List of closing prices.
        header : Sequence[str]
            Column names for the DataFrame.
        duration : int
            The number of days to calculate the increase rate over.

        Returns
        -------
        pd.Series
            Series of increase rates, indexed by date.
        """
        increase_rate_dict = {}
        increase_rate_dict["code"] = str(close_prices[0])  # Assuming the first header is the stock code
        increase_rate_dict["name"] = str(close_prices[1])  # Assuming the first header is the stock name

        prices_list = list(close_prices[2:])
        for j, prices in enumerate([prices_list[i:i + duration] for i in range(len(prices_list) - duration + 1)]):
            if len(prices) < duration:
                continue
            counter = 0
            for i, p in enumerate(prices):
                if i == 0:
                    continue
                if p > prices[i - 1]:
                    counter += 1
            increase_rate = round(counter / duration * 100, 2) if duration > 1 else 0
            date_str = header[2 + duration + j - 1]  # Corresponding date for the increase rate value
            increase_rate_dict[date_str] = increase_rate
        return pd.Series(increase_rate_dict)