import sys
from pathlib import Path

import pandas as pd
import pytest

import main


@pytest.fixture
def fundamentals_data() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "code": "A",
                "operating_income": 500_000,
                "operating_cash_flow": 200_000,
                "eps": 2,
                "ROE (%)": 15,
                "ROIC (%)": 30,
            },
            {
                "code": "B",
                "operating_income": 600_000,
                "operating_cash_flow": 200_000,
                "eps": 2,
                "ROE (%)": 20,
                "ROIC (%)": 30,
            },
            {
                "code": "C",
                "operating_income": -500_000,
                "operating_cash_flow": 200_000,
                "eps": 2,
                "ROE (%)": 20,
                "ROIC (%)": 30,
            },
            {
                "code": "D",
                "operating_income": 500_000,
                "operating_cash_flow": -1,
                "eps": 2,
                "ROE (%)": 20,
                "ROIC (%)": 30,
            },
            {
                "code": "E",
                "operating_income": 100_000,
                "operating_cash_flow": 200_000,
                "eps": 2,
                "ROE (%)": 20,
                "ROIC (%)": 30,
            },
            {
                "code": "F",
                "operating_income": 500_000,
                "operating_cash_flow": 200_000,
                "eps": -1,
                "ROE (%)": 20,
                "ROIC (%)": 30,
            },
            {
                "code": "G",
                "operating_income": 500_000,
                "operating_cash_flow": 200_000,
                "eps": 2,
                "ROE (%)": -1,
                "ROIC (%)": 30,
            },
            {
                "code": "H",
                "operating_income": 500_000,
                "operating_cash_flow": 200_000,
                "eps": 2,
                "ROE (%)": 20,
                "ROIC (%)": -1,
            },
            {
                "code": "I",
                "operating_income": 500_000,
                "operating_cash_flow": 200_000,
                "eps": 2,
                "ROE (%)": 10,
                "ROIC (%)": 25,
            },
        ]
    )


def test_handle_fundamentals_filters_ranks_and_limits(
    monkeypatch: pytest.MonkeyPatch,
    fundamentals_data: pd.DataFrame,
) -> None:
    monkeypatch.setattr(
        main.pd, "read_excel", lambda _: fundamentals_data.copy()
    )

    result = main.handle_fundamentals(Path("fundamentals.xlsx"), num=10)

    assert result["code"].tolist() == ["B", "A", "I"]
    assert (
        main.handle_fundamentals(Path("fundamentals.xlsx"), num=2)["code"].tolist()
        == ["B", "A"]
    )


def test_handle_fundamentals_rejects_unreadable_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(main.pd, "read_excel", lambda _: None)

    with pytest.raises(ValueError, match="Failed to read fundamentals report"):
        main.handle_fundamentals(Path("missing.xlsx"), num=10)


def test_build_stock_analysis_series_applies_vip_thresholds() -> None:
    long_rsi = pd.Series(
        {"code": "2330", "name": "台積電", "2026-10-06": 35, "2026-10-07": 35}
    )
    short_bias = pd.Series(
        {"code": "2330", "name": "台積電", "2026-10-06": 0.1, "2026-10-07": 0.2}
    )
    close_prices = pd.Series(
        {"code": "2330", "name": "台積電", "2026-10-06": 100, "2026-10-07": 101}
    )

    vip_result = main._build_stock_analysis_series(
        long_rsi, short_bias, close_prices, is_vip=True
    )
    regular_result = main._build_stock_analysis_series(
        long_rsi, short_bias, close_prices, is_vip=False
    )

    assert [series.name[2] for series in vip_result] == [
        "Evaluation",
        "Close",
        "Bottom Rebound",
        "Drawdown Refill",
        "Top Pullback",
    ]
    assert vip_result[0].tolist() == ["--", "buy"]
    assert vip_result[2].tolist() == ["--", "buy"]
    assert regular_result[0].tolist() == ["--", "--"]
    assert regular_result[2].tolist() == ["--", "--"]


