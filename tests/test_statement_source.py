from __future__ import annotations

import datetime
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest
import requests

from src import statement_source, workflow
from src.report_generator import FundamentalsReportBuilder
from src.statement_source import BALANCE, CASH, INCOME, Quarter, latest_quarter

D = datetime.date
PARENT_INCOME, PARENT_EQUITY = "淨利（淨損）歸屬於母公司業主", "歸屬於母公司業主之權益合計"


def _table(columns: list[str], *rows: list[str]) -> str:
    head = "".join(f"<th>{column}</th>" for column in columns)
    body = "".join(
        "<tr class='even'>" + "".join(f"<td align='right'>&nbsp;{cell}</td>" for cell in row) + "</tr>"
        for row in rows
    )
    return f"<table><tr><th colspan='9'>單位：新台幣仟元</th></tr><tr>{head}</tr>{body}</table>"


def _pages(code: str, name: str, parent_income: str, parent_equity: str) -> dict[str, str]:
    """One market's pages: a bank (other columns) and one company."""
    return {
        INCOME: _table(["公司代號", "公司名稱", "利息淨收益"], ["2801", "彰銀", "1"]) + _table(
            ["公司代號", "公司<br>名稱", "營業毛利（毛損）", "營業利益（損失）", "稅前淨利（淨損）",
             "所得稅費用（利益）", "本期淨利（淨損）", PARENT_INCOME, "基本每股盈餘（元）"],
            [code, name, "300,000", "200,000", "200,000", "40,000", "160,000", parent_income, "5.00"],
        ),
        BALANCE: _table(
            ["公司代號", "公司名稱", "資產總計", "流動負債", PARENT_EQUITY, "權益總計"],
            [code, name, "1,000,000", "200,000", parent_equity, "800,000"],
        ),
        CASH: _table(
            ["公司代號", "公司名稱", "營業活動之淨現金流入（流出）"],
            ["2801", "彰銀", "-5"], [code, name, "150,000"],
        ),
    }


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Mock:
    pages = {
        "sii": _pages("2330", "台積電", "150,000", "750,000"),
        "otc": _pages("7765", "中華資安", "--", "--"),
    }
    statements = {page: name for name, (page, _marker) in statement_source._PAGES.items()}

    def post(url: str, data: dict[str, str], **_kwargs: object) -> Mock:
        return Mock(content=pages[data["TYPEK"]][statements[url.rsplit("/", 1)[1]]].encode())

    poster = Mock(side_effect=post)
    monkeypatch.setattr(statement_source, "_http_post", poster)
    monkeypatch.setattr(statement_source, "taipei_today", lambda: D(2026, 12, 12))
    return poster


@pytest.mark.parametrize(
    ("today", "label"),
    [
        (D(2026, 12, 12), "115Q3"),
        (D(2026, 11, 16), "115Q2"),  # companies may still file on this Monday
        (D(2026, 11, 17), "115Q3"),
        (D(2026, 8, 17), "115Q2"),
        (D(2026, 5, 18), "115Q1"),
        (D(2026, 4, 3), "114Q4"),
        (D(2026, 1, 5), "114Q3"),
    ],
)
def test_the_newest_quarter_every_company_has_filed(today: datetime.date, label: str) -> None:
    assert latest_quarter(today).label == label


def test_both_markets_are_read_and_banks_left_out(site: Mock) -> None:
    statements = statement_source.download_statements()

    assert statements.quarter == Quarter(2026, 3)
    assert statements.income["公司代號"].tolist() == ["2330", "7765"]
    assert statements.income["公司名稱"].tolist() == ["台積電", "中華資安"]
    assert statements.markets["2330"] == "上市" and statements.markets["7765"] == "上櫃"
    assert site.call_count == 6
    data = site.call_args_list[1].kwargs["data"]
    assert (data["TYPEK"], data["year"], data["season"]) == ("otc", "115", "03")


def test_a_temporary_failure_is_retried(site: Mock) -> None:
    answer = site.side_effect
    failures = [requests.ConnectionError("reset"), Mock(content="查詢過於頻繁".encode())]
    site.side_effect = lambda *args, **kwargs: (
        _raise_or_return(failures.pop(0)) if failures else answer(*args, **kwargs)
    )

    assert len(statement_source.download_statements().cash) == 4
    assert site.call_count == 8


def _raise_or_return(value: object) -> object:
    if isinstance(value, Exception):
        raise value
    return value


def test_the_stock_list_of_the_newest_statements(site: Mock, tmp_path: Path) -> None:
    report, stocks = tmp_path / "report.xlsx", tmp_path / "stocks.xlsx"

    workflow.build_handlers()["download_fundamentals"](
        num=10, fundamentals_output=str(report), stock_list_output=str(stocks)
    )

    saved = pd.read_excel(stocks, dtype={"code": str})
    # 2801 is a bank; 7765 files only totals, which are used instead.
    assert saved[["code", "市場", "財報季度", "ROE (%)", "ROIC (%)"]].values.tolist() == [
        ["2330", "上市", "115Q3", 20.0, 20.0],
        ["7765", "上櫃", "115Q3", 20.0, 20.0],
    ]
    assert len(pd.read_excel(report)) == 2


def test_no_list_is_made_from_part_of_the_statements(site: Mock, tmp_path: Path) -> None:
    answer = site.side_effect

    def post(url: str, data: dict[str, str], **kwargs: object) -> object:
        if data["TYPEK"] == "otc" and url.endswith("t163sb20"):
            raise requests.ConnectionError("blocked")
        return answer(url, data=data, **kwargs)

    site.side_effect = post
    report, stocks = tmp_path / "report.xlsx", tmp_path / "stocks.xlsx"

    with pytest.raises(RuntimeError, match="115Q3 上櫃現金流量表.*改用自己下載的 CSV"):
        workflow.download_fundamentals_and_filter(10, str(report), str(stocks))
    assert not report.exists() and not stocks.exists()


def test_the_same_output_is_refused_before_downloading(site: Mock, tmp_path: Path) -> None:
    path = str(tmp_path / "same.xlsx")

    with pytest.raises(ValueError, match="不同的輸出檔案"):
        workflow.download_fundamentals_and_filter(10, path, path)
    site.assert_not_called()


def test_a_blank_parent_share_uses_the_total_and_a_zero_stays() -> None:
    frame = pd.DataFrame({PARENT_EQUITY: ["--", None, "", "0", "5"], "權益總計": ["1", "2", "3", "4", "6"]})

    share = FundamentalsReportBuilder._parent_share(frame, PARENT_EQUITY, "權益總計")

    assert share.tolist() == [1, 2, 3, 0, 5]
