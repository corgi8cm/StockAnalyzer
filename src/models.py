"""Data models for stock analysis."""

import math
from dataclasses import dataclass

from src.constants import (
    FILL_NEXT_OPEN,
    FILL_PRICE_MODES,
    FILL_SIGNAL_CLOSE,
    MAX_SLIPPAGE_PERCENT,
)


@dataclass(frozen=True)
class BacktestConfig:
    """How backtested trades are filled.

    ``fill`` is ``next_open`` (a signal known at the close fills at the next
    session's open) or ``signal_close`` (the ideal fill at the signal's own
    close). ``slippage_percent`` worsens every fill: buys pay that much more
    and sells receive that much less. ``exit_rule`` (see
    :func:`src.rules.compile_exit_rule`) decides when an open position is
    sold instead of every SELL signal; empty means every SELL signal.
    """

    fill: str = FILL_NEXT_OPEN
    slippage_percent: float = 0.1
    exit_rule: str = ""

    def __post_init__(self) -> None:
        if self.fill not in FILL_PRICE_MODES:
            raise ValueError(f"未知的成交價模式：{self.fill}")
        if (
            not isinstance(self.slippage_percent, (int, float))
            or not math.isfinite(self.slippage_percent)
            or not 0 <= self.slippage_percent <= MAX_SLIPPAGE_PERCENT
        ):
            raise ValueError(f"滑價須介於 0 到 {MAX_SLIPPAGE_PERCENT:g}%。")

    def describe(self) -> str:
        """e.g. ``隔日開盤價成交、滑價每邊 0.1%``."""
        text = f"{FILL_PRICE_MODES[self.fill]}成交、滑價每邊 {self.slippage_percent:g}%"
        return text + (f"、出場條件 {self.exit_rule}" if self.exit_rule else "")


@dataclass(frozen=True)
class AllocationConfig:
    """Cash for today's buy suggestions, spent ``amount_per_buy`` at a time.

    Each BUY signal (a new stock or an add-on) is one buy of the same amount,
    so ``cash // amount_per_buy`` suggestions are allocated.
    """

    cash: float = 100_000.0
    amount_per_buy: float = 10_000.0

    def __post_init__(self) -> None:
        for value, label in ((self.cash, "可用資金"), (self.amount_per_buy, "每筆買進金額")):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{label}須為正數。")
        if self.amount_per_buy > self.cash:
            raise ValueError("每筆買進金額不可超過可用資金。")

    @property
    def buy_slots(self) -> int:
        """How many buys the cash covers."""
        return int(self.cash // self.amount_per_buy)


# Analysis workbooks saved before backtest settings existed were filled at
# the signal close without slippage.
LEGACY_BACKTEST = BacktestConfig(FILL_SIGNAL_CLOSE, 0.0)


@dataclass
class StockCode:
    """Represents a stock code with name."""
    code: str
    name: str


@dataclass
class AnalysisConfig:
    """Configuration for technical analysis."""
    volume_ratio_threshold: float = 1.3
    short_rsi_min: float = 55.0
    short_rsi_max: float = 75.0
    rsi_long_term_range: int = 14
    rsi_short_term_range: int = 6
    ma_long_term_range: int = 30
    ma_short_term_range: int = 5
    drawdown_refill_trigger_ratio: float = 0.9
    bottom_rebound_rsi_limit: float = 30.0
    bottom_rebound_vip_rsi_limit: float = 40.0
    bottom_rebound_bias_change_min: float = 0.0
    bottom_rebound_price_change_min: float = 0.0
    bottom_rebound_rsi_change_min: float = -10.0
    top_pullback_rsi_limit: float = 70.0
    macd_fast_period: int = 5
    macd_slow_period: int = 13
    macd_signal_period: int = 4
    macd_history_days: int = 60
    macd_confirmation_days: int = 3
    macd_opposite_signal_cooldown_days: int = 3
    volume_chip_ma_days: int = 20
    volume_chip_low_days: int = 10
    volume_chip_low_mild_days: int = 13
    volume_chip_surge_ratio: float = 1.5
    volume_chip_volume_mild_ratio: float = 1.3
    volume_chip_volume_high_score: float = 2.0
    volume_chip_volume_mild_score: float = 1.0
    volume_chip_low_high_score: float = 2.0
    volume_chip_low_mild_score: float = 1.0
    volume_chip_reversal_score: float = 1.0
    # 4 needs both a volume surge and a recent low (2 points each); at 3,
    # either one plus almost any candle with a lower shadow was a BUY.
    volume_chip_buy_score_threshold: float = 4.0
    volume_long_term_range: int = 5
    volume_short_term_range: int = 1
    increase_rate_duration: int = 30
    target_price_strategy: str = "bollinger"
    target_price_atr_days: int = 14
    target_price_atr_multiple: float = 2.0
    target_price_high_days: int = 60
    target_price_bollinger_days: int = 20
    target_price_bollinger_std: float = 2.0
    backtest_fill: str = FILL_NEXT_OPEN
    backtest_slippage_percent: float = 0.1
    allocation_cash: float = 100_000.0
    allocation_amount_per_buy: float = 10_000.0
    # From rules.yaml (``exit``), not the GUI; empty sells on every SELL signal.
    backtest_exit_rule: str = ""

    @property
    def backtest(self) -> BacktestConfig:
        """The trade-fill settings; raises ``ValueError`` when invalid."""
        return BacktestConfig(
            self.backtest_fill, self.backtest_slippage_percent, self.backtest_exit_rule
        )

    @property
    def allocation(self) -> AllocationConfig:
        """Today's capital-allocation settings; raises ``ValueError`` when invalid."""
        return AllocationConfig(self.allocation_cash, self.allocation_amount_per_buy)


@dataclass(frozen=True)
class TradeSummary:
    """A long trade built from the BUYs before a SELL, closed at that SELL
    or marked at the latest close.

    ``entry_date`` is the first BUY's fill date and ``entry_price`` the
    average fill price of all ``buy_count`` BUYs (equal shares per BUY);
    ``end_date``/``end_price`` are the exit fill or the mark. Fills follow a
    :class:`BacktestConfig`, so with next-open fills they are a session after
    the signal; ``exit_signal_date`` is the closing SELL's own signal date
    (empty while the position is open).
    """

    code: str
    name: str
    status: str
    entry_date: str
    entry_price: float
    end_date: str
    end_price: float
    return_percent: float
    holding_sessions: int
    buy_count: int = 1
    exit_signal_date: str = ""


@dataclass(frozen=True)
class TradeSignal:
    """A dated BUY or SELL signal and its corresponding close price.

    ``strategies`` lists the trackers that voted for the signal (joined with
    、) and ``us_market`` summarizes the previous US session; both are empty
    when the analysis workbook does not provide them.
    """

    code: str
    name: str
    signal: str
    signal_date: str
    close_price: float
    change_percent: float
    strategies: str = ""
    us_market: str = ""


@dataclass
class FilteringConfig:
    """Configuration for stock filtering."""
    min_operating_income: float = 100000.0
    min_eps: float = 0.0
    min_roe: float = 0.0
    min_roic: float = 0.0


@dataclass
class RSIResult:
    """Result of RSI analysis."""
    code: str
    name: str
    date: str
    short_rsi: float | None
    long_rsi: float | None


@dataclass
class StockAnalysisResult:
    """Complete analysis result for a stock."""
    code: str
    name: str
    eps: float
    roe: float
    roic: float
    short_rsi: float | None = None
    long_rsi: float | None = None
    volume_ratio: float | None = None
