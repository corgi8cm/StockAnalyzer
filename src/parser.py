"""Technical indicators computed for every stock at once.

Each analyzer takes a wide frame with ``code`` and ``name`` columns followed
by one column per trading date (oldest first) and returns a frame of the same
shape limited to the requested history.
"""

import datetime as dt
import logging
from collections.abc import Sequence

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from src.clock import taipei_today
from src.constants import TARGET_PRICE_STRATEGIES
from src.data_processor import in_date_order
from src.models import AnalysisConfig
from src.retriever import Retriever

logger = logging.getLogger(__name__)

_LABEL_COLUMNS = ("code", "name")


def _date_columns(frame: pd.DataFrame) -> list[object]:
    """The frame's session columns, oldest first (stock data written before
    4.17.0 could list a session out of order)."""
    return in_date_order(column for column in frame.columns if column not in _LABEL_COLUMNS)


def _require_labels(frame: pd.DataFrame, indicator: str) -> None:
    missing = set(_LABEL_COLUMNS).difference(frame.columns)
    if missing:
        raise ValueError(
            f"{indicator} input is missing required columns: "
            + ", ".join(sorted(missing))
        )


def _require_price_history(
    close_prices: pd.DataFrame,
    required_days: int,
    indicator: str,
) -> None:
    """Fail clearly when there are too few date columns for an indicator."""
    available_days = len(_date_columns(close_prices))
    if available_days < required_days:
        raise ValueError(
            f"{indicator} needs {required_days} days of close prices but only "
            f"{available_days} are available; download a longer kbar history "
            "or shorten the indicator history."
        )


def _numeric_values(frame: pd.DataFrame, columns: Sequence[object]) -> np.ndarray:
    """Return ``columns`` as a float matrix; non-numeric cells become NaN."""
    return (
        frame.loc[:, list(columns)]
        .apply(pd.to_numeric, errors="coerce")
        .to_numpy(dtype=float)
    )


def _window_sums(values: np.ndarray, window: int) -> np.ndarray:
    """Exact sums of each run of ``window`` consecutive columns.

    Column ``k`` of the result covers input columns ``k .. k + window - 1``;
    any NaN in a window makes that sum NaN. Unlike a rolling sum, every window
    is summed from scratch, so flat prices give exactly zero.
    """
    return sliding_window_view(values, window, axis=1).sum(axis=-1)


def _labelled_frame(
    source: pd.DataFrame,
    dates: Sequence[object],
    values: np.ndarray,
    stringify_labels: bool = True,
    index: pd.Index | None = None,
) -> pd.DataFrame:
    labels = source.loc[:, list(_LABEL_COLUMNS)]
    if stringify_labels:
        labels = labels.astype(str)
    result = pd.DataFrame(values, columns=list(dates), index=source.index)
    result = pd.concat([labels, result], axis=1)
    if index is not None:
        result.index = index
    return result


