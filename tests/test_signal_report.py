import datetime
from pathlib import Path

import pandas as pd
import pytest

from src import backtest as backtest_module
from src import signal_report
from src.models import TradeSignal, TradeSummary
from src.suggestion_history import SuggestionTracking
from src.suggestions import BuySuggestion, SellSuggestion, TradeSuggestions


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

    trades = signal_report.summarize_analyze_report(report_path)

    assert trades == [
        TradeSummary(
            code="2330",
            name="TSMC",
            status="持倉中",
            entry_date="2026-10-09",
            # Still holding: BUYs on 10-09, 10-13 and 10-14 are averaged.
            entry_price=pytest.approx((129.5 + 130 + 131) / 3),
            end_date="2026-10-14",
            end_price=131.0,
            return_percent=pytest.approx((131 / ((129.5 + 130 + 131) / 3) - 1) * 100),
            holding_sessions=4,
            buy_count=3,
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

    trades = signal_report.summarize_analyze_report(report_path)

    assert trades == [
        TradeSummary(
            code="2330",
            name="TSMC",
            status="已平倉",
            entry_date="2026-10-12",
            # BUYs at 100 and 104 average to 102 before the SELL at 110.
            entry_price=102,
            end_date="2026-10-14",
            end_price=110,
            return_percent=pytest.approx((110 / 102 - 1) * 100),
            holding_sessions=3,
            buy_count=2,
            exit_signal_date="2026-10-14",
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

    assert signal_report.summarize_analyze_report(report_path) == [
        TradeSummary(
            code="2330",
            name="TSMC",
            status="已平倉",
            entry_date="2026-10-09",
            entry_price=100,
            end_date="2026-10-12",
            end_price=110,
            return_percent=pytest.approx(10.0),
            holding_sessions=2,
            exit_signal_date="2026-10-12",
        ),
        TradeSummary(
            code="2330",
            name="TSMC",
            status="已平倉",
            entry_date="2026-10-13",
            entry_price=120,
            end_date="2026-10-14",
            end_price=132,
            return_percent=pytest.approx(10.0),
            holding_sessions=2,
            exit_signal_date="2026-10-14",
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

    assert signal_report.summarize_analyze_report(report_path) == [
        TradeSummary(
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

    trade = signal_report.summarize_analyze_report(report_path)[0]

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

    trade = signal_report.summarize_analyze_report(report_path)[0]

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
        signal_report.summarize_analyze_report(report_path)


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

    assert signal_report.summarize_analyze_report(report_path) == []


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

    assert signal_report.summarize_analyze_signals(report_path) == [
        TradeSignal(
            "2330", "TSMC", "BUY", "2026-10-12", 120,
            pytest.approx((120 - 120) / 120 * 100),
        ),
        TradeSignal(
            "2330", "TSMC", "BUY", "2026-10-08", 110,
            pytest.approx((120 - 110) / 120 * 100),
        ),
        TradeSignal(
            "2330", "TSMC", "BUY", "2026-10-07", 100,
            pytest.approx((120 - 100) / 120 * 100),
        ),
        TradeSignal(
            "2317", "Hon Hai", "SELL", "2026-10-12", 220, 0,
        ),
        TradeSignal(
            "2317", "Hon Hai", "SELL", "2026-10-08", 210,
            pytest.approx((220 - 210) / 220 * 100),
        ),
        TradeSignal(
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

    created: list[tuple[TradeSignal, object]] = []

    def create_stock_table(
        _parent: FakeContent,
        signal: TradeSignal,
        performance: object = None,
    ) -> FakeTreeview:
        created.append((signal, performance))
        return FakeTreeview()

    monkeypatch.setattr(
        StockAnalyzerGUI,
        "_create_stock_history_table",
        staticmethod(create_stock_table),
    )
    closed_history = FakePanel()
    open_history = FakePanel()
    signals = [
        TradeSignal(
            "2330", "TSMC", "BUY", "2026-10-15", 100, 15,
            strategies="Bottom Rebound", us_market="美股 2026-10-14：S&P +1.00%",
        ),
        TradeSignal("2330", "TSMC", "BUY", "2026-10-13", 110, 5),
        TradeSignal("2317", "Hon Hai", "SELL", "2026-10-15", 200, -5),
        TradeSignal("2317", "Hon Hai", "SELL", "2026-10-14", 210, 0),
    ]

    tsmc_performance = object()
    StockAnalyzerGUI._populate_trade_history(
        closed_history, open_history, signals, {"2330": tsmc_performance}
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
    tsmc_rows = closed_history.tables[("2330", "TSMC")].rows
    assert tsmc_rows[0][4:] == ("Bottom Rebound", "美股 2026-10-14：S&P +1.00%")
    assert tsmc_rows[1][4:] == ("—", "—")
    assert [performance for _, performance in created] == [tsmc_performance, None]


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
    output_file = tmp_path / "analysis_report.html"

    generated_file = signal_report.generate_signal_html_report(results, output_file)

    content = generated_file.read_text(encoding="utf-8")
    assert generated_file == output_file
    assert "<svg" in content
    assert "BUY" in content
    assert "SELL" in content
    assert content.count('class="y-axis-label"') == 5
    assert ">94.6</text>" in content
    assert "2330 | TSMC" in content
    assert "2317 | Hon Hai" not in content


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

    assert signal_report.summarize_analyze_report(report_path) == []


def test_summarize_analyze_report_rejects_unexpected_format(
    tmp_path: Path,
) -> None:
    report_path = tmp_path / "invalid_analyze_result.xlsx"
    with pd.ExcelWriter(report_path, engine="openpyxl") as writer:
        pd.DataFrame({"Wrong": [1]}).to_excel(
            writer, sheet_name="Analyze Result", index=False
        )

    with pytest.raises(ValueError, match="缺少必要欄位"):
        signal_report.summarize_analyze_report(report_path)


def test_summarize_analyze_signals_restores_leading_zero_stock_codes(
    tmp_path: Path,
) -> None:
    report_path = tmp_path / "numeric_code.xlsx"
    pd.DataFrame(
        [[50, "ETF", "Evaluation", "buy"], [None, None, "Close", 150]],
        columns=["Code", "Name", "Description", "20261012"],
    ).to_excel(report_path, sheet_name="Analyze Result", index=False)

    signals = signal_report.summarize_analyze_signals(report_path)

    assert [signal.code for signal in signals] == ["0050"]
    assert signal_report.summarize_analyze_report(report_path)[0].code == "0050"


def test_summarize_analyze_signals_rejects_duplicate_dates(tmp_path: Path) -> None:
    report_path = tmp_path / "duplicate.xlsx"
    pd.DataFrame(
        [["2330", "TSMC", "Evaluation", "buy", "buy"], [None, None, "Close", 1, 1]],
        columns=["Code", "Name", "Description", "20261012", "2026-10-12"],
    ).to_excel(report_path, sheet_name="Analyze Result", index=False)

    with pytest.raises(ValueError, match="無法整理訊號"):
        signal_report.summarize_analyze_signals(report_path)
    with pytest.raises(ValueError, match="無法配對交易"):
        signal_report.summarize_analyze_report(report_path)


def test_generate_signal_html_report_escapes_stock_names(tmp_path: Path) -> None:
    results = pd.DataFrame(
        [["buy"], [100]],
        columns=["2026-10-12"],
        index=pd.MultiIndex.from_tuples(
            [("2330", "<b>TSMC</b>", "Evaluation"), ("2330", "<b>TSMC</b>", "Close")],
            names=["Code", "Name", "Description"],
        ),
    )

    path = signal_report.generate_signal_html_report(results, tmp_path / "chart.html")

    content = path.read_text(encoding="utf-8")
    assert "&lt;b&gt;TSMC&lt;/b&gt;" in content
    assert "<b>TSMC</b>" not in content


def _strategy_results(rows: list[tuple[str, list[object]]]) -> pd.DataFrame:
    return pd.DataFrame(
        [values for _, values in rows],
        columns=["2026-10-12", "2026-10-13"],
        index=pd.MultiIndex.from_tuples(
            [("2330", "TSMC", description) for description, _ in rows],
            names=["Code", "Name", "Description"],
        ),
    )


def _signal_table_rows(content: str) -> list[str]:
    body = content.split('<table class="signals">', 1)[1].split("<tbody>", 1)[1]
    return body.split("</tbody>", 1)[0].split("</tr>")[:-1]


def test_signal_html_report_lists_strategies_behind_each_signal(tmp_path: Path) -> None:
    results = _strategy_results(
        [
            ("Evaluation", ["buy", "sell"]),
            ("Close", [100, 95]),
            ("Bottom Rebound", ["buy", "buy"]),
            ("Drawdown Refill", ["buy", "--"]),
            ("MACD Short Swing", ["--", "sell"]),
        ]
    )

    path = signal_report.generate_signal_html_report(results, tmp_path / "chart.html")

    content = path.read_text(encoding="utf-8")
    buy_row, sell_row = _signal_table_rows(content)
    assert "2026-10-12" in buy_row
    assert "<td>Bottom Rebound、Drawdown Refill</td>" in buy_row
    # A MACD exit overrides Bottom Rebound's buy vote; only MACD is credited.
    assert "<td>MACD Short Swing</td>" in sell_row
    assert (
        "<title>2026-10-12 BUY｜收盤 100｜策略：Bottom Rebound、Drawdown Refill</title>"
        in content
    )
    net = (95 * (1 - 0.001425 - 0.003)) / (100 * (1 + 0.001425)) * 100 - 100
    assert (
        f"<title>2026-10-13 SELL｜收盤 95｜淨報酬 {net:+.2f}%｜策略：MACD Short Swing</title>"
        in content
    )


def test_signal_html_report_shows_dash_without_matching_strategy(tmp_path: Path) -> None:
    results = _strategy_results(
        [("Evaluation", ["buy", "--"]), ("Close", [100, 101])]
    )

    path = signal_report.generate_signal_html_report(results, tmp_path / "chart.html")

    (row,) = _signal_table_rows(path.read_text(encoding="utf-8"))
    assert row.endswith("<td>—</td>")


def test_signal_html_report_escapes_strategy_names(tmp_path: Path) -> None:
    results = _strategy_results(
        [
            ("Evaluation", ["buy", "--"]),
            ("Close", [100, 101]),
            ("<script>x</script>", ["buy", "--"]),
        ]
    )

    path = signal_report.generate_signal_html_report(results, tmp_path / "chart.html")

    content = path.read_text(encoding="utf-8")
    assert "<script>" not in content
    assert "&lt;script&gt;x&lt;/script&gt;" in content


# --- Profit calculation -----------------------------------------------------

FEE = 0.001425


def _trade(
    code: str = "2330",
    entry_price: float = 100,
    end_price: float = 110,
    status: str = "已平倉",
) -> TradeSummary:
    return TradeSummary(
        code=code,
        name="Stock",
        status=status,
        entry_date="2026-10-12",
        entry_price=entry_price,
        end_date="2026-10-13",
        end_price=end_price,
        return_percent=(end_price / entry_price - 1) * 100,
        holding_sessions=2,
    )


@pytest.mark.parametrize(
    ("code", "expected"),
    [("2330", 0.003), ("1101", 0.003), ("0050", 0.001), ("00878", 0.001), ("006208", 0.001)],
)
def test_transaction_tax_rate_uses_etf_rate_for_00_codes(code: str, expected: float) -> None:
    assert backtest_module.transaction_tax_rate(code) == expected


@pytest.mark.parametrize(
    ("code", "tax"),
    [("2330", 0.003), ("0050", 0.001)],
)
def test_net_return_deducts_both_broker_fees_and_sale_tax(code: str, tax: float) -> None:
    trade = _trade(code=code, entry_price=100, end_price=110)

    expected = (110 * (1 - FEE - tax)) / (100 * (1 + FEE)) * 100 - 100

    assert backtest_module.net_return_percent(trade) == pytest.approx(expected)
    assert backtest_module.net_return_percent(trade) < trade.return_percent


def test_net_return_of_flat_trade_is_the_round_trip_cost() -> None:
    trade = _trade(entry_price=100, end_price=100)

    # Buying and selling at the same price loses roughly 0.585% to costs.
    assert backtest_module.net_return_percent(trade) == pytest.approx(
        ((1 - FEE - 0.003) / (1 + FEE) - 1) * 100
    )
    assert backtest_module.net_return_percent(trade) == pytest.approx(-0.584, abs=1e-3)


def test_net_return_applies_selling_costs_to_open_positions() -> None:
    closed = _trade(status="已平倉")
    open_trade = _trade(status="持倉中")

    assert backtest_module.net_return_percent(open_trade) == pytest.approx(
        backtest_module.net_return_percent(closed)
    )


@pytest.mark.parametrize(
    ("returns", "expected"),
    [([], 0.0), ([10.0], 10.0), ([10.0, -10.0], -1.0), ([50.0, 50.0], 125.0)],
)
def test_compounded_return_chains_trades(returns: list[float], expected: float) -> None:
    assert backtest_module.compounded_return_percent(returns) == pytest.approx(expected)


def test_pair_long_trades_averages_buys_before_sell_and_ignores_flat_sells() -> None:
    dates = [datetime.date(2026, 10, day) for day in (5, 6, 7, 8, 9, 12)]
    events = [
        (dates[0], 90.0, "SELL"),   # flat: ignored, no short
        (dates[1], 100.0, "BUY"),   # opens
        (dates[2], 95.0, "BUY"),    # adds equal shares: average entry 97.5
        (dates[3], 110.0, "SELL"),  # closes
        (dates[4], 105.0, "BUY"),   # opens, still open at the end
    ]

    trades = backtest_module._pair_long_trades(
        "2330", "TSMC", events, dates, (dates[5], 120.0)
    )

    assert [
        (
            t.status, t.entry_date, t.entry_price, t.buy_count,
            t.end_date, t.end_price, t.holding_sessions,
        )
        for t in trades
    ] == [
        ("已平倉", "2026-10-06", 97.5, 2, "2026-10-08", 110.0, 3),
        ("持倉中", "2026-10-09", 105.0, 1, "2026-10-12", 120.0, 2),
    ]
    assert trades[0].return_percent == pytest.approx((110 / 97.5 - 1) * 100)


def _profit_results(
    evaluations: list[str],
    closes: list[float],
    code: str = "2330",
    name: str = "TSMC",
) -> pd.DataFrame:
    columns = [f"2026-10-{day:02d}" for day in range(5, 5 + len(evaluations))]
    return pd.DataFrame(
        [evaluations, closes],
        columns=columns,
        index=pd.MultiIndex.from_tuples(
            [(code, name, "Evaluation"), (code, name, "Close")],
            names=["Code", "Name", "Description"],
        ),
    )


def _write_report(tmp_path: Path, results: pd.DataFrame) -> str:
    return signal_report.generate_signal_html_report(
        results, tmp_path / "chart.html"
    ).read_text(encoding="utf-8")


def _section(content: str, heading: str) -> str:
    return content.split(f"<h2>{heading}</h2>", 1)[1].split("</section>", 1)[0]


def test_signal_html_report_labels_closing_sell_with_net_return(tmp_path: Path) -> None:
    content = _write_report(
        tmp_path, _profit_results(["buy", "--", "sell"], [100, 105, 110])
    )
    net = backtest_module.net_return_percent(_trade(entry_price=100, end_price=110))

    assert f">SELL {net:+.1f}%</text>" in content
    assert f"｜淨報酬 {net:+.2f}%｜" in content


def test_signal_html_report_keeps_plain_label_for_unmatched_sell(tmp_path: Path) -> None:
    content = _write_report(tmp_path, _profit_results(["sell", "--"], [100, 101]))

    assert ">SELL</text>" in content
    assert "淨報酬 " not in content.split("<h2>2330 | TSMC</h2>", 1)[1].split("<table")[0]
    assert "沒有完整的買進交易" in content


def test_signal_html_report_shows_trade_table_and_stock_summary(tmp_path: Path) -> None:
    # Win 100 -> 110, then a still-open position 120 -> 114 (unrealized loss).
    content = _write_report(
        tmp_path,
        _profit_results(["buy", "sell", "buy", "--"], [100, 110, 120, 114]),
    )
    first = backtest_module.net_return_percent(_trade(entry_price=100, end_price=110))
    second = backtest_module.net_return_percent(
        _trade(entry_price=120, end_price=114, status="持倉中")
    )
    stock = _section(content, "2330 | TSMC")

    assert "交易 2 筆｜已平倉勝率 100.0%（1/1）" in stock
    assert (
        f"累計淨報酬（複利）{signal_report._percent_html(backtest_module.compounded_return_percent([first, second]))}"
        in stock
    )
    trade_rows = stock.split("<th class=\"num\">淨報酬</th></tr></thead><tbody>", 1)[1]
    closed_row, open_row = trade_rows.split("</tbody>", 1)[0].split("</tr>")[:2]
    assert "<td>2026-10-05</td>" in closed_row and "<td>2026-10-06</td>" in closed_row
    assert "<td>已平倉</td>" in closed_row
    assert '<span class="gain">+10.00%</span>' in closed_row
    assert f'<span class="gain">{first:+.2f}%</span>' in closed_row
    assert "<td>持倉中（未實現）</td>" in open_row
    assert "<td>2026-10-08</td>" in open_row
    assert f'<span class="loss">{second:+.2f}%</span>' in open_row


def test_signal_html_report_overall_summary_aggregates_all_stocks(tmp_path: Path) -> None:
    results = pd.concat(
        [
            _profit_results(["buy", "sell", "--"], [100, 110, 111], "2330", "TSMC"),
            _profit_results(["buy", "sell", "buy"], [50, 45, 46], "0050", "ETF"),
            _profit_results(["--", "--", "--"], [10, 11, 12], "1101", "Cement"),
        ]
    )
    content = _write_report(tmp_path, results)
    returns = [
        backtest_module.net_return_percent(_trade("2330", 100, 110)),
        backtest_module.net_return_percent(_trade("0050", 50, 45)),
        backtest_module.net_return_percent(_trade("0050", 46, 46, "持倉中")),
    ]
    overall = _section(content, "整體績效")

    assert content.index("<h2>整體績效</h2>") < content.index("<h2>2330 | TSMC</h2>")
    assert "2 檔股票、3 筆交易（已平倉 2、持倉中 1）" in overall
    assert "已平倉勝率 50.0%（1/2）" in overall
    assert (
        f"平均每筆淨報酬 {signal_report._percent_html(sum(returns) / 3)}" in overall
    )
    assert "ETF 0.1%" in overall and "股票 0.3%" in overall


def test_signal_html_report_win_rate_counts_net_not_gross_return(tmp_path: Path) -> None:
    # +0.3% gross is a loss after ~0.585% round-trip costs.
    content = _write_report(tmp_path, _profit_results(["buy", "sell"], [100, 100.3]))

    assert "已平倉勝率 0.0%（0/1）" in _section(content, "整體績效")


def test_signal_html_report_without_signals_has_no_performance_section(
    tmp_path: Path,
) -> None:
    content = _write_report(tmp_path, _profit_results(["--", "--"], [100, 101]))

    assert "整體績效" not in content
    assert "此分析結果沒有買入或賣出訊號" in content


def test_signal_html_report_matches_excel_trade_summary(tmp_path: Path) -> None:
    results = _profit_results(["buy", "buy", "sell", "--", "buy"], [100, 98, 104, 103, 101])
    content = _write_report(tmp_path, results)
    report_path = tmp_path / "analyze.xlsx"
    results.reset_index().to_excel(report_path, sheet_name="Analyze Result", index=False)

    summaries = signal_report.summarize_analyze_report(report_path)

    stock = _section(content, "2330 | TSMC")
    for trade in summaries:
        assert f"<td>{trade.entry_date}</td>" in stock
        assert f"{backtest_module.net_return_percent(trade):+.2f}%" in stock
    assert [trade.status for trade in summaries] == ["已平倉", "持倉中"]


def test_pair_long_trades_averages_each_batch_separately() -> None:
    dates = [datetime.date(2026, 10, day) for day in (5, 6, 7, 8, 9, 12, 13)]
    events = [
        (dates[0], 100.0, "BUY"),
        (dates[1], 110.0, "BUY"),
        (dates[2], 120.0, "SELL"),   # closes batch 1 at avg 105
        (dates[3], 90.0, "BUY"),
        (dates[4], 80.0, "BUY"),
        (dates[5], 70.0, "BUY"),
        (dates[6], 88.0, "SELL"),    # closes batch 2 at avg 80
    ]

    trades = backtest_module._pair_long_trades(
        "2330", "TSMC", events, dates, (dates[6], 88.0)
    )

    assert [(t.entry_date, t.entry_price, t.buy_count, t.end_price) for t in trades] == [
        ("2026-10-05", 105.0, 2, 120.0),
        ("2026-10-08", 80.0, 3, 88.0),
    ]
    assert [t.holding_sessions for t in trades] == [3, 4]
    assert trades[1].return_percent == pytest.approx(10.0)


def test_pair_long_trades_closes_on_first_sell_of_a_sell_streak() -> None:
    dates = [datetime.date(2026, 10, day) for day in (5, 6, 7, 8)]
    events = [
        (dates[0], 100.0, "BUY"),
        (dates[1], 104.0, "BUY"),
        (dates[2], 110.0, "SELL"),   # first SELL after the BUYs: exit here
        (dates[3], 120.0, "SELL"),   # already flat: ignored
    ]

    (trade,) = backtest_module._pair_long_trades(
        "2330", "TSMC", events, dates, (dates[3], 120.0)
    )

    assert (trade.status, trade.entry_price, trade.end_date, trade.end_price) == (
        "已平倉", 102.0, "2026-10-07", 110.0,
    )


def test_pair_long_trades_marks_open_averaged_position_at_latest_close() -> None:
    dates = [datetime.date(2026, 10, day) for day in (5, 6, 7)]
    events = [(dates[0], 100.0, "BUY"), (dates[1], 90.0, "BUY")]

    (trade,) = backtest_module._pair_long_trades(
        "2330", "TSMC", events, dates, (dates[2], 99.75)
    )

    assert (trade.status, trade.entry_price, trade.buy_count, trade.end_price) == (
        "持倉中", 95.0, 2, 99.75,
    )
    assert trade.return_percent == pytest.approx(5.0)
    assert trade.holding_sessions == 3


def test_net_return_uses_average_entry_price() -> None:
    averaged = backtest_module._pair_long_trades(
        "2330",
        "TSMC",
        [
            (datetime.date(2026, 10, 5), 100.0, "BUY"),
            (datetime.date(2026, 10, 6), 110.0, "BUY"),
            (datetime.date(2026, 10, 7), 115.5, "SELL"),
        ],
        [datetime.date(2026, 10, day) for day in (5, 6, 7)],
        (datetime.date(2026, 10, 7), 115.5),
    )[0]

    assert backtest_module.net_return_percent(averaged) == pytest.approx(
        (115.5 * (1 - FEE - 0.003)) / (105 * (1 + FEE)) * 100 - 100
    )


def test_signal_html_report_uses_average_entry_for_exit_label_and_table(
    tmp_path: Path,
) -> None:
    content = _write_report(
        tmp_path, _profit_results(["buy", "buy", "--", "sell"], [100, 110, 108, 115.5])
    )
    net = backtest_module.net_return_percent(
        _trade(entry_price=105, end_price=115.5)
    )
    stock = _section(content, "2330 | TSMC")
    trade_row = stock.split("<th class=\"num\">淨報酬</th></tr></thead><tbody>", 1)[1]

    assert f">SELL {net:+.1f}%</text>" in content
    assert "<th>首次進場日</th><th class=\"num\">BUY 次數</th>" in stock
    assert trade_row.startswith(
        '<tr><td>2026-10-05</td><td class="num">2</td><td class="num">105.00</td>'
    )
    assert '<span class="gain">+10.00%</span>' in trade_row
    assert "進場價為這些 BUY 收盤價的平均" in _section(content, "整體績效")



# --- Previous US session section -------------------------------------------

def _us_moves() -> list:
    from src.us_market import UsMarketMove

    session = datetime.date(2026, 10, 28)
    return [
        UsMarketMove("^GSPC", "S&P 500", session, 7743.98, 7722.60),
        UsMarketMove("^SOX", "費城半導體", session, 11000.0, 11200.0),
    ]


def test_signal_html_report_shows_previous_us_session(tmp_path: Path) -> None:
    content = signal_report.generate_signal_html_report(
        _profit_results(["buy", "--"], [100, 101]),
        tmp_path / "chart.html",
        us_market_moves=_us_moves(),
    ).read_text(encoding="utf-8")
    section = _section(content, "前一交易日美股")

    assert content.index("<h2>前一交易日美股</h2>") < content.index("<h2>整體績效</h2>")
    assert "美股 2026-10-28：S&amp;P 500 上漲 0.28%" in section
    sp500, sox = section.split("<tbody>", 1)[1].split("</tr>")[:2]
    assert "<td>S&amp;P 500</td><td>2026-10-28</td>" in sp500
    assert '<td class="num">7,743.98</td><td class="num">+21.38</td>' in sp500
    assert '<span class="gain">+0.28%</span>' in sp500
    assert '<span class="loss">-1.79%</span>' in sox


def test_signal_html_report_notes_unavailable_us_market(tmp_path: Path) -> None:
    content = signal_report.generate_signal_html_report(
        _profit_results(["--", "--"], [100, 101]),
        tmp_path / "chart.html",
        us_market_moves=[],
    ).read_text(encoding="utf-8")

    assert "無法取得前一交易日美股資料" in _section(content, "前一交易日美股")
    assert "此分析結果沒有買入或賣出訊號" in content


def test_signal_html_report_omits_us_market_by_default(tmp_path: Path) -> None:
    content = _write_report(tmp_path, _profit_results(["buy", "--"], [100, 101]))

    assert "前一交易日美股" not in content


def _history() -> object:
    from src.us_market import UsMarketHistory

    return UsMarketHistory(
        {
            "^GSPC": [
                (datetime.date(2026, 10, 1), 100.0),
                (datetime.date(2026, 10, 2), 102.0),   # Fri: +2%
                (datetime.date(2026, 10, 5), 101.0),   # Mon: -0.98%
            ],
            "^SOX": [
                (datetime.date(2026, 10, 1), 200.0),
                (datetime.date(2026, 10, 2), 190.0),   # Fri: -5%
                (datetime.date(2026, 10, 5), 199.5),   # Mon: +5%
            ],
        }
    )


def test_each_signal_shows_us_session_before_its_own_date(tmp_path: Path) -> None:
    # Signals on Mon 10-05 (-> US Fri 10-02) and Tue 10-06 (-> US Mon 10-05).
    content = signal_report.generate_signal_html_report(
        _profit_results(["buy", "sell"], [100, 103]),
        tmp_path / "chart.html",
        us_market_history=_history(),
    ).read_text(encoding="utf-8")
    buy_row, sell_row = _signal_table_rows(content)

    assert "<title>2026-10-05 BUY｜收盤 100｜策略：—\n美股 2026-10-02：S&amp;P +2.00%、費半 -5.00%</title>" in content
    assert "\n美股 2026-10-05：S&amp;P -0.98%、費半 +5.00%</title>" in content
    assert buy_row.endswith(
        '<td class="us-market">10/2　S&amp;P <span class="gain">+2.00%</span> '
        '費半 <span class="loss">-5.00%</span></td>'
    )
    assert '<td class="us-market">10/5　S&amp;P <span class="loss">-0.98%</span>' in sell_row
    assert "<th>判斷策略</th><th>前一交易日美股</th></tr>" in content


def test_signal_us_cell_shows_dash_without_prior_us_data(tmp_path: Path) -> None:
    from src.us_market import UsMarketHistory

    content = signal_report.generate_signal_html_report(
        _profit_results(["buy", "--"], [100, 101]),
        tmp_path / "chart.html",
        us_market_history=UsMarketHistory({}),
    ).read_text(encoding="utf-8")

    (row,) = _signal_table_rows(content)
    assert row.endswith('<td class="us-market">—</td>')
    assert "\n前一交易日美股：無資料</title>" in content


def test_signal_rows_have_no_us_column_without_history(tmp_path: Path) -> None:
    content = _write_report(tmp_path, _profit_results(["buy", "--"], [100, 101]))

    assert "前一交易日美股" not in content
    assert 'class="us-market"' not in content


def _stock_results(rows: list[list[object]], stocks: list[tuple[str, str]]) -> pd.DataFrame:
    index = [
        (code, name, description)
        for code, name in stocks
        for description in ("Evaluation", "Close")
    ]
    return pd.DataFrame(
        rows,
        index=pd.MultiIndex.from_tuples(index, names=["Code", "Name", "Description"]),
        columns=["2026-10-12", "2026-10-13", "2026-10-14"],
    )


def test_each_stocks_tables_start_collapsed_with_row_counts(tmp_path: Path) -> None:
    import re

    results = _stock_results(
        [["buy", "--", "sell"], [100, 101, 110], ["sell", "--", "--"], [50, 51, 52]],
        [("2330", "TSMC"), ("2317", "Hon Hai")],
    )

    content = signal_report.generate_signal_html_report(
        results, tmp_path / "chart.html"
    ).read_text(encoding="utf-8")

    sections = re.findall(r"<section(?: id=\"[^\"]*\")?><h2>(.*?)</h2>(.*?)</section>", content)
    by_stock = {title: body for title, body in sections if "|" in title}
    tsmc, hon_hai = by_stock["2330 | TSMC"], by_stock["2317 | Hon Hai"]
    # The chart and the performance summary stay visible above the folds.
    assert tsmc.index("<svg") < tsmc.index("<details>")
    assert "<summary>訊號明細（2 筆）</summary>" in tsmc
    assert "<summary>交易明細（1 筆）</summary>" in tsmc
    assert tsmc.index("累計淨報酬") < tsmc.index("<summary>交易明細")
    assert "<details open" not in content
    # Every table of a stock is inside a fold, and every fold holds one table.
    assert tsmc.count("<details>") == tsmc.count('<table class="signals">') == 2
    assert tsmc.count("</details>") == 2
    # A stock with only a SELL while flat has no trades to fold.
    assert "<summary>訊號明細（1 筆）</summary>" in hon_hai
    assert "交易明細" not in hon_hai
    assert "沒有完整的買進交易" in hon_hai
    assert "details>summary{cursor:pointer" in content
    assert "點選標題即可展開" in content


def _two_stock_results() -> pd.DataFrame:
    return pd.DataFrame(
        [["buy", "sell"], [100, 95], ["sell", "buy"], [80, 82]],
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


def test_generate_signal_html_report_puts_today_first_and_earlier_signals_later(
    tmp_path: Path,
) -> None:
    suggestions = TradeSuggestions(
        buys=[BuySuggestion("2317", "Hon Hai", datetime.date(2026, 10, 13), 82.0, 2,
                            75.0, 4, 3, 12.5, "Bottom Rebound", target_price=90.2)],
        sells=[SellSuggestion("2330", "TSMC", datetime.date(2026, 10, 12), 95.0, 1,
                              datetime.date(2026, 10, 8), datetime.date(2026, 10, 8),
                              80.0, 18.75, "", sessions_since=1, latest_close=93.1)],
    )

    content = signal_report.generate_signal_html_report(
        _two_stock_results(), tmp_path / "report.html", suggestions=suggestions
    ).read_text(encoding="utf-8")

    assert "<title>台股分析報告</title>" in content
    assert "<h1>台股分析報告（2026-10-13）</h1>" in content
    positions = [
        content.index(text)
        for text in ("<h2>今日操作（2026-10-13）</h2>", "<h2>整體績效</h2>", "<h2>先前的訊號</h2>",
                     "2330 | TSMC", "2317 | Hon Hai")
    ]
    assert positions == sorted(positions)
    assert "<summary>今日賣出：0 檔</summary>" in content
    assert "<summary>今日買進：1 檔，約 9,936 元</summary>" in content
    assert "<summary>先前的賣出訊號（1 檔）</summary>" in content
    assert "<summary>先前的買入建議（0 檔）</summary>" in content
    # Today's lists start open, the earlier ones folded.
    assert content.count('<details class="group" open>') == 2
    assert content.count('<details class="group">') == 2
    # Each suggestion is listed once.
    assert content.count('<a href="#stock-2317">') == content.count('<a href="#stock-2330">') == 1
    assert '<td class="num">1</td><td class="num">93.10</td><td class="num"><span class="loss">-2.00%</span></td>' in content
    # Each suggested code links to its stock's chart section.
    assert '<a href="#stock-2317">2317</a></td><td>Hon Hai</td>' in content
    assert '<section id="stock-2317"><h2>2317 | Hon Hai</h2>' in content
    assert '<a href="#stock-2330">2330</a>' in content
    assert '<section id="stock-2330">' in content
    assert "<td>2026-10-12</td>" in content
    assert '75.0%（3/4）' in content
    assert '90.20（<span class="gain">+10.00%</span>）' in content
    assert '<span class="gain">+12.50%</span>' in content
    assert '<span class="gain">+18.75%</span>' in content
    assert "<td>Bottom Rebound</td>" in content and "<td>—</td>" in content


def test_generate_signal_html_report_without_suggestions_omits_the_section(
    tmp_path: Path,
) -> None:
    content = signal_report.generate_signal_html_report(
        _two_stock_results(), tmp_path / "report.html"
    ).read_text(encoding="utf-8")

    assert "今日操作" not in content and "先前的訊號" not in content


def test_suggestion_sections_note_empty_lists() -> None:
    empty = TradeSuggestions([], [])
    today = signal_report.today_actions_html(empty)
    earlier = signal_report.earlier_signals_html(empty)

    assert "<h2>今日操作</h2>" in today
    assert "今天沒有新的賣出建議。" in today and "今天沒有新的買入建議。" in today
    assert "沒有先前的賣出訊號。" in earlier and "沒有先前的買入建議。" in earlier
    assert "<table" not in today + earlier


def _tracking(days: int = 1, samples: int = 4) -> SuggestionTracking:
    from src.suggestion_history import DayOutcome, HorizonStats

    return SuggestionTracking(
        horizons=[
            HorizonStats("buy", 5, samples, 2.5 if samples else None, 3 if samples else 0, 4, 1),
            HorizonStats("buy", 20, 0, None, 0),
            HorizonStats("sell", 5, 2 if samples else 0, -4.0 if samples else None, 1),
            HorizonStats("sell", 20, 0, None, 0),
        ],
        days=[
            DayOutcome(datetime.date(2026, 11, 2), 4, 2, {5: 2.5 if samples else None, 20: None},
                       {5: -4.0 if samples else None, 20: None})
        ] * days,
        recorded_days=days,
    )


def test_suggestion_tracking_html_shows_totals_and_days() -> None:
    section = signal_report.suggestion_tracking_html(_tracking())

    assert section.startswith('<section id="suggestion-tracking"><h2>過去建議追蹤</h2>')
    assert (
        '<tr><td>買入</td><td class="num">5 日</td><td class="num">4</td>'
        '<td class="num"><span class="gain">+2.50%</span></td>'
        '<td class="num">75.0%（3/4）</td><td class="num">25.0%（1/4）</td></tr>'
    ) in section
    # Sells have no target price; horizons not reached yet show a dash.
    assert (
        '<tr><td>賣出</td><td class="num">5 日</td><td class="num">2</td>'
        '<td class="num"><span class="loss">-4.00%</span></td>'
        '<td class="num">50.0%（1/2）</td><td class="num">—</td></tr>'
    ) in section
    assert '<tr><td>買入</td><td class="num">20 日</td><td class="num">0</td>' in section
    assert "各日建議的平均報酬（最近 1 天，共記錄 1 天）" in section
    assert '<th class="num">買入 5 日後</th><th class="num">買入 20 日後</th>' in section
    assert (
        '<tr><td>2026-11-02</td><td class="num">4</td>'
        '<td class="num"><span class="gain">+2.50%</span></td><td class="num">—</td>'
        '<td class="num">2</td>'
    ) in section


def test_suggestion_tracking_html_before_any_record() -> None:
    from src.suggestion_history import SuggestionTracking

    section = signal_report.suggestion_tracking_html(SuggestionTracking([], [], 0))

    assert "從這次分析開始記錄每天的買賣建議" in section
    assert "<table" not in section


def test_suggestion_tracking_html_while_no_day_has_enough_sessions() -> None:
    section = signal_report.suggestion_tracking_html(_tracking(days=3, samples=0))

    assert "已記錄 3 天的建議，還沒有一天累積到足夠的後續交易日。" in section


def test_generate_signal_html_report_puts_tracking_after_suggestions(tmp_path: Path) -> None:
    content = signal_report.generate_signal_html_report(
        _two_stock_results(), tmp_path / "report.html",
        suggestions=TradeSuggestions([], []), suggestion_tracking=_tracking(),
    ).read_text(encoding="utf-8")

    positions = [
        content.index(text)
        for text in ("<h2>先前的訊號</h2>", "<h2>過去建議追蹤</h2>", "2330 | TSMC")
    ]
    assert positions == sorted(positions)


def test_generate_signal_html_report_without_tracking_omits_it(tmp_path: Path) -> None:
    content = signal_report.generate_signal_html_report(
        _two_stock_results(), tmp_path / "report.html"
    ).read_text(encoding="utf-8")

    assert "過去建議追蹤" not in content
