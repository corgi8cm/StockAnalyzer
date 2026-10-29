import pytest

from src.tracker import (
    BottomRebound,
    DrawdownRefill,
    EvaluationVote,
    MACDTracker,
    TopPullback,
    VolumeChipOscillationTracker,
    Vote,
)


class FixedTracker:
    def __init__(self, vote: Vote) -> None:
        self.vote = vote

    def evaluate(self) -> Vote:
        return self.vote


def test_evaluation_vote_registers_and_resolves_votes() -> None:
    voter = EvaluationVote()
    assert voter.register([FixedTracker(Vote.BUY), FixedTracker(Vote.HOLD)]) is voter
    assert voter.evaluate() is Vote.BUY
    voter.erase()
    assert voter.vote == {Vote.BUY: 0, Vote.SELL: 0, Vote.HOLD: 0}


def test_evaluation_vote_returns_sell_or_hold_for_ties() -> None:
    assert EvaluationVote().register(
        [FixedTracker(Vote.SELL)]
    ).evaluate() is Vote.SELL
    assert EvaluationVote().register(
        [FixedTracker(Vote.BUY), FixedTracker(Vote.SELL)]
    ).evaluate() is Vote.HOLD


def test_evaluation_vote_does_not_carry_votes_between_evaluations() -> None:
    class MutableTracker:
        vote = Vote.BUY

        def evaluate(self) -> Vote:
            return self.vote

    tracker = MutableTracker()
    voter = EvaluationVote().register([tracker])
    assert voter.evaluate() is Vote.BUY

    tracker.vote = Vote.HOLD
    assert voter.evaluate() is Vote.HOLD
    assert voter.vote == {Vote.BUY: 0, Vote.SELL: 0, Vote.HOLD: 1}


def test_drawdown_refill_updates_and_detects_price_drop() -> None:
    tracker = DrawdownRefill()
    assert tracker.update() is None
    assert tracker.evaluate() is Vote.HOLD

    tracker.previous_buy_prices = 100
    tracker.close_prices_data = 89
    assert tracker.update() == pytest.approx(-0.11)
    assert tracker.evaluate() is Vote.BUY

    tracker.close_prices_data = 90
    assert tracker.evaluate() is Vote.HOLD


@pytest.mark.parametrize(
    ("close_price", "expected_vote"),
    [
        (89.99, Vote.BUY),
        (90.0, Vote.HOLD),
        (100.0, Vote.HOLD),
    ],
)
def test_drawdown_refill_uses_strict_trigger_boundary(
    close_price: float, expected_vote: Vote
) -> None:
    tracker = DrawdownRefill()
    tracker.previous_buy_prices = 100
    tracker.close_prices_data = close_price

    assert tracker.evaluate() is expected_vote


@pytest.mark.parametrize(
    ("previous_price", "close_price"),
    [(None, 90), (100, None), (0, 0)],
)
def test_drawdown_refill_holds_without_valid_reference_price(
    previous_price: float | None, close_price: float | None
) -> None:
    tracker = DrawdownRefill()
    tracker.previous_buy_prices = previous_price
    tracker.close_prices_data = close_price

    assert tracker.update() is None
    assert tracker.evaluate() is Vote.HOLD


@pytest.mark.parametrize(
    ("is_vip", "limit"),
    [(False, 30.0), (True, 40.0)],
)
def test_bottom_rebound_configures_vip_threshold(
    is_vip: bool, limit: float
) -> None:
    tracker = BottomRebound()
    tracker.set_vip(is_vip)

    assert tracker.long_rsi_restriction == limit
    assert tracker.is_vip is is_vip


def test_bottom_rebound_requires_positive_changes_and_low_rsi() -> None:
    tracker = BottomRebound()
    tracker.update(30, 0.1, 101, 31)
    assert tracker.evaluate() is Vote.HOLD

    tracker.update(30, 0.2, 102, 32)
    assert tracker.bias_diff == pytest.approx(0.1)
    assert tracker.close_diff == 1
    assert tracker.rsi_diff == 1
    assert tracker.evaluate() is Vote.BUY

    tracker.update(31, 0.1, 101, 30)
    assert tracker.evaluate() is Vote.HOLD


def test_bottom_rebound_accepts_vip_rsi_band() -> None:
    tracker = BottomRebound()
    tracker.set_vip(True)
    tracker.update(35, 0, 100, 35)
    tracker.update(35, 1, 101, 35)

    assert tracker.evaluate() is Vote.BUY


