import datetime
from pathlib import Path
from typing import Callable
from unittest.mock import Mock, call

import pandas as pd
import pytest

import main
from src import workflow
from src.models import AnalysisConfig
from src.retriever import KbarsData
from src.us_market import UsMarketHistory
from tests.conftest import analyze_call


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
        pd, "read_excel", lambda _: fundamentals_data.copy()
    )

    result = workflow.handle_fundamentals(Path("fundamentals.xlsx"), num=10)

    assert result["code"].tolist() == ["B", "A", "I"]
    assert (
        workflow.handle_fundamentals(Path("fundamentals.xlsx"), num=2)["code"].tolist()
        == ["B", "A"]
    )


def test_handle_fundamentals_rejects_unreadable_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pd, "read_excel", lambda _: None)

    with pytest.raises(ValueError, match="Failed to read fundamentals report"):
        workflow.handle_fundamentals(Path("missing.xlsx"), num=10)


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
    monkeypatch.setattr(workflow, "run_fundamentals_report", generate_report)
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


def test_run_get_data_falls_back_to_minute_kbars_per_stock_and_skips_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    date = pd.Timestamp("2024-01-08").date()
    kbars = KbarsData(
        Close=[100],
        Volume=[20],
        ts=[pd.Timestamp("2024-01-08").value],
    )
    retriever = Mock()
    retriever.get_daily_kbars_map.return_value = None
    retriever.get_kbars.side_effect = [kbars, None]
    close_series_map = {"2330": pd.Series([100])}
    volume_series_map = {"2330": pd.Series([20])}
    open_series_map = {"2330": pd.Series([99])}
    high_series_map = {"2330": pd.Series([101])}
    low_series_map = {"2330": pd.Series([98])}
    retriever.get_close_series_map.return_value = close_series_map
    retriever.get_volume_series_map.return_value = volume_series_map
    retriever.get_open_series_map.return_value = open_series_map
    retriever.get_high_series_map.return_value = high_series_map
    retriever.get_low_series_map.return_value = low_series_map
    monkeypatch.setattr(workflow, "Retriever", lambda _: retriever)

    report_builder = Mock()
    monkeypatch.setattr(
        workflow, "StockDataReportBuilder", lambda: report_builder
    )

    df_codes = pd.DataFrame(
        {"code": ["2330", "2317"], "name": ["TSMC", "Hon Hai"]}
    )
    assert workflow.run_get_data(Mock(), date, 55, df_codes) is True

    assert retriever.get_kbars.call_args_list == [
        call("2330", date, 55),
        call("2317", date, 55),
    ]
    retriever.get_close_series_map.assert_called_once_with({"2330": kbars})
    retriever.get_volume_series_map.assert_called_once_with({"2330": kbars})
    retriever.get_open_series_map.assert_called_once_with({"2330": kbars})
    retriever.get_high_series_map.assert_called_once_with({"2330": kbars})
    retriever.get_low_series_map.assert_called_once_with({"2330": kbars})
    report_builder.set_code_name_map.assert_called_once_with(
        {"2330": "TSMC", "2317": "Hon Hai"}
    )
    fundamentals_call, *series_calls = report_builder.register_sheet.call_args_list
    assert fundamentals_call.args[0] == "Fundamentals"
    pd.testing.assert_frame_equal(fundamentals_call.args[1], df_codes)
    assert series_calls == [
        call("Close Prices", close_series_map),
        call("Volume", volume_series_map),
        call("Open Prices", open_series_map),
        call("High Prices", high_series_map),
        call("Low Prices", low_series_map),
    ]
    report_builder.build.assert_called_once_with("2024-01-08")


def test_run_get_data_reports_empty_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    retriever = Mock()
    retriever.get_daily_kbars_map.return_value = {}
    retriever.get_close_series_map.return_value = {}
    retriever.get_volume_series_map.return_value = {}
    monkeypatch.setattr(workflow, "Retriever", lambda _: retriever)
    empty_codes = pd.DataFrame({"code": [], "name": []})

    assert workflow.run_get_data(
        Mock(), pd.Timestamp("2024-01-08").date(), 60, empty_codes
    ) is False


def test_run_get_data_uses_daily_quotes_and_normalizes_excel_codes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    date = pd.Timestamp("2024-01-08").date()
    kbars = KbarsData(Close=[100], Volume=[20], ts=[pd.Timestamp("2024-01-08").value])
    retriever = Mock()
    retriever.get_daily_kbars_map.return_value = {"0050": kbars}
    retriever.get_close_series_map.return_value = {"0050": pd.Series([100])}
    retriever.get_volume_series_map.return_value = {"0050": pd.Series([20])}
    monkeypatch.setattr(workflow, "Retriever", lambda _: retriever)
    report_builder = Mock()
    monkeypatch.setattr(workflow, "StockDataReportBuilder", lambda: report_builder)
    # Excel turns "0050" into 50 and "2330" into 2330.0.
    df_codes = pd.DataFrame({"code": [50, 2330.0], "name": ["元大台灣50", "台積電"]})

    assert workflow.run_get_data(Mock(), date, 30, df_codes) is True

    retriever.get_daily_kbars_map.assert_called_once_with(["0050", "2330"], date, 30)
    retriever.get_kbars.assert_not_called()
    report_builder.set_code_name_map.assert_called_once_with(
        {"0050": "元大台灣50", "2330": "台積電"}
    )
    fundamentals = report_builder.register_sheet.call_args_list[0].args[1]
    assert fundamentals["code"].tolist() == ["0050", "2330"]
    assert df_codes["code"].tolist() == [50, 2330.0]


