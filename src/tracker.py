import logging
import math
from collections import Counter, deque
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import ClassVar, Protocol

logger: logging.Logger = logging.getLogger(__name__)


class Vote(Enum):
    """A normalized buy, sell, or no-action recommendation."""

    BUY = "buy"
    SELL = "sell"
    HOLD = "--"


NAN = float("nan")


@dataclass(frozen=True)
class DailyBar:
    """One stock's inputs for one trading session.

    Inputs a run does not provide stay NaN; each tracker lists the fields it
    reads in ``REQUIRED_FIELDS``. ``short_rsi`` drives Bottom Rebound's RSI
    change and falls back to the long-term RSI when no short RSI is given.
    """

    close: float = NAN
    long_rsi: float = NAN
    short_rsi: float = NAN
    bias: float = NAN
    open: float = NAN
    high: float = NAN
    low: float = NAN
    volume: float = NAN
    volume_ma: float = NAN
    macd_dif: float = NAN
    macd_signal: float = NAN
    macd_histogram: float = NAN


class Tracker(Protocol):
    """Structural interface implemented by each buy/sell strategy."""

    NAME: str
    # DailyBar fields the strategy reads.
    REQUIRED_FIELDS: ClassVar[frozenset[str]] = frozenset()
    # A SELL from this strategy overrides the combined vote, so a position
    # exit is not delayed by other strategies' BUY votes.
    SELL_OVERRIDES_VOTE: ClassVar[bool] = False

    def update(self, bar: DailyBar) -> None:
        """Advance the strategy by one trading session."""
        ...

    def evaluate(self) -> Vote:
        """Return the current strategy's vote."""
        ...

    def record_evaluation(self, evaluation: Vote, bar: DailyBar) -> None:
        """Observe the combined vote for the session; no-op by default."""
        return None


class EvaluationVote:
    """Handles evaluation voting for stock analysis."""

    def __init__(self) -> None:
        self.trackers: list[Tracker] = []
        self.vote: dict[Vote, int] = {
            Vote.BUY: 0,
            Vote.SELL: 0,
            Vote.HOLD: 0,
        }

    def register(self, trackers: Sequence[Tracker]) -> "EvaluationVote":
        """Add trackers to the evaluation vote."""
        self.trackers.extend(trackers)
        return self

    def evaluate(self) -> Vote:
        """Evaluate current tracker votes without carrying counts across calls."""
        counts: Counter[Vote] = Counter()
        for tracker in self.trackers:
            evaluation = tracker.evaluate()
            if isinstance(evaluation, Vote):
                counts[evaluation] += 1
            else:
                logger.warning("Unknown evaluation from %s: %r", tracker, evaluation)

        self.vote = {vote: counts[vote] for vote in Vote}
        if self.vote[Vote.BUY] > self.vote[Vote.SELL]:
            return Vote.BUY
        if self.vote[Vote.SELL] > self.vote[Vote.BUY]:
            return Vote.SELL
        return Vote.HOLD

    def erase(self) -> None:
        """Reset the vote counts for a new evaluation."""
        self.vote = {key: 0 for key in self.vote}


