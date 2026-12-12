"""Industry fund flow: the calculation, the cache it reads, the bubble chart
and how the download and analyze steps use it."""

import datetime
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from src import analysis, sector_flow, workflow
from src.paths import data_dir
from src.price_adjustment import Adjustment
from src.retriever import Retriever
from src.sector_flow import (
    SectorFlow,
    SectorFlowReport,
    StockTurnover,
    industry_name,
    load_sector_flows,
    sector_flow_report,
    sector_flow_sheet,
    update_stock_industries,
)
from src.sector_flow_html import _axis_limit, labelled_categories, sector_flow_html
from src.signal_report import generate_signal_html_report
from tests.conftest import analyze_call

D = datetime.date
# Newest first: the period is the latest session(s), then the starting
# session, then the baseline.
SESSIONS = [D(2026, 10, 30), D(2026, 10, 29), D(2026, 10, 28), D(2026, 10, 27)]
INDUSTRIES = {
    "2330": ("24", "台積電"),
    "2454": ("24", "聯發科"),
    "2317": ("31", "鴻海"),
    "0050": ("00", "元大台灣50"),
}


def _quotes(rows: list[tuple[datetime.date, str, float, float]]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["trade_date", "code", "close", "volume"])


def _market() -> pd.DataFrame:
    """Semiconductors take a larger share on the latest day than before."""
    rows = []
    for session in SESSIONS[1:]:
        rows += [
            (session, "2330", 100.0, 10.0),  # 1000
            (session, "2454", 50.0, 20.0),  # 1000
            (session, "2317", 100.0, 20.0),  # 2000
            (session, "0050", 10.0, 1000.0),  # ETF: excluded
            (session, "9999", 10.0, 1000.0),  # unknown industry: excluded
        ]
    rows += [
        (SESSIONS[0], "2330", 110.0, 30.0),  # 3300, +10%
        (SESSIONS[0], "2454", 45.0, 20.0),  # 900, -10%
        (SESSIONS[0], "2317", 100.0, 18.0),  # 1800, 0%
        (SESSIONS[0], "0050", 10.0, 1000.0),
    ]
    return _quotes(rows)


def test_sector_flow_report_compares_turnover_share_with_the_baseline() -> None:
    report = sector_flow_report(_market(), INDUSTRIES, SESSIONS, period=1)

    assert report is not None
    assert (report.sessions, report.start_date, report.end_date) == (1, SESSIONS[0], SESSIONS[0])
    assert report.baseline_sessions == 3
    assert report.market_amount == 6000
    semis, other = report.flows  # largest turnover first
    assert (semis.category, semis.name, semis.stock_count) == ("24", "半導體", 2)
    assert semis.amount == 4200
    assert semis.share_percent == pytest.approx(70.0)
    assert semis.baseline_share_percent == pytest.approx(50.0)
    assert semis.flow_points == pytest.approx(20.0)
    # Turnover-weighted: (+10% x 3300 - 10% x 900) / 4200.
    assert semis.change_percent == pytest.approx((10 * 3300 - 10 * 900) / 4200)
    assert [stock.code for stock in semis.top_stocks] == ["2330", "2454"]
    assert semis.top_stocks[0] == StockTurnover("2330", "台積電", 3300, pytest.approx(10.0))
    assert (other.name, other.flow_points, other.change_percent) == (
        "其他電子", pytest.approx(-20.0), pytest.approx(0.0)
    )


def test_multi_session_periods_sum_turnover_and_start_from_the_prior_close() -> None:
    report = sector_flow_report(_market(), INDUSTRIES, SESSIONS, period=2)

    assert report is not None
    assert (report.start_date, report.baseline_sessions) == (SESSIONS[1], 2)
    semis = next(flow for flow in report.flows if flow.category == "24")
    assert semis.amount == 4200 + 2000
    # 2330: 100 -> 110 from 10/28 to 10/30.
    assert semis.top_stocks[0].change_percent == pytest.approx(10.0)


def test_stocks_without_a_starting_close_count_in_turnover_but_not_change() -> None:
    quotes = _market()
    quotes = quotes[~((quotes["code"] == "2454") & (quotes["trade_date"] == SESSIONS[1]))]

    report = sector_flow_report(quotes, INDUSTRIES, SESSIONS, period=1)

    assert report is not None
    semis = report.flows[0]
    assert semis.amount == 4200
    assert semis.change_percent == pytest.approx(10.0)
    assert semis.top_stocks[1].change_percent is None


