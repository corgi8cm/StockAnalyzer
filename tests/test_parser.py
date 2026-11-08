import datetime
from types import SimpleNamespace

import pandas as pd
import pytest

from src.models import AnalysisConfig
from src.parser import (
    BiasAnalyzer,
    IncreaseRateAnalyzer,
    MACDAnalyzer,
    MovingAverageAnalyzer,
    RSIAnalyzer,
    TargetPriceAnalyzer,
    VolumeAnalyzer,
    VolumeMovingAverageAnalyzer,
    describe_target_price,
    target_price_settings,
)
from src.retriever import KbarsData


def test_macd_analyzer_calculates_indicators_and_limits_history() -> None:
    close_prices = pd.DataFrame(
        [["2330", "TSMC", 10, 12, 11, 14]],
        columns=["code", "name", "d1", "d2", "d3", "d4"],
    )
    analyzer = MACDAnalyzer()
    analyzer.set_close_prices(close_prices)

    dif, signal, histogram = analyzer.build(history_days=3)

    assert dif.columns.tolist() == ["code", "name", "d2", "d3", "d4"]
    assert dif.loc[0, ["d2", "d3", "d4"]].tolist() == pytest.approx(
        [0.38095238, 0.39002268, 0.94806176]
    )
    assert signal.loc[0, ["d2", "d3", "d4"]].tolist() == pytest.approx(
        [0.15238095, 0.24743764, 0.52768729]
    )
    assert histogram.loc[0, ["d2", "d3", "d4"]].tolist() == pytest.approx(
        [0.45714286, 0.28517008, 0.84074895]
    )


def test_macd_analyzer_accepts_custom_periods_and_calculation_days() -> None:
    close_prices = pd.DataFrame(
        [["2330", "TSMC", 10, 12, 11, 14, 15]],
        columns=["code", "name", "d1", "d2", "d3", "d4", "d5"],
    )
    analyzer = MACDAnalyzer()
    analyzer.set_close_prices(close_prices)

    dif, signal, histogram = analyzer.build(
        history_days=2,
        fast_period=2,
        slow_period=3,
        signal_period=2,
        calculation_days=4,
    )

    assert dif.columns.tolist() == ["code", "name", "d4", "d5"]
    assert dif.loc[0, ["d4", "d5"]].tolist() == pytest.approx(
        [0.36111111, 0.49537037]
    )
    assert signal.loc[0, ["d4", "d5"]].tolist() == pytest.approx(
        [0.20370370, 0.39814815]
    )
    assert histogram.loc[0, ["d4", "d5"]].tolist() == pytest.approx(
        [0.31481481, 0.19444444]
    )


@pytest.mark.parametrize(
    ("fast", "slow", "signal", "calculation_days"),
    [(0, 13, 4, 60), (5, 5, 4, 60), (5, 13, 0, 60), (5, 13, 4, 0)],
)
def test_macd_analyzer_validates_periods_and_calculation_days(
    fast: int,
    slow: int,
    signal: int,
    calculation_days: int,
) -> None:
    analyzer = MACDAnalyzer()
    analyzer.set_close_prices(
        pd.DataFrame(
            [["2330", "TSMC", 10, 11]],
            columns=["code", "name", "d1", "d2"],
        )
    )

    with pytest.raises(ValueError):
        analyzer.build(1, fast, slow, signal, calculation_days)


def test_macd_analyzer_requires_close_prices_and_valid_history() -> None:
    with pytest.raises(ValueError, match="must be set"):
        MACDAnalyzer().build(history_days=5)

    analyzer = MACDAnalyzer()
    analyzer.set_close_prices(
        pd.DataFrame([["2330", "TSMC", 10]], columns=["code", "name", "d1"])
    )
    with pytest.raises(ValueError, match="duration must be positive"):
        analyzer.build(history_days=0)


def test_macd_analyzer_rejects_missing_stock_metadata() -> None:
    analyzer = MACDAnalyzer()
    analyzer.set_close_prices(pd.DataFrame({"d1": [10]}))

    with pytest.raises(ValueError, match="missing required columns"):
        analyzer.build(history_days=1)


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
    # Each 3-period RSI uses 3 price changes (4 closes): d1..d4 and d2..d5.
    assert long_rsi.loc["2330", ["d4", "d5"]].tolist() == [66.67, 75.0]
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