class DrawdownRefill(Tracker):
    """Detects drawdown refill patterns in stock prices."""

    NAME: str = "Drawdown Refill"
    REQUIRED_FIELDS = frozenset({"close"})

    def __init__(self, seed_reference: bool = False) -> None:
        self.previous_buy_prices: float | None = None
        self.close_prices_data: float | None = None
        self.diff_ratio: float = 0.9
        # Without Bottom Rebound nothing else sets the first reference price,
        # so the first valid close is used instead.
        self.seed_reference = seed_reference

    def update(self, bar: DailyBar) -> None:
        self.close_prices_data = bar.close
        # A missing first session (suspension, new listing) must not pin the
        # reference to NaN.
        if (
            self.seed_reference
            and self.previous_buy_prices is None
            and _is_valid_price(bar.close)
        ):
            self.previous_buy_prices = bar.close

    def record_evaluation(self, evaluation: Vote, bar: DailyBar) -> None:
        """Use the close of every combined BUY as the next reference."""
        if evaluation is Vote.BUY and _is_valid_price(bar.close):
            self.previous_buy_prices = bar.close

    def change_ratio(self) -> float | None:
        if self.close_prices_data is None or self.previous_buy_prices is None:
            return None
        if not (
            math.isfinite(self.close_prices_data)
            and math.isfinite(self.previous_buy_prices)
        ):
            return None
        if self.previous_buy_prices == 0:
            return None
        return round(
                (self.close_prices_data - self.previous_buy_prices)
                / self.previous_buy_prices,
                2,
            )

    def evaluate(self) -> Vote:
        """Get the previous buy price for the most recent stock."""
        close, reference = self.close_prices_data, self.previous_buy_prices
        if self.change_ratio() is None or close is None or reference is None:
            return Vote.HOLD
        if close < reference * self.diff_ratio:
            return Vote.BUY
        return Vote.HOLD


class BottomRebound(Tracker):
    """Detects bottom rebound patterns in stock prices."""

    NAME: str = "Bottom Rebound"
    REQUIRED_FIELDS = frozenset({"long_rsi", "bias", "close", "short_rsi"})

    def __init__(self) -> None:
        self.long_rsi_data: float | None = None

        self.current_bias: float | None = None
        self.previous_bias: float | None = None
        self.bias_diff: float | None = None

        self.current_close: float | None = None
        self.previous_close: float | None = None
        self.close_diff: float | None = None

        self.current_rsi: float | None = None
        self.previous_rsi: float | None = None
        self.rsi_diff: float | None = None

        self.long_rsi_restriction: float = 30.0
        self.bias_diff_restriction: float = 0.0
        self.close_diff_restriction: float = 0.0
        self.rsi_diff_restriction: float = -10.0

        self.is_vip: bool = False

    def set_vip(self, is_vip: bool) -> None:
        """Set whether the stock is a VIP stock."""
        self.is_vip = is_vip
        if self.is_vip:
            self.long_rsi_restriction = 40.0
            self.bias_diff_restriction = 0
            self.close_diff_restriction = 0
            self.rsi_diff_restriction = -10.0
        else:
            self.long_rsi_restriction = 30.0
            self.bias_diff_restriction = 0.0
            self.close_diff_restriction = 0.0
            self.rsi_diff_restriction = -10.0

    def update(self, bar: DailyBar) -> None:
        self.step(bar.long_rsi, bar.bias, bar.close, bar.short_rsi)

    def step(
        self,
        long_rsi_data: float,
        bias: float,
        close: float,
        rsi: float
    ) -> None:
        self.long_rsi_data = long_rsi_data

        self.previous_bias = self.current_bias
        self.current_bias = bias
        self.bias_diff = self.current_bias - self.previous_bias if self.previous_bias is not None else None

        self.previous_close = self.current_close
        self.current_close = close
        self.close_diff = self.current_close - self.previous_close if self.previous_close is not None else None

        self.previous_rsi = self.current_rsi
        self.current_rsi = rsi
        self.rsi_diff = self.current_rsi - self.previous_rsi if self.previous_rsi is not None else None

    def evaluate(self) -> Vote:
        """Evaluate if the stock is showing a bottom rebound pattern."""
        if self.long_rsi_data is None or self.bias_diff is None or self.close_diff is None or self.rsi_diff is None:
            return Vote.HOLD
        # Check for a simple bottom rebound pattern
        if (self.long_rsi_data <= self.long_rsi_restriction
            and self.bias_diff > self.bias_diff_restriction
            and self.close_diff > self.close_diff_restriction
            and self.rsi_diff > self.rsi_diff_restriction
        ):
            return Vote.BUY
        return Vote.HOLD