@pytest.mark.parametrize(
    ("parameters", "expected"),
    [
        ({}, AnalysisConfig()),
        ({"macd_fast_period": 3, "top_pullback_rsi_limit": None},
         AnalysisConfig(macd_fast_period=3)),
    ],
)
def test_build_analysis_config_overrides_only_given_values(
    parameters: dict[str, object], expected: AnalysisConfig
) -> None:
    assert workflow.build_analysis_config(**parameters) == expected


def test_build_analysis_config_rejects_unknown_parameters() -> None:
    with pytest.raises(TypeError, match="Unknown analysis parameters: typo_days"):
        workflow.build_analysis_config(typo_days=3)


def test_gui_analyze_reads_short_rsi_for_bottom_rebound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frames = {
        "Close Prices": pd.DataFrame([["2330", "TSMC", 100]], columns=["code", "name", "2026-10-15"]),
        "Long Term RSI": pd.DataFrame([["2330", "TSMC", 30]], columns=["code", "name", "2026-10-15"]),
        "Short Term RSI": pd.DataFrame([["2330", "TSMC", 20]], columns=["code", "name", "2026-10-15"]),
        "Short Bias Ratios": pd.DataFrame([["2330", "TSMC", 0.1]], columns=["code", "name", "2026-10-15"]),
    }
    reads: list[tuple[str, str]] = []

    def read_excel(path: str, sheet_name: str) -> pd.DataFrame:
        reads.append((path, sheet_name))
        if sheet_name not in frames:
            raise ValueError(f"Worksheet named '{sheet_name}' not found")
        return frames[sheet_name]

    captured: dict[str, object] = {}
    monkeypatch.setattr(pd, "read_excel", read_excel)
    monkeypatch.setattr(
        workflow, "run_analyze", lambda *args, **kwargs: captured.update(analyze_call(*args, **kwargs))
    )

    workflow.analyze(
        date="2026-10-15",
        vip=None,
        enabled_trackers=["Bottom Rebound"],
        bottom_rebound_rsi_limit=35,
    )

    assert (str(Path("output", "2026-10-15_calculate_report.xlsx")), "Short Term RSI") in reads
    assert captured["short_rsi"] is frames["Short Term RSI"]
    assert captured["config"] == AnalysisConfig(bottom_rebound_rsi_limit=35)


def test_gui_calculate_passes_config_built_from_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    close_prices = pd.DataFrame([["2330", "TSMC", 100]], columns=["code", "name", "d1"])
    monkeypatch.setattr(pd, "read_excel", lambda path, sheet_name: close_prices)
    run_calculate = Mock()
    monkeypatch.setattr(workflow, "run_calculate", run_calculate)

    workflow.calculate(date="2026-10-15", calculate_duration=20, rsi_long_term_range=10)

    args, kwargs = run_calculate.call_args
    assert args[:2] == (20, "2026-10-15")
    assert kwargs["config"] == AnalysisConfig(rsi_long_term_range=10)


def test_gui_calculate_rejects_empty_stock_data(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pd, "read_excel", lambda path, sheet_name: pd.DataFrame(columns=["code", "name"])
    )

    with pytest.raises(ValueError, match="沒有任何股票"):
        workflow.calculate(date="2026-10-15", calculate_duration=20)


def test_gui_download_logs_out_even_when_no_data_is_returned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api_manager = Mock()
    monkeypatch.setattr(workflow, "ApiManager", lambda: api_manager)
    monkeypatch.setattr(pd, "read_excel", lambda path: pd.DataFrame({"code": ["2330"], "name": ["TSMC"]}))
    monkeypatch.setattr(workflow, "run_get_data", lambda *args: False)

    with pytest.raises(RuntimeError, match="沒有取得任何股票資料"):
        workflow.download_data("list.xlsx", "2026-10-15", 60, "key.yaml", "SecondKey")

    api_manager.logout.assert_called_once_with()


