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
    open_series_map = {"2330": pd.Series([99])}
    high_series_map = {"2330": pd.Series([101])}
    low_series_map = {"2330": pd.Series([98])}
    retriever.get_close_series_map.return_value = close_series_map
    retriever.get_volume_series_map.return_value = volume_series_map
    retriever.get_open_series_map.return_value = open_series_map
    retriever.get_high_series_map.return_value = high_series_map
    retriever.get_low_series_map.return_value = low_series_map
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
    retriever.get_open_series_map.assert_called_once_with({"2330": kbars})
    retriever.get_high_series_map.assert_called_once_with({"2330": kbars})
    retriever.get_low_series_map.assert_called_once_with({"2330": kbars})
    report_builder.set_code_name_map.assert_called_once_with(
        {"2330": "TSMC", "2317": "Hon Hai"}
    )
    assert report_builder.register_sheet.call_args_list == [
        call("Fundamentals", df_codes),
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
        def login(self, path: Path, key_name: str) -> str:
            events.append(("login", path, key_name))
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
    def read_excel(path: str, sheet_name: str | None = None) -> pd.DataFrame:
        events.append(("read_excel", Path(path).name, sheet_name))
        if sheet_name == "Close Prices":
            return pd.DataFrame(
                [["2330", "TSMC", 99, 100]],
                columns=["code", "name", "2026-10-12", "2026-10-13"],
            )
        if sheet_name in {"Long Term RSI", "Short Bias Ratios"}:
            return pd.DataFrame(
                [["2330", "TSMC", 50]],
                columns=["code", "name", "2026-10-13"],
            )
        return pd.DataFrame({"code": ["2330"]})

    monkeypatch.setattr(main.pd, "read_excel", read_excel)
    monkeypatch.setattr(
        main,
        "run_calculate",
        lambda duration, data_date, fundamentals, close_prices, config=None, df_volume=None: events.append(
            ("calculate", duration, data_date, config, df_volume)
        ),
    )
    monkeypatch.setattr(
        main,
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
    assert calculate_event[3] == main.AnalysisConfig(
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
        raise AssertionError(f"Unexpected workbook sheet: {sheet_name}")

    captured: dict[str, object] = {}
    monkeypatch.setattr(main.pd, "read_excel", read_excel)
    monkeypatch.setattr(
        main,
        "run_analyze",
        lambda _date, _rsi, _bias, closes, *_args, **_kwargs: captured.update(
            close_prices=closes,
            kwargs=_kwargs,
        ),
    )

    handlers["analyze"](
        date="2026-10-15",
        vip=None,
        drawdown_refill_trigger_ratio=main.AnalysisConfig().drawdown_refill_trigger_ratio,
        bottom_rebound_rsi_limit=main.AnalysisConfig().bottom_rebound_rsi_limit,
        bottom_rebound_vip_rsi_limit=main.AnalysisConfig().bottom_rebound_vip_rsi_limit,
        bottom_rebound_bias_change_min=main.AnalysisConfig().bottom_rebound_bias_change_min,
        bottom_rebound_price_change_min=main.AnalysisConfig().bottom_rebound_price_change_min,
        bottom_rebound_rsi_change_min=main.AnalysisConfig().bottom_rebound_rsi_change_min,
        top_pullback_rsi_limit=main.AnalysisConfig().top_pullback_rsi_limit,
        enabled_trackers=[
            "MACD Short Swing",
            "Volume & Chip Oscillation",
        ],
    )

    pd.testing.assert_frame_equal(
        captured["close_prices"],
        close_prices.loc[:, ["code", "name", "2026-10-14", "2026-10-15"]],
    )
    assert captured["kwargs"]["df_macd_dif"] is macd_dif
    assert captured["kwargs"]["df_macd_signal"] is macd_signal
    assert captured["kwargs"]["df_macd_histogram"] is macd_histogram
    for key, frame in (
        ("df_open_prices", open_prices),
        ("df_high_prices", high_prices),
        ("df_low_prices", low_prices),
        ("df_volume", volume),
        ("df_volume_moving_average", volume_ma),
    ):
        pd.testing.assert_frame_equal(
            captured["kwargs"][key],
            frame.loc[:, ["code", "name", "2026-10-14", "2026-10-15"]],
        )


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
            "20261014",
            "20261013",
            "20261012",
            "20261009",
            "20261008",
            "20261007",
        ],
    )
    with pd.ExcelWriter(report_path, engine="openpyxl") as writer:
        report.to_excel(writer, sheet_name="Analyze Result", index=False)

    trades = main.summarize_analyze_report(report_path)

    assert trades == [
        main.TradeSummary(
            code="2330",
            name="TSMC",
            status="持倉中",
            entry_date="2026-10-09",
            entry_price=129.5,
            end_date="2026-10-14",
            end_price=131.0,
            return_percent=pytest.approx((131 / 129.5 - 1) * 100),
            holding_sessions=4,
        )
    ]


def test_summarize_analyze_report_pairs_buys_and_sells_in_date_order(
    tmp_path: Path,
) -> None:
    report_path = tmp_path / "sell_streak.xlsx"
    report = pd.DataFrame(
        [
            ["2330", "TSMC", "Evaluation", "sell", "buy", "buy", "--", "sell"],
            [None, None, "Close", 110, 100, 104, 102, 90],
        ],
        columns=[
            "Code",
            "Name",
            "Description",
            "20261014",
            "20261012",
            "20261013",
            "20261008",
            "20261007",
        ],
    )
    with pd.ExcelWriter(report_path, engine="openpyxl") as writer:
        report.to_excel(writer, sheet_name="Analyze Result", index=False)

    trades = main.summarize_analyze_report(report_path)

    assert trades == [
        main.TradeSummary(
            code="2330",
            name="TSMC",
            status="已平倉",
            entry_date="2026-10-12",
            entry_price=100,
            end_date="2026-10-14",
            end_price=110,
            return_percent=pytest.approx(10.0),
            holding_sessions=3,
        )
    ]


def test_summarize_analyze_report_keeps_separate_trade_batches(
    tmp_path: Path,
) -> None:
    report_path = tmp_path / "multiple_trades.xlsx"
    report = pd.DataFrame(
        [
            ["2330", "TSMC", "Evaluation", "sell", "buy", "sell", "buy", "--"],
            [None, None, "Close", 132, 120, 110, 100, 98],
        ],
        columns=[
            "Code",
            "Name",
            "Description",
            "20261014",
            "20261013",
            "20261012",
            "20261009",
            "20261008",
        ],
    )
    with pd.ExcelWriter(report_path, engine="openpyxl") as writer:
        report.to_excel(writer, sheet_name="Analyze Result", index=False)

    assert main.summarize_analyze_report(report_path) == [
        main.TradeSummary(
            code="2330",
            name="TSMC",
            status="已平倉",
            entry_date="2026-10-09",
            entry_price=100,
            end_date="2026-10-12",
            end_price=110,
            return_percent=pytest.approx(10.0),
            holding_sessions=2,
        ),
        main.TradeSummary(
            code="2330",
            name="TSMC",
            status="已平倉",
            entry_date="2026-10-13",
            entry_price=120,
            end_date="2026-10-14",
            end_price=132,
            return_percent=pytest.approx(10.0),
            holding_sessions=2,
        ),
    ]


def test_summarize_analyze_report_marks_open_trade_at_latest_valid_close(
    tmp_path: Path,
) -> None:
    report_path = tmp_path / "open_trade.xlsx"
    report = pd.DataFrame(
        [
            ["2330", "TSMC", "Evaluation", "buy", "--", "--"],
            [None, None, "Close", 100, 105, None],
        ],
        columns=["Code", "Name", "Description", "20261012", "20261013", "20261014"],
    )
    with pd.ExcelWriter(report_path, engine="openpyxl") as writer:
        report.to_excel(writer, sheet_name="Analyze Result", index=False)

    assert main.summarize_analyze_report(report_path) == [
        main.TradeSummary(
            code="2330",
            name="TSMC",
            status="持倉中",
            entry_date="2026-10-12",
            entry_price=100,
            end_date="2026-10-13",
            end_price=105,
            return_percent=pytest.approx(5.0),
            holding_sessions=2,
        )
    ]


def test_summarize_analyze_report_counts_sessions_not_weekend_columns(
    tmp_path: Path,
) -> None:
    report_path = tmp_path / "weekend_column.xlsx"
    report = pd.DataFrame(
        [
            ["2330", "TSMC", "Evaluation", "--", "buy", "--"],
            [None, None, "Close", 120, 100, 110],
        ],
        columns=["Code", "Name", "Description", "20261013", "20261012", "20261011"],
    )
    with pd.ExcelWriter(report_path, engine="openpyxl") as writer:
        report.to_excel(writer, sheet_name="Analyze Result", index=False)

    trade = main.summarize_analyze_report(report_path)[0]

    assert trade.entry_date == "2026-10-12"
    assert trade.end_date == "2026-10-13"
    assert trade.end_price == 120
    assert trade.holding_sessions == 2


def test_summarize_analyze_report_counts_same_day_open_as_one_session(
    tmp_path: Path,
) -> None:
    report_path = tmp_path / "same_day.xlsx"
    report = pd.DataFrame(
        [
            ["2330", "TSMC", "Evaluation", "buy"],
            [None, None, "Close", 100],
        ],
        columns=["Code", "Name", "Description", "20261014"],
    )
    with pd.ExcelWriter(report_path, engine="openpyxl") as writer:
        report.to_excel(writer, sheet_name="Analyze Result", index=False)

    trade = main.summarize_analyze_report(report_path)[0]

    assert trade.end_date == trade.entry_date == "2026-10-14"
    assert trade.holding_sessions == 1
    assert trade.return_percent == 0


def test_summarize_analyze_report_rejects_signal_without_valid_price(
    tmp_path: Path,
) -> None:
    report_path = tmp_path / "zero_entry.xlsx"
    report = pd.DataFrame(
        [
            ["2330", "TSMC", "Evaluation", "buy", "--"],
            [None, None, "Close", 0, 100],
        ],
        columns=["Code", "Name", "Description", "20261013", "20261014"],
    )
    with pd.ExcelWriter(report_path, engine="openpyxl") as writer:
        report.to_excel(writer, sheet_name="Analyze Result", index=False)

    with pytest.raises(ValueError, match="沒有有效收盤價"):
        main.summarize_analyze_report(report_path)


def test_summarize_analyze_report_does_not_treat_sell_as_short_entry(
    tmp_path: Path,
) -> None:
    report_path = tmp_path / "unmatched_sell.xlsx"
    report = pd.DataFrame(
        [
            ["2330", "TSMC", "Evaluation", "sell", "sell"],
            [None, None, "Close", 100, 90],
        ],
        columns=["Code", "Name", "Description", "20261013", "20261012"],
    )
    with pd.ExcelWriter(report_path, engine="openpyxl") as writer:
        report.to_excel(writer, sheet_name="Analyze Result", index=False)

    assert main.summarize_analyze_report(report_path) == []


def test_summarize_analyze_signals_returns_latest_consecutive_signal_run(
    tmp_path: Path,
) -> None:
    report_path = tmp_path / "latest_signal_runs.xlsx"
    report = pd.DataFrame(
        [
            ["2330", "TSMC", "Evaluation", "sell", "buy", "buy", "--", "buy"],
            [None, None, "Close", 90, 100, 110, 115, 120],
            ["2317", "Hon Hai", "Evaluation", "sell", "--", "sell", "--", "sell"],
            [None, None, "Close", 200, 205, 210, 215, 220],
        ],
        columns=[
            "Code",
            "Name",
            "Description",
            "20261005",
            "20261007",
            "20261008",
            "20261009",
            "20261012",
        ],
    )
    with pd.ExcelWriter(report_path, engine="openpyxl") as writer:
        report.to_excel(writer, sheet_name="Analyze Result", index=False)

    assert main.summarize_analyze_signals(report_path) == [
        main.TradeSignal(
            "2330", "TSMC", "BUY", "2026-10-12", 120,
            pytest.approx((120 - 120) / 120 * 100),
        ),
        main.TradeSignal(
            "2330", "TSMC", "BUY", "2026-10-08", 110,
            pytest.approx((120 - 110) / 120 * 100),
        ),
        main.TradeSignal(
            "2330", "TSMC", "BUY", "2026-10-07", 100,
            pytest.approx((120 - 100) / 120 * 100),
        ),
        main.TradeSignal(
            "2317", "Hon Hai", "SELL", "2026-10-12", 220, 0,
        ),
        main.TradeSignal(
            "2317", "Hon Hai", "SELL", "2026-10-08", 210,
            pytest.approx((220 - 210) / 220 * 100),
        ),
        main.TradeSignal(
            "2317", "Hon Hai", "SELL", "2026-10-05", 200,
            pytest.approx((220 - 200) / 220 * 100),
        ),
    ]


def test_trade_history_ui_groups_each_stock_latest_signal_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.gui import StockAnalyzerGUI

    class FakeTreeview:
        def __init__(self) -> None:
            self.rows: list[tuple[object, ...]] = []
            self.row_tags: list[tuple[str, ...]] = []

        def insert(
            self,
            parent: str,
            index: str,
            values: tuple[object, ...],
            tags: tuple[str, ...] = (),
        ) -> None:
            self.rows.append(values)
            self.row_tags.append(tags)

    class FakeContent:
        pass

    class FakePanel:
        def __init__(self) -> None:
            self.content = FakeContent()
            self.tables: dict[tuple[str, str], FakeTreeview] = {}

    def create_stock_table(
        _parent: FakeContent,
        signal: main.TradeSignal,
    ) -> FakeTreeview:
        return FakeTreeview()

    monkeypatch.setattr(
        StockAnalyzerGUI,
        "_create_stock_history_table",
        staticmethod(create_stock_table),
    )
    closed_history = FakePanel()
    open_history = FakePanel()
    signals = [
        main.TradeSignal("2330", "TSMC", "BUY", "2026-10-15", 100, 15),
        main.TradeSignal("2330", "TSMC", "BUY", "2026-10-13", 110, 5),
        main.TradeSignal("2317", "Hon Hai", "SELL", "2026-10-15", 200, -5),
        main.TradeSignal("2317", "Hon Hai", "SELL", "2026-10-14", 210, 0),
    ]

    StockAnalyzerGUI._populate_trade_history(
        closed_history, open_history, signals
    )

    assert len(closed_history.tables) == 1
    assert len(open_history.tables) == 1
    assert len(closed_history.tables[("2330", "TSMC")].rows) == 2
    assert len(open_history.tables[("2317", "Hon Hai")].rows) == 2
    assert closed_history.tables[("2330", "TSMC")].rows[0][0] == "2026-10-15"
    assert closed_history.tables[("2330", "TSMC")].rows[1][0] == "2026-10-13"
    assert closed_history.tables[("2330", "TSMC")].rows[0][3] == "+15.00%"
    assert closed_history.tables[("2330", "TSMC")].row_tags[0] == ("positive",)
    assert open_history.tables[("2317", "Hon Hai")].row_tags[0] == ("negative",)


def test_generate_signal_html_report_marks_signals_and_omits_no_signal_stocks(
    tmp_path: Path,
) -> None:
    results = pd.DataFrame(
        [
            ["buy", "sell"],
            [100, 95],
            ["--", "--"],
            [80, 82],
        ],
        index=pd.MultiIndex.from_tuples(
            [
                ("2330", "TSMC", "Evaluation"),
                ("2330", "TSMC", "Close"),
                ("2317", "Hon Hai", "Evaluation"),
                ("2317", "Hon Hai", "Close"),
            ],
            names=["Code", "Name", "Description"],
        ),
        columns=["2026-10-12", "2026-10-13"],
    )
    output_file = tmp_path / "signal_charts.html"

    generated_file = main.generate_signal_html_report(results, output_file)

    content = generated_file.read_text(encoding="utf-8")
    assert generated_file == output_file
    assert "<svg" in content
    assert "BUY" in content
    assert "SELL" in content
    assert content.count('class="y-axis-label"') == 5
    assert ">94.6</text>" in content
    assert "2330 | TSMC" in content
    assert "2317 | Hon Hai" not in content


def test_run_analyze_writes_excel_and_signal_chart(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    columns = ["code", "name", "2026-10-12", "2026-10-13"]
    long_rsi = pd.DataFrame([["2330", "TSMC", 25, 25]], columns=columns)
    short_bias = pd.DataFrame([["2330", "TSMC", 0.1, 0.2]], columns=columns)
    close_prices = pd.DataFrame([["2330", "TSMC", 100, 101]], columns=columns)

    main.run_analyze(
        "2026-10-13",
        long_rsi,
        short_bias,
        close_prices,
    )

    assert (tmp_path / "2026-10-13_analyze_result.xlsx").is_file()
    chart = (tmp_path / "2026-10-13_signal_charts.html").read_text(
        encoding="utf-8"
    )
    assert "2330 | TSMC" in chart
    assert "BUY" in chart


def test_run_analyze_aligns_input_rows_by_stock_code(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    captured: dict[str, pd.DataFrame] = {}
    monkeypatch.setattr(
        main,
        "generate_signal_html_report",
        lambda results, _path: captured.setdefault("results", results),
    )
    columns = ["code", "name", "2026-10-12"]
    long_rsi = pd.DataFrame(
        [["2330", "TSMC", 50], ["2317", "Hon Hai", 50]],
        columns=columns,
    )
    short_bias = pd.DataFrame(
        [["2317", "Hon Hai", 0], ["2330", "TSMC", 0]],
        columns=columns,
    )
    close_prices = pd.DataFrame(
        [["2317", "Hon Hai", 200], ["2330", "TSMC", 100]],
        columns=columns,
    )

    main.run_analyze(
        "2026-10-13",
        long_rsi,
        short_bias,
        close_prices,
        enabled_trackers=[],
    )

    result = captured["results"]
    assert result.loc[("2330", "TSMC", "Close"), "2026-10-12"] == 100
    assert result.loc[("2317", "Hon Hai", "Close"), "2026-10-12"] == 200


def test_run_analyze_rejects_mismatched_input_stocks() -> None:
    columns = ["code", "name", "2026-10-12"]
    long_rsi = pd.DataFrame([["2330", "TSMC", 50]], columns=columns)
    short_bias = pd.DataFrame([["2317", "Hon Hai", 0]], columns=columns)
    close_prices = pd.DataFrame([["2330", "TSMC", 100]], columns=columns)

    with pytest.raises(ValueError, match="股票代號不一致"):
        main.run_analyze(
            "2026-10-13",
            long_rsi,
            short_bias,
            close_prices,
            enabled_trackers=[],
        )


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


def test_build_stock_analysis_series_uses_selected_trackers_and_drawdown_ratio() -> None:
    long_rsi = pd.Series(
        {
            "code": "2330",
            "name": "台積電",
            "2026-10-05": 30,
            "2026-10-06": 30,
            "2026-10-07": 30,
        }
    )
    short_bias = pd.Series(
        {
            "code": "2330",
            "name": "台積電",
            "2026-10-05": 0,
            "2026-10-06": 1,
            "2026-10-07": 1,
        }
    )
    close_prices = pd.Series(
        {
            "code": "2330",
            "name": "台積電",
            "2026-10-05": 100,
            "2026-10-06": 101,
            "2026-10-07": 80,
        }
    )

    result = main._build_stock_analysis_series(
        long_rsi,
        short_bias,
        close_prices,
        config=main.AnalysisConfig(drawdown_refill_trigger_ratio=0.85),
        enabled_trackers=["Bottom Rebound", "Drawdown Refill"],
    )

    assert [series.name[2] for series in result] == [
        "Evaluation",
        "Close",
        "Bottom Rebound",
        "Drawdown Refill",
    ]
    assert result[0].tolist() == ["--", "buy", "buy"]
    assert result[-1].tolist() == ["--", "--", "buy"]


def test_build_stock_analysis_series_adds_macd_tracker_signals() -> None:
    dates = ["2026-10-05", "2026-10-06", "2026-10-07"]
    long_rsi = pd.Series(
        {"code": "2330", "name": "TSMC", **dict.fromkeys(dates, 50)}
    )
    short_bias = pd.Series(
        {"code": "2330", "name": "TSMC", **dict.fromkeys(dates, 0)}
    )
    close_prices = pd.Series(
        {"code": "2330", "name": "TSMC", **dict.fromkeys(dates, 100)}
    )
    macd_dif = pd.Series(
        {"code": "2330", "name": "TSMC", dates[0]: -0.2, dates[1]: -0.1, dates[2]: -0.3}
    )
    macd_signal = pd.Series(
        {"code": "2330", "name": "TSMC", dates[0]: -0.1, dates[1]: -0.2, dates[2]: -0.2}
    )
    macd_histogram = pd.Series(
        {"code": "2330", "name": "TSMC", dates[0]: -0.2, dates[1]: 0.2, dates[2]: -0.2}
    )

    result = main._build_stock_analysis_series(
        long_rsi,
        short_bias,
        close_prices,
        config=main.AnalysisConfig(
            macd_confirmation_days=1,
            macd_opposite_signal_cooldown_days=0,
        ),
        enabled_trackers=["MACD Short Swing"],
        macd_dif_data=macd_dif,
        macd_signal_data=macd_signal,
        macd_histogram_data=macd_histogram,
    )
    rows_by_description = {
        series.name[2]: series.tolist() for series in result
    }

    assert rows_by_description["MACD Short Swing"] == ["--", "buy", "sell"]
    assert rows_by_description["Evaluation"] == ["--", "buy", "sell"]


def test_build_stock_analysis_series_adds_volume_chip_buy_signal() -> None:
    dates = ["2026-10-05", "2026-10-06", "2026-10-07"]
    long_rsi = pd.Series(
        {"code": "2330", "name": "TSMC", **dict.fromkeys(dates, 50)}
    )
    short_bias = pd.Series(
        {"code": "2330", "name": "TSMC", **dict.fromkeys(dates, 0)}
    )
    close_prices = pd.Series(
        {"code": "2330", "name": "TSMC", **dict(zip(dates, [12, 11, 10]))}
    )
    open_prices = pd.Series(
        {"code": "2330", "name": "TSMC", **dict(zip(dates, [12, 11, 9.5]))}
    )
    high_prices = pd.Series(
        {"code": "2330", "name": "TSMC", **dict(zip(dates, [12.5, 11.5, 10.5]))}
    )
    low_prices = pd.Series(
        {"code": "2330", "name": "TSMC", **dict(zip(dates, [11.5, 10.5, 9]))}
    )
    volumes = pd.Series(
        {"code": "2330", "name": "TSMC", **dict(zip(dates, [100, 100, 181]))}
    )
    volume_ma = pd.Series(
        {"code": "2330", "name": "TSMC", **dict.fromkeys(dates, 100)}
    )

    result = main._build_stock_analysis_series(
        long_rsi,
        short_bias,
        close_prices,
        config=main.AnalysisConfig(
            volume_chip_low_days=3,
            volume_chip_surge_ratio=1.5,
        ),
        enabled_trackers=["Volume & Chip Oscillation"],
        open_prices_data=open_prices,
        high_prices_data=high_prices,
        low_prices_data=low_prices,
        volume_data=volumes,
        volume_moving_average_data=volume_ma,
    )
    rows_by_description = {
        series.name[2]: series.tolist() for series in result
    }

    assert rows_by_description["Volume & Chip Oscillation"] == [
        "--",
        "--",
        "buy",
    ]
    assert rows_by_description["Evaluation"] == ["--", "--", "buy"]


def test_build_stock_analysis_series_requires_macd_data_when_enabled() -> None:
    long_rsi = pd.Series(
        {"code": "2330", "name": "TSMC", "2026-10-05": 50}
    )
    short_bias = pd.Series(
        {"code": "2330", "name": "TSMC", "2026-10-05": 0}
    )
    close_prices = pd.Series(
        {"code": "2330", "name": "TSMC", "2026-10-05": 100}
    )

    with pytest.raises(ValueError, match="必須提供 DIF、Signal 與 Histogram"):
        main._build_stock_analysis_series(
            long_rsi,
            short_bias,
            close_prices,
            enabled_trackers=["MACD Short Swing"],
        )


def test_macd_exit_overrides_a_conflicting_buy_vote() -> None:
    dates = ["2026-10-05", "2026-10-06", "2026-10-07"]
    long_rsi = pd.Series(
        {"code": "2330", "name": "TSMC", **dict.fromkeys(dates, 30)}
    )
    short_bias = pd.Series(
        {"code": "2330", "name": "TSMC", **dict(zip(dates, [0, 1, 2]))}
    )
    close_prices = pd.Series(
        {"code": "2330", "name": "TSMC", **dict(zip(dates, [100, 101, 102]))}
    )
    macd_dif = pd.Series(
        {"code": "2330", "name": "TSMC", **dict(zip(dates, [-0.2, -0.1, -0.3]))}
    )
    macd_signal = pd.Series(
        {"code": "2330", "name": "TSMC", **dict(zip(dates, [-0.1, -0.2, -0.2]))}
    )
    macd_histogram = pd.Series(
        {"code": "2330", "name": "TSMC", **dict(zip(dates, [-0.2, 0.2, -0.2]))}
    )

    result = main._build_stock_analysis_series(
        long_rsi,
        short_bias,
        close_prices,
        config=main.AnalysisConfig(
            macd_confirmation_days=1,
            macd_opposite_signal_cooldown_days=0,
        ),
        enabled_trackers=["Bottom Rebound", "MACD Short Swing"],
        macd_dif_data=macd_dif,
        macd_signal_data=macd_signal,
        macd_histogram_data=macd_histogram,
    )
    rows_by_description = {
        series.name[2]: series.tolist() for series in result
    }

    assert rows_by_description["Bottom Rebound"] == ["--", "buy", "buy"]
    assert rows_by_description["MACD Short Swing"] == ["--", "buy", "sell"]
    assert rows_by_description["Evaluation"] == ["--", "buy", "sell"]


def test_drawdown_refill_uses_first_close_as_reference_without_bottom_rebound() -> None:
    long_rsi = pd.Series(
        {"code": "2330", "name": "台積電", "2026-10-06": 50, "2026-10-07": 50}
    )
    short_bias = pd.Series(
        {"code": "2330", "name": "台積電", "2026-10-06": 0, "2026-10-07": 0}
    )
    close_prices = pd.Series(
        {"code": "2330", "name": "台積電", "2026-10-06": 100, "2026-10-07": 84}
    )

    result = main._build_stock_analysis_series(
        long_rsi,
        short_bias,
        close_prices,
        enabled_trackers=["Drawdown Refill"],
    )

    assert result[0].tolist() == ["--", "buy"]
    assert [series.name[2] for series in result] == [
        "Evaluation",
        "Close",
        "Drawdown Refill",
    ]


def test_analysis_config_applies_each_tracker_threshold() -> None:
    long_rsi = pd.Series(
        {"code": "2330", "name": "TSMC", "2026-10-06": 35, "2026-10-07": 36}
    )
    short_bias = pd.Series(
        {"code": "2330", "name": "TSMC", "2026-10-06": 1, "2026-10-07": 0.5}
    )
    close_prices = pd.Series(
        {"code": "2330", "name": "TSMC", "2026-10-06": 100, "2026-10-07": 101}
    )

    result = main._build_stock_analysis_series(
        long_rsi,
        short_bias,
        close_prices,
        config=main.AnalysisConfig(
            bottom_rebound_rsi_limit=40,
            bottom_rebound_bias_change_min=-1,
            bottom_rebound_price_change_min=0.5,
            bottom_rebound_rsi_change_min=0,
            top_pullback_rsi_limit=35,
        ),
        enabled_trackers=["Bottom Rebound", "Top Pullback"],
    )
    rows_by_description = {series.name[2]: series.tolist() for series in result}

    assert rows_by_description["Bottom Rebound"] == ["--", "buy"]
    assert rows_by_description["Top Pullback"] == ["--", "sell"]
    assert rows_by_description["Evaluation"] == ["--", "--"]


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
    monkeypatch.setattr(main, "RSIAnalyzer", FakeRSIAnalyzer)
    monkeypatch.setattr(main, "MovingAverageAnalyzer", FakeMovingAverageAnalyzer)
    monkeypatch.setattr(main, "BiasAnalyzer", FakeBiasAnalyzer)
    monkeypatch.setattr(main, "IncreaseRateAnalyzer", FakeIncreaseRateAnalyzer)
    monkeypatch.setattr(main, "MACDAnalyzer", FakeMACDAnalyzer)
    monkeypatch.setattr(main, "CalculationReportBuilder", lambda: builder)

    config = main.AnalysisConfig(
        rsi_short_term_range=8,
        rsi_long_term_range=18,
        ma_short_term_range=10,
        macd_fast_period=3,
        macd_slow_period=10,
        macd_signal_period=3,
        macd_history_days=90,
        volume_chip_ma_days=2,
    )
    main.run_calculate(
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
