from pathlib import Path
from typing import Callable
from unittest.mock import Mock, call

import pandas as pd
import pytest
from unittest.mock import Mock, call

import main
from src.retriever import KbarsData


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


def test_gui_fundamentals_workflow_generates_report_and_filtered_list(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fundamentals_data: pd.DataFrame,
) -> None:
    from src import gui

    handlers: dict[str, Callable[..., None]] = {}
    monkeypatch.setattr(
        gui,
        "launch_gui",
        lambda received, version: handlers.update(received),
    )
    generate_report = Mock(return_value=fundamentals_data.copy())
    monkeypatch.setattr(main, "run_fundamentals_report", generate_report)
    main._launch_gui()

    fundamentals_output = tmp_path / "fundamentals_report.xlsx"
    stock_list_output = tmp_path / "filtered_fundamentals.xlsx"
    handlers["fundamentals"](
        income="income.csv",
        balance="balance.csv",
        cash="cash.csv",
        num=2,
        fundamentals_output=str(fundamentals_output),
        stock_list_output=str(stock_list_output),
    )

    generate_report.assert_called_once_with(
        "income.csv",
        "balance.csv",
        "cash.csv",
        str(fundamentals_output),
    )
    assert pd.read_excel(stock_list_output)["code"].tolist() == ["B", "A"]
    assert "filter" not in handlers


def test_run_get_data_requests_full_duration_once_per_stock_and_skips_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    date = pd.Timestamp("2024-01-08").date()
    kbars = KbarsData(
        Close=[100],
        Volume=[20],
        ts=[pd.Timestamp("2024-01-08").value],
    )
    retriever = Mock()
    retriever.get_kbars.side_effect = [kbars, None]
    close_series_map = {"2330": pd.Series([100])}
    volume_series_map = {"2330": pd.Series([20])}
    retriever.get_close_series_map.return_value = close_series_map
    retriever.get_volume_series_map.return_value = volume_series_map
    monkeypatch.setattr(main, "Retriever", lambda _: retriever)

    report_builder = Mock()
    monkeypatch.setattr(
        main, "StockDataReportBuilder", lambda: report_builder
    )

    df_codes = pd.DataFrame(
        {"code": ["2330", "2317"], "name": ["TSMC", "Hon Hai"]}
    )
    assert main.run_get_data(Mock(), date, 55, df_codes) is True

    assert retriever.get_kbars.call_args_list == [
        call("2330", date, 55),
        call("2317", date, 55),
    ]
    retriever.get_close_series_map.assert_called_once_with({"2330": kbars})
    retriever.get_volume_series_map.assert_called_once_with({"2330": kbars})
    report_builder.set_code_name_map.assert_called_once_with(
        {"2330": "TSMC", "2317": "Hon Hai"}
    )
    assert report_builder.register_sheet.call_args_list == [
        call("Fundamentals", df_codes),
        call("Close Prices", close_series_map),
        call("Volume", volume_series_map),
    ]
    report_builder.build.assert_called_once_with("2024-01-08")


def test_run_get_data_reports_empty_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    retriever = Mock()
    retriever.get_close_series_map.return_value = {}
    retriever.get_volume_series_map.return_value = {}
    monkeypatch.setattr(main, "Retriever", lambda _: retriever)
    empty_codes = pd.DataFrame({"code": [], "name": []})

    assert main.run_get_data(
        Mock(), pd.Timestamp("2024-01-08").date(), 60, empty_codes
    ) is False


def test_gui_full_analysis_runs_commands_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import gui

    handlers: dict[str, Callable[..., None]] = {}
    launched_versions: list[str] = []
    monkeypatch.setattr(
        gui,
        "launch_gui",
        lambda received, version: (
            handlers.update(received),
            launched_versions.append(version),
        ),
    )
    main._launch_gui()
    assert launched_versions == [main.APP_VERSION]
    events: list[tuple[object, ...]] = []

    class FakeApiManager:
        def login(self, path: Path, key_name: str) -> None:
            events.append(("login", path, key_name))

        def get_api(self) -> str:
            return "api"

        def logout(self) -> None:
            events.append(("logout",))

    monkeypatch.setattr(main, "ApiManager", FakeApiManager)
    monkeypatch.setattr(
        main,
        "run_get_data",
        lambda api, data_date, duration, codes: (
            events.append(("get_data", api, data_date, duration)),
            True,
        )[1],
    )
    monkeypatch.setattr(
        main.pd,
        "read_excel",
        lambda path, sheet_name=None: (
            events.append(("read_excel", Path(path).name, sheet_name))
            or pd.DataFrame({"code": ["2330"]})
        ),
    )
    monkeypatch.setattr(
        main,
        "run_calculate",
        lambda duration, data_date, fundamentals, close_prices: events.append(
            ("calculate", duration, data_date)
        ),
    )
    monkeypatch.setattr(
        main,
        "run_analyze",
        lambda *args: events.append(("analyze", args[0], args[-1])),
    )

    full_analysis = handlers["full_analysis"]
    full_analysis(
        from_list="etf_200.xlsx",
        date="2026-10-13",
        data_duration=60,
        calculate_duration=30,
        vip="filtered_fundamentals.xlsx",
        api_key="api_key.yaml",
        api_key_name="SecondKey",
    )

    assert [
        event[0]
        for event in events
        if event[0] in {"get_data", "calculate", "analyze"}
    ] == ["get_data", "calculate", "analyze"]
    assert ("calculate", 30, "2026-10-13") in events
    assert next(
        event
        for event in events
        if event[0] == "read_excel"
        and event[1] == "2026-10-13_stock_data.xlsx"
    ) == (
        "read_excel",
        "2026-10-13_stock_data.xlsx",
        "Fundamentals",
    )
    assert any(
        event == ("read_excel", "2026-10-13_calculate_report.xlsx", "Increase Rate")
        for event in events
    )
    analyze_event = next(event for event in events if event[0] == "analyze")
    assert analyze_event[1] == "2026-10-13"
    assert isinstance(analyze_event[2], pd.DataFrame)