def test_volume_moving_average_calculates_selected_history() -> None:
    volume = pd.DataFrame(
        {
            "code": ["2330"],
            "name": ["TSMC"],
            "2024-01-01": [10],
            "2024-01-02": [20],
            "2024-01-03": [30],
            "2024-01-04": [40],
        }
    )
    analyzer = VolumeMovingAverageAnalyzer().set_volume(volume)

    result = analyzer.build(window_days=3, history_days=2)

    assert result.columns.tolist() == [
        "code",
        "name",
        "2024-01-03",
        "2024-01-04",
    ]
    assert result.loc[0, "2024-01-03"] == pytest.approx(20)
    assert result.loc[0, "2024-01-04"] == pytest.approx(30)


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


def test_rsi_compute_uses_single_price_change() -> None:
    assert RSIAnalyzer._compute_rsi([10, 11]) == 100
    assert RSIAnalyzer._compute_rsi([11, 10]) == 0
    assert RSIAnalyzer._compute_rsi([10, 10]) == 0


def test_rsi_uses_term_range_price_changes_per_date() -> None:
    # 14 closes alternate +1/-1 -> 13 changes; a 13-period RSI must see all
    # of them (7 gains, 6 losses) rather than dropping the oldest change.
    closes = [10, 11] * 7
    analyzer = RSIAnalyzer()
    analyzer.set_close_prices(
        pd.DataFrame(
            [["2330", "TSMC", *closes]],
            columns=["code", "name", *[f"d{i}" for i in range(len(closes))]],
        )
    )

    long_rsi, _ = analyzer.build(long_term_range=13, short_term_range=1, duration=1)

    assert long_rsi.loc[0, "d13"] == pytest.approx(round(100 - 100 / (1 + 7 / 6), 2))


def test_rsi_propagates_missing_close_as_nan() -> None:
    close_prices = pd.DataFrame(
        [["2330", "TSMC", 10, float("nan"), 12, 13]],
        columns=["code", "name", "d1", "d2", "d3", "d4"],
    )
    analyzer = RSIAnalyzer()
    analyzer.set_close_prices(close_prices)

    long_rsi, _ = analyzer.build(long_term_range=2, short_term_range=1, duration=1)

    assert pd.isna(long_rsi.loc[0, "d4"])


@pytest.mark.parametrize(
    ("long_range", "short_range", "duration"),
    [(3, 2, 3), (5, 2, 1)],
)
def test_rsi_rejects_insufficient_close_history(
    long_range: int, short_range: int, duration: int
) -> None:
    analyzer = RSIAnalyzer()
    analyzer.set_close_prices(
        pd.DataFrame(
            [["2330", "TSMC", 10, 11, 12, 13, 14]],
            columns=["code", "name", "d1", "d2", "d3", "d4", "d5"],
        )
    )

    with pytest.raises(ValueError, match="RSI needs .* only 5 are available"):
        analyzer.build(long_range, short_range, duration)


def test_rsi_validates_positive_periods() -> None:
    analyzer = RSIAnalyzer()
    analyzer.set_close_prices(
        pd.DataFrame([["2330", "TSMC", 10, 11]], columns=["code", "name", "d1", "d2"])
    )

    with pytest.raises(ValueError, match="must be positive"):
        analyzer.build(0, 1, 1)
    with pytest.raises(ValueError, match="must be set"):
        RSIAnalyzer().build(1, 1, 1)


def test_moving_average_rejects_insufficient_close_history() -> None:
    analyzer = MovingAverageAnalyzer()
    analyzer.set_close_prices(
        pd.DataFrame(
            [["2330", "TSMC", 10, 11, 12]],
            columns=["code", "name", "d1", "d2", "d3"],
        )
    )

    with pytest.raises(ValueError, match="moving average needs 4 days"):
        analyzer.build(window_days=2, history_days=3)


