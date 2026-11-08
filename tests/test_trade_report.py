import datetime
from pathlib import Path

import pandas as pd
import pytest

from src import analysis, signal_report, trade_report
from src import backtest as backtest_module
from src.models import TradeSummary
from src.trade_report import StockAnalysis, StockPerformance, StockSignal
from src.us_market import US_INDICES, UsMarketHistory, UsMarketMove

D = datetime.date


def _report(rows: list[tuple[str, str, str, list[object]]], dates: list[str]) -> pd.DataFrame:
    """Flat report rows: (code, name, description, values per date)."""
    return pd.DataFrame(
        [[code, name, description, *values] for code, name, description, values in rows],
        columns=["Code", "Name", "Description", *dates],
    )


DATES = ["20261005", "20261006", "20261007", "20261008"]


def _trade(entry: float, end: float, status: str = "已平倉") -> TradeSummary:
    return TradeSummary("2330", "TSMC", status, "2026-10-05", entry, "2026-10-06", end,
                        (end / entry - 1) * 100, 2)


# --- StockPerformance ---------------------------------------------------------

def test_performance_counts_closed_net_wins_and_compounds_all_trades() -> None:
    trades = [_trade(100, 110), _trade(100, 100.3), _trade(100, 120, "持倉中")]

    stats = StockPerformance.from_trades(trades)

    net = [backtest_module.net_return_percent(trade) for trade in trades]
    assert (stats.trades, stats.closed, stats.wins) == (3, 2, 1)
    assert stats.win_rate == pytest.approx(50.0)
    assert stats.cumulative_net_return == pytest.approx(
        backtest_module.compounded_return_percent(net)
    )


def test_performance_without_closed_trades_has_no_win_rate() -> None:
    stats = StockPerformance.from_trades([_trade(100, 120, "持倉中")])

    assert stats.win_rate is None
    assert stats.describe().startswith("已平倉勝率 —｜累計淨報酬 +")


def test_performance_describe() -> None:
    assert (
        StockPerformance(3, 3, 2, 4.21).describe()
        == "已平倉勝率 66.7%（2/3）｜累計淨報酬 +4.21%"
    )


# --- StockAnalysis --------------------------------------------------------------

def _signals(*items: tuple[int, str]) -> tuple[StockSignal, ...]:
    return tuple(StockSignal(D(2026, 10, day), signal, 100.0, ()) for day, signal in items)


def test_runs_group_consecutive_same_direction_signals() -> None:
    analysis_ = StockAnalysis(
        "2330", "TSMC",
        _signals((1, "BUY"), (2, "BUY"), (5, "SELL"), (6, "BUY"), (7, "SELL"), (8, "SELL")),
        (),
    )

    assert [[s.signal_date.day for s in run] for run in analysis_.runs()] == [
        [1, 2], [5], [6], [7, 8],
    ]
    assert StockAnalysis("2330", "TSMC", (), ()).runs() == []


def test_stock_analyses_capture_strategies_and_trades() -> None:
    report = _report(
        [
            ("2330", "TSMC", "Evaluation", ["buy", "--", "sell", "--"]),
            (None, None, "Close", [100, 105, 110, 108]),
            (None, None, "Bottom Rebound", ["buy", "--", "--", "--"]),
            (None, None, "Top Pullback", ["--", "--", "sell", "--"]),
            (None, None, "MACD Short Swing", ["buy", "--", "sell", "--"]),
        ],
        DATES,
    )

    (stock,) = trade_report.stock_analyses_from_report(report, "測試")

    assert stock.code == "2330"
    assert [(s.signal, s.close_price, s.strategies) for s in stock.signals] == [
        ("BUY", 100.0, ("Bottom Rebound", "MACD Short Swing")),
        ("SELL", 110.0, ("Top Pullback", "MACD Short Swing")),
    ]
    assert [(t.status, t.entry_price, t.end_price) for t in stock.trades] == [
        ("已平倉", 100.0, 110.0)
    ]


def test_stock_analyses_strict_mode_rejects_signal_without_close() -> None:
    report = _report(
        [("2330", "TSMC", "Evaluation", ["buy", "sell", "--", "--"]),
         (None, None, "Close", [100, None, 110, 111])],
        DATES,
    )

    with pytest.raises(ValueError, match="2026-10-06 有賣出訊號，但沒有有效收盤價"):
        trade_report.stock_analyses_from_report(report, "測試")
    (lenient,) = trade_report.stock_analyses_from_report(report, "測試", strict=False)
    assert [s.signal for s in lenient.signals] == ["BUY"]
    assert lenient.trades[0].status == "持倉中"


def test_stock_without_any_close_has_no_trades() -> None:
    report = _report(
        [("2330", "TSMC", "Evaluation", ["--"] * 4), (None, None, "Close", [None] * 4)],
        DATES,
    )

    (stock,) = trade_report.stock_analyses_from_report(report, "測試")

    assert stock.signals == () and stock.trades == ()