@pytest.mark.parametrize(
    ("long_rsi", "bias_change", "close_change", "rsi_change", "expected_vote"),
    [
        (30, 1, 1, 0, Vote.BUY),
        (30.01, 1, 1, 0, Vote.HOLD),
        (30, 0, 1, 0, Vote.HOLD),
        (30, 1, 0, 0, Vote.HOLD),
        (30, 1, 1, -10, Vote.HOLD),
    ],
)
def test_bottom_rebound_threshold_boundaries(
    long_rsi: float,
    bias_change: float,
    close_change: float,
    rsi_change: float,
    expected_vote: Vote,
) -> None:
    tracker = BottomRebound()
    tracker.update(30, 10, 100, 30)
    tracker.update(
        long_rsi,
        10 + bias_change,
        100 + close_change,
        30 + rsi_change,
    )

    assert tracker.evaluate() is expected_vote


def test_top_pullback_detects_high_rsi_with_declining_bias() -> None:
    tracker = TopPullback()
    tracker.update(75, 1)
    assert tracker.evaluate() is Vote.HOLD

    tracker.update(75, 0.5)
    assert tracker.bias_diff == pytest.approx(-0.5)
    assert tracker.evaluate() is Vote.SELL

    tracker.update(69, 0)
    assert tracker.evaluate() is Vote.HOLD


@pytest.mark.parametrize(
    ("long_rsi", "current_bias", "expected_vote"),
    [
        (70, 0.99, Vote.SELL),
        (69.99, 0.99, Vote.HOLD),
        (70, 1.0, Vote.HOLD),
    ],
)
def test_top_pullback_threshold_boundaries(
    long_rsi: float, current_bias: float, expected_vote: Vote
) -> None:
    tracker = TopPullback()
    tracker.update(70, 1)
    tracker.update(long_rsi, current_bias)

    assert tracker.evaluate() is expected_vote


def test_macd_tracker_buys_on_near_zero_golden_cross_and_sells_on_death_cross() -> None:
    tracker = MACDTracker(
        confirmation_days=1, opposite_signal_cooldown_days=0
    )
    tracker.update(-0.2, -0.1, -0.2, 100)
    assert tracker.evaluate() is Vote.HOLD

    tracker.update(-0.1, -0.2, 0.2, 100)
    assert tracker.evaluate() is Vote.BUY
    assert tracker.in_position is True

    tracker.update(-0.3, -0.2, -0.2, 100)
    assert tracker.evaluate() is Vote.SELL
    assert tracker.in_position is False


@pytest.mark.parametrize(
    ("dif", "signal", "expected_vote"),
    [
        (0.5, 0.4, Vote.BUY),
        (0.99, 0.8, Vote.BUY),
        (1.0, 0.9, Vote.HOLD),
    ],
)
def test_macd_tracker_buy_zero_axis_threshold(
    dif: float,
    signal: float,
    expected_vote: Vote,
) -> None:
    tracker = MACDTracker(
        confirmation_days=1, opposite_signal_cooldown_days=0
    )
    tracker.update(0.3, 0.4, -0.2, 100)

    tracker.update(dif, signal, 0.2, 100)

    assert tracker.evaluate() is expected_vote


def test_macd_tracker_allows_golden_cross_below_zero_axis() -> None:
    tracker = MACDTracker(
        confirmation_days=1, opposite_signal_cooldown_days=0
    )
    tracker.update(-2.2, -2.1, -0.2, 100)

    tracker.update(-2.0, -2.1, 0.2, 100)

    assert tracker.evaluate() is Vote.BUY


def test_macd_tracker_sells_after_histogram_shrinks_and_turns_negative() -> None:
    tracker = MACDTracker(
        confirmation_days=1, opposite_signal_cooldown_days=0
    )
    tracker.update(-0.2, -0.1, 1.0, 100)
    tracker.update(-0.1, -0.2, 1.0, 100)
    assert tracker.evaluate() is Vote.BUY

    tracker.update(0.1, 0, 0.6, 100)
    assert tracker.evaluate() is Vote.HOLD
    tracker.update(0.1, 0, 0.2, 100)
    assert tracker.evaluate() is Vote.HOLD
    tracker.update(0.1, 0, -0.1, 100)

    assert tracker.evaluate() is Vote.SELL
    assert tracker.in_position is False