def test_summarize_analyze_report_finds_latest_action_and_close(
    tmp_path: Path,
) -> None:
    report_path = tmp_path / "analyze_result.xlsx"
    report = pd.DataFrame(
        [
            [2330, "TSMC", "Evaluation", "buy", "buy", "--", "buy", "sell", "--"],
            [None, None, "Close", 131, 130, 130.5, 129.5, 128, 127],
            [None, None, "Bottom Rebound", "--", "--", "--", "--", "--", "--"],
            [None, None, "Drawdown Refill", "--", "--", "--", "--", "--", "--"],
            [None, None, "Top Pullback", "--", "--", "--", "--", "sell", "--"],
            [2317, "Hon Hai", "Evaluation", "--", "--", "--", "--", "--", "--"],
            [None, None, "Close", 200, 199, 201, 200, 198, 197],
            [None, None, "Bottom Rebound", "--", "--", "--", "--", "--", "--"],
            [None, None, "Drawdown Refill", "--", "--", "--", "--", "--", "--"],
            [None, None, "Top Pullback", "--", "--", "--", "--", "--", "--"],
        ],
        columns=[
            "Code",
            "Name",
            "Description",
            "20261013",
            "20261010",
            "20261011",
            "20261008",
            "20261006",
            "20261005",
        ],
    )
    with pd.ExcelWriter(report_path, engine="openpyxl") as writer:
        report.to_excel(writer, sheet_name="Analyze Result", index=False)

    assert main.summarize_analyze_report(report_path) == [
        ("2330", "TSMC", "買入", "2026-10-08", "129.5"),
        ("2330", "TSMC", "買入", "2026-10-10", "130"),
        ("2330", "TSMC", "買入", "2026-10-13", "131"),
    ]


def test_summarize_analyze_report_returns_empty_when_no_signals(
    tmp_path: Path,
) -> None:
    report_path = tmp_path / "no_signal_analyze_result.xlsx"
    report = pd.DataFrame(
        [
            [2317, "Hon Hai", "Evaluation", "--"],
            [None, None, "Close", 200],
            [None, None, "Bottom Rebound", "--"],
            [None, None, "Drawdown Refill", "--"],
            [None, None, "Top Pullback", "--"],
        ],
        columns=["Code", "Name", "Description", "20261013"],
    )
    with pd.ExcelWriter(report_path, engine="openpyxl") as writer:
        report.to_excel(writer, sheet_name="Analyze Result", index=False)

    assert main.summarize_analyze_report(report_path) == []


def test_summarize_analyze_report_rejects_unexpected_format(
    tmp_path: Path,
) -> None:
    report_path = tmp_path / "invalid_analyze_result.xlsx"
    with pd.ExcelWriter(report_path, engine="openpyxl") as writer:
        pd.DataFrame({"Wrong": [1]}).to_excel(
            writer, sheet_name="Analyze Result", index=False
        )

    with pytest.raises(ValueError, match="缺少必要欄位"):
        main.summarize_analyze_report(report_path)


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
    caplog: pytest.LogCaptureFixture,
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
    assert "短期=6 日、長期=14 日、歷史=30 日" in caplog.text
    assert "計算 5 日移動平均；歷史=30 日" in caplog.text
    assert "計算 30 日漲勢比率" in caplog.text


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


def test_main_always_opens_gui(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launched: list[bool] = []
    monkeypatch.setattr(main, "_launch_gui", lambda: launched.append(True))

    main.main()

    assert launched == [True]