def _rsi_values(closes: np.ndarray, term_range: int) -> np.ndarray:
    """RSI for each date with ``term_range`` prior price changes.

    Column ``k`` is the RSI at close column ``k + term_range``.
    """
    changes = np.diff(closes, axis=1)
    gains = _window_sums(np.where(changes > 0, changes, np.where(np.isnan(changes), np.nan, 0.0)), term_range)
    losses = _window_sums(np.where(changes < 0, -changes, np.where(np.isnan(changes), np.nan, 0.0)), term_range)
    with np.errstate(divide="ignore", invalid="ignore"):
        rsi = 100 - 100 / (1 + gains / losses)
    rsi = np.where(losses == 0, np.where(gains > 0, 100.0, 0.0), rsi)
    # Keep NaN windows NaN (the comparisons above are False for NaN).
    return np.round(np.where(np.isnan(gains), np.nan, rsi), 2)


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

    A ``term_range``-period RSI uses ``term_range`` price changes (simple
    averages), i.e. ``term_range + 1`` closes per date.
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
        """Return long- and short-term RSI for the last ``duration`` dates."""
        if self.close_prices is None:
            raise ValueError("Close prices must be set before building RSI.")
        if min(long_term_range, short_term_range, duration) <= 0:
            raise ValueError("RSI periods and history duration must be positive.")
        _require_labels(self.close_prices, "RSI")
        _require_price_history(
            self.close_prices,
            max(long_term_range, short_term_range) + duration,
            "RSI",
        )
        return (
            self._build_one(long_term_range, duration),
            self._build_one(short_term_range, duration),
        )

    def _build_one(self, term_range: int, duration: int) -> pd.DataFrame:
        assert self.close_prices is not None
        dates = _date_columns(self.close_prices)
        closes = _numeric_values(self.close_prices, dates)
        rsi = _rsi_values(closes, term_range)
        return _labelled_frame(self.close_prices, dates[-duration:], rsi[:, -duration:])

    @staticmethod
    def _compute_rsi(closes: Sequence[float]) -> float:
        """RSI (0-100) of one window, using every change in ``closes``."""
        if len(closes) < 2:
            return 0.0
        values = np.asarray([closes], dtype=float)
        return float(_rsi_values(values, len(closes) - 1)[0, -1])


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
        """Return DIF, Signal and Histogram=(DIF-Signal)*2 for the last dates.

        EMAs start from the most recent ``calculation_days`` closes, or from
        the first output date when ``history_days`` is longer.
        """
        if self.close_prices is None:
            raise ValueError("Close prices must be set before building MACD.")
        if history_days <= 0:
            raise ValueError("MACD history duration must be positive.")
        if min(fast_period, slow_period, signal_period, calculation_days) <= 0:
            raise ValueError("MACD periods and calculation duration must be positive.")
        if fast_period >= slow_period:
            raise ValueError("MACD fast period must be shorter than slow period.")
        missing_columns = set(_LABEL_COLUMNS).difference(self.close_prices.columns)
        if missing_columns:
            raise ValueError(
                "Close prices are missing required columns: "
                + ", ".join(sorted(missing_columns))
            )
        date_columns = _date_columns(self.close_prices)
        if not date_columns:
            raise ValueError("Close prices contain no date columns for MACD.")

        selected_dates = date_columns[-history_days:]
        # The EMAs must cover every output date, so a longer output history
        # extends the calculation window.
        if history_days > calculation_days:
            logger.warning(
                "MACD 計算回溯 %s 日短於輸出 %s 日，改以 %s 日計算 EMA",
                calculation_days,
                history_days,
                history_days,
            )
            calculation_days = history_days
        calculation_dates = date_columns[-min(len(date_columns), calculation_days):]
        # Transpose so each stock is a column and EMAs run along the dates.
        closes = pd.DataFrame(
            _numeric_values(self.close_prices, calculation_dates).T,
            index=calculation_dates,
        )
        fast_ema = closes.ewm(span=fast_period, adjust=False).mean()
        slow_ema = closes.ewm(span=slow_period, adjust=False).mean()
        dif = fast_ema - slow_ema
        signal = dif.ewm(span=signal_period, adjust=False).mean()
        histogram = (dif - signal) * 2
        index = pd.RangeIndex(len(self.close_prices))
        return tuple(  # type: ignore[return-value]
            _labelled_frame(
                self.close_prices,
                selected_dates,
                values.loc[selected_dates].to_numpy().T,
                stringify_labels=False,
                index=index,
            )
            for values in (dif, signal, histogram)
        )


class MovingAverageAnalyzer:
    """Simple moving average of close prices."""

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
        """Return ``window_days`` averages for the last ``history_days`` dates."""
        if self.close_prices is None:
            raise ValueError("Close prices must be set before building averages.")
        if window_days <= 0 or history_days <= 0:
            raise ValueError("Moving-average periods must be positive.")
        _require_labels(self.close_prices, "Moving average")
        _require_price_history(
            self.close_prices, window_days + history_days - 1, "moving average"
        )
        dates = _date_columns(self.close_prices)
        closes = _numeric_values(self.close_prices, dates)
        averages = _window_sums(closes, window_days) / window_days
        return _labelled_frame(
            self.close_prices, dates[-history_days:], averages[:, -history_days:]
        )