# --- Report sheets --------------------------------------------------------------

def _two_stock_analyses() -> list[StockAnalysis]:
    report = _report(
        [
            ("2330", "TSMC", "Evaluation", ["buy", "buy", "sell", "--"]),
            (None, None, "Close", [100, 110, 120, 118]),
            (None, None, "Bottom Rebound", ["buy", "buy", "--", "--"]),
            (None, None, "Top Pullback", ["--", "--", "sell", "--"]),
            ("2317", "Hon Hai", "Evaluation", ["--", "--", "--", "--"]),
            (None, None, "Close", [50, 51, 52, 53]),
            (None, None, "Bottom Rebound", ["--"] * 4),
            (None, None, "Top Pullback", ["--"] * 4),
        ],
        DATES,
    )
    return trade_report.stock_analyses_from_report(report, "測試")


def test_report_sheets_without_us_market() -> None:
    sheets = trade_report.build_report_sheets(_two_stock_analyses())

    assert set(sheets) == {"訊號明細", "交易績效", "個股績效"}
    details = sheets["訊號明細"]
    assert details.columns.tolist() == trade_report.SIGNAL_DETAIL_COLUMNS
    assert details[["股票代號", "日期", "訊號", "收盤價", "判斷策略"]].values.tolist() == [
        ["2330", "2026-10-05", "BUY", 100.0, "Bottom Rebound"],
        ["2330", "2026-10-06", "BUY", 110.0, "Bottom Rebound"],
        ["2330", "2026-10-07", "SELL", 120.0, "Top Pullback"],
    ]
    net = (120 * (1 - 0.001425 - 0.003)) / (105 * 1.001425) * 100 - 100
    assert details["平倉淨報酬(%)"].isna().tolist() == [True, True, False]
    assert details.loc[2, "平倉淨報酬(%)"] == pytest.approx(round(net, 2))

    (trade,) = sheets["交易績效"].to_dict(orient="records")
    assert trade == {
        "股票代號": "2330", "股票名稱": "TSMC", "狀態": "已平倉",
        "首次進場日": "2026-10-05", "BUY 次數": 2, "平均進場價": 105.0,
        "出場／標記日": "2026-10-07", "出場價": 120.0, "出場訊號日": "2026-10-07",
        "持有交易日": 3,
        "毛報酬(%)": round((120 / 105 - 1) * 100, 2), "淨報酬(%)": round(net, 2),
    }
    (stock,) = sheets["個股績效"].to_dict(orient="records")
    assert stock == {
        "股票代號": "2330", "股票名稱": "TSMC", "交易筆數": 1, "已平倉筆數": 1,
        "獲利筆數": 1, "已平倉勝率(%)": 100.0, "累計淨報酬(%)": round(net, 2),
    }


def test_report_sheets_include_us_market_per_signal_and_report_date() -> None:
    history = UsMarketHistory(
        {
            "^GSPC": [(D(2026, 10, 1), 100.0), (D(2026, 10, 2), 102.0), (D(2026, 10, 5), 101.0)],
            "^SOX": [(D(2026, 10, 1), 200.0), (D(2026, 10, 2), 190.0), (D(2026, 10, 5), 199.5)],
        }
    )
    moves = history.moves_before(D(2026, 10, 8))

    sheets = trade_report.build_report_sheets(_two_stock_analyses(), moves, history)

    details = sheets["訊號明細"]
    assert details.columns.tolist() == (
        trade_report.SIGNAL_DETAIL_COLUMNS + trade_report.US_MARKET_DETAIL_COLUMNS
    )
    first = details.iloc[0]
    assert first["美股交易日"] == "2026-10-02"
    assert first["前一交易日美股"] == "美股 2026-10-02：S&P +2.00%、費半 -5.00%"
    assert first["S&P 500(%)"] == 2.0 and first["費城半導體(%)"] == -5.0
    assert pd.isna(first["道瓊工業(%)"])
    assert details.iloc[1]["美股交易日"] == "2026-10-05"
    assert sheets["前一交易日美股"].to_dict(orient="records") == [
        {"指數": "S&P 500", "代號": "^GSPC", "美股交易日": "2026-10-05",
         "收盤": 101.0, "漲跌": -1.0, "漲跌幅(%)": -0.98},
        {"指數": "費城半導體", "代號": "^SOX", "美股交易日": "2026-10-05",
         "收盤": 199.5, "漲跌": 9.5, "漲跌幅(%)": 5.0},
    ]