def test_moving_average_uses_exact_history_boundary() -> None:
    analyzer = MovingAverageAnalyzer()
    analyzer.set_close_prices(
        pd.DataFrame(
            [["2330", "TSMC", 10, 11, 12]],
            columns=["code", "name", "d1", "d2", "d3"],
        )
    )

    averages = analyzer.build(window_days=2, history_days=2)

    assert averages.loc[0, ["d2", "d3"]].tolist() == [10.5, 11.5]


def test_bias_ratio_returns_zero_when_average_is_zero() -> None:
    columns = ["code", "name", "d1", "d2"]
    bias = (
        BiasAnalyzer()
        .set_close_prices(pd.DataFrame([["2330", "TSMC", 10, 12]], columns=columns))
        .set_day_avg(pd.DataFrame([["2330", "TSMC", 0, 10]], columns=columns))
        .build()
    )

    assert bias.loc[0].to_dict() == {"code": "2330", "name": "TSMC", "d1": 0, "d2": 20.0}


def test_volume_moving_average_leaves_incomplete_windows_empty() -> None:
    volume = pd.DataFrame(
        [["2330", "TSMC", 100, 200, 300]],
        columns=["code", "name", "d1", "d2", "d3"],
    )

    result = VolumeMovingAverageAnalyzer().set_volume(volume).build(
        window_days=2, history_days=3
    )

    assert pd.isna(result.loc[0, "d1"])
    assert result.loc[0, ["d2", "d3"]].tolist() == [150, 250]


def test_rsi_of_flat_prices_is_zero_after_volatile_window() -> None:
    # A rolling sum would leave floating-point residue here; exact window sums don't.
    closes = [10.1, 10.7, 9.3, 10.0, 10.0, 10.0, 10.0]
    analyzer = RSIAnalyzer()
    analyzer.set_close_prices(
        pd.DataFrame(
            [["2330", "TSMC", *closes]],
            columns=["code", "name", *[f"d{i}" for i in range(len(closes))]],
        )
    )

    long_rsi, _ = analyzer.build(long_term_range=3, short_term_range=3, duration=1)

    assert long_rsi.loc[0, "d6"] == 0.0


def test_analyzers_handle_many_stocks_independently() -> None:
    close_prices = pd.DataFrame(
        [["2330", "TSMC", 10, 11, 12, 13], ["2317", "Hon Hai", 13, 12, 11, 10]],
        columns=["code", "name", "d1", "d2", "d3", "d4"],
        index=["2330", "2317"],
    )
    analyzer = RSIAnalyzer()
    analyzer.set_close_prices(close_prices)

    long_rsi, _ = analyzer.build(long_term_range=2, short_term_range=2, duration=2)
    averages = MovingAverageAnalyzer()
    averages.set_close_prices(close_prices)

    assert long_rsi.index.tolist() == ["2330", "2317"]
    assert long_rsi[["d3", "d4"]].values.tolist() == [[100.0, 100.0], [0.0, 0.0]]
    assert averages.build(window_days=2, history_days=1)["d4"].tolist() == [12.5, 10.5]


def test_increase_rate_returns_no_dates_when_history_is_shorter_than_duration() -> None:
    close_prices = pd.DataFrame(
        [["2330", "TSMC", 10, 11]], columns=["code", "name", "d1", "d2"]
    )

    result = IncreaseRateAnalyzer().set_close_prices(close_prices).build(duration=5)

    assert result.columns.tolist() == ["code", "name"]


def test_increase_rate_with_single_day_window_is_zero() -> None:
    close_prices = pd.DataFrame(
        [["2330", "TSMC", 10, 11]], columns=["code", "name", "d1", "d2"]
    )

    result = IncreaseRateAnalyzer().set_close_prices(close_prices).build(duration=1)

    assert result.loc[0, ["d1", "d2"]].tolist() == [0.0, 0.0]


def test_analyzers_treat_non_numeric_cells_as_missing() -> None:
    close_prices = pd.DataFrame(
        [["2330", "TSMC", 10, "--", 12]], columns=["code", "name", "d1", "d2", "d3"]
    )
    averages = MovingAverageAnalyzer()
    averages.set_close_prices(close_prices)

    result = averages.build(window_days=2, history_days=2)

    assert result.loc[0, ["d2", "d3"]].isna().all()


