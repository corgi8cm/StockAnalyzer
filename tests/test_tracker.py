import pytest

from src.tracker import (
    BottomRebound,
    DrawdownRefill,
    EvaluationVote,
    TopPullback,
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