class VolumeMovingAverageAnalyzer:
    """Calculate rolling volume averages for each stock."""

    def __init__(self) -> None:
        self.volume: pd.DataFrame | None = None

    def set_volume(self, volume: pd.DataFrame) -> "VolumeMovingAverageAnalyzer":
        self.volume = volume
        return self

    def build(self, window_days: int, history_days: int) -> pd.DataFrame:
        """Return ``window_days`` volume averages; incomplete windows are NaN."""
        if self.volume is None:
            raise ValueError("Volume data must be set before building averages.")
        if window_days <= 0 or history_days <= 0:
            raise ValueError("Volume moving-average periods must be positive.")
        if not set(_LABEL_COLUMNS).issubset(self.volume.columns):
            raise ValueError("Volume data must contain code and name columns.")

        date_columns = _date_columns(self.volume)
        if not date_columns:
            raise ValueError("Volume data contains no date columns.")

        output_dates = date_columns[-history_days:]
        volumes = pd.DataFrame(
            _numeric_values(self.volume, date_columns).T, index=date_columns
        )
        averages = volumes.rolling(window=window_days, min_periods=window_days).mean()
        return _labelled_frame(
            self.volume,
            output_dates,
            averages.loc[output_dates].to_numpy().T,
            stringify_labels=False,
            index=pd.RangeIndex(len(self.volume)),
        )


class BiasAnalyzer:
    """BIAS: percentage deviation of the close from its moving average."""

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
        """Return ``(close - average) / average * 100`` (0 where average is 0)."""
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

        dates = _date_columns(average_frame)
        closes = _numeric_values(close_frame, dates)
        averages = _numeric_values(average_frame, dates)
        with np.errstate(divide="ignore", invalid="ignore"):
            bias = np.round((closes - averages) / averages * 100, 2)
        bias = np.where(averages == 0, 0.0, bias)
        return _labelled_frame(close_frame, dates, bias)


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
        """Return the short/long average volume ratio, or ``None``.

        ``end_date`` defaults to today in Taiwan.
        """
        end_date = end_date or taipei_today()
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
    """Share of up-days within each ``duration``-close window."""

    def __init__(self) -> None:
        """Initialize Increase Rate Analyzer."""
        self.close_prices: pd.DataFrame | None = None

    def set_close_prices(self, close_prices: pd.DataFrame) -> "IncreaseRateAnalyzer":
        """Set close price data for increase rate analysis."""
        self.close_prices = close_prices
        return self

    def build(self, duration: int) -> pd.DataFrame:
        """Return up-day counts over ``duration`` closes, divided by ``duration``.

        A window of ``duration`` closes has ``duration - 1`` comparisons, so the
        rate tops out below 100%; ``duration == 1`` yields 0.
        """
        if self.close_prices is None:
            raise ValueError("Close prices must be set before building increase rates.")
        if duration <= 0:
            raise ValueError("Increase-rate duration must be positive.")
        dates = _date_columns(self.close_prices)
        output_dates = dates[duration - 1:]
        closes = _numeric_values(self.close_prices, dates)
        rates: np.ndarray
        if not output_dates:
            rates = np.empty((len(closes), 0))
        elif duration == 1:
            rates = np.zeros((len(closes), len(output_dates)))
        else:
            # NaN comparisons are False, so missing closes never count as up-days.
            increases = (np.diff(closes, axis=1) > 0).astype(float)
            rates = np.round(
                _window_sums(increases, duration - 1) / duration * 100, 2
            )
        return _labelled_frame(self.close_prices, output_dates, rates)


def target_price_settings(config: AnalysisConfig) -> tuple[str, int, float]:
    """``(strategy, days, multiple)`` of ``config``'s target-price strategy;
    ``recent_high`` has no multiple."""
    strategy = config.target_price_strategy
    settings = {
        "atr": (config.target_price_atr_days, config.target_price_atr_multiple),
        "recent_high": (config.target_price_high_days, 1.0),
        "bollinger": (
            config.target_price_bollinger_days,
            config.target_price_bollinger_std,
        ),
    }
    if strategy not in settings:
        raise ValueError(f"未知的目標價策略：{strategy}")
    days, multiple = settings[strategy]
    return strategy, days, multiple