def test_industry_without_any_price_change_has_no_change() -> None:
    quotes = _market()
    quotes = quotes[~((quotes["code"] == "2317") & (quotes["trade_date"] == SESSIONS[1]))]

    report = sector_flow_report(quotes, INDUSTRIES, SESSIONS, period=1)

    assert report is not None
    assert report.flows[1].change_percent is None


@pytest.mark.parametrize(
    ("sessions", "quotes"),
    [
        (SESSIONS[:2], _market()),  # no baseline session
        (SESSIONS, _quotes([])),  # no turnover
    ],
)
def test_sector_flow_report_needs_a_baseline_and_turnover(
    sessions: list[datetime.date], quotes: pd.DataFrame
) -> None:
    assert sector_flow_report(quotes, INDUSTRIES, sessions, period=1) is None


def test_unknown_industry_codes_get_a_generic_name() -> None:
    assert industry_name("24") == "半導體"
    assert industry_name("99") == "產業 99"


def _cache(tmp_path: Path, quotes: pd.DataFrame | None = None) -> Path:
    """A price cache written by the retriever itself."""
    path = tmp_path / ".stock_close_cache.sqlite3"
    retriever = Retriever(SimpleNamespace(), price_cache_path=path)
    frame = _market() if quotes is None else quotes
    for session, rows in frame.groupby("trade_date"):
        retriever._store_daily_quotes(
            session,
            [(code, close, close, close, close, volume) for _, code, close, volume in rows.itertuples(index=False)],
        )
    return path


def _api(contracts: dict[str, object]) -> SimpleNamespace:
    from tests.conftest import fake_contracts

    return SimpleNamespace(contracts=fake_contracts(contracts))


def test_update_stock_industries_saves_the_latest_sessions_stocks(tmp_path: Path) -> None:
    cache = _cache(tmp_path)
    api = _api(
        {
            "2330": SimpleNamespace(category="24", name="台積電"),
            "2454": SimpleNamespace(category="24", name="聯發科"),
            "2317": SimpleNamespace(category="31", name="鴻海"),
            "0050": SimpleNamespace(category="", name="元大台灣50"),
        }
    )

    assert update_stock_industries(api, cache) == 3

    reports = load_sector_flows(cache, SESSIONS[0], periods=(1,))
    assert [flow.name for flow in reports[0].flows] == ["半導體", "其他電子"]
    assert reports[0].flows[0].top_stocks[0].name == "台積電"


def test_update_stock_industries_with_an_empty_cache(tmp_path: Path) -> None:
    cache = _cache(tmp_path, _quotes([]))
    Retriever(SimpleNamespace(), price_cache_path=cache)._daily_quotes_connection().close()

    assert update_stock_industries(_api({}), cache) == 0


def _industries(cache: Path, industries: dict[str, tuple[str, str]]) -> None:
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(cache)) as connection, connection:
        sector_flow._industry_table(connection)
        connection.executemany(
            "INSERT INTO stock_industries VALUES (?, ?, ?)",
            [(code, category, name) for code, (category, name) in industries.items()],
        )


def test_load_sector_flows_ends_at_the_latest_session_on_or_before_the_date(
    tmp_path: Path,
) -> None:
    cache = _cache(tmp_path)
    _industries(cache, INDUSTRIES)

    reports = load_sector_flows(cache, D(2026, 10, 31), periods=(1, 2, 20), baseline_sessions=1)

    assert [(report.sessions, report.end_date) for report in reports] == [
        (1, SESSIONS[0]), (2, SESSIONS[0])
    ]
    earlier = load_sector_flows(cache, SESSIONS[1], periods=(1,), baseline_sessions=1)
    assert earlier[0].end_date == SESSIONS[1]


def test_load_sector_flows_without_cache_industries_or_sessions(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="src.sector_flow")
    assert load_sector_flows(tmp_path / "missing.sqlite3", SESSIONS[0]) == []

    cache = _cache(tmp_path)
    assert load_sector_flows(cache, SESSIONS[0]) == []  # no industries yet

    _industries(cache, INDUSTRIES)
    assert load_sector_flows(cache, D(2020, 1, 1)) == []  # no sessions that early
    assert load_sector_flows(cache, SESSIONS[0], periods=(5,)) == []
    assert "略過產業資金流向" in caplog.text


def _report(*flows: SectorFlow, sessions: int = 1) -> SectorFlowReport:
    return SectorFlowReport(sessions, SESSIONS[0], SESSIONS[0], 20, 1e12, flows)