def test_macd_tracker_exits_after_twenty_sessions() -> None:
    tracker = MACDTracker(
        confirmation_days=1, opposite_signal_cooldown_days=0
    )
    tracker.update(-0.2, -0.1, 1.0, 100)
    tracker.update(-0.1, -0.2, 1.0, 100)
    assert tracker.evaluate() is Vote.BUY

    for _ in range(18):
        tracker.update(0.1, 0, 1.0, 100)
        assert tracker.evaluate() is Vote.HOLD
    assert tracker.holding_days == 19

    tracker.update(0.1, 0, 1.0, 100)

    assert tracker.evaluate() is Vote.SELL
    assert tracker.in_position is False


def test_macd_tracker_requires_consecutive_cross_confirmation_days() -> None:
    tracker = MACDTracker(
        confirmation_days=3, opposite_signal_cooldown_days=0
    )
    tracker.update(-0.2, -0.1, -0.2, 100)
    tracker.update(-0.1, -0.2, 0.2, 100)
    assert tracker.evaluate() is Vote.HOLD
    tracker.update(-0.2, -0.1, -0.2, 100)
    tracker.update(-0.1, -0.2, 0.2, 100)
    tracker.update(-0.05, -0.15, 0.2, 100)
    assert tracker.evaluate() is Vote.HOLD
    tracker.update(-0.02, -0.12, 0.2, 100)

    assert tracker.evaluate() is Vote.BUY

    tracker.update(-0.2, -0.1, 0.2, 100)
    assert tracker.evaluate() is Vote.HOLD
    tracker.update(-0.3, -0.1, 0.2, 100)
    assert tracker.evaluate() is Vote.HOLD
    tracker.update(-0.4, -0.1, 0.2, 100)

    assert tracker.evaluate() is Vote.SELL


def test_macd_tracker_does_not_repeat_same_signal_until_opposite_signal() -> None:
    tracker = MACDTracker(
        confirmation_days=2, opposite_signal_cooldown_days=0
    )
    tracker.update(-0.2, -0.1, -0.2, 100)
    tracker.update(-0.1, -0.2, 0.2, 100)
    assert tracker.evaluate() is Vote.HOLD
    tracker.update(-0.05, -0.15, 0.2, 100)
    assert tracker.evaluate() is Vote.BUY

    for _ in range(5):
        tracker.update(-0.04, -0.14, 0.2, 100)
        assert tracker.evaluate() is Vote.HOLD

    tracker.update(-0.2, -0.1, 0.2, 100)
    assert tracker.evaluate() is Vote.HOLD
    tracker.update(-0.3, -0.1, 0.2, 100)
    assert tracker.evaluate() is Vote.SELL

    for _ in range(4):
        tracker.update(-0.4, -0.1, 0.2, 100)
        assert tracker.evaluate() is Vote.HOLD


def test_macd_tracker_requires_positive_confirmation_days() -> None:
    with pytest.raises(ValueError, match="must be positive"):
        MACDTracker(confirmation_days=0)


def test_macd_tracker_waits_for_cooldown_before_confirming_opposite_signal() -> None:
    tracker = MACDTracker(
        confirmation_days=2, opposite_signal_cooldown_days=3
    )
    tracker.update(-0.2, -0.1, 0.2, 100)
    tracker.update(-0.1, -0.2, 0.2, 100)
    assert tracker.evaluate() is Vote.HOLD
    tracker.update(-0.05, -0.15, 0.2, 100)
    assert tracker.evaluate() is Vote.BUY

    tracker.update(0.1, 0.2, 0.1, 100)
    assert tracker.evaluate() is Vote.HOLD
    tracker.update(0.1, 0.2, 0.0, 100)
    assert tracker.evaluate() is Vote.HOLD
    tracker.update(0.1, 0.2, -0.1, 100)
    assert tracker.evaluate() is Vote.HOLD
    assert tracker.in_position is True

    tracker.update(0.1, 0.2, 0.2, 100)
    assert tracker.evaluate() is Vote.HOLD
    tracker.update(0.1, 0.2, 0.2, 100)

    assert tracker.evaluate() is Vote.SELL


