from __future__ import annotations

import datetime
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest
import requests

from src import price_adjustment as pa
from src.price_adjustment import Adjustment
from src.retriever import KbarsData

D = datetime.date
SOURCES = {source.key: source for source in pa.SOURCES}


def _reply(key: str, *rows: tuple[str, str, str, str]) -> dict[str, object]:
    """A reply of ``key``'s list with ``(date, code, close before, reference)``
    rows, in the exchange's own shape."""
    source = SOURCES[key]
    table = {
        "fields": ["名稱", source.date, source.code, source.reference, source.close_before],
        "data": [["x", date, f"{code}  ", after, before] for date, code, before, after in rows],
    }
    if key.startswith("tpex"):
        return {"stat": "ok", "tables": [table]}
    return {"stat": "OK", **table}


def _kbars(dates: list[datetime.date], closes: list[float], volume: float = 1000) -> KbarsData:
    return KbarsData(
        Close=list(closes), Volume=[volume] * len(closes),
        ts=[pd.Timestamp(day).value for day in dates],
        Open=list(closes), High=list(closes), Low=list(closes),
    )


@pytest.fixture
def exchange(monkeypatch: pytest.MonkeyPatch) -> Callable[..., Mock]:
    """Serve ``replies`` (empty for lists not given); an exception is raised."""

    def serve(**replies: object) -> Mock:
        def get(url: str, **_kwargs: object) -> object:
            key = next(source.key for source in pa.SOURCES if source.url == url)
            reply = replies.get(key, _reply(key))
            if isinstance(reply, Exception):
                raise reply
            return Mock(json=lambda: reply)

        getter = Mock(side_effect=get)
        monkeypatch.setattr(pa, "_http_get", getter)
        monkeypatch.setattr(pa, "taipei_today", lambda: D(2026, 12, 12))
        return getter

    return serve


# --- parsing ------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["115年08月10日", "115/08/10", "1150810"])
def test_every_date_format_of_the_exchanges(text: str) -> None:
    (item,) = pa.parse_adjustments(
        SOURCES["tpex_par_value"], _reply("tpex_par_value", (text, "5904", "720.00", "72.00"))
    )

    assert item == Adjustment("5904", D(2026, 8, 10), 0.1, "tpex_par_value")
    assert (item.label, item.changes_shares) == ("上櫃面額變更", True)


def test_rows_without_a_price_change_are_left_out() -> None:
    reply = _reply(
        "twse_dividend",
        ("115年07月01日", "1101", "1,215.00", "1,200.00"),
        ("115年07月01日", "1102", "--", "20.00"),
        ("115年07月01日", "1103", "20.00", "0.00"),
        ("115年07月01日", "1104", "20.00", "20.00"),
    )

    items = pa.parse_adjustments(SOURCES["twse_dividend"], reply)

    assert [(item.code, item.factor) for item in items] == [("1101", 1200 / 1215)]


def test_a_period_without_events_is_not_an_error() -> None:
    assert pa.parse_adjustments(
        SOURCES["twse_reduction"], {"stat": "很抱歉，沒有符合條件的資料!"}
    ) == []
    assert pa.parse_adjustments(SOURCES["tpex_reduction"], _reply("tpex_reduction")) == []


