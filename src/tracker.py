import logging
from collections import Counter
from collections.abc import Sequence
from enum import Enum
from typing import Protocol

logger: logging.Logger = logging.getLogger(__name__)


class Vote(Enum):
    """A normalized buy, sell, or no-action recommendation."""

    BUY = "buy"
    SELL = "sell"
    HOLD = "--"

    
class Tracker(Protocol):
    """Structural interface implemented by each buy/sell strategy."""

    def evaluate(self) -> Vote:
        """Return the current strategy's vote."""
        ...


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

    def __init__(self) -> None:
        self.previous_buy_prices: float | None = None
        self.close_prices_data: float | None = None
        self.diff_ratio: float = 0.9

    def update(self) -> float | None:
        if self.close_prices_data is None or self.previous_buy_prices is None:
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
        if self.update() is None:
            return Vote.HOLD
        if self.close_prices_data < self.previous_buy_prices * self.diff_ratio:
            return Vote.BUY
        return Vote.HOLD


class BottomRebound(Tracker):
    """Detects bottom rebound patterns in stock prices."""

    NAME: str = "Bottom Rebound"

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

    def update(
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

    def __init__(self) -> None:
        self.long_rsi_data: float | None = None
        self.long_rsi_restriction: float = 70.0

        self.current_bias: float | None = None
        self.previous_bias: float | None = None
        self.bias_diff: float | None = None

    def update(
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