def test_download_reports_its_own_error_when_the_logout_fails_too(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    api_manager = Mock()
    api_manager.logout.side_effect = ConnectionError("logout failed")
    monkeypatch.setattr(workflow, "ApiManager", lambda: api_manager)
    monkeypatch.setattr(pd, "read_excel", lambda path: pd.DataFrame({"code": ["2330"], "name": ["TSMC"]}))
    monkeypatch.setattr(workflow, "run_get_data", lambda *args: False)

    with pytest.raises(RuntimeError, match="沒有取得任何股票資料"):
        workflow.download_data("list.xlsx", "2026-10-15", 60, "key.yaml", "SecondKey")

    assert "登出 Shioaji 失敗" in caplog.text


def test_gui_fundamentals_rejects_same_output_paths(tmp_path: Path) -> None:
    output = str(tmp_path / "same.xlsx")

    with pytest.raises(ValueError, match="不同的輸出檔案"):
        workflow.generate_fundamentals_and_filter("i.csv", "b.csv", "c.csv", 10, output, output)


def test_prepare_orders_builds_recommendations_and_connects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    signals = [object()]
    recommendations = [object()]
    session = object()
    monkeypatch.setattr(workflow, "summarize_analyze_signals", lambda path: signals)
    monkeypatch.setattr(
        workflow, "build_order_recommendations", lambda received: recommendations
    )
    connect = Mock(return_value=session)
    monkeypatch.setattr(workflow, "connect_order_session", connect)

    setup = workflow.prepare_orders("key.yaml", "SecondKey", "result.xlsx", True)

    assert setup.session is session
    assert setup.recommendations is recommendations
    connect.assert_called_once_with(
        "key.yaml", "SecondKey", True, ca_path=None, ca_password=None, person_id=None
    )


def test_build_handlers_exposes_every_gui_action() -> None:
    assert set(workflow.build_handlers()) == {
        "fundamentals",
        "download_fundamentals",
        "full_analysis",
        "download_data",
        "calculate",
        "analyze",
        "trade_history",
        "order_setup",
        "place_order",
        "logout_order_session",
        "us_market",
        "trade_suggestions",
        "rule_trial",
    }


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
        def login(self, path: Path, key_name: str) -> str:
            events.append(("login", path, key_name))
            return "api"

        def logout(self) -> None:
            events.append(("logout",))

    monkeypatch.setattr(workflow, "ApiManager", FakeApiManager)
    monkeypatch.setattr(
        workflow,
        "run_get_data",
        lambda api, data_date, duration, codes: (
            events.append(("get_data", api, data_date, duration)),
            True,
        )[1],
    )
    def read_excel(path: str, sheet_name: str | None = None) -> pd.DataFrame:
        events.append(("read_excel", Path(path).name, sheet_name))
        if sheet_name in {"Close Prices", "Open Prices"}:
            return pd.DataFrame(
                [["2330", "TSMC", 99, 100]],
                columns=["code", "name", "2026-10-12", "2026-10-13"],
            )
        if sheet_name in {"Long Term RSI", "Short Bias Ratios"}:
            return pd.DataFrame(
                [["2330", "TSMC", 50]],
                columns=["code", "name", "2026-10-13"],
            )
        if sheet_name in {"Target Prices", "Target Price Strategy"}:
            raise ValueError(f"Worksheet named '{sheet_name}' not found")
        return pd.DataFrame({"code": ["2330"]})

    monkeypatch.setattr(pd, "read_excel", read_excel)
    monkeypatch.setattr(
        workflow,
        "run_calculate",
        lambda duration, data_date, fundamentals, close_prices, config=None, df_volume=None, **_: events.append(
            ("calculate", duration, data_date, config, df_volume)
        ),
    )
    monkeypatch.setattr(
        workflow,
        "run_analyze",
        lambda *args, **kwargs: events.append(
            ("analyze", args[0], args[-1], kwargs)
        ),
    )

    full_analysis = handlers["full_analysis"]
    full_analysis(
        from_list="etf_200.xlsx",
        date="2026-10-13",
        data_duration=60,
        calculate_duration=30,
        rsi_short_term_range=8,
        rsi_long_term_range=18,
        ma_short_term_range=10,
        drawdown_refill_trigger_ratio=0.85,
        enabled_trackers=["Drawdown Refill", "Top Pullback"],
        vip="filtered_fundamentals.xlsx",
        api_key="api_key.yaml",
        api_key_name="SecondKey",
        bottom_rebound_rsi_limit=34,
        bottom_rebound_vip_rsi_limit=44,
        bottom_rebound_bias_change_min=0.2,
        bottom_rebound_price_change_min=0.5,
        bottom_rebound_rsi_change_min=-8,
        top_pullback_rsi_limit=68,
        macd_fast_period=3,
        macd_slow_period=10,
        macd_signal_period=3,
        macd_history_days=90,
        macd_opposite_signal_cooldown_days=5,
        volume_chip_ma_days=15,
        volume_chip_low_days=7,
        volume_chip_surge_ratio=2.2,
        volume_chip_low_mild_days=12,
        volume_chip_volume_mild_ratio=1.4,
        volume_chip_volume_high_score=2.5,
        volume_chip_volume_mild_score=0.8,
        volume_chip_low_high_score=1.5,
        volume_chip_low_mild_score=0.7,
        volume_chip_reversal_score=1.2,
        volume_chip_buy_score_threshold=4.5,
    )

    assert [
        event[0]
        for event in events
        if event[0] in {"get_data", "calculate", "analyze"}
    ] == ["get_data", "calculate", "analyze"]
    calculate_event = next(event for event in events if event[0] == "calculate")
    assert calculate_event[1:3] == (30, "2026-10-13")
    assert calculate_event[3] == AnalysisConfig(
        rsi_short_term_range=8,
        rsi_long_term_range=18,
        ma_short_term_range=10,
        drawdown_refill_trigger_ratio=0.85,
        bottom_rebound_rsi_limit=34,
        bottom_rebound_vip_rsi_limit=44,
        bottom_rebound_bias_change_min=0.2,
        bottom_rebound_price_change_min=0.5,
        bottom_rebound_rsi_change_min=-8,
        top_pullback_rsi_limit=68,
        macd_fast_period=3,
        macd_slow_period=10,
        macd_signal_period=3,
        macd_history_days=90,
        macd_opposite_signal_cooldown_days=5,
        volume_chip_ma_days=15,
        volume_chip_low_days=7,
        volume_chip_surge_ratio=2.2,
        volume_chip_low_mild_days=12,
        volume_chip_volume_mild_ratio=1.4,
        volume_chip_volume_high_score=2.5,
        volume_chip_volume_mild_score=0.8,
        volume_chip_low_high_score=1.5,
        volume_chip_low_mild_score=0.7,
        volume_chip_reversal_score=1.2,
        volume_chip_buy_score_threshold=4.5,
    )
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
    assert (
        "read_excel",
        "2026-10-13_calculate_report.xlsx",
        "Long Term RSI",
    ) in events
    assert (
        "read_excel",
        "2026-10-13_calculate_report.xlsx",
        "Short Bias Ratios",
    ) in events
    analyze_event = next(event for event in events if event[0] == "analyze")
    assert analyze_event[1] == "2026-10-13"
    assert isinstance(analyze_event[2], pd.DataFrame)
    assert analyze_event[3]["config"] == calculate_event[3]
    assert analyze_event[3]["enabled_trackers"] == [
        "Drawdown Refill",
        "Top Pullback",
    ]


def test_analyze_workflow_aligns_close_prices_to_calculation_dates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import gui

    handlers: dict[str, Callable[..., None]] = {}
    monkeypatch.setattr(
        gui,
        "launch_gui",
        lambda received, _version: handlers.update(received),
    )
    main._launch_gui()

    close_prices = pd.DataFrame(
        [["2330", "TSMC", 100, 101, 102, 103]],
        columns=[
            "code",
            "name",
            "2026-10-12",
            "2026-10-13",
            "2026-10-14",
            "2026-10-15",
        ],
    )
    long_rsi = pd.DataFrame(
        [["2330", "TSMC", 50, 55]],
        columns=["code", "name", "2026-10-14", "2026-10-15"],
    )
    short_bias = pd.DataFrame(
        [["2330", "TSMC", 0.1, 0.2]],
        columns=["code", "name", "2026-10-14", "2026-10-15"],
    )
    macd_dif = pd.DataFrame(
        [["2330", "TSMC", 0.1, 0.2]],
        columns=["code", "name", "2026-10-14", "2026-10-15"],
    )
    macd_signal = pd.DataFrame(
        [["2330", "TSMC", 0.0, 0.1]],
        columns=["code", "name", "2026-10-14", "2026-10-15"],
    )
    macd_histogram = pd.DataFrame(
        [["2330", "TSMC", 0.2, 0.2]],
        columns=["code", "name", "2026-10-14", "2026-10-15"],
    )
    open_prices = pd.DataFrame(
        [["2330", "TSMC", 99, 100, 101, 102]],
        columns=[
            "code",
            "name",
            "2026-10-12",
            "2026-10-13",
            "2026-10-14",
            "2026-10-15",
        ],
    )
    high_prices = pd.DataFrame(
        [["2330", "TSMC", 101, 102, 103, 104]],
        columns=open_prices.columns,
    )
    low_prices = pd.DataFrame(
        [["2330", "TSMC", 98, 99, 100, 101]],
        columns=open_prices.columns,
    )
    volume = pd.DataFrame(
        [["2330", "TSMC", 100, 110, 120, 130]],
        columns=open_prices.columns,
    )
    volume_ma = pd.DataFrame(
        [["2330", "TSMC", 105, 115]],
        columns=["code", "name", "2026-10-14", "2026-10-15"],
    )

    def read_excel(path: str, sheet_name: str) -> pd.DataFrame:
        if sheet_name == "Close Prices":
            return close_prices
        if sheet_name == "Long Term RSI":
            return long_rsi
        if sheet_name == "Short Bias Ratios":
            return short_bias
        if sheet_name == "MACD DIF":
            return macd_dif
        if sheet_name == "MACD Signal":
            return macd_signal
        if sheet_name == "MACD Histogram":
            return macd_histogram
        if sheet_name == "Open Prices":
            return open_prices
        if sheet_name == "High Prices":
            return high_prices
        if sheet_name == "Low Prices":
            return low_prices
        if sheet_name == "Volume":
            return volume
        if sheet_name == "Volume Moving Average":
            return volume_ma
        if sheet_name in {"Target Prices", "Target Price Strategy", "價格還原"}:
            raise ValueError(f"Worksheet named '{sheet_name}' not found")
        raise AssertionError(f"Unexpected workbook sheet: {sheet_name}")

    captured: dict[str, object] = {}
    monkeypatch.setattr(pd, "read_excel", read_excel)
    monkeypatch.setattr(
        workflow,
        "run_analyze",
        lambda *args, **kwargs: captured.update(kwargs=analyze_call(*args, **kwargs)),
    )

    handlers["analyze"](
        date="2026-10-15",
        vip=None,
        drawdown_refill_trigger_ratio=AnalysisConfig().drawdown_refill_trigger_ratio,
        bottom_rebound_rsi_limit=AnalysisConfig().bottom_rebound_rsi_limit,
        bottom_rebound_vip_rsi_limit=AnalysisConfig().bottom_rebound_vip_rsi_limit,
        bottom_rebound_bias_change_min=AnalysisConfig().bottom_rebound_bias_change_min,
        bottom_rebound_price_change_min=AnalysisConfig().bottom_rebound_price_change_min,
        bottom_rebound_rsi_change_min=AnalysisConfig().bottom_rebound_rsi_change_min,
        top_pullback_rsi_limit=AnalysisConfig().top_pullback_rsi_limit,
        enabled_trackers=[
            "MACD Short Swing",
            "Volume & Chip Oscillation",
        ],
    )

    pd.testing.assert_frame_equal(
        captured["kwargs"]["close"],
        close_prices.loc[:, ["code", "name", "2026-10-14", "2026-10-15"]],
    )
    assert captured["kwargs"]["macd_dif"] is macd_dif
    assert captured["kwargs"]["macd_signal"] is macd_signal
    assert captured["kwargs"]["macd_histogram"] is macd_histogram
    for key, frame in (
        ("open", open_prices),
        ("high", high_prices),
        ("low", low_prices),
        ("volume", volume),
        ("volume_ma", volume_ma),
    ):
        pd.testing.assert_frame_equal(
            captured["kwargs"][key],
            frame.loc[:, ["code", "name", "2026-10-14", "2026-10-15"]],
        )


def test_run_calculate_wires_analyzers_and_report_builder(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    close_prices = pd.DataFrame({"code": ["2330"], "2026-10-06": [100]})
    volume = pd.DataFrame(
        {
            "code": ["2330"],
            "name": ["TSMC"],
            "2026-10-05": [10],
            "2026-10-06": [20],
            "2026-10-07": [30],
        }
    )
    fundamentals = pd.DataFrame({"code": ["2330"]})
    long_rsi = pd.DataFrame({"code": ["2330"]})
    short_rsi = pd.DataFrame({"code": ["2330"]})
    moving_average = pd.DataFrame({"code": ["2330"]})
    bias = pd.DataFrame({"code": ["2330"]})
    increase_rate = pd.DataFrame({"code": ["2330"]})
    macd_dif = pd.DataFrame({"code": ["2330"]})
    macd_signal = pd.DataFrame({"code": ["2330"]})
    macd_histogram = pd.DataFrame({"code": ["2330"]})

    class FakeRSIAnalyzer:
        def set_close_prices(self, data: pd.DataFrame) -> None:
            assert data is close_prices

        def build(
            self, long_term_range: int, short_term_range: int, duration: int
        ) -> tuple[pd.DataFrame, pd.DataFrame]:
            assert (long_term_range, short_term_range, duration) == (18, 8, 30)
            return long_rsi, short_rsi

    class FakeMovingAverageAnalyzer:
        def set_close_prices(self, data: pd.DataFrame) -> None:
            assert data is close_prices

        def build(self, window_days: int, history_days: int) -> pd.DataFrame:
            assert (window_days, history_days) == (10, 30)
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

    class FakeMACDAnalyzer:
        FAST_PERIOD = 5
        SLOW_PERIOD = 13
        SIGNAL_PERIOD = 4

        def set_close_prices(self, data: pd.DataFrame) -> None:
            assert data is close_prices

        def build(
            self,
            history_days: int,
            fast_period: int,
            slow_period: int,
            signal_period: int,
            calculation_days: int,
        ) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
            assert history_days == 30
            assert (fast_period, slow_period, signal_period, calculation_days) == (
                3,
                10,
                3,
                90,
            )
            return macd_dif, macd_signal, macd_histogram

    class FakeReportBuilder:
        def __init__(self) -> None:
            self.sheets: dict[str, pd.DataFrame] = {}
            self.date: str | None = None

        def register_sheet(self, name: str, data: pd.DataFrame) -> None:
            self.sheets[name] = data

        def build(self, date: str) -> None:
            self.date = date

    builder = FakeReportBuilder()
    monkeypatch.setattr(workflow, "RSIAnalyzer", FakeRSIAnalyzer)
    monkeypatch.setattr(workflow, "MovingAverageAnalyzer", FakeMovingAverageAnalyzer)
    monkeypatch.setattr(workflow, "BiasAnalyzer", FakeBiasAnalyzer)
    monkeypatch.setattr(workflow, "IncreaseRateAnalyzer", FakeIncreaseRateAnalyzer)
    monkeypatch.setattr(workflow, "MACDAnalyzer", FakeMACDAnalyzer)
    monkeypatch.setattr(workflow, "CalculationReportBuilder", lambda: builder)

    config = AnalysisConfig(
        rsi_short_term_range=8,
        rsi_long_term_range=18,
        ma_short_term_range=10,
        macd_fast_period=3,
        macd_slow_period=10,
        macd_signal_period=3,
        macd_history_days=90,
        volume_chip_ma_days=2,
        # ATR needs high and low prices, so no target prices are added here.
        target_price_strategy="atr",
    )
    workflow.run_calculate(
        30,
        "2026-10-07",
        fundamentals,
        close_prices,
        config=config,
        df_volume=volume,
    )

    assert builder.sheets.keys() == {
        "Fundamentals",
        "Short Term RSI",
        "Long Term RSI",
        "Short Bias Ratios",
        "MACD DIF",
        "MACD Signal",
        "MACD Histogram",
        "Volume Moving Average",
        "Increase Rate",
    }
    pd.testing.assert_frame_equal(
        builder.sheets["Volume Moving Average"],
        pd.DataFrame(
            {
                "code": ["2330"],
                "name": ["TSMC"],
                "2026-10-05": [float("nan")],
                "2026-10-06": [15.0],
                "2026-10-07": [25.0],
            }
        ),
    )
    assert builder.date == "2026-10-07"
    assert "短期=8 日、長期=18 日、歷史=30 日" in caplog.text
    assert "計算 10 日移動平均；歷史=30 日" in caplog.text
    assert "計算 30 日漲勢比率" in caplog.text


def test_run_calculate_skips_empty_stock_data(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def unexpected_analyzer() -> None:
        pytest.fail("Analyzers should not be constructed when no stocks are present")

    monkeypatch.setattr(workflow, "RSIAnalyzer", unexpected_analyzer)
    empty_close_prices = pd.DataFrame({"code": pd.Series(dtype=str)})

    workflow.run_calculate(
        30,
        "2026-10-07",
        pd.DataFrame(),
        empty_close_prices,
    )

    assert "No stock data to analyze" in caplog.text



def test_gui_analyze_fetches_us_history_once_for_all_analysis_dates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import datetime

    columns = ["code", "name", "20261013", "20261014", "20261015"]
    frame = pd.DataFrame([["2330", "TSMC", 30, 31, 32]], columns=columns)
    monkeypatch.setattr(pd, "read_excel", lambda path, sheet_name: frame)
    moves = [object()]
    requested: list[tuple[object, object]] = []

    class FakeHistory:
        def moves_before(self, date: datetime.date) -> list[object]:
            assert date == datetime.date(2026, 10, 15)
            return moves

    history = FakeHistory()
    monkeypatch.setattr(
        workflow,
        "fetch_us_market_history",
        lambda first, last: (requested.append((first, last)), history)[1],
    )
    monkeypatch.setattr(workflow, "headline", lambda received: "headline")
    captured: dict[str, object] = {}
    monkeypatch.setattr(workflow, "run_analyze", lambda *args, **kwargs: captured.update(analyze_call(*args, **kwargs)))

    workflow.analyze(date="2026-10-15", vip=None, enabled_trackers=["Top Pullback"])

    assert requested == [(datetime.date(2026, 10, 13), datetime.date(2026, 10, 15))]
    assert captured["us_market_history"] is history
    assert captured["us_market_moves"] is moves


def test_gui_analyze_still_runs_when_us_market_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # conftest makes every US-market request fail as if offline.
    frame = pd.DataFrame([["2330", "TSMC", 30]], columns=["code", "name", "2026-10-15"])
    monkeypatch.setattr(pd, "read_excel", lambda path, sheet_name: frame)
    captured: dict[str, object] = {}
    monkeypatch.setattr(workflow, "run_analyze", lambda *args, **kwargs: captured.update(analyze_call(*args, **kwargs)))

    workflow.analyze(date="2026-10-15", vip=None, enabled_trackers=["Top Pullback"])

    assert captured["us_market_moves"] == []
    assert captured["us_market_history"].closes == {}


@pytest.mark.parametrize(
    ("argument", "expected_offset"),
    [("2026-10-15", None), (None, 0)],
    ids=["explicit-date", "defaults-to-today"],
)
def test_us_market_handler_parses_taiwan_date(
    monkeypatch: pytest.MonkeyPatch,
    argument: str | None,
    expected_offset: int | None,
) -> None:
    import datetime

    requested: list[datetime.date] = []
    monkeypatch.setattr(
        workflow, "fetch_us_market_moves", lambda date: (requested.append(date), ["m"])[1]
    )

    assert workflow.us_market(argument) == ["m"]
    expected = (
        datetime.date(2026, 10, 15) if expected_offset is None else workflow.taipei_today()
    )
    assert requested == [expected]


def _price_frame(offset: float) -> pd.DataFrame:
    dates = pd.bdate_range("2026-09-01", periods=40).strftime("%Y-%m-%d")
    return pd.DataFrame(
        [["2330", "TSMC", *(100 + offset + index % 5 for index in range(40))]],
        columns=["code", "name", *dates],
    )


@pytest.mark.parametrize(
    ("config", "high_low", "method"),
    [
        (
            AnalysisConfig(target_price_strategy="atr"),
            True,
            "ATR 倍數：收盤價 + 2 × 14 日 ATR",
        ),
        # The default strategy needs only closes.
        (
            AnalysisConfig(),
            False,
            "布林通道上緣：20 日均價 + 2 倍標準差",
        ),
    ],
)
def test_run_calculate_writes_target_prices(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    config: AnalysisConfig,
    high_low: bool,
    method: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    closes = _price_frame(0)

    workflow.run_calculate(
        5,
        "2026-10-26",
        pd.DataFrame({"code": ["2330"], "name": ["TSMC"]}),
        closes,
        config=config,
        df_high_prices=_price_frame(1) if high_low else None,
        df_low_prices=_price_frame(-1) if high_low else None,
    )

    report = tmp_path / "output" / "2026-10-26_calculate_report.xlsx"
    targets = pd.read_excel(report, sheet_name="Target Prices")
    assert targets.columns.tolist() == ["code", "name", *closes.columns[-5:]]
    assert (targets.iloc[0, 2:] > closes.iloc[0, -5:].to_numpy()).all()
    strategy = pd.read_excel(report, sheet_name="Target Price Strategy")
    assert strategy.to_dict("records") == [
        {"策略": method.split("：")[0], "說明": method}
    ]


def test_run_calculate_skips_target_prices_without_high_and_low(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.chdir(tmp_path)

    workflow.run_calculate(
        5,
        "2026-10-26",
        pd.DataFrame({"code": ["2330"]}),
        _price_frame(0),
        config=AnalysisConfig(target_price_strategy="atr"),
    )

    sheets = pd.ExcelFile(tmp_path / "output" / "2026-10-26_calculate_report.xlsx").sheet_names
    assert "Target Prices" not in sheets
    assert "略過ATR 倍數目標價計算" in caplog.text


@pytest.mark.parametrize("strategy", ["atr", "bollinger"])
def test_gui_calculate_reads_high_and_low_only_when_the_strategy_needs_them(
    monkeypatch: pytest.MonkeyPatch, strategy: str
) -> None:
    close_prices = pd.DataFrame({"code": ["2330"], "name": ["TSMC"], "2026-10-15": [1]})
    reads: list[str] = []

    def read_excel(path: str, sheet_name: str) -> pd.DataFrame:
        reads.append(sheet_name)
        return close_prices

    run_calculate = Mock()
    monkeypatch.setattr(pd, "read_excel", read_excel)
    monkeypatch.setattr(workflow, "run_calculate", run_calculate)

    workflow.calculate("2026-10-15", 5, target_price_strategy=strategy)

    needs_high_low = strategy == "atr"
    assert ("High Prices" in reads) is needs_high_low
    assert ("df_high_prices" in run_calculate.call_args.kwargs) is needs_high_low


def test_analyze_workflow_passes_target_prices_and_method(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    columns = ["code", "name", "2026-10-14", "2026-10-15"]
    target_prices = pd.DataFrame([["2330", "TSMC", 0, 110, 111]], columns=[*columns[:2], "2026-10-13", *columns[2:]])
    frames = {
        "Close Prices": pd.DataFrame([["2330", "TSMC", 100, 101]], columns=columns),
        "Long Term RSI": pd.DataFrame([["2330", "TSMC", 50, 51]], columns=columns),
        "Short Bias Ratios": pd.DataFrame([["2330", "TSMC", 1, 2]], columns=columns),
        "Target Prices": target_prices,
        "Target Price Strategy": pd.DataFrame({"策略": ["ATR 倍數"], "說明": ["ATR 倍數：x"]}),
    }

    def read_excel(path: str, sheet_name: str) -> pd.DataFrame:
        if sheet_name not in frames:
            raise ValueError(f"Worksheet named '{sheet_name}' not found")
        return frames[sheet_name]

    captured: dict[str, object] = {}
    monkeypatch.setattr(pd, "read_excel", read_excel)
    monkeypatch.setattr(workflow, "fetch_us_market_history", lambda *_: UsMarketHistory({}))
    monkeypatch.setattr(
        workflow, "run_analyze", lambda *args, **kwargs: captured.update(analyze_call(*args, **kwargs))
    )

    workflow.analyze(date="2026-10-15", vip=None, enabled_trackers=["Top Pullback"])

    aligned = captured["target_price"]
    assert isinstance(aligned, pd.DataFrame)
    assert aligned.columns.tolist() == columns
    assert captured["target_price_method"] == "ATR 倍數：x"


def test_analyze_tracks_earlier_suggestions_and_records_this_runs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, recorded_suggestions: list
) -> None:
    import datetime

    from src.suggestion_history import SuggestionTracking
    from src.suggestions import TradeSuggestions
    from src.us_market import UsMarketHistory

    columns = ["code", "name", "2026-10-14", "2026-10-15"]
    frames = {
        "Close Prices": pd.DataFrame([["2330", "TSMC", 100, 101]], columns=columns),
        "Long Term RSI": pd.DataFrame([["2330", "TSMC", 50, 51]], columns=columns),
        "Short Bias Ratios": pd.DataFrame([["2330", "TSMC", 1, 2]], columns=columns),
    }

    def read_excel(path: str, sheet_name: str) -> pd.DataFrame:
        if sheet_name not in frames:
            raise ValueError(f"Worksheet named '{sheet_name}' not found")
        return frames[sheet_name]

    tracking = SuggestionTracking([], [], 0)
    load = Mock(return_value=tracking)
    suggestions = TradeSuggestions([], [])
    captured: dict[str, object] = {}
    monkeypatch.setattr(pd, "read_excel", read_excel)
    monkeypatch.setattr(workflow, "fetch_us_market_history", lambda *_: UsMarketHistory({}))
    monkeypatch.setattr(workflow, "load_sector_flows", lambda *_: [])
    monkeypatch.setattr(workflow, "load_suggestion_tracking", load)
    monkeypatch.setattr(
        workflow, "run_analyze",
        lambda *args, **kwargs: (captured.update(analyze_call(*args, **kwargs)), suggestions)[1],
    )

    workflow.analyze(date="2026-10-15", vip=None, enabled_trackers=["Top Pullback"])

    cache = tmp_path / ".stock_close_cache.sqlite3"
    load.assert_called_once_with(cache, datetime.date(2026, 10, 15))
    assert captured["suggestion_tracking"] is tracking
    assert recorded_suggestions == [(cache, datetime.date(2026, 10, 15), suggestions)]


def test_run_get_data_writes_adjusted_prices(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from src import price_adjustment

    monkeypatch.chdir(tmp_path)
    par_value = next(s for s in price_adjustment.SOURCES if s.key == "tpex_par_value")

    def get(url: str, **_kwargs: object) -> object:
        rows = [["1150810", "5904", "720.00", "72.00"]] if url == par_value.url else []
        table = {
            "fields": [par_value.date, par_value.code, par_value.close_before, par_value.reference],
            "data": rows,
        }
        return Mock(json=lambda: {"stat": "ok", "tables": [table]})

    monkeypatch.setattr(price_adjustment, "_http_get", get)
    monkeypatch.setattr(price_adjustment, "taipei_today", lambda: datetime.date(2026, 8, 10))
    days = ["2026-08-07", "2026-08-10"]
    prices = [720.0, 79.2]
    monkeypatch.setattr(
        workflow.Retriever, "get_daily_kbars_map",
        lambda *_: {"5904": KbarsData(
            Close=prices, Volume=[10, 100], ts=[pd.Timestamp(day).value for day in days],
            Open=prices, High=prices, Low=prices,
        )},
    )

    assert workflow.run_get_data(
        Mock(), "2026-08-10", 2, pd.DataFrame({"code": ["5904"], "name": ["寶雅"]})
    )

    (path,) = tmp_path.glob("output/*_stock_data.xlsx")
    sheets = pd.read_excel(path, sheet_name=None, dtype={"code": str, "股票代號": str})
    assert sheets["Close Prices"].iloc[0].tolist() == ["5904", "寶雅", 72.0, 79.2]
    assert sheets["Open Prices"].iloc[0].tolist() == ["5904", "寶雅", 72.0, 79.2]
    assert sheets["Volume"].iloc[0].tolist() == ["5904", "寶雅", 100, 100]
    assert sheets["價格還原"].iloc[0].tolist() == ["5904", "寶雅", "2026-08-10", "上櫃面額變更", 0.1]