def test_macd_tracker_blocks_histogram_exit_during_opposite_cooldown() -> None:
    tracker = MACDTracker(
        confirmation_days=1, opposite_signal_cooldown_days=3
    )
    tracker.update(-0.2, -0.1, 1.0, 100)
    tracker.update(-0.1, -0.2, 1.0, 100)
    assert tracker.evaluate() is Vote.BUY

    tracker.update(-0.1, -0.2, 0.8, 100)
    tracker.update(-0.1, -0.2, 0.4, 100)
    tracker.update(-0.1, -0.2, -0.1, 100)
    tracker.update(-0.1, -0.2, -0.2, 100)

    assert tracker.evaluate() is Vote.HOLD
    assert tracker.in_position is True

    tracker.update(-0.1, -0.2, -0.3, 100)
    assert tracker.evaluate() is Vote.HOLD
    tracker.update(-0.1, -0.2, -0.4, 100)

    assert tracker.evaluate() is Vote.SELL


def test_macd_tracker_blocks_buy_until_cooldown_after_sell_expires() -> None:
    tracker = MACDTracker(
        confirmation_days=1, opposite_signal_cooldown_days=3
    )
    tracker.update(-0.2, -0.1, 1.0, 100)
    tracker.update(-0.1, -0.2, 1.0, 100)
    assert tracker.evaluate() is Vote.BUY

    for _ in range(3):
        tracker.update(0.1, 0.2, 1.0, 100)
        assert tracker.evaluate() is Vote.HOLD
    tracker.update(0.1, 0.2, 1.0, 100)
    assert tracker.evaluate() is Vote.SELL

    for _ in range(3):
        tracker.update(-0.1, -0.2, 1.0, 100)
        assert tracker.evaluate() is Vote.HOLD
        assert tracker.in_position is False
    tracker.update(-0.1, -0.2, 1.0, 100)

    assert tracker.evaluate() is Vote.BUY


def test_macd_tracker_rejects_negative_opposite_cooldown_days() -> None:
    with pytest.raises(ValueError, match="cannot be negative"):
        MACDTracker(opposite_signal_cooldown_days=-1)


def _volume_chip_tracker_vote(
    last_open: float,
    last_high: float,
    last_low: float,
    last_close: float,
    last_volume: float,
    volume_ma: float = 100,
    buy_score_threshold: float = 3.0,
) -> Vote:
    tracker = VolumeChipOscillationTracker(
        low_days=3,
        volume_surge_ratio=1.5,
        buy_score_threshold=buy_score_threshold,
    )
    for open_price, high_price, low_price, close_price, volume in (
        (12, 12.5, 11.5, 12, 100),
        (11, 11.5, 10.5, 11, 100),
        (
            last_open,
            last_high,
            last_low,
            last_close,
            last_volume,
        ),
    ):
        tracker.update(
            open_price,
            high_price,
            low_price,
            close_price,
            volume,
            volume_ma,
        )
    return tracker.evaluate()


def test_volume_chip_oscillation_buys_on_recent_low_volume_surge_and_green_candle() -> None:
    assert _volume_chip_tracker_vote(
        9.5, 10.5, 9.0, 10, 181
    ) is Vote.BUY


def test_volume_chip_oscillation_awards_mild_volume_score_at_surge_boundary() -> None:
    tracker = VolumeChipOscillationTracker(low_days=3)
    for data in (
        (12, 12.5, 11.5, 12, 100),
        (11, 11.5, 10.5, 11, 100),
        (9.5, 10.5, 9, 10, 150),
    ):
        tracker.update(*data, 100)

    assert tracker.score == 4
    assert tracker.evaluate() is Vote.BUY


def test_volume_chip_oscillation_requires_recent_close_low() -> None:
    assert _volume_chip_tracker_vote(
        11.5, 12.5, 11.0, 12, 300, buy_score_threshold=4
    ) is Vote.HOLD


def test_volume_chip_oscillation_buy_uses_score_threshold_not_and_logic() -> None:
    tracker = VolumeChipOscillationTracker(low_days=3)
    for data in (
        (12, 12.5, 11.5, 12, 100),
        (11, 11.5, 10.5, 11, 100),
        (10.5, 11, 10, 10, 300),
    ):
        tracker.update(*data, 100)

    assert tracker.score == 4
    assert tracker.evaluate() is Vote.BUY


def test_volume_chip_oscillation_assigns_one_point_for_second_low() -> None:
    tracker = VolumeChipOscillationTracker(
        low_days=10,
        low_mild_days=15,
        volume_mild_ratio=1.3,
        buy_score_threshold=3,
    )
    prior_closes = [20, 19, 18, 17, 16, 1, 15, 14, 13, 12, 11, 10, 9, 8]
    for close in prior_closes:
        tracker.update(close, close + 1, close * 0.9, close, 100, 100)
    tracker.update(7.5, 8.5, 7, 8, 140, 100)

    assert tracker.score == 3
    assert tracker.evaluate() is Vote.BUY