def test_report_sheets_keep_headers_when_empty() -> None:
    sheets = trade_report.build_report_sheets([], [], UsMarketHistory({}))

    assert sheets["訊號明細"].empty
    assert sheets["訊號明細"].columns.tolist()[-len(US_INDICES):] == [
        f"{name}(%)" for _, name in US_INDICES
    ]
    assert sheets["交易績效"].columns.tolist() == trade_report.TRADE_COLUMNS
    assert sheets["前一交易日美股"].columns.tolist() == trade_report.US_MARKET_COLUMNS


# --- Workbook round trip -----------------------------------------------------------

def _run_analysis(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    columns = ["code", "name", "2026-10-05", "2026-10-06", "2026-10-07"]
    frame = lambda *values: pd.DataFrame([["2330", "TSMC", *values]], columns=columns)  # noqa: E731
    history = UsMarketHistory(
        {"^GSPC": [(D(2026, 9, 30), 100.0), (D(2026, 10, 1), 101.0),
                   (D(2026, 10, 2), 103.02), (D(2026, 10, 5), 102.0),
                   (D(2026, 10, 6), 104.04)]}
    )
    analysis.run_analyze(
        "2026-10-07",
        analysis.AnalysisFrames(
            long_rsi=frame(75, 76, 72),
            bias=frame(1.0, 0.5, 0.2),
            close=frame(100, 101, 102),
        ),
        enabled_trackers=["Top Pullback"],
        context=analysis.ReportContext(
            us_market_moves=history.moves_before(D(2026, 10, 7)),
            us_market_history=history,
        ),
    )
    return tmp_path / "output" / "2026-10-07_analyze_result.xlsx"


def test_run_analyze_saves_signal_chart_sheets_in_workbook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workbook = _run_analysis(tmp_path, monkeypatch)

    with pd.ExcelFile(workbook) as excel:
        assert excel.sheet_names == [
            "Analyze Result", "訊號明細", "交易績效", "個股績效", "前一交易日美股",
            "回測設定", "資金配置設定",
        ]
        details = pd.read_excel(excel, sheet_name="訊號明細", dtype={"股票代號": str})
    assert details[["股票代號", "日期", "訊號", "判斷策略"]].values.tolist() == [
        ["2330", "2026-10-06", "SELL", "Top Pullback"],
        ["2330", "2026-10-07", "SELL", "Top Pullback"],
    ]
    assert details["前一交易日美股"].tolist() == [
        "美股 2026-10-05：S&P -0.99%",
        "美股 2026-10-06：S&P +2.00%",
    ]


def test_load_trade_history_adds_strategies_us_market_and_performance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workbook = _run_analysis(tmp_path, monkeypatch)

    history = trade_report.load_trade_history(workbook)

    assert [(s.signal_date, s.strategies, s.us_market) for s in history.signals] == [
        ("2026-10-07", "Top Pullback", "美股 2026-10-06：S&P +2.00%"),
        ("2026-10-06", "Top Pullback", "美股 2026-10-05：S&P -0.99%"),
    ]
    assert history.performance == {"2330": StockPerformance(0, 0, 0, 0.0)}


def test_old_workbook_without_signal_details_has_blank_us_market(tmp_path: Path) -> None:
    workbook = tmp_path / "old.xlsx"
    _report(
        [("2330", "TSMC", "Evaluation", ["buy", "--", "--", "--"]),
         (None, None, "Close", [100, 101, 102, 103]),
         (None, None, "Bottom Rebound", ["buy", "--", "--", "--"])],
        DATES,
    ).to_excel(workbook, sheet_name="Analyze Result", index=False)

    (signal,) = trade_report.load_trade_history(workbook).signals

    assert (signal.strategies, signal.us_market) == ("Bottom Rebound", "")


def test_report_sheets_match_html_trade_statistics(tmp_path: Path) -> None:
    analyses = _two_stock_analyses()
    results = _report(
        [
            ("2330", "TSMC", "Evaluation", ["buy", "buy", "sell", "--"]),
            ("2330", "TSMC", "Close", [100, 110, 120, 118]),
        ],
        DATES,
    ).set_index(["Code", "Name", "Description"])
    html = signal_report.generate_signal_html_report(results, tmp_path / "c.html").read_text(
        encoding="utf-8"
    )

    stats = trade_report.build_report_sheets(analyses)["個股績效"].iloc[0]
    assert f"交易 {stats['交易筆數']} 筆｜已平倉勝率 100.0%（1/1）" in html
    assert f"{stats['累計淨報酬(%)']:+.2f}%" in html


def test_us_market_move_type_is_shared() -> None:
    # The sheets accept the same move objects the HTML report uses.
    move = UsMarketMove("^GSPC", "S&P 500", D(2026, 10, 2), 102.0, 100.0)
    sheet = trade_report.build_report_sheets([], [move])["前一交易日美股"]
    assert sheet.iloc[0]["漲跌幅(%)"] == 2.0