class TopPullback(Tracker):
    """Detects top pullback patterns in stock prices."""

    NAME: str = "Top Pullback"
    REQUIRED_FIELDS = frozenset({"long_rsi", "bias"})

    def __init__(self) -> None:
        self.long_rsi_data: float | None = None
        self.long_rsi_restriction: float = 70.0

        self.current_bias: float | None = None
        self.previous_bias: float | None = None
        self.bias_diff: float | None = None

    def update(self, bar: DailyBar) -> None:
        self.step(bar.long_rsi, bar.bias)

    def step(
        self,
        long_rsi_data: float,
        bias: float,
    ) -> None:
        self.long_rsi_data = long_rsi_data

        self.previous_bias = self.current_bias
        self.current_bias = bias
        self.bias_diff = self.current_bias - self.previous_bias if self.previous_bias is not None else None

    def evaluate(self) -> Vote:
        """Evaluate if the stock is showing a top pullback pattern."""
        if self.long_rsi_data is None or self.bias_diff is None:
            return Vote.HOLD
        # Check for a simple top pullback pattern
        if (
            self.long_rsi_data >= self.long_rsi_restriction
            and self.bias_diff < 0
        ):
            return Vote.SELL
        return Vote.HOLD


class MACDTracker(Tracker):
    """Track MACD crossovers, histogram reversals, and time-based exits."""

    NAME: str = "MACD Short Swing"
    ZERO_AXIS_ABSOLUTE_LIMIT = 0.5
    ZERO_AXIS_PRICE_RATIO = 0.01
    MAX_HOLDING_DAYS = 20
    REQUIRED_FIELDS = frozenset({"macd_dif", "macd_signal", "macd_histogram", "close"})
    SELL_OVERRIDES_VOTE = True

    def __init__(
        self,
        confirmation_days: int = 3,
        opposite_signal_cooldown_days: int = 3,
    ) -> None:
        if confirmation_days <= 0:
            raise ValueError("MACD confirmation days must be positive.")
        if opposite_signal_cooldown_days < 0:
            raise ValueError(
                "MACD opposite signal cooldown days cannot be negative."
            )
        self.confirmation_days = confirmation_days
        self.opposite_signal_cooldown_days = opposite_signal_cooldown_days
        self.opposite_signal_cooldown_remaining = 0
        self.cooldown_just_expired = False
        self.previous_dif: float | None = None
        self.previous_signal: float | None = None
        self.previous_histogram: float | None = None
        self.two_days_ago_histogram: float | None = None
        self.dif: float | None = None
        self.signal: float | None = None
        self.histogram: float | None = None
        self.close: float | None = None
        self.holding_days = 0
        self.in_position = False
        self.current_vote = Vote.HOLD
        self.last_signal: Vote | None = None
        self.previous_side: int | None = None
        self.bullish_streak = 0
        self.bearish_streak = 0

    def update(self, bar: DailyBar) -> None:
        self.step(bar.macd_dif, bar.macd_signal, bar.macd_histogram, bar.close)

    def step(
        self,
        dif: float,
        signal: float,
        histogram: float,
        close: float,
    ) -> None:
        """Advance the strategy by one trading session."""
        self.current_vote = Vote.HOLD
        opposite_cooldown_active = (
            self.opposite_signal_cooldown_remaining > 0
        )
        cooldown_ended_this_session = (
            self.cooldown_just_expired and not opposite_cooldown_active
        )
        if opposite_cooldown_active:
            self.opposite_signal_cooldown_remaining -= 1
            if self.opposite_signal_cooldown_remaining == 0:
                self.cooldown_just_expired = True

        values = (dif, signal, histogram, close)
        if not all(math.isfinite(value) for value in values) or close <= 0:
            self.previous_dif = None
            self.previous_signal = None
            self.previous_histogram = None
            self.two_days_ago_histogram = None
            self.previous_side = None
            self.bullish_streak = 0
            self.bearish_streak = 0
            return

        current_side = 1 if dif > signal else -1 if dif < signal else 0
        if cooldown_ended_this_session and self.last_signal == Vote.BUY:
            self.previous_histogram = None
            self.two_days_ago_histogram = None

        if self.previous_side is None:
            self.bullish_streak = 0
            self.bearish_streak = 0
        elif current_side == self.previous_side:
            if current_side > 0 and self.bullish_streak > 0:
                self.bullish_streak += 1
            elif current_side < 0 and self.bearish_streak > 0:
                self.bearish_streak += 1
        elif current_side > 0:
            self.bullish_streak = 1
            self.bearish_streak = 0
        elif current_side < 0:
            self.bearish_streak = 1
            self.bullish_streak = 0
        else:
            self.bullish_streak = 0
            self.bearish_streak = 0

        confirmed_up = self.bullish_streak == self.confirmation_days
        confirmed_down = self.bearish_streak == self.confirmation_days
        if self.last_signal == Vote.BUY:
            opposite_side = -1
        elif self.last_signal == Vote.SELL:
            opposite_side = 1
        else:
            opposite_side = None
        if opposite_cooldown_active and opposite_side == current_side:
            if current_side > 0:
                self.bullish_streak = 0
            elif current_side < 0:
                self.bearish_streak = 0
            confirmed_up = False
            confirmed_down = False
        elif not opposite_cooldown_active and self.cooldown_just_expired:
            if current_side == opposite_side:
                if current_side > 0:
                    self.bullish_streak = 1
                    confirmed_up = self.confirmation_days == 1
                elif current_side < 0:
                    self.bearish_streak = 1
                    confirmed_down = self.confirmation_days == 1
            self.cooldown_just_expired = False

        near_zero_or_below = dif <= 0 or (
            abs(dif) <= self.ZERO_AXIS_ABSOLUTE_LIMIT
            or abs(dif) < close * self.ZERO_AXIS_PRICE_RATIO
        )

        if self.in_position:
            self.holding_days += 1
            histogram_reversed = (
                self.two_days_ago_histogram is not None
                and self.previous_histogram is not None
                and histogram < self.previous_histogram
                and self.previous_histogram < self.two_days_ago_histogram
                and histogram < 0
            )
            if not opposite_cooldown_active and (
                (
                    confirmed_down
                    and self.last_signal != Vote.SELL
                )
                or histogram_reversed
                or self.holding_days >= self.MAX_HOLDING_DAYS
            ):
                if self.last_signal != Vote.SELL:
                    self.current_vote = Vote.SELL
                    self.last_signal = Vote.SELL
                    self.opposite_signal_cooldown_remaining = (
                        self.opposite_signal_cooldown_days
                    )
                    self.cooldown_just_expired = False
                    self.in_position = False
                    self.holding_days = 0
        elif (
            not opposite_cooldown_active
            and confirmed_up
            and near_zero_or_below
            and self.last_signal != Vote.BUY
        ):
            self.current_vote = Vote.BUY
            self.last_signal = Vote.BUY
            self.opposite_signal_cooldown_remaining = (
                self.opposite_signal_cooldown_days
            )
            self.cooldown_just_expired = False
            self.in_position = True
            self.holding_days = 1

        self.previous_side = current_side
        self.two_days_ago_histogram = self.previous_histogram
        self.previous_histogram = histogram
        self.previous_dif = dif
        self.previous_signal = signal
        self.dif = dif
        self.signal = signal
        self.histogram = histogram
        self.close = close

    def evaluate(self) -> Vote:
        """Return the vote calculated by the most recent update."""
        return self.current_vote