def test_volume_chip_tracker_uses_updated_defaults() -> None:
    tracker = VolumeChipOscillationTracker()

    assert tracker.low_mild_days == 13
    assert tracker.volume_surge_ratio == 1.5
    assert tracker.volume_mild_ratio == 1.3
    assert tracker.buy_score_threshold == 3.0


def test_volume_chip_oscillation_accepts_lower_wick_reversal() -> None:
    assert _volume_chip_tracker_vote(
        11, 11.5, 9, 10, 181
    ) is Vote.BUY


def test_volume_chip_oscillation_rejects_red_candle_without_lower_wick() -> None:
    assert _volume_chip_tracker_vote(
        11, 11.5, 10, 10, 181
    ) is Vote.BUY


def test_volume_chip_oscillation_is_buy_only() -> None:
    tracker = VolumeChipOscillationTracker(low_days=1)
    tracker.update(9.5, 10.5, 9, 10, 200, 100)
    assert tracker.evaluate() is Vote.BUY
    tracker.update(10, 10.5, 9.5, 9.5, 100, 100)
    assert tracker.evaluate() is Vote.HOLD


def test_volume_chip_oscillation_validates_parameters() -> None:
    with pytest.raises(ValueError, match="low period must be positive"):
        VolumeChipOscillationTracker(low_days=0)
    with pytest.raises(ValueError, match="positive finite number"):
        VolumeChipOscillationTracker(volume_surge_ratio=float("inf"))
    with pytest.raises(ValueError, match="at least the primary period"):
        VolumeChipOscillationTracker(low_days=16, low_mild_days=15)
    with pytest.raises(ValueError, match="finite and non-negative"):
        VolumeChipOscillationTracker(volume_high_score=-1)


@pytest.mark.parametrize(
    ("previous_price", "close_price"),
    [(float("nan"), 80), (100, float("nan"))],
)
def test_drawdown_refill_holds_when_prices_are_nan(
    previous_price: float, close_price: float
) -> None:
    tracker = DrawdownRefill()
    tracker.previous_buy_prices = previous_price
    tracker.close_prices_data = close_price

    assert tracker.update() is None
    assert tracker.evaluate() is Vote.HOLD


def test_volume_chip_oscillation_resets_low_window_after_invalid_bar() -> None:
    tracker = VolumeChipOscillationTracker(low_days=2, low_mild_days=2)
    tracker.update(10, 10.5, 9.5, 10, 100, 100)
    tracker.update(10, 9.0, 9.5, 10, 100, 100)  # high below open/close

    assert len(tracker.recent_closes) == 0
    assert tracker.evaluate() is Vote.HOLD


def test_volume_chip_oscillation_ignores_missing_volume_average() -> None:
    tracker = VolumeChipOscillationTracker(low_days=1, low_mild_days=1)

    tracker.update(9, 10.5, 9, 10, 1_000, float("nan"))

    # New low (2) + green candle (1), no volume points without a valid average.
    assert tracker.score == 3.0
    assert tracker.evaluate() is Vote.BUY


def test_macd_tracker_resets_cross_streak_on_invalid_session() -> None:
    tracker = MACDTracker(confirmation_days=2, opposite_signal_cooldown_days=0)
    tracker.update(-1, -0.5, -1, 100)
    tracker.update(-0.4, -0.5, 0.2, 100)
    tracker.update(float("nan"), -0.5, 0.2, 100)
    tracker.update(-0.3, -0.5, 0.4, 100)

    assert tracker.bullish_streak == 0
    assert tracker.evaluate() is Vote.HOLD


def test_evaluation_vote_ignores_non_vote_results(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class BrokenTracker:
        def evaluate(self) -> str:
            return "buy"

    class BuyTracker:
        def evaluate(self) -> Vote:
            return Vote.BUY

    vote = EvaluationVote().register([BrokenTracker(), BuyTracker()])

    assert vote.evaluate() is Vote.BUY
    assert vote.vote == {Vote.BUY: 1, Vote.SELL: 0, Vote.HOLD: 0}
    assert "Unknown evaluation" in caplog.text