def describe_target_price(config: AnalysisConfig) -> str:
    """e.g. ``ATR 倍數：收盤價 + 2 × 14 日 ATR``."""
    strategy, days, multiple = target_price_settings(config)
    rule = {
        "atr": f"收盤價 + {multiple:g} × {days} 日 ATR",
        "recent_high": f"近 {days} 日最高價",
        "bollinger": f"{days} 日均價 + {multiple:g} 倍標準差",
    }[strategy]
    return f"{TARGET_PRICE_STRATEGIES[strategy]}：{rule}"


class TargetPriceAnalyzer:
    """Daily target prices from one of ``TARGET_PRICE_STRATEGIES``.

    * ``atr``: close plus ``multiple`` times the average true range, where the
      true range is the largest of high − low, |high − previous close| and
      |low − previous close|.
    * ``recent_high``: the highest high of the last ``days`` sessions.
    * ``bollinger``: the ``days``-close average plus ``multiple`` population
      standard deviations (the upper Bollinger band).

    Dates without a full window are NaN. High and low prices are matched to
    the closes by stock code.
    """

    NEEDS_HIGH_LOW = frozenset({"atr", "recent_high"})

    def __init__(
        self,
        close_prices: pd.DataFrame,
        high_prices: pd.DataFrame | None = None,
        low_prices: pd.DataFrame | None = None,
    ) -> None:
        _require_labels(close_prices, "Target price")
        self.close_prices = close_prices
        self.high_prices = high_prices
        self.low_prices = low_prices

    def _aligned(self, frame: pd.DataFrame, dates: Sequence[object]) -> np.ndarray:
        """``frame``'s values on ``dates`` in close-price stock order."""
        _require_labels(frame, "Target price")
        indexed = frame.set_axis(pd.Index(frame["code"].astype(str)), axis=0)
        indexed = indexed.loc[~indexed.index.duplicated()]
        rows = indexed.reindex(
            index=self.close_prices["code"].astype(str), columns=list(dates)
        )
        return rows.apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)

    def build(
        self,
        strategy: str,
        history_days: int,
        days: int,
        multiple: float = 1.0,
    ) -> pd.DataFrame:
        """Target prices for the last ``history_days`` dates."""
        if strategy not in TARGET_PRICE_STRATEGIES:
            raise ValueError(f"未知的目標價策略：{strategy}")
        if days <= 0 or history_days <= 0:
            raise ValueError("Target-price periods must be positive.")
        dates = _date_columns(self.close_prices)
        closes = pd.DataFrame(_numeric_values(self.close_prices, dates).T)
        if strategy in self.NEEDS_HIGH_LOW:
            if self.high_prices is None or self.low_prices is None:
                raise ValueError(
                    f"{TARGET_PRICE_STRATEGIES[strategy]}目標價需要最高價與最低價。"
                )
            highs = pd.DataFrame(self._aligned(self.high_prices, dates).T)
            lows = pd.DataFrame(self._aligned(self.low_prices, dates).T)
        if strategy == "atr":
            previous = closes.shift(1)
            true_range = pd.concat(
                [
                    highs - lows,
                    (highs - previous).abs(),
                    (lows - previous).abs(),
                ]
            ).groupby(level=0).max()
            # The first session has no previous close: its range is high − low.
            true_range.iloc[0] = (highs - lows).iloc[0]
            average = true_range.rolling(days, min_periods=days).mean()
            targets = closes + multiple * average
        elif strategy == "recent_high":
            targets = highs.rolling(days, min_periods=days).max()
        else:
            window = closes.rolling(days, min_periods=days)
            targets = window.mean() + multiple * window.std(ddof=0)
        values = np.round(targets.to_numpy().T, 2)
        return _labelled_frame(
            self.close_prices, dates[-history_days:], values[:, -history_days:]
        )
