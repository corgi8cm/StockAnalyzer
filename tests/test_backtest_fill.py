"""Next-open fills and slippage for backtested trades."""

import datetime
import logging
import math
from pathlib import Path

import pandas as pd
import pytest

from src import analysis, signal_report, suggestions, trade_report, workflow
from src import backtest as backtest_module
from src.backtest import (
    Fill,
)
from src.gui_forms import (
    BACKTEST_FIELDS,
    BACKTEST_PARAMETER_KEYS,
    FORMS,
    _parse_field_value,
)
from src.models import LEGACY_BACKTEST, AnalysisConfig, BacktestConfig
from tests.conftest import analyze_call

D = datetime.date
NEXT_OPEN = BacktestConfig("next_open", 0.1)
NEXT_OPEN_NO_SLIP = BacktestConfig("next_open", 0.0)

# Mon 10-05 .. Mon 10-12 (10-10 and 10-11 are the weekend).
SESSIONS = [D(2026, 10, day) for day in (5, 6, 7, 8, 9, 12)]
CLOSES = [100.0, 102.0, 104.0, 110.0, 107.0, 112.0]
OPENS = [99.0, 101.0, 103.0, 109.0, 108.0, 111.0]
DATES = [session.strftime("%Y%m%d") for session in SESSIONS]


def _closes() -> list[tuple[datetime.date, float]]:
    return list(zip(SESSIONS, CLOSES))


def _opens() -> dict[datetime.date, float]:
    return dict(zip(SESSIONS, OPENS))


def _signal(index: int, signal: str) -> tuple[datetime.date, float, str]:
    return SESSIONS[index], CLOSES[index], signal


def _report(evaluations: list[str], opens: list[object] | None = OPENS) -> pd.DataFrame:
    rows = [
        ["2330", "TSMC", "Evaluation", *evaluations],
        ["2330", "TSMC", "Close", *CLOSES],
    ]
    if opens is not None:
        rows.append(["2330", "TSMC", "Open", *opens])
    rows.append(["2330", "TSMC", "Top Pullback", *evaluations])
    return pd.DataFrame(rows, columns=["Code", "Name", "Description", *DATES])


def _write_workbook(
    path: Path, report: pd.DataFrame, backtest: BacktestConfig | None
) -> Path:
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        report.to_excel(writer, sheet_name="Analyze Result", index=False)
        if backtest is not None:
            backtest_module.backtest_settings_sheet(backtest).to_excel(
                writer, sheet_name="回測設定", index=False
            )
    return path


# --- BacktestConfig ------------------------------------------------------------------

def test_backtest_defaults_to_next_open_with_slippage() -> None:
    assert BacktestConfig() == BacktestConfig("next_open", 0.1)
    assert AnalysisConfig().backtest == BacktestConfig()
    assert LEGACY_BACKTEST == BacktestConfig("signal_close", 0.0)