class VolumeChipOscillationTracker(Tracker):
    """Buy on a low-price reversal accompanied by a volume surge."""

    NAME: str = "Volume & Chip Oscillation"
    REQUIRED_FIELDS = frozenset({"open", "high", "low", "close", "volume", "volume_ma"})

    def __init__(
        self,
        low_days: int = 10,
        volume_surge_ratio: float = 1.5,
        low_mild_days: int = 13,
        volume_mild_ratio: float = 1.3,
        volume_high_score: float = 2.0,
        volume_mild_score: float = 1.0,
        low_high_score: float = 2.0,
        low_mild_score: float = 1.0,
        reversal_score: float = 1.0,
        buy_score_threshold: float = 4.0,
    ) -> None:
        if low_days <= 0:
            raise ValueError("Volume-chip low period must be positive.")
        if low_mild_days < low_days:
            raise ValueError(
                "Volume-chip secondary low period must be at least the primary period."
            )
        if not math.isfinite(volume_surge_ratio) or volume_surge_ratio <= 0:
            raise ValueError("Volume surge ratio must be a positive finite number.")
        if not math.isfinite(volume_mild_ratio) or volume_mild_ratio <= 0:
            raise ValueError(
                "Mild volume ratio must be a positive finite number."
            )
        scores = (
            volume_high_score,
            volume_mild_score,
            low_high_score,
            low_mild_score,
            reversal_score,
            buy_score_threshold,
        )
        if not all(math.isfinite(score) and score >= 0 for score in scores):
            raise ValueError("Volume-chip scores must be finite and non-negative.")
        if volume_mild_ratio >= volume_surge_ratio:
            raise ValueError(
                "Mild volume ratio must be lower than the surge ratio."
            )
        self.low_days = low_days
        self.low_mild_days = low_mild_days
        self.volume_surge_ratio = volume_surge_ratio
        self.volume_mild_ratio = volume_mild_ratio
        self.volume_high_score = volume_high_score
        self.volume_mild_score = volume_mild_score
        self.low_high_score = low_high_score
        self.low_mild_score = low_mild_score
        self.reversal_score = reversal_score
        self.buy_score_threshold = buy_score_threshold
        self.score = 0.0
        self.recent_closes: deque[float] = deque(maxlen=low_mild_days)
        self.current_vote = Vote.HOLD

    def update(self, bar: DailyBar) -> None:
        self.step(bar.open, bar.high, bar.low, bar.close, bar.volume, bar.volume_ma)

    def step(
        self,
        open_price: float,
        high_price: float,
        low_price: float,
        close_price: float,
        volume: float,
        volume_moving_average: float,
    ) -> None:
        """Evaluate one OHLCV session against the configured volume average."""
        self.current_vote = Vote.HOLD
        self.score = 0.0
        ohlcv = (open_price, high_price, low_price, close_price, volume)
        if (
            not all(math.isfinite(value) for value in ohlcv)
            or min(open_price, high_price, low_price, close_price) <= 0
            or volume < 0
            or low_price > min(open_price, close_price)
            or high_price < max(open_price, close_price)
        ):
            self.recent_closes.clear()
            return

        self.recent_closes.append(close_price)
        if math.isfinite(volume_moving_average) and volume_moving_average > 0:
            volume_ratio = volume / volume_moving_average
            if volume_ratio > self.volume_surge_ratio:
                self.score += self.volume_high_score
            elif volume_ratio > self.volume_mild_ratio:
                self.score += self.volume_mild_score

        if len(self.recent_closes) >= self.low_days:
            if close_price <= min(list(self.recent_closes)[-self.low_days:]):
                self.score += self.low_high_score
            elif len(self.recent_closes) >= self.low_mild_days:
                ordered_closes = sorted(self.recent_closes)
                if (
                    len(ordered_closes) >= 2
                    and ordered_closes[0] < close_price
                    and close_price == ordered_closes[1]
                ):
                    self.score += self.low_mild_score

        bullish_reversal = (
            close_price > open_price
            or (low_price < open_price and close_price > low_price)
        )
        if bullish_reversal:
            self.score += self.reversal_score
        if self.score >= self.buy_score_threshold:
            self.current_vote = Vote.BUY

    def evaluate(self) -> Vote:
        """Return the current buy-only strategy vote."""
        return self.current_vote


def _is_valid_price(value: float | None) -> bool:
    return value is not None and math.isfinite(value) and value > 0