def _flow(category: str, amount: float, flow: float, change: float | None) -> SectorFlow:
    return SectorFlow(
        category, industry_name(category), 2, amount, 10 + flow, 10, change,
        (StockTurnover("2330", "台<積>電", amount, change),),
    )


def test_sector_flow_sheet_lists_every_period_and_industry() -> None:
    sheet = sector_flow_sheet(
        [_report(_flow("24", 4.2e11, 1.234, 2.345)), _report(_flow("31", 1e8, -1, None), sessions=5)]
    )

    assert sheet.columns.tolist() == sector_flow.SECTOR_FLOW_COLUMNS
    assert sheet.to_dict("records")[0] == {
        "期間(交易日)": 1, "起始日": "2026-10-30", "結束日": "2026-10-30",
        "產業代碼": "24", "產業": "半導體", "股票數": 2, "成交金額(億)": 4200.0,
        "成交比重(%)": 11.23, "前期比重(%)": 10.0, "資金流向(百分點)": 1.23,
        "漲跌幅(%)": 2.35, "成交金額前三名": "2330 台<積>電",
    }
    assert pd.isna(sheet.loc[1, "漲跌幅(%)"])


@pytest.mark.parametrize("reports", [None, [], [_report()]])
def test_sector_flow_html_is_empty_without_flows(reports: list[SectorFlowReport] | None) -> None:
    assert sector_flow_html(reports) == ""


def test_sector_flow_html_has_one_tab_and_chart_per_period() -> None:
    flows = (_flow("24", 4e11, 2.0, 3.0), _flow("31", 1e11, -2.0, -1.0), _flow("17", 5e10, 0.1, None))

    page = sector_flow_html([_report(*flows), _report(*flows, sessions=5)])

    assert page.count("<svg") == 2
    assert page.count('type="radio"') == 2
    assert 'id="flow-1" checked' in page and 'id="flow-5">' in page
    assert "#flow-5:checked~.flow-5{display:block}" in page
    assert page.count('class="flow-bubble"') == 6
    assert "台&lt;積&gt;電" in page and "台<積>電" not in page
    assert 'fill="#c0392b"' in page and 'fill="#16803c"' in page and 'fill="#8a94a6"' in page
    assert "資金流向 +2.00 百分點" in page
    assert "漲跌 —" in page


def test_only_the_largest_and_biggest_moves_are_labelled() -> None:
    flows = [_flow(f"{index:02d}", 1e9 * (20 - index), (index - 10) / 10, 0.0) for index in range(1, 20)]

    labelled = labelled_categories(flows)

    largest = {f"{index:02d}" for index in range(1, 9)}
    inflows = {"17", "18", "19"}
    assert labelled == largest | inflows  # outflows 01-03 are already among the largest
    page = sector_flow_html([_report(*flows)])
    named = {flow.name for flow in flows if f">{flow.name}</text>" in page}
    assert named == {industry_name(category) for category in labelled}


def test_axis_limit_pads_the_largest_value_and_has_a_minimum() -> None:
    assert _axis_limit([-4.0, 2.0], 1.0) == pytest.approx(4.6)
    assert _axis_limit([0.1], 1.0) == 1.0
    assert _axis_limit([], 0.5) == 0.5


def test_signal_report_and_workbook_include_the_flows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    columns = ["code", "name", "2026-10-29", "2026-10-30"]
    frame = lambda *values: pd.DataFrame([["2330", "TSMC", *values]], columns=columns)  # noqa: E731
    flows = [_report(_flow("24", 4e11, 2.0, 3.0))]

    analysis.run_analyze(
        "2026-10-30",
        analysis.AnalysisFrames(
            long_rsi=frame(25, 25),
            bias=frame(0.1, 0.2),
            close=frame(100, 101),
        ),
        enabled_trackers=["Bottom Rebound"],
        context=analysis.ReportContext(
            sector_flows=flows,
        ),
    )

    sheet = pd.read_excel(tmp_path / "output" / "2026-10-30_analyze_result.xlsx", sheet_name="產業資金流向")
    assert sheet["產業"].tolist() == ["半導體"]
    chart = (tmp_path / "output" / "2026-10-30_analysis_report.html").read_text(encoding="utf-8")
    assert "<h2>產業資金流向</h2>" in chart