@pytest.mark.parametrize(
    ("fill", "slippage", "message"),
    [
        ("tomorrow", 0.1, "未知的成交價模式"),
        ("next_open", -0.01, "滑價須介於 0 到 10%"),
        ("next_open", 10.01, "滑價須介於 0 到 10%"),
        ("next_open", math.nan, "滑價須介於 0 到 10%"),
        ("next_open", math.inf, "滑價須介於 0 到 10%"),
        ("next_open", "0.1", "滑價須介於 0 到 10%"),
    ],
)
def test_backtest_rejects_invalid_settings(
    fill: str, slippage: object, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        BacktestConfig(fill, slippage)  # type: ignore[arg-type]


@pytest.mark.parametrize("slippage", [0, 0.0, 10, 10.0])
def test_backtest_accepts_slippage_bounds(slippage: float) -> None:
    assert BacktestConfig("signal_close", slippage).slippage_percent == slippage


def test_backtest_describe() -> None:
    assert NEXT_OPEN.describe() == "隔日開盤價成交、滑價每邊 0.1%"
    assert LEGACY_BACKTEST.describe() == "訊號當日收盤價成交、滑價每邊 0%"


def test_analysis_config_validation_rejects_invalid_backtest() -> None:
    with pytest.raises(ValueError, match="未知的成交價模式"):
        analysis.validate_analysis_config(AnalysisConfig(backtest_fill="close"))
    with pytest.raises(ValueError, match="滑價"):
        analysis.validate_analysis_config(AnalysisConfig(backtest_slippage_percent=-1))


# --- fill_signals ------------------------------------------------------------------

def test_next_open_fills_each_signal_at_the_following_open_with_slippage() -> None:
    fills = backtest_module.fill_signals(
        [_signal(0, "BUY"), _signal(3, "SELL")], _opens(), NEXT_OPEN
    )

    assert fills == [
        Fill(SESSIONS[1], pytest.approx(101 * 1.001), "BUY", SESSIONS[0]),
        Fill(SESSIONS[4], pytest.approx(108 * 0.999), "SELL", SESSIONS[3]),
    ]


def test_next_open_crosses_the_weekend() -> None:
    (fill,) = backtest_module.fill_signals(
        [_signal(4, "BUY")], _opens(), NEXT_OPEN_NO_SLIP
    )

    assert (fill.date, fill.price, fill.signal_date) == (SESSIONS[5], 111.0, SESSIONS[4])


def test_next_open_skips_sessions_without_an_open_price() -> None:
    opens = _opens()
    del opens[SESSIONS[1]]

    (fill,) = backtest_module.fill_signals([_signal(0, "BUY")], opens, NEXT_OPEN_NO_SLIP)

    assert (fill.date, fill.price) == (SESSIONS[2], 103.0)


def test_next_open_leaves_signals_on_the_latest_session_unfilled() -> None:
    fills = backtest_module.fill_signals(
        [_signal(4, "BUY"), _signal(5, "SELL")], _opens(), NEXT_OPEN_NO_SLIP
    )

    assert [(fill.signal, fill.date) for fill in fills] == [("BUY", SESSIONS[5])]


def test_next_open_without_open_prices_fills_nothing() -> None:
    assert backtest_module.fill_signals([_signal(0, "BUY")], None, NEXT_OPEN) == []


def test_signal_close_fills_on_the_signal_date_with_slippage() -> None:
    fills = backtest_module.fill_signals(
        [_signal(0, "BUY"), _signal(3, "SELL")],
        None,
        BacktestConfig("signal_close", 0.5),
    )

    assert fills == [
        Fill(SESSIONS[0], pytest.approx(100 * 1.005), "BUY", SESSIONS[0]),
        Fill(SESSIONS[3], pytest.approx(110 * 0.995), "SELL", SESSIONS[3]),
    ]


def test_signal_close_without_slippage_keeps_the_close() -> None:
    (fill,) = backtest_module.fill_signals([_signal(1, "BUY")], _opens(), LEGACY_BACKTEST)

    assert (fill.date, fill.price) == (SESSIONS[1], 102.0)


# --- simulate_long_trades -----------------------------------------------------------

def test_simulated_trade_enters_and_exits_at_next_opens() -> None:
    (trade,) = backtest_module.simulate_long_trades(
        "2330",
        "TSMC",
        [_signal(0, "BUY"), _signal(1, "BUY"), _signal(3, "SELL")],
        _closes(),
        _opens(),
        NEXT_OPEN,
    )

    entry = (101 * 1.001 + 103 * 1.001) / 2
    exit_price = 108 * 0.999
    assert trade.status == "已平倉"
    assert (trade.entry_date, trade.end_date) == ("2026-10-06", "2026-10-09")
    assert trade.exit_signal_date == "2026-10-08"
    assert trade.entry_price == pytest.approx(entry)
    assert trade.end_price == pytest.approx(exit_price)
    assert trade.return_percent == pytest.approx((exit_price / entry - 1) * 100)
    assert (trade.buy_count, trade.holding_sessions) == (2, 4)


def test_next_open_is_less_favourable_than_the_ideal_close_fill() -> None:
    signals = [_signal(0, "BUY"), _signal(3, "SELL")]

    (ideal,) = backtest_module.simulate_long_trades(
        "2330", "TSMC", signals, _closes(), _opens(), LEGACY_BACKTEST
    )
    (realistic,) = backtest_module.simulate_long_trades(
        "2330", "TSMC", signals, _closes(), _opens(), NEXT_OPEN
    )

    assert ideal.return_percent == pytest.approx(10.0)
    assert realistic.return_percent == pytest.approx((108 * 0.999 / (101 * 1.001) - 1) * 100)
    assert backtest_module.net_return_percent(realistic) < backtest_module.net_return_percent(ideal)


def test_open_position_is_marked_at_the_latest_close_less_sell_slippage() -> None:
    (trade,) = backtest_module.simulate_long_trades(
        "2330", "TSMC", [_signal(2, "BUY")], _closes(), _opens(), NEXT_OPEN
    )

    assert trade.status == "持倉中"
    assert (trade.entry_date, trade.end_date) == ("2026-10-08", "2026-10-12")
    assert trade.end_price == pytest.approx(112 * 0.999)
    assert trade.exit_signal_date == ""


def test_sell_on_the_latest_session_keeps_the_position_open() -> None:
    (trade,) = backtest_module.simulate_long_trades(
        "2330",
        "TSMC",
        [_signal(0, "BUY"), _signal(5, "SELL")],
        _closes(),
        _opens(),
        NEXT_OPEN_NO_SLIP,
    )

    assert (trade.status, trade.end_date, trade.end_price) == ("持倉中", "2026-10-12", 112.0)


def test_buy_on_the_latest_session_opens_no_trade() -> None:
    assert backtest_module.simulate_long_trades(
        "2330", "TSMC", [_signal(5, "BUY")], _closes(), _opens(), NEXT_OPEN
    ) == []


def test_sell_while_flat_is_ignored_after_next_open_fill(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="src.backtest")

    trades = backtest_module.simulate_long_trades(
        "2330", "TSMC", [_signal(0, "SELL")], _closes(), _opens(), NEXT_OPEN
    )

    assert trades == []
    # The log, kept out of main.log by its level, names the signal date, not the fill date.
    assert "2026-10-05" in caplog.text
    assert {record.levelname for record in caplog.records} == {"DEBUG"}


def test_simulation_without_closes_has_no_trades() -> None:
    assert backtest_module.simulate_long_trades(
        "2330", "TSMC", [_signal(0, "BUY")], [], _opens(), NEXT_OPEN
    ) == []


def test_pair_long_trades_accepts_fills_and_plain_tuples() -> None:
    from_fills = backtest_module._pair_long_trades(
        "2330",
        "TSMC",
        [Fill(SESSIONS[1], 100.0, "BUY", SESSIONS[0]),
         Fill(SESSIONS[3], 110.0, "SELL", SESSIONS[2])],
        SESSIONS,
        (SESSIONS[-1], 112.0),
    )
    from_tuples = backtest_module._pair_long_trades(
        "2330",
        "TSMC",
        [(SESSIONS[1], 100.0, "BUY"), (SESSIONS[3], 110.0, "SELL")],
        SESSIONS,
        (SESSIONS[-1], 112.0),
    )

    assert from_fills[0].exit_signal_date == "2026-10-07"
    # Without a signal date the fill date stands in for it.
    assert from_tuples[0].exit_signal_date == "2026-10-08"
    assert from_fills[0].end_date == from_tuples[0].end_date == "2026-10-08"


def test_exit_returns_are_keyed_by_the_selling_signal_date() -> None:
    trades = backtest_module.simulate_long_trades(
        "2330",
        "TSMC",
        [_signal(0, "BUY"), _signal(3, "SELL"), _signal(4, "BUY")],
        _closes(),
        _opens(),
        NEXT_OPEN,
    )

    returns = backtest_module.exit_returns_by_signal_date(trades)

    assert list(returns) == ["2026-10-08"]
    assert returns["2026-10-08"] == pytest.approx(
        backtest_module.net_return_percent(trades[0])
    )


# --- effective_backtest and saved settings -------------------------------------------

def test_effective_backtest_defaults_to_legacy() -> None:
    assert backtest_module.effective_backtest(None, True) == LEGACY_BACKTEST


def test_effective_backtest_keeps_next_open_with_open_prices() -> None:
    assert backtest_module.effective_backtest(NEXT_OPEN, True) == NEXT_OPEN


def test_effective_backtest_falls_back_to_close_without_open_prices(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="src.backtest")

    effective = backtest_module.effective_backtest(NEXT_OPEN, False)

    assert effective == BacktestConfig("signal_close", 0.1)
    assert "沒有開盤價" in caplog.text


def test_signal_close_needs_no_open_prices(caplog: pytest.LogCaptureFixture) -> None:
    config = BacktestConfig("signal_close", 0.2)

    assert backtest_module.effective_backtest(config, False) == config
    assert caplog.text == ""


@pytest.mark.parametrize(
    "backtest", [NEXT_OPEN, LEGACY_BACKTEST, BacktestConfig("signal_close", 2.5)]
)
def test_backtest_settings_round_trip_through_the_workbook(
    tmp_path: Path, backtest: BacktestConfig
) -> None:
    path = _write_workbook(tmp_path / "result.xlsx", _report(["--"] * 6), backtest)

    assert backtest_module.read_backtest_config(path) == backtest


def test_backtest_settings_sheet_is_readable() -> None:
    sheet = backtest_module.backtest_settings_sheet(NEXT_OPEN)

    assert sheet.columns.tolist() == ["項目", "key", "value", "說明"]
    assert sheet[["key", "value"]].values.tolist() == [
        ["fill", "next_open"], ["slippage_percent", 0.1], ["exit_rule", ""]
    ]
    assert sheet.loc[0, "說明"] == "隔日開盤價"


def test_workbook_without_settings_uses_legacy_fills(tmp_path: Path) -> None:
    path = _write_workbook(tmp_path / "old.xlsx", _report(["--"] * 6), None)

    assert backtest_module.read_backtest_config(path) == LEGACY_BACKTEST


@pytest.mark.parametrize(
    ("sheet", "message"),
    [
        (pd.DataFrame({"name": ["fill"], "value": ["next_open"]}), "缺少 key 或 value"),
        (pd.DataFrame({"key": ["slippage_percent"], "value": ["a lot"]}), "滑價不是數值"),
        (pd.DataFrame({"key": ["fill"], "value": ["tomorrow"]}), "未知的成交價模式"),
        (pd.DataFrame({"key": ["slippage_percent"], "value": [50]}), "滑價須介於"),
    ],
)
def test_invalid_saved_settings_are_rejected(
    tmp_path: Path, sheet: pd.DataFrame, message: str
) -> None:
    path = tmp_path / "bad.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        _report(["--"] * 6).to_excel(writer, sheet_name="Analyze Result", index=False)
        sheet.to_excel(writer, sheet_name="回測設定", index=False)

    with pytest.raises(ValueError, match=message):
        backtest_module.read_backtest_config(path)


def test_missing_saved_keys_default_to_legacy_values(tmp_path: Path) -> None:
    path = tmp_path / "partial.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        _report(["--"] * 6).to_excel(writer, sheet_name="Analyze Result", index=False)
        pd.DataFrame({"key": ["slippage_percent"], "value": [0.3]}).to_excel(
            writer, sheet_name="回測設定", index=False
        )

    assert backtest_module.read_backtest_config(path) == BacktestConfig("signal_close", 0.3)


# --- Reports built from analysis results ---------------------------------------------

EVALUATIONS = ["buy", "--", "--", "sell", "--", "--"]


def test_open_row_is_not_listed_as_a_strategy() -> None:
    (analysis_,) = trade_report.stock_analyses_from_report(
        _report(EVALUATIONS), "測試", backtest=NEXT_OPEN
    )

    assert [signal.strategies for signal in analysis_.signals] == [
        ("Top Pullback",), ("Top Pullback",)
    ]


def test_stock_analyses_fill_at_next_open_when_open_rows_exist() -> None:
    (analysis_,) = trade_report.stock_analyses_from_report(
        _report(EVALUATIONS), "測試", backtest=NEXT_OPEN
    )

    (trade,) = analysis_.trades
    assert (trade.entry_date, trade.end_date) == ("2026-10-06", "2026-10-09")
    assert trade.entry_price == pytest.approx(101 * 1.001)
    # Signals keep their own date and close.
    assert [(s.signal_date, s.close_price) for s in analysis_.signals] == [
        (SESSIONS[0], 100.0), (SESSIONS[3], 110.0)
    ]


def test_stock_analyses_default_to_legacy_fills() -> None:
    (analysis_,) = trade_report.stock_analyses_from_report(_report(EVALUATIONS), "測試")

    (trade,) = analysis_.trades
    assert (trade.entry_date, trade.entry_price, trade.end_price) == ("2026-10-05", 100.0, 110.0)


def test_stock_analyses_without_open_rows_fall_back_to_the_close() -> None:
    (analysis_,) = trade_report.stock_analyses_from_report(
        _report(EVALUATIONS, opens=None), "測試", backtest=NEXT_OPEN
    )

    (trade,) = analysis_.trades
    assert trade.entry_date == "2026-10-05"
    assert trade.entry_price == pytest.approx(100 * 1.001)


def test_blank_open_cells_are_skipped() -> None:
    opens: list[object] = [99.0, None, "n/a", 109.0, 108.0, 111.0]

    (analysis_,) = trade_report.stock_analyses_from_report(
        _report(EVALUATIONS, opens), "測試", backtest=NEXT_OPEN_NO_SLIP
    )

    (trade,) = analysis_.trades
    assert (trade.entry_date, trade.entry_price) == ("2026-10-08", 109.0)


def test_report_sheets_put_the_net_return_on_the_selling_signal_row() -> None:
    sheets = trade_report.build_report_sheets(
        trade_report.stock_analyses_from_report(
            _report(EVALUATIONS), "測試", backtest=NEXT_OPEN
        )
    )

    details = sheets["訊號明細"]
    (trade,) = sheets["交易績效"].to_dict(orient="records")
    assert details["平倉淨報酬(%)"].isna().tolist() == [True, False]
    assert details.loc[1, "日期"] == "2026-10-08"
    assert details.loc[1, "平倉淨報酬(%)"] == trade["淨報酬(%)"]
    assert (trade["出場／標記日"], trade["出場訊號日"]) == ("2026-10-09", "2026-10-08")
    assert trade["出場價"] == pytest.approx(108 * 0.999)


def test_open_trades_have_no_exit_signal_date_in_the_sheet() -> None:
    sheets = trade_report.build_report_sheets(
        trade_report.stock_analyses_from_report(
            _report(["buy", "--", "--", "--", "--", "--"]), "測試", backtest=NEXT_OPEN
        )
    )

    (trade,) = sheets["交易績效"].to_dict(orient="records")
    assert trade["狀態"] == "持倉中"
    assert trade["出場訊號日"] is None


def test_loading_a_workbook_uses_its_saved_settings(tmp_path: Path) -> None:
    report = _report(EVALUATIONS)
    new = _write_workbook(tmp_path / "new.xlsx", report, NEXT_OPEN)
    old = _write_workbook(tmp_path / "old.xlsx", report, None)

    (new_trade,) = trade_report.load_stock_analyses(new)[0].trades
    (old_trade,) = trade_report.load_stock_analyses(old)[0].trades

    assert new_trade.entry_price == pytest.approx(101 * 1.001)
    assert old_trade.entry_price == 100.0


def test_summarize_analyze_report_uses_saved_settings(tmp_path: Path) -> None:
    path = _write_workbook(tmp_path / "result.xlsx", _report(EVALUATIONS), NEXT_OPEN)

    (trade,) = signal_report.summarize_analyze_report(path)

    assert (trade.entry_date, trade.end_date, trade.exit_signal_date) == (
        "2026-10-06", "2026-10-09", "2026-10-08"
    )


def test_buy_suggestions_judge_win_rate_with_saved_fills(tmp_path: Path) -> None:
    # Ideal close fills win (100 -> 110); the next opens lose (101 -> 95).
    opens = [99.0, 101.0, 103.0, 109.0, 95.0, 111.0]
    evaluations = ["buy", "--", "--", "sell", "buy", "--"]
    ideal = _write_workbook(tmp_path / "ideal.xlsx", _report(evaluations, opens), LEGACY_BACKTEST)
    realistic = _write_workbook(tmp_path / "real.xlsx", _report(evaluations, opens), NEXT_OPEN)

    (ideal_buy,) = suggestions.build_trade_suggestions(ideal, min_closed_trades=1).buys
    assert ideal_buy.win_rate == 100.0
    assert suggestions.build_trade_suggestions(realistic, min_closed_trades=1).buys == []


# --- HTML signal charts --------------------------------------------------------------

def _html(tmp_path: Path, report: pd.DataFrame, backtest: BacktestConfig | None) -> str:
    return signal_report.generate_signal_html_report(
        report.set_index(["Code", "Name", "Description"]),
        tmp_path / "chart.html",
        backtest=backtest,
    ).read_text(encoding="utf-8")


def test_html_explains_next_open_fills_and_slippage(tmp_path: Path) -> None:
    content = _html(tmp_path, _report(EVALUATIONS), NEXT_OPEN)

    assert "下一個交易日開盤價買進" in content
    assert "視為尚未成交" in content
    assert "滑價每邊 0.1%" in content
    assert "以訊號當日收盤價成交為理想情境" not in content


def test_html_labels_the_selling_signal_with_the_next_open_return(tmp_path: Path) -> None:
    (trade,) = trade_report.stock_analyses_from_report(
        _report(EVALUATIONS), "測試", backtest=NEXT_OPEN
    )[0].trades
    net = backtest_module.net_return_percent(trade)

    content = _html(tmp_path, _report(EVALUATIONS), NEXT_OPEN)

    assert f"SELL {net:+.1f}%" in content
    assert f"淨報酬 {net:+.2f}%" in content
    # The trade table shows the actual fill dates.
    assert "<td>2026-10-06</td>" in content and "<td>2026-10-09</td>" in content


def test_html_without_open_rows_explains_close_fills(tmp_path: Path) -> None:
    content = _html(tmp_path, _report(EVALUATIONS, opens=None), NEXT_OPEN)

    assert "以訊號當日收盤價成交為理想情境" in content
    assert "滑價每邊 0.1%" in content


def test_html_defaults_to_legacy_without_slippage(tmp_path: Path) -> None:
    content = _html(tmp_path, _report(EVALUATIONS), None)

    assert "以訊號當日收盤價成交為理想情境" in content
    assert "未計滑價" in content
    assert "SELL +9.4%" in content  # 100 -> 110 after fees and tax


# --- run_analyze -------------------------------------------------------------------

def _frame(*values: float) -> pd.DataFrame:
    columns = ["code", "name", "2026-10-05", "2026-10-06", "2026-10-07"]
    return pd.DataFrame([["2330", "TSMC", *values]], columns=columns)


def test_run_analyze_saves_open_row_and_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    analysis.run_analyze(
        "2026-10-07",
        analysis.AnalysisFrames(
            long_rsi=_frame(75, 76, 72),
            bias=_frame(1.0, 0.5, 0.2),
            close=_frame(100, 101, 102),
            open=_frame(99, 100.5, 101.5),
        ),
        config=AnalysisConfig(backtest_slippage_percent=0.25),
        enabled_trackers=["Top Pullback"],
    )

    workbook = tmp_path / "output" / "2026-10-07_analyze_result.xlsx"
    result = pd.read_excel(workbook, sheet_name="Analyze Result")
    assert result["Description"].tolist() == ["Evaluation", "Close", "Open", "Top Pullback"]
    assert result.iloc[2, 3:].tolist() == [99, 100.5, 101.5]
    assert backtest_module.read_backtest_config(workbook) == BacktestConfig("next_open", 0.25)
    chart = (tmp_path / "output" / "2026-10-07_analysis_report.html").read_text(encoding="utf-8")
    assert "下一個交易日開盤價買進" in chart


def test_run_analyze_without_open_prices_saves_requested_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    analysis.run_analyze(
        "2026-10-07",
        analysis.AnalysisFrames(
            long_rsi=_frame(75, 76, 72),
            bias=_frame(1.0, 0.5, 0.2),
            close=_frame(100, 101, 102),
        ),
        config=AnalysisConfig(backtest_fill="signal_close", backtest_slippage_percent=0),
        enabled_trackers=["Top Pullback"],
    )

    workbook = tmp_path / "output" / "2026-10-07_analyze_result.xlsx"
    result = pd.read_excel(workbook, sheet_name="Analyze Result")
    assert "Open" not in result["Description"].tolist()
    assert backtest_module.read_backtest_config(workbook) == LEGACY_BACKTEST


def test_run_analyze_rejects_open_prices_on_other_dates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    shifted = _frame(99, 100, 101).rename(columns={"2026-10-07": "2026-10-08"})

    with pytest.raises(ValueError, match="開盤價 的日期欄位與其他分析資料不一致"):
        analysis.run_analyze(
            "2026-10-07",
            analysis.AnalysisFrames(
                long_rsi=_frame(75, 76, 72),
                bias=_frame(1.0, 0.5, 0.2),
                close=_frame(100, 101, 102),
                open=shifted,
            ),
            enabled_trackers=["Top Pullback"],
        )


def test_run_analyze_still_requires_the_whole_volume_chip_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    with pytest.raises(ValueError, match="必須同時提供 Open、High、Low"):
        analysis.run_analyze(
            "2026-10-07",
            analysis.AnalysisFrames(
                long_rsi=_frame(75, 76, 72),
                bias=_frame(1.0, 0.5, 0.2),
                close=_frame(100, 101, 102),
                high=_frame(101, 102, 103),
            ),
            enabled_trackers=["Top Pullback"],
        )


# --- workflow ------------------------------------------------------------------------

def _analyze_with(
    monkeypatch: pytest.MonkeyPatch, frames: dict[str, pd.DataFrame], **parameters: object
) -> tuple[list[str], dict[str, object]]:
    sheets: list[str] = []

    def read_excel(path: str, sheet_name: str) -> pd.DataFrame:
        sheets.append(sheet_name)
        if sheet_name not in frames:
            raise ValueError(f"Worksheet named '{sheet_name}' not found")
        return frames[sheet_name]

    captured: dict[str, object] = {}
    monkeypatch.setattr(pd, "read_excel", read_excel)
    monkeypatch.setattr(
        workflow, "run_analyze", lambda *args, **kwargs: captured.update(analyze_call(*args, **kwargs))
    )
    workflow.analyze(
        date="2026-10-15", vip=None, enabled_trackers=["Top Pullback"], **parameters
    )
    return sheets, captured


def _input_frames() -> dict[str, pd.DataFrame]:
    def frame(value: float) -> pd.DataFrame:
        return pd.DataFrame([["2330", "TSMC", value]], columns=["code", "name", "2026-10-15"])

    return {
        "Close Prices": frame(100),
        "Long Term RSI": frame(50),
        "Short Bias Ratios": frame(0.1),
    }


def test_analyze_reads_open_prices_for_next_open_fills(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frames = _input_frames()
    frames["Open Prices"] = frames["Close Prices"].assign(**{"2026-10-15": 99})

    sheets, captured = _analyze_with(monkeypatch, frames)

    assert "Open Prices" in sheets
    opens = captured["open"]
    assert isinstance(opens, pd.DataFrame)
    assert opens["2026-10-15"].tolist() == [99]
    assert captured["config"] == AnalysisConfig()


def test_analyze_skips_open_prices_for_close_fills(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sheets, captured = _analyze_with(
        monkeypatch, _input_frames(), backtest_fill="signal_close", backtest_slippage_percent=0.0
    )

    assert "Open Prices" not in sheets
    assert "open" not in captured
    assert captured["config"] == AnalysisConfig(
        backtest_fill="signal_close", backtest_slippage_percent=0.0
    )


def test_analyze_warns_when_stock_data_has_no_open_prices(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="src.workflow")

    _, captured = _analyze_with(monkeypatch, _input_frames())

    assert "open" not in captured
    assert "無法以隔日開盤價成交" in caplog.text


# --- GUI form fields -----------------------------------------------------------------

def test_analyze_action_includes_backtest_fields() -> None:
    actions = {name: keys for form in FORMS for name, _, keys in form.actions}

    assert BACKTEST_PARAMETER_KEYS == ("backtest_fill", "backtest_slippage_percent")
    assert set(BACKTEST_PARAMETER_KEYS) <= set(actions["analyze"])
    assert not set(BACKTEST_PARAMETER_KEYS) & set(actions["calculate"])


def test_fill_field_defaults_to_the_next_open_label() -> None:
    fill_field, slippage_field = BACKTEST_FIELDS

    assert fill_field.default == "隔日開盤價"
    assert fill_field.choices == (
        ("next_open", "隔日開盤價"), ("signal_close", "訊號當日收盤價")
    )
    assert slippage_field.default == "0.1"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("隔日開盤價", "next_open"), ("訊號當日收盤價", "signal_close"), ("signal_close", "signal_close")],
)
def test_choice_field_maps_labels_and_values(raw: str, expected: str) -> None:
    assert _parse_field_value(BACKTEST_FIELDS[0], raw) == expected


def test_choice_field_rejects_unknown_options() -> None:
    with pytest.raises(ValueError, match="選項無效：明天"):
        _parse_field_value(BACKTEST_FIELDS[0], "明天")


@pytest.mark.parametrize(("raw", "expected"), [("0", 0.0), ("0.25", 0.25), ("10", 10.0)])
def test_slippage_field_accepts_its_range(raw: str, expected: float) -> None:
    assert _parse_field_value(BACKTEST_FIELDS[1], raw) == expected


@pytest.mark.parametrize(("raw", "message"), [("-0.1", "大於或等於 0"), ("10.5", "小於或等於 10")])
def test_slippage_field_rejects_out_of_range(raw: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _parse_field_value(BACKTEST_FIELDS[1], raw)


def test_real_gui_shows_backtest_dropdown(real_gui) -> None:  # noqa: ANN001
    import tkinter as tk
    from tkinter import ttk

    field, variable = real_gui.fields["analyze"]["backtest_fill"]
    assert variable.get() == "隔日開盤價"
    assert _parse_field_value(field, variable.get()) == "next_open"
    _, slippage = real_gui.fields["analyze"]["backtest_slippage_percent"]
    assert slippage.get() == "0.1"

    def widgets(widget: tk.Misc) -> list[tk.Misc]:
        return [widget, *(w for child in widget.winfo_children() for w in widgets(child))]

    boxes = [
        widget for widget in widgets(real_gui.root)
        if isinstance(widget, ttk.Combobox) and str(widget.cget("textvariable")) == str(variable)
    ]
    assert len(boxes) == 1
    assert str(boxes[0].cget("state")) == "readonly"
    assert list(boxes[0].cget("values")) == ["隔日開盤價", "訊號當日收盤價"]


def test_run_analyze_with_open_and_target_prices_keeps_them_out_of_strategies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    columns = ["code", "name", "2026-10-12", "2026-10-13", "2026-10-14"]

    def frame(*values: float) -> pd.DataFrame:
        return pd.DataFrame([["2330", "TSMC", *values]], columns=columns)

    analysis.run_analyze(
        "2026-10-14",
        analysis.AnalysisFrames(
            long_rsi=frame(25, 25, 25),
            bias=frame(0.1, 0.2, 0.3),
            close=frame(100, 101, 102),
            open=frame(99, 100.5, 101.5),
            target_price=frame(108, 111.1, 112),
        ),
        enabled_trackers=["Bottom Rebound"],
    )

    workbook = tmp_path / "output" / "2026-10-14_analyze_result.xlsx"
    result = pd.read_excel(workbook, sheet_name="Analyze Result")
    assert result["Description"].tolist() == [
        "Evaluation", "Close", "Open", "Target Price", "Bottom Rebound",
    ]
    (stock,) = trade_report.load_stock_analyses(workbook)
    assert [
        (item.signal_date, item.signal, item.strategies, item.target_price)
        for item in stock.signals
    ] == [
        (datetime.date(2026, 10, 13), "BUY", ("Bottom Rebound",), 111.1),
        (datetime.date(2026, 10, 14), "BUY", ("Bottom Rebound",), 112.0),
    ]
    # The 10/13 BUY fills at the 10/14 open plus the default 0.1% slippage;
    # the 10/14 BUY has no next open yet, so it is not added.
    (trade,) = stock.trades
    assert (trade.entry_date, trade.buy_count) == ("2026-10-14", 1)
    assert trade.entry_price == pytest.approx(101.5 * 1.001)
