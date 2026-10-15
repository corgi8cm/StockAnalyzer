import datetime
from types import SimpleNamespace

import pandas as pd
import pytest

from src.parser import (
    BiasAnalyzer,
    IncreaseRateAnalyzer,
    MovingAverageAnalyzer,
    RSIAnalyzer,
    VolumeAnalyzer,
)
from src.retriever import KbarsData


def test_rsi_compute_handles_empty_gain_and_loss_cases() -> None:
    assert RSIAnalyzer._compute_rsi([100]) == 0
    assert RSIAnalyzer._compute_rsi([10, 11, 12]) == 100
    assert RSIAnalyzer._compute_rsi([12, 11, 10]) == 0
    assert RSIAnalyzer._compute_rsi([10, 12, 11]) == 66.67


def test_rsi_calculate_and_build_preserve_stock_and_date_labels() -> None:
    close_prices = pd.DataFrame(
        [["2330", "TSMC", 10, 11, 12, 11, 13]],
        columns=["code", "name", "d1", "d2", "d3", "d4", "d5"],
        index=["2330"],
    )
    analyzer = RSIAnalyzer()
    analyzer.set_close_prices(close_prices)

    long_rsi, short_rsi = analyzer.build(
        long_term_range=3, short_term_range=3, duration=2
    )

    assert long_rsi.loc["2330", ["code", "name"]].tolist() == ["2330", "TSMC"]
    assert long_rsi.loc["2330", ["d4", "d5"]].tolist() == [50.0, 66.67]
    pd.testing.assert_frame_equal(long_rsi, short_rsi)


def test_moving_average_calculate_and_build() -> None:
    close_prices = pd.DataFrame(
        [["2330", "TSMC", 10, 11, 12, 13]],
        columns=["code", "name", "d1", "d2", "d3", "d4"],
        index=["2330"],
    )
    analyzer = MovingAverageAnalyzer()
    analyzer.set_close_prices(close_prices)

    averages = analyzer.build(window_days=2, history_days=2)

    assert averages.loc["2330", ["code", "name"]].tolist() == ["2330", "TSMC"]
    assert averages.loc["2330", ["d3", "d4"]].tolist() == [11.5, 12.5]


def test_bias_analyzer_requires_both_inputs() -> None:
    with pytest.raises(ValueError, match="Close prices and day averages"):
        BiasAnalyzer().build()


def test_bias_analyzer_calculates_percentages_and_handles_zero_average() -> None:
    close_prices = pd.DataFrame(
        [["2330", "TSMC", 110, 90, 100]],
        columns=["code", "name", "d1", "d2", "d3"],
        index=["2330"],
    )
    day_average = pd.DataFrame(
        [["2330", "TSMC", 100, 100, 0]],
        columns=["code", "name", "d1", "d2", "d3"],
        index=["2330"],
    )
    analyzer = BiasAnalyzer()
    assert analyzer.set_close_prices(close_prices) is analyzer
    assert analyzer.set_day_avg(day_average) is analyzer

    result = analyzer.build()

    assert result.loc["2330", ["code", "name"]].tolist() == ["2330", "TSMC"]
    assert result.loc["2330", ["d1", "d2", "d3"]].tolist() == [10.0, -10.0, 0.0]


def test_bias_analyzer_aligns_close_prices_to_average_history() -> None:
    close_prices = pd.DataFrame(
        [["2330", "TSMC", 10, 11, 12, 13, 14]],
        columns=["code", "name", "d1", "d2", "d3", "d4", "d5"],
        index=["2330"],
    )
    average_analyzer = MovingAverageAnalyzer()
    average_analyzer.set_close_prices(close_prices)
    day_average = average_analyzer.build(window_days=2, history_days=3)

    analyzer = BiasAnalyzer()
    analyzer.set_close_prices(close_prices)
    analyzer.set_day_avg(day_average)

    result = analyzer.build()

    assert result.loc["2330", ["d3", "d4", "d5"]].tolist() == [
        4.35,
        4.0,
        3.7,
    ]


def test_volume_analyzer_fetches_history_and_calculates_ratio() -> None:
    retriever = SimpleNamespace(
        get_kbars=lambda code, end_date, duration: KbarsData(
            Close=[1] * duration,
            Volume=[1, 2, 3, 4, 6],
            ts=[],
        )
    )
    analyzer = VolumeAnalyzer(retriever)
    end_date = datetime.date(2024, 1, 2)

    ratio = analyzer.analyze("2330", 5, 2, end_date)

    assert ratio == pytest.approx(1.5625)
    assert analyzer.volume_ratios == {"2330": pytest.approx(1.5625)}


@pytest.mark.parametrize(
    "kbars",
    [
        None,
        KbarsData(Close=[1], Volume=[10, 20], ts=[]),
        KbarsData(Close=[1], Volume=[0, 0, 0, 0, 0], ts=[]),
    ],
)
def test_volume_analyzer_returns_none_without_usable_history(kbars: KbarsData | None) -> None:
    retriever = SimpleNamespace(get_kbars=lambda *_: kbars)
    analyzer = VolumeAnalyzer(retriever)

    assert analyzer.analyze("2330", 5, 1, datetime.date(2024, 1, 2)) is None
    assert analyzer.volume_ratios == {}


def test_volume_analyzer_update_stores_single_day_ratio() -> None:
    retriever = SimpleNamespace(
        get_kbars=lambda *_: KbarsData(
            Close=[1, 1, 1], Volume=[1, 2, 6], ts=[]
        )
    )
    analyzer = VolumeAnalyzer(retriever)

    analyzer.update("2330", 3)

    assert analyzer.volume_ratios["2330"] == pytest.approx(2.0)


def test_increase_rate_calculate_and_build() -> None:
    close_prices = pd.DataFrame(
        [["2330", "TSMC", 10, 11, 9, 10]],
        columns=["code", "name", "d1", "d2", "d3", "d4"],
        index=["2330"],
    )
    analyzer = IncreaseRateAnalyzer()
    assert analyzer.set_close_prices(close_prices) is analyzer

    result = analyzer.build(duration=2)

    assert result.loc["2330", ["code", "name"]].tolist() == ["2330", "TSMC"]
    assert result.loc["2330", ["d2", "d3", "d4"]].tolist() == [
        50.0,
        0.0,
        50.0,
    ]


def test_increase_rate_analyzer_requires_close_prices() -> None:
    with pytest.raises(ValueError, match="Close prices must be set"):
        IncreaseRateAnalyzer().build(duration=2)