def test_flows_are_shown_even_without_signals(tmp_path: Path) -> None:
    index = pd.MultiIndex.from_tuples(
        [("2330", "TSMC", "Evaluation"), ("2330", "TSMC", "Close")],
        names=["Code", "Name", "Description"],
    )
    results = pd.DataFrame({"2026-10-30": ["HOLD", 100]}, index=index)

    path = generate_signal_html_report(
        results, tmp_path / "chart.html", sector_flows=[_report(_flow("24", 4e11, 2.0, 3.0))]
    )

    page = path.read_text(encoding="utf-8")
    assert "<h2>產業資金流向</h2>" in page
    assert "此分析結果沒有買入或賣出訊號" in page


def test_workbook_has_no_flow_sheet_without_flows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    columns = ["code", "name", "2026-10-29", "2026-10-30"]
    frame = lambda *values: pd.DataFrame([["2330", "TSMC", *values]], columns=columns)  # noqa: E731

    analysis.run_analyze(
        "2026-10-30",
        analysis.AnalysisFrames(
            long_rsi=frame(25, 25),
            bias=frame(0.1, 0.2),
            close=frame(100, 101),
        ),
        enabled_trackers=["Bottom Rebound"],
    )

    assert "產業資金流向" not in pd.ExcelFile(tmp_path / "output" / "2026-10-30_analyze_result.xlsx").sheet_names


def _download(monkeypatch: pytest.MonkeyPatch, update: Mock) -> Mock:
    from src.retriever import KbarsData

    kbars = KbarsData(Close=[100], Volume=[20], ts=[pd.Timestamp("2024-01-08").value])
    monkeypatch.chdir(data_dir())  # the test's temporary folder
    retriever = Mock(price_cache_path=Path("cache.sqlite3"))
    retriever.get_daily_kbars_map.return_value = {"2330": kbars}
    retriever.get_close_series_map.return_value = {"2330": pd.Series([100])}
    retriever.get_volume_series_map.return_value = {"2330": pd.Series([20])}
    monkeypatch.setattr(workflow, "Retriever", lambda _: retriever)
    monkeypatch.setattr(workflow, "StockDataReportBuilder", Mock)
    monkeypatch.setattr(workflow, "update_stock_industries", update)
    return retriever


def test_download_saves_industries_to_the_price_cache(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="src.workflow")
    update = Mock(return_value=1969)
    _download(monkeypatch, update)
    api = Mock()

    assert workflow.run_get_data(api, "2024-01-08", 30, pd.DataFrame({"code": ["2330"], "name": ["TSMC"]}))

    update.assert_called_once_with(api, Path("cache.sqlite3"))
    assert "已更新 1969 檔股票的產業分類" in caplog.text


def test_download_still_succeeds_when_industries_fail(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _download(monkeypatch, Mock(side_effect=RuntimeError("contracts not ready")))

    assert workflow.run_get_data(Mock(), "2024-01-08", 30, pd.DataFrame({"code": ["2330"], "name": ["TSMC"]}))
    assert "無法更新股票產業分類" in caplog.text


def test_analyze_step_passes_flows_from_the_working_folder_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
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

    flows = [_report(_flow("24", 4e11, 2.0, 3.0))]
    load = Mock(return_value=flows)
    captured: dict[str, object] = {}
    monkeypatch.setattr(pd, "read_excel", read_excel)
    monkeypatch.setattr(workflow, "fetch_us_market_history", lambda *_: UsMarketHistory({}))
    monkeypatch.setattr(workflow, "load_sector_flows", load)
    monkeypatch.setattr(workflow, "run_analyze", lambda *args, **kwargs: captured.update(analyze_call(*args, **kwargs)))

    workflow.analyze(date="2026-10-15", vip=None, enabled_trackers=["Top Pullback"])

    load.assert_called_once_with(tmp_path / ".stock_close_cache.sqlite3", D(2026, 10, 15))
    assert captured["sector_flows"] is flows


def test_a_dividend_is_not_a_fall_of_the_industry() -> None:
    quotes = _quotes(
        [(session, "2330", 100.0, 10.0) for session in SESSIONS[1:]]
        + [(SESSIONS[0], "2330", 95.0, 10.0)]
    )
    dividend = Adjustment("2330", SESSIONS[0], 0.95, "twse_dividend")

    raw = sector_flow_report(quotes, INDUSTRIES, SESSIONS, period=1)
    adjusted = sector_flow_report(
        quotes, INDUSTRIES, SESSIONS, period=1, adjustments={"2330": [dividend]}
    )

    assert raw is not None and raw.flows[0].change_percent == pytest.approx(-5)
    assert adjusted is not None and adjusted.flows[0].change_percent == pytest.approx(0)