def _expected_macd(closes: list[float], fast: int, slow: int, signal: int) -> pd.Series:
    series = pd.Series(closes, dtype=float)
    dif = (
        series.ewm(span=fast, adjust=False).mean()
        - series.ewm(span=slow, adjust=False).mean()
    )
    return dif, dif.ewm(span=signal, adjust=False).mean()


def test_macd_extends_calculation_window_to_cover_longer_output_history(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Regression: history_days (output) > calculation_days used to raise KeyError.
    closes = [10, 12, 11, 14, 15, 13, 16, 18]
    dates = [f"d{index}" for index in range(len(closes))]
    analyzer = MACDAnalyzer()
    analyzer.set_close_prices(
        pd.DataFrame([["2330", "TSMC", *closes]], columns=["code", "name", *dates])
    )

    dif, signal, histogram = analyzer.build(
        history_days=6, fast_period=2, slow_period=3, signal_period=2, calculation_days=3
    )

    assert dif.columns.tolist() == ["code", "name", *dates[-6:]]
    assert not dif[dates[-6:]].isna().any(axis=None)
    expected_dif, expected_signal = _expected_macd(closes[-6:], 2, 3, 2)
    assert dif.loc[0, dates[-6:]].tolist() == pytest.approx(expected_dif.tolist())
    assert signal.loc[0, dates[-6:]].tolist() == pytest.approx(expected_signal.tolist())
    assert histogram.loc[0, dates[-6:]].tolist() == pytest.approx(
        ((expected_dif - expected_signal) * 2).tolist()
    )
    assert "MACD 計算回溯 3 日短於輸出 6 日" in caplog.text


def test_macd_output_history_longer_than_data_returns_all_dates() -> None:
    closes = [10, 12, 11, 14]
    analyzer = MACDAnalyzer()
    analyzer.set_close_prices(
        pd.DataFrame([["2330", "TSMC", *closes]], columns=["code", "name", "d1", "d2", "d3", "d4"])
    )

    dif, _, _ = analyzer.build(history_days=300, calculation_days=60)

    assert dif.columns.tolist() == ["code", "name", "d1", "d2", "d3", "d4"]
    expected_dif, _ = _expected_macd(closes, 5, 13, 4)
    assert dif.loc[0, ["d1", "d2", "d3", "d4"]].tolist() == pytest.approx(expected_dif.tolist())


def test_macd_keeps_configured_window_when_output_is_shorter(
    caplog: pytest.LogCaptureFixture,
) -> None:
    closes = [10, 12, 11, 14, 15, 13, 16, 18]
    dates = [f"d{index}" for index in range(len(closes))]
    analyzer = MACDAnalyzer()
    analyzer.set_close_prices(
        pd.DataFrame([["2330", "TSMC", *closes]], columns=["code", "name", *dates])
    )

    dif, _, _ = analyzer.build(
        history_days=2, fast_period=2, slow_period=3, signal_period=2, calculation_days=5
    )

    # EMAs still start 5 closes back, not at the first output date.
    expected_dif, _ = _expected_macd(closes[-5:], 2, 3, 2)
    assert dif.loc[0, dates[-2:]].tolist() == pytest.approx(expected_dif.tolist()[-2:])
    assert "MACD 計算回溯" not in caplog.text


def _target_frames() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    columns = ["code", "name", "d1", "d2", "d3"]
    closes = pd.DataFrame(
        [["2330", "TSMC", 10, 11, 12], ["2317", "Hon Hai", 20, 21, 19]],
        columns=columns,
    )
    # High/low rows come in another stock order and are matched by code.
    highs = pd.DataFrame(
        [["2317", "Hon Hai", 21, 22, 20], ["2330", "TSMC", 11, 12, 13]],
        columns=columns,
    )
    lows = pd.DataFrame(
        [["2330", "TSMC", 9, 10, 11], ["2317", "Hon Hai", 19, 20, 18]],
        columns=columns,
    )
    return closes, highs, lows


@pytest.mark.parametrize(
    ("strategy", "days", "multiple", "expected"),
    [
        # True ranges: 2330 is 2, 2, 2; 2317 is 2, 2, max(2, 1, 3) = 3.
        ("atr", 2, 2.0, [[15.0, 16.0], [25.0, 24.0]]),
        ("recent_high", 2, 1.0, [[12.0, 13.0], [22.0, 22.0]]),
        # 2330 on d2: mean 10.5 + 2 × population std 0.5.
        ("bollinger", 2, 2.0, [[11.5, 12.5], [21.5, 22.0]]),
    ],
)
def test_target_price_analyzer_strategies(
    strategy: str, days: int, multiple: float, expected: list[list[float]]
) -> None:
    analyzer = TargetPriceAnalyzer(*_target_frames())

    targets = analyzer.build(strategy, history_days=2, days=days, multiple=multiple)

    assert targets.columns.tolist() == ["code", "name", "d2", "d3"]
    assert targets["code"].tolist() == ["2330", "2317"]
    assert targets[["d2", "d3"]].to_numpy().tolist() == expected


def test_target_price_analyzer_leaves_incomplete_windows_blank() -> None:
    targets = TargetPriceAnalyzer(*_target_frames()).build(
        "bollinger", history_days=3, days=2, multiple=2.0
    )

    assert targets["d1"].isna().all()


def test_target_price_analyzer_requires_high_and_low_prices() -> None:
    closes, _, _ = _target_frames()

    with pytest.raises(ValueError, match="需要最高價與最低價"):
        TargetPriceAnalyzer(closes).build("atr", history_days=2, days=2)


@pytest.mark.parametrize(
    ("strategy", "days", "message"),
    [("typo", 2, "未知的目標價策略"), ("bollinger", 0, "must be positive")],
)
def test_target_price_analyzer_rejects_invalid_settings(
    strategy: str, days: int, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        TargetPriceAnalyzer(*_target_frames()).build(strategy, 2, days)


@pytest.mark.parametrize(
    ("config", "settings", "description"),
    [
        (
            AnalysisConfig(target_price_strategy="atr"),
            ("atr", 14, 2.0),
            "ATR 倍數：收盤價 + 2 × 14 日 ATR",
        ),
        (AnalysisConfig(), ("bollinger", 20, 2.0), "布林通道上緣：20 日均價 + 2 倍標準差"),
        (
            AnalysisConfig(target_price_strategy="recent_high", target_price_high_days=30),
            ("recent_high", 30, 1.0),
            "近期高點：近 30 日最高價",
        ),
        (
            AnalysisConfig(
                target_price_strategy="bollinger", target_price_bollinger_std=2.5
            ),
            ("bollinger", 20, 2.5),
            "布林通道上緣：20 日均價 + 2.5 倍標準差",
        ),
    ],
)
def test_target_price_settings_and_description(
    config: AnalysisConfig, settings: tuple[str, int, float], description: str
) -> None:
    assert target_price_settings(config) == settings
    assert describe_target_price(config) == description


def test_target_price_settings_reject_unknown_strategy() -> None:
    with pytest.raises(ValueError, match="未知的目標價策略"):
        target_price_settings(AnalysisConfig(target_price_strategy="typo"))


def test_indicators_read_sessions_oldest_first_whatever_the_column_order() -> None:
    ordered = pd.DataFrame(
        [["2330", "TSMC", 10, 12, 11, 15, 14]],
        columns=["code", "name", 20250811, 20250812, 20250813, 20250814, 20250815],
    )
    shuffled = ordered.loc[:, ["code", "name", 20250811, 20250812, 20250814, 20250815, 20250813]]

    def rsi_and_average(close_prices: pd.DataFrame) -> tuple[list[object], list[object]]:
        rsi = RSIAnalyzer()
        rsi.set_close_prices(close_prices)
        long_rsi, _ = rsi.build(2, 2, 3)
        average = MovingAverageAnalyzer()
        average.set_close_prices(close_prices)
        averages = average.build(window_days=2, history_days=3)
        return long_rsi.iloc[0].tolist(), averages.iloc[0].tolist()

    assert rsi_and_average(shuffled) == rsi_and_average(ordered)
