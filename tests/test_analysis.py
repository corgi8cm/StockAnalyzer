from pathlib import Path

import pandas as pd
import pytest

from src import analysis
from src.models import AnalysisConfig


def _inputs(
    long_rsi: pd.Series,
    bias: pd.Series,
    close: pd.Series,
    **extra: pd.Series | None,
) -> dict[str, pd.Series]:
    """The builder's input rows; ``None`` extras are left out."""
    rows = {"long_rsi": long_rsi, "bias": bias, "close": close, **extra}
    return {field: row for field, row in rows.items() if row is not None}


def test_run_analyze_writes_excel_and_signal_chart(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    columns = ["code", "name", "2026-10-12", "2026-10-13"]
    long_rsi = pd.DataFrame([["2330", "TSMC", 25, 25]], columns=columns)
    short_bias = pd.DataFrame([["2330", "TSMC", 0.1, 0.2]], columns=columns)
    close_prices = pd.DataFrame([["2330", "TSMC", 100, 101]], columns=columns)

    analysis.run_analyze(
        "2026-10-13",
        analysis.AnalysisFrames(
            long_rsi=long_rsi,
            bias=short_bias,
            close=close_prices,
        ),
    )

    assert (tmp_path / "output" / "2026-10-13_analyze_result.xlsx").is_file()
    chart = (tmp_path / "output" / "2026-10-13_analysis_report.html").read_text(
        encoding="utf-8"
    )
    assert "2330 | TSMC" in chart
    assert "BUY" in chart
    # One BUY without closed trades is not a suggestion; the section still
    # comes before the stock charts.
    assert "<title>台股分析報告</title>" in chart
    assert "<h1>台股分析報告（2026-10-13）</h1>" in chart
    assert "<summary>買入建議（0 檔）</summary>" in chart and "沒有買入建議" in chart
    assert chart.index("<h2>買賣建議</h2>") < chart.index("2330 | TSMC")


def test_run_analyze_aligns_input_rows_by_stock_code(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    captured: dict[str, pd.DataFrame] = {}
    monkeypatch.setattr(
        analysis,
        "generate_signal_html_report",
        lambda results, _path, **_kwargs: captured.setdefault("results", results),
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

    analysis.run_analyze(
        "2026-10-13",
        analysis.AnalysisFrames(
            long_rsi=long_rsi,
            bias=short_bias,
            close=close_prices,
        ),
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
        analysis.run_analyze(
            "2026-10-13",
            analysis.AnalysisFrames(
                long_rsi=long_rsi,
                bias=short_bias,
                close=close_prices,
            ),
            enabled_trackers=[],
        )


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

    vip_result = analysis.build_stock_analysis_series(
        _inputs(long_rsi, short_bias, close_prices), is_vip=True
    )
    regular_result = analysis.build_stock_analysis_series(
        _inputs(long_rsi, short_bias, close_prices), is_vip=False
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

    result = analysis.build_stock_analysis_series(
        _inputs(long_rsi, short_bias, close_prices),
        config=AnalysisConfig(drawdown_refill_trigger_ratio=0.85),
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

    result = analysis.build_stock_analysis_series(
        _inputs(
            long_rsi,
            short_bias,
            close_prices,
            macd_dif=macd_dif,
            macd_signal=macd_signal,
            macd_histogram=macd_histogram,
        ),
        config=AnalysisConfig(
            macd_confirmation_days=1,
            macd_opposite_signal_cooldown_days=0,
        ),
        enabled_trackers=["MACD Short Swing"],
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

    result = analysis.build_stock_analysis_series(
        _inputs(
            long_rsi,
            short_bias,
            close_prices,
            open=open_prices,
            high=high_prices,
            low=low_prices,
            volume=volumes,
            volume_ma=volume_ma,
        ),
        config=AnalysisConfig(
            volume_chip_low_days=3,
            volume_chip_surge_ratio=1.5,
        ),
        enabled_trackers=["Volume & Chip Oscillation"],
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
        analysis.build_stock_analysis_series(
            _inputs(long_rsi, short_bias, close_prices),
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

    result = analysis.build_stock_analysis_series(
        _inputs(
            long_rsi,
            short_bias,
            close_prices,
            macd_dif=macd_dif,
            macd_signal=macd_signal,
            macd_histogram=macd_histogram,
        ),
        config=AnalysisConfig(
            macd_confirmation_days=1,
            macd_opposite_signal_cooldown_days=0,
        ),
        enabled_trackers=["Bottom Rebound", "MACD Short Swing"],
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

    result = analysis.build_stock_analysis_series(
        _inputs(long_rsi, short_bias, close_prices),
        enabled_trackers=["Drawdown Refill"],
    )

    assert result[0].tolist() == ["--", "buy"]
    assert [series.name[2] for series in result] == [
        "Evaluation",
        "Close",
        "Drawdown Refill",
    ]


def test_drawdown_refill_skips_missing_first_close_when_seeding_reference() -> None:
    dates = ["2026-10-05", "2026-10-06", "2026-10-07"]
    long_rsi = pd.Series({"code": "2330", "name": "TSMC", **dict.fromkeys(dates, 50)})
    short_bias = pd.Series({"code": "2330", "name": "TSMC", **dict.fromkeys(dates, 0)})
    close_prices = pd.Series(
        {
            "code": "2330",
            "name": "TSMC",
            "2026-10-05": float("nan"),
            "2026-10-06": 100,
            "2026-10-07": 84,
        }
    )

    result = analysis.build_stock_analysis_series(
        _inputs(long_rsi, short_bias, close_prices),
        enabled_trackers=["Drawdown Refill"],
    )

    assert result[0].tolist() == ["--", "--", "buy"]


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

    result = analysis.build_stock_analysis_series(
        _inputs(long_rsi, short_bias, close_prices),
        config=AnalysisConfig(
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


def _bottom_rebound_series(short_rsi: pd.Series | None) -> list[str]:
    dates = ["2026-10-06", "2026-10-07"]
    long_rsi = pd.Series({"code": "2330", "name": "TSMC", dates[0]: 25, dates[1]: 26})
    short_bias = pd.Series({"code": "2330", "name": "TSMC", dates[0]: -1, dates[1]: 0})
    close_prices = pd.Series({"code": "2330", "name": "TSMC", dates[0]: 100, dates[1]: 101})
    result = analysis.build_stock_analysis_series(
        _inputs(long_rsi, short_bias, close_prices, short_rsi=short_rsi),
        config=AnalysisConfig(bottom_rebound_rsi_change_min=-5),
        enabled_trackers=["Bottom Rebound"],
    )
    return result[2].tolist()


def test_bottom_rebound_uses_short_rsi_change_when_provided() -> None:
    # Long RSI rises (+1) but short RSI collapses (-20 < -5): no rebound.
    short_rsi = pd.Series(
        {"code": "2330", "name": "TSMC", "2026-10-06": 40, "2026-10-07": 20}
    )

    assert _bottom_rebound_series(short_rsi) == ["--", "--"]


def test_bottom_rebound_falls_back_to_long_rsi_change() -> None:
    assert _bottom_rebound_series(None) == ["--", "buy"]


def test_run_analyze_passes_short_rsi_rows_to_bottom_rebound(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    columns = ["code", "name", "2026-10-06", "2026-10-07"]
    frame = lambda first, second: pd.DataFrame(  # noqa: E731
        [["2330", "TSMC", first, second]], columns=columns
    )
    captured: dict[str, pd.DataFrame] = {}
    monkeypatch.setattr(
        analysis,
        "generate_signal_html_report",
        lambda results, _path, **_kwargs: captured.setdefault("results", results),
    )

    analysis.run_analyze(
        "2026-10-07",
        analysis.AnalysisFrames(
            long_rsi=frame(25, 26),
            bias=frame(-1, 0),
            close=frame(100, 101),
            short_rsi=frame(40, 20),
        ),
        config=AnalysisConfig(bottom_rebound_rsi_change_min=-5),
        enabled_trackers=["Bottom Rebound"],
    )

    rows = captured["results"]
    assert rows.loc[("2330", "TSMC", "Bottom Rebound")].tolist() == ["--", "--"]


def test_run_analyze_rejects_short_rsi_for_other_stocks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    columns = ["code", "name", "2026-10-07"]
    frame = pd.DataFrame([["2330", "TSMC", 1]], columns=columns)

    with pytest.raises(ValueError, match="短期 RSI 股票代號不一致"):
        analysis.run_analyze(
            "2026-10-07",
            analysis.AnalysisFrames(
                long_rsi=frame,
                bias=frame,
                close=frame,
                short_rsi=pd.DataFrame([["2317", "Hon Hai", 1]], columns=columns),
            ),
            enabled_trackers=["Bottom Rebound"],
        )


def test_run_analyze_matches_numeric_and_text_stock_codes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(analysis, "generate_signal_html_report", lambda *_, **__: None)
    columns = ["code", "name", "2026-10-07"]

    analysis.run_analyze(
        "2026-10-07",
        analysis.AnalysisFrames(
            long_rsi=pd.DataFrame([["0050", "ETF", 50]], columns=columns),
            bias=pd.DataFrame([[50, "ETF", 0]], columns=columns),
            close=pd.DataFrame([[50.0, "ETF", 100]], columns=columns),
        ),
        enabled_trackers=["Top Pullback"],
    )

    assert (tmp_path / "output" / "2026-10-07_analyze_result.xlsx").exists()



def test_run_analyze_forwards_us_market_data_to_html_report(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    received: dict[str, object] = {}
    monkeypatch.setattr(
        analysis,
        "generate_signal_html_report",
        lambda results, path, **kwargs: received.update(kwargs),
    )
    columns = ["code", "name", "2026-10-07"]
    frame = pd.DataFrame([["2330", "TSMC", 50]], columns=columns)
    import datetime

    from src.allocation import AllocationPlan
    from src.models import AllocationConfig
    from src.suggestions import TradeSuggestions
    from src.us_market import UsMarketHistory, UsMarketMove

    moves = [UsMarketMove("^GSPC", "S&P 500", datetime.date(2026, 10, 6), 101.0, 100.0)]
    history = UsMarketHistory({})

    analysis.run_analyze(
        "2026-10-07",
        analysis.AnalysisFrames(
            long_rsi=frame,
            bias=frame,
            close=frame,
        ),
        enabled_trackers=["Top Pullback"],
        context=analysis.ReportContext(
            us_market_moves=moves,
            us_market_history=history,
            price_note="adjusted",
        ),
    )

    assert received == {
        "us_market_moves": moves,
        "us_market_history": history,
        "target_price_method": None,
        "backtest": AnalysisConfig().backtest,
        "sector_flows": None,
        "price_note": "adjusted",
        "suggestions": TradeSuggestions(
            buys=[],
            sells=[],
            allocation=AllocationPlan(
                AllocationConfig(), datetime.date(2026, 10, 7), [], [], []
            ),
        ),
        "suggestion_tracking": None,
    }


@pytest.mark.parametrize(
    ("inputs", "message"),
    [
        ({"long_rsi", "bias"}, "缺少必要分析資料：close"),
        ({"long_rsi", "bias", "close", "rsi"}, "未知的分析資料：rsi"),
        ({"long_rsi", "bias", "close", "open"}, "必須同時提供 Open、High"),
    ],
    ids=["missing", "unknown", "partial-group"],
)
def test_build_stock_analysis_series_validates_input_names(
    inputs: set[str], message: str
) -> None:
    row = pd.Series({"code": "2330", "name": "TSMC", "2026-10-07": 1})

    with pytest.raises(ValueError, match=message):
        analysis.build_stock_analysis_series(dict.fromkeys(inputs, row))


def test_build_stock_analysis_series_runs_trackers_whose_inputs_are_present() -> None:
    row = pd.Series({"code": "2330", "name": "TSMC", "2026-10-07": 1})
    macd = dict.fromkeys(("macd_dif", "macd_signal", "macd_histogram"), row)

    result = analysis.build_stock_analysis_series(_inputs(row, row, row, **macd))

    assert [series.name[2] for series in result] == [
        "Evaluation", "Close", "Bottom Rebound", "Drawdown Refill",
        "Top Pullback", "MACD Short Swing",
    ]


def test_run_analyze_adds_target_prices_to_reports(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    columns = ["code", "name", "2026-10-12", "2026-10-13"]
    long_rsi = pd.DataFrame([["2330", "TSMC", 25, 25]], columns=columns)
    short_bias = pd.DataFrame([["2330", "TSMC", 0.1, 0.2]], columns=columns)
    close_prices = pd.DataFrame([["2330", "TSMC", 100, 101]], columns=columns)
    target_prices = pd.DataFrame([["2330", "TSMC", 108, 111.1]], columns=columns)

    analysis.run_analyze(
        "2026-10-13",
        analysis.AnalysisFrames(
            long_rsi=long_rsi,
            bias=short_bias,
            close=close_prices,
            target_price=target_prices,
        ),
        enabled_trackers=["Bottom Rebound"],
        context=analysis.ReportContext(
            target_price_method="ATR 倍數：收盤價 + 2 × 14 日 ATR",
        ),
    )

    workbook = tmp_path / "output" / "2026-10-13_analyze_result.xlsx"
    result = pd.read_excel(workbook, sheet_name="Analyze Result")
    assert result["Description"].tolist() == [
        "Evaluation", "Close", "Target Price", "Bottom Rebound",
    ]
    details = pd.read_excel(workbook, sheet_name="訊號明細")
    assert details[["日期", "訊號", "收盤價", "目標價"]].to_dict("records") == [
        {"日期": "2026-10-13", "訊號": "BUY", "收盤價": 101, "目標價": 111.1}
    ]
    chart = (tmp_path / "output" / "2026-10-13_analysis_report.html").read_text(encoding="utf-8")
    assert '<th class="num">目標價</th>' in chart
    assert "111.10（" in chart and "+10.00%" in chart
    assert "｜目標價 111.1（+10.0%）" in chart
    assert "ATR 倍數：收盤價 + 2 × 14 日 ATR" in chart


def test_run_analyze_rejects_target_prices_for_other_stocks() -> None:
    columns = ["code", "name", "2026-10-12"]
    frame = pd.DataFrame([["2330", "TSMC", 50]], columns=columns)

    with pytest.raises(ValueError, match="目標價 股票代號不一致"):
        analysis.run_analyze(
            "2026-10-13",
            analysis.AnalysisFrames(
                long_rsi=frame,
                bias=frame,
                close=frame,
                target_price=pd.DataFrame([["2317", "Hon Hai", 60]], columns=columns),
            ),
        )


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"target_price_strategy": "typo"}, "未知的目標價策略"),
        ({"target_price_atr_days": 0}, "目標價的天數"),
        ({"target_price_bollinger_std": 0.0}, "目標價的天數"),
        ({"target_price_atr_multiple": float("inf")}, "目標價的天數"),
    ],
)
def test_validate_analysis_config_rejects_invalid_target_price_settings(
    changes: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        analysis.validate_analysis_config(AnalysisConfig(**changes))  # type: ignore[arg-type]


def test_build_stock_analysis_series_steps_through_sessions_oldest_first() -> None:
    # A session listed last by mistake must still be evaluated in date order.
    def row(values: dict[str, float]) -> pd.Series:
        return pd.Series({"code": "2330", "name": "TSMC", **values})

    dates = ["2026-10-05", "2026-10-07", "2026-10-06"]
    close_prices = row(dict(zip(dates, [100, 80, 101])))

    result = analysis.build_stock_analysis_series(
        _inputs(row(dict.fromkeys(dates, 50)), row(dict.fromkeys(dates, 0)), close_prices),
        config=AnalysisConfig(drawdown_refill_trigger_ratio=0.85),
        enabled_trackers=["Drawdown Refill"],
    )

    assert result[1].index.tolist() == ["2026-10-05", "2026-10-06", "2026-10-07"]
    assert result[1].tolist() == [100, 101, 80]