@pytest.mark.parametrize(
    "reply",
    [
        {"stat": "查詢日期錯誤"},
        {"stat": "OK", "fields": ["股票代號"], "data": [["2330"]]},
        _reply("twse_dividend", ("2026-07-01", "2330", "100", "99")),
    ],
)
def test_an_unexpected_reply_is_an_error(reply: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        pa.parse_adjustments(SOURCES["twse_dividend"], reply)


# --- cache --------------------------------------------------------------------------

def test_later_runs_only_ask_for_new_days(tmp_path: Path, exchange: Callable[..., Mock]) -> None:
    cache = tmp_path / "c.sqlite3"
    get = exchange(twse_dividend=_reply("twse_dividend", ("115年07月01日", "2330", "100", "99")))

    assert pa.update_price_adjustments(cache, D(2025, 1, 1), D(2026, 11, 30)) == []
    # Two requests per list: at most a year is asked for at once.
    assert get.call_count == 2 * len(pa.SOURCES)
    assert get.call_args_list[0].kwargs["params"] == {
        "startDate": "20250101", "endDate": "20251231", "response": "json",
    }

    get.reset_mock()
    pa.update_price_adjustments(cache, D(2025, 2, 1), D(2026, 11, 30))
    get.assert_not_called()

    pa.update_price_adjustments(cache, D(2025, 2, 1), D(2026, 12, 31))
    tpex = next(c for c in get.call_args_list if c.args[0] == SOURCES["tpex_dividend"].url)
    # A week is read again and nothing after today.
    assert tpex.kwargs["params"]["startDate"] == "2026/11/23"
    assert tpex.kwargs["params"]["endDate"] == "2026/12/12"
    with closing(sqlite3.connect(cache)) as connection:
        assert list(pa.load_price_adjustments(connection)) == ["2330"]
        assert pa.load_price_adjustments(connection, ["2317"]) == {}


def test_an_earlier_start_reads_the_whole_period_again(
    tmp_path: Path, exchange: Callable[..., Mock]
) -> None:
    cache = tmp_path / "c.sqlite3"
    get = exchange()
    pa.update_price_adjustments(cache, D(2026, 11, 1), D(2026, 11, 30))
    get.reset_mock()

    pa.update_price_adjustments(cache, D(2026, 10, 1), D(2026, 11, 15))

    params = get.call_args_list[0].kwargs["params"]
    assert (params["startDate"], params["endDate"]) == ("20261001", "20261130")


def test_a_failed_list_keeps_its_cache_and_is_tried_next_time(
    tmp_path: Path, exchange: Callable[..., Mock], caplog: pytest.LogCaptureFixture
) -> None:
    cache = tmp_path / "c.sqlite3"
    reply = _reply("twse_dividend", ("115年11月02日", "2330", "100", "99"))
    exchange(twse_dividend=reply)
    pa.update_price_adjustments(cache, D(2026, 11, 1), D(2026, 11, 10))

    get = exchange(twse_dividend=requests.ConnectionError("blocked"))
    assert pa.update_price_adjustments(cache, D(2026, 11, 1), D(2026, 11, 20)) == ["上市除權息"]
    assert "無法取得上市除權息資料：blocked" in caplog.text
    with closing(sqlite3.connect(cache)) as connection:
        assert list(pa.load_price_adjustments(connection)) == ["2330"]

    get = exchange(twse_dividend=reply)
    assert pa.update_price_adjustments(cache, D(2026, 11, 1), D(2026, 11, 20)) == []
    assert get.call_count == 1  # the other lists are up to date


def test_a_cache_without_adjustments(tmp_path: Path) -> None:
    with closing(sqlite3.connect(tmp_path / "c.sqlite3")) as connection:
        assert pa.load_price_adjustments(connection) == {}


# --- applying -----------------------------------------------------------------------

DAYS = [D(2026, 8, 6), D(2026, 8, 7), D(2026, 8, 10), D(2026, 8, 11)]
SPLIT = Adjustment("5904", D(2026, 8, 10), 0.1, "tpex_par_value")
DIVIDEND = Adjustment("5904", D(2026, 8, 7), 0.95, "tpex_dividend")


def test_prices_before_a_split_are_scaled_and_later_ones_untouched() -> None:
    adjusted = pa.adjust_kbars(_kbars(DAYS, [700, 720, 79.2, 80]), [SPLIT], DAYS[-1])

    for prices in (adjusted.Open, adjusted.High, adjusted.Low, adjusted.Close):
        assert prices == [70, 72, 79.2, 80]
    assert adjusted.Volume == [10000, 10000, 1000, 1000]


def test_dividends_scale_prices_but_not_volumes_and_events_add_up() -> None:
    adjusted = pa.adjust_kbars(_kbars(DAYS, [700, 720, 79.2, 80]), [DIVIDEND, SPLIT], DAYS[-1])

    assert adjusted.Close == [66.5, 72, 79.2, 80]
    assert adjusted.Volume == [10000, 10000, 1000, 1000]


def test_events_after_the_report_date_are_not_applied() -> None:
    kbars = _kbars(DAYS[:2], [700, 720])

    assert pa.adjust_kbars(kbars, [SPLIT], DAYS[1]) is kbars


def test_price_factor_counts_only_events_in_between() -> None:
    adjustments = {"5904": [DIVIDEND, SPLIT]}

    assert pa.price_factor(adjustments, "5904", DAYS[0], DAYS[3]) == pytest.approx(0.095)
    assert pa.price_factor(adjustments, "5904", DAYS[1], DAYS[2]) == 0.1
    assert pa.price_factor(adjustments, "5904", DAYS[2], DAYS[3]) == 1
    assert pa.price_factor(adjustments, "2330", DAYS[0], DAYS[3]) == 1


def test_adjust_prices_reports_what_was_applied_and_what_is_suspicious(
    tmp_path: Path, exchange: Callable[..., Mock], caplog: pytest.LogCaptureFixture
) -> None:
    exchange(
        tpex_par_value=_reply("tpex_par_value", ("1150810", "5904", "720", "72")),
        twse_par_value=requests.ConnectionError("blocked"),
    )

    prices = pa.adjust_prices(
        {
            "5904": _kbars(DAYS, [700, 720, 79.2, 80]),
            "6919": _kbars(DAYS, [1200, 1215, 133.5, 130]),  # its split is in the failed list
            "00631L": _kbars(DAYS, [100, 100, 80, 80]),  # ETF: may move more than 10%
            "9999": _kbars([], []),
        },
        tmp_path / "c.sqlite3",
        DAYS[-1],
    )

    assert prices.kbars["5904"].Close == [70, 72, 79.2, 80]
    assert [item.code for item in prices.applied] == ["5904"]
    assert prices.failed == ["上市面額變更"]
    warnings = [r.getMessage() for r in caplog.records if "可能有未還原" in r.getMessage()]
    assert len(warnings) == 1 and warnings[0].startswith("6919 在 2026-08-10")

    sheet = pa.adjustment_sheet(prices, {"5904": "寶雅"})
    assert sheet.to_numpy().tolist() == [
        ["", "", "", "上市面額變更", "無法取得"],
        ["5904", "寶雅", "2026-08-10", "上櫃面額變更", 0.1],
    ]
    note = pa.describe_adjustments(sheet)
    assert "已還原" in note and "無法更新上市面額變更資料" in note


def test_adjust_prices_without_any_bars(tmp_path: Path, exchange: Callable[..., Mock]) -> None:
    get = exchange()

    assert pa.adjust_prices({"2330": _kbars([], [])}, tmp_path / "c.sqlite3", DAYS[0]).applied == []
    get.assert_not_called()


def test_the_note_of_complete_and_of_older_workbooks() -> None:
    complete = pa.describe_adjustments(pa.adjustment_sheet(pa.AdjustedPrices({}, [SPLIT], []), {}))

    assert "已還原" in complete and "無法更新" not in complete
    assert "未還原" in pa.describe_adjustments(None)