def test_run_calculate_wires_analyzers_and_report_builder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    close_prices = pd.DataFrame({"code": ["2330"], "2026-10-06": [100]})
    fundamentals = pd.DataFrame({"code": ["2330"]})
    long_rsi = pd.DataFrame({"code": ["2330"]})
    short_rsi = pd.DataFrame({"code": ["2330"]})
    moving_average = pd.DataFrame({"code": ["2330"]})
    bias = pd.DataFrame({"code": ["2330"]})
    increase_rate = pd.DataFrame({"code": ["2330"]})

    class FakeRSIAnalyzer:
        def set_close_prices(self, data: pd.DataFrame) -> None:
            assert data is close_prices

        def build(
            self, long_term_range: int, short_term_range: int, duration: int
        ) -> tuple[pd.DataFrame, pd.DataFrame]:
            assert (long_term_range, short_term_range, duration) == (14, 6, 30)
            return long_rsi, short_rsi

    class FakeMovingAverageAnalyzer:
        def set_close_prices(self, data: pd.DataFrame) -> None:
            assert data is close_prices

        def build(self, window_days: int, history_days: int) -> pd.DataFrame:
            assert (window_days, history_days) == (5, 30)
            return moving_average

    class FakeBiasAnalyzer:
        def set_close_prices(self, data: pd.DataFrame) -> None:
            assert data is close_prices

        def set_day_avg(self, data: pd.DataFrame) -> None:
            assert data is moving_average

        def build(self) -> pd.DataFrame:
            return bias

    class FakeIncreaseRateAnalyzer:
        def set_close_prices(self, data: pd.DataFrame) -> None:
            assert data is close_prices

        def build(self, duration: int) -> pd.DataFrame:
            assert duration == 30
            return increase_rate

    class FakeReportBuilder:
        def __init__(self) -> None:
            self.sheets: dict[str, pd.DataFrame] = {}
            self.date: str | None = None

        def register_sheet(self, name: str, data: pd.DataFrame) -> None:
            self.sheets[name] = data

        def build(self, date: str) -> None:
            self.date = date

    builder = FakeReportBuilder()
    monkeypatch.setattr(main, "RSIAnalyzer", FakeRSIAnalyzer)
    monkeypatch.setattr(main, "MovingAverageAnalyzer", FakeMovingAverageAnalyzer)
    monkeypatch.setattr(main, "BiasAnalyzer", FakeBiasAnalyzer)
    monkeypatch.setattr(main, "IncreaseRateAnalyzer", FakeIncreaseRateAnalyzer)
    monkeypatch.setattr(main, "CalculationReportBuilder", lambda: builder)

    main.run_calculate(30, "2026-10-07", fundamentals, close_prices)

    assert builder.sheets == {
        "Fundamentals": fundamentals,
        "Short Term RSI": short_rsi,
        "Long Term RSI": long_rsi,
        "Short Bias Ratios": bias,
        "Increase Rate": increase_rate,
    }
    assert builder.date == "2026-10-07"


def test_run_calculate_skips_empty_stock_data(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def unexpected_analyzer() -> None:
        pytest.fail("Analyzers should not be constructed when no stocks are present")

    monkeypatch.setattr(main, "RSIAnalyzer", unexpected_analyzer)
    empty_close_prices = pd.DataFrame({"code": pd.Series(dtype=str)})

    main.run_calculate(
        30,
        "2026-10-07",
        pd.DataFrame(),
        empty_close_prices,
    )

    assert "No stock data to analyze" in caplog.text


def test_argument_manager_parses_calculate_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        ["main.py", "calculate", "--stock_data", "2026-10-07_stock_data.xlsx"],
    )

    args = main.ArgumentManager().parse_args()

    assert args.command == "calculate"
    assert args.stock_data == "2026-10-07_stock_data.xlsx"
    assert args.num == 200
    assert args.duration == 30
