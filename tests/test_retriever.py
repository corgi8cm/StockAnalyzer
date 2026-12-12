import datetime
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pandas as pd
import pytest

from src.data_processor import DateCalculator
from src.retriever import KbarsData, Retriever
from tests.conftest import fake_contracts


def make_retriever(
    stocks: dict[str, object] | None = None,
    price_cache_path: Path | None = None,
) -> Retriever:
    api = SimpleNamespace(
        contracts=fake_contracts(stocks if stocks is not None else {"2330": "stock"})
    )
    return Retriever(api, price_cache_path=price_cache_path)


def test_get_stock_returns_none_for_an_unknown_code() -> None:
    assert make_retriever().get_stock("9999") is None


def test_get_stock_returns_contract() -> None:
    retriever = make_retriever()

    assert retriever.get_stock("2330") == "stock"


def test_series_maps_sort_dates_and_keep_values_aligned() -> None:
    retriever = make_retriever()
    kbars = {
        "2330": KbarsData(
            Close=[30, 10, 20],
            Volume=[300, 100, 200],
            ts=[
                pd.Timestamp("2024-01-03").value,
                pd.Timestamp("2024-01-01").value,
                pd.Timestamp("2024-01-02").value,
            ],
            Open=[29, 9, 19],
            High=[31, 11, 21],
            Low=[28, 8, 18],
        )
    }

    close = retriever.get_close_series_map(kbars)["2330"]
    volume = retriever.get_volume_series_map(kbars)["2330"]
    opening = retriever.get_open_series_map(kbars)["2330"]
    high = retriever.get_high_series_map(kbars)["2330"]
    low = retriever.get_low_series_map(kbars)["2330"]

    assert close.index.tolist() == ["20240101", "20240102", "20240103"]
    assert close.tolist() == [10, 20, 30]
    assert volume.index.tolist() == close.index.tolist()
    assert volume.tolist() == [100, 200, 300]
    assert opening.index.tolist() == close.index.tolist()
    assert opening.tolist() == [9, 19, 29]
    assert high.tolist() == [11, 21, 31]
    assert low.tolist() == [8, 18, 28]


def test_get_kbars_computes_range_and_warns_on_stale_data(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
) -> None:
    retriever = make_retriever(price_cache_path=tmp_path / "prices.sqlite3")
    kbars = KbarsData(
        Close=[100],
        Volume=[20],
        ts=[pd.Timestamp("2024-01-04").value],
    )
    retrieve = Mock(return_value=kbars)
    monkeypatch.setattr(retriever, "retrieve_kbars", retrieve)

    result = retriever.get_kbars("2330", datetime.date(2024, 1, 8), 1)

    assert result == kbars
    retrieve.assert_called_once_with(
        "stock", datetime.date(2024, 1, 5), datetime.date(2024, 1, 8)
    )
    assert "latest data point is 2024-01-04" in caplog.text


def test_get_kbars_returns_none_for_empty_response(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    retriever = make_retriever()
    monkeypatch.setattr(
        retriever,
        "retrieve_kbars",
        lambda *_: KbarsData(Close=[], Volume=[], ts=[]),
    )

    assert retriever.get_kbars("2330", datetime.date(2024, 1, 8), 1) is None
    assert "No kbar data found for 2330" in caplog.text


def test_get_kbars_chunks_requests_over_20_workdays_and_combines_results(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    retriever = make_retriever(price_cache_path=tmp_path / "prices.sqlite3")
    end_date = datetime.date(2024, 1, 8)
    chunks = [
        KbarsData(
            Close=[30],
            Volume=[300],
            ts=[pd.Timestamp("2024-01-08").value],
        ),
        KbarsData(
            Close=[20],
            Volume=[200],
            ts=[pd.Timestamp("2023-12-08").value],
        ),
        KbarsData(
            Close=[10],
            Volume=[100],
            ts=[pd.Timestamp("2023-11-09").value],
        ),
    ]
    retrieve = Mock(side_effect=chunks)
    monkeypatch.setattr(retriever, "retrieve_kbars", retrieve)

    result = retriever.get_kbars("2330", end_date, 55)

    assert result == KbarsData(
        Close=[10, 20, 30],
        Volume=[100, 200, 300],
        ts=[
            pd.Timestamp("2023-11-09").value,
            pd.Timestamp("2023-12-08").value,
            pd.Timestamp("2024-01-08").value,
        ],
    )
    assert retrieve.call_args_list == [
        call("stock", datetime.date(2023, 12, 11), datetime.date(2024, 1, 8)),
        call("stock", datetime.date(2023, 11, 10), datetime.date(2023, 12, 8)),
        call("stock", datetime.date(2023, 10, 19), datetime.date(2023, 11, 9)),
    ]


@pytest.mark.parametrize(
    "failed_chunk",
    [None, KbarsData(Close=[], Volume=[], ts=[])],
    ids=["missing", "empty"],
)
def test_get_kbars_returns_none_when_a_chunk_is_missing_or_empty(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failed_chunk: KbarsData | None,
    tmp_path: Path,
) -> None:
    retriever = make_retriever(price_cache_path=tmp_path / "prices.sqlite3")
    retrieve = Mock(
        side_effect=[
            KbarsData(
                Close=[30],
                Volume=[300],
                ts=[pd.Timestamp("2024-01-08").value],
            ),
            failed_chunk,
        ]
    )
    monkeypatch.setattr(retriever, "retrieve_kbars", retrieve)

    result = retriever.get_kbars("2330", datetime.date(2024, 1, 8), 55)

    assert result is None
    assert retrieve.call_count == 2
    assert "Failed to retrieve kbars chunk for 2330" in caplog.text


def test_get_kbars_keeps_first_seen_close_when_api_changes_history(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    retriever = make_retriever(price_cache_path=tmp_path / "prices.sqlite3")
    ts = pd.Timestamp("2024-01-05").value
    retrieve = Mock(
        side_effect=[
            KbarsData(Close=[100], Volume=[20], ts=[ts]),
            KbarsData(Close=[98], Volume=[25], ts=[ts]),
        ]
    )
    monkeypatch.setattr(retriever, "retrieve_kbars", retrieve)

    first_result = retriever.get_kbars(
        "2330", datetime.date(2024, 1, 8), 1
    )
    later_result = retriever.get_kbars(
        "2330", datetime.date(2024, 1, 8), 1
    )

    assert first_result is not None
    assert later_result is not None
    assert first_result.Close == [100]
    assert later_result.Close == [100]
    assert later_result.Volume == [25]


def test_preserve_first_seen_closes_rejects_mismatched_series_lengths(
    tmp_path: Path,
) -> None:
    retriever = make_retriever(price_cache_path=tmp_path / "prices.sqlite3")
    kbars = KbarsData(
        Close=[100, 101],
        Volume=[10, 11],
        ts=[pd.Timestamp("2024-01-05").value],
    )

    with pytest.raises(ValueError, match="Close and timestamp counts do not match"):
        retriever._preserve_first_seen_closes("2330", kbars)

    assert not (tmp_path / "prices.sqlite3").exists()


@pytest.mark.parametrize("date_column", ["20240105", "2024-01-05"])
def test_get_kbars_seeds_cache_from_existing_stock_data_reports(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    date_column: str,
) -> None:
    pd.DataFrame(
        {"code": [2330], "name": ["TSMC"], date_column: [100]}
    ).to_excel(tmp_path / "2024-01-08_stock_data.xlsx", sheet_name="Close Prices", index=False)
    retriever = make_retriever(price_cache_path=tmp_path / "prices.sqlite3")
    monkeypatch.setattr(
        retriever,
        "retrieve_kbars",
        lambda *_: KbarsData(
            Close=[98],
            Volume=[25],
            ts=[pd.Timestamp("2024-01-05").value],
        ),
    )

    result = retriever.get_kbars("2330", datetime.date(2024, 1, 8), 1)

    assert result is not None
    assert result.Close == [100]


def test_cache_seeding_skips_blank_closes_and_rows_without_a_code(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    pd.DataFrame(
        {
            "code": [2330, None, 50],
            "name": ["TSMC", "Blank", "ETF"],
            "20240104": [99, 1, None],
            "20240105": [100, 2, 150],
        }
    ).to_excel(tmp_path / "2024-01-08_stock_data.xlsx", sheet_name="Close Prices", index=False)
    cache = tmp_path / "prices.sqlite3"
    retriever = make_retriever(price_cache_path=cache)
    monkeypatch.setattr(
        retriever,
        "retrieve_kbars",
        lambda *_: KbarsData(Close=[98], Volume=[25], ts=[pd.Timestamp("2024-01-05").value]),
    )

    retriever.get_kbars("2330", datetime.date(2024, 1, 8), 1)

    with sqlite3.connect(cache) as connection:
        rows = connection.execute(
            "SELECT code, trade_date, close FROM close_prices ORDER BY code, trade_date"
        ).fetchall()
    assert rows == [
        ("0050", "20240105", 150.0),
        ("2330", "20240104", 99.0),
        ("2330", "20240105", 100.0),
    ]


def test_retrieve_kbars_calls_api_and_converts_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = Mock()
    api.kbars.return_value = SimpleNamespace(
        Open=[9, 10],
        High=[11, 12],
        Low=[8, 9],
        Close=[10, 11],
        Volume=[100, 120],
        ts=[1, 2],
    )
    retriever = Retriever(
        SimpleNamespace(contracts=fake_contracts({"2330": "stock"}))
    )
    retriever.api = api
    sleep = Mock()
    monkeypatch.setattr("src.retriever.time.sleep", sleep)

    result = retriever.retrieve_kbars(
        "stock", datetime.date(2024, 1, 1), datetime.date(2024, 1, 2)
    )

    assert result == KbarsData(
        Open=[9, 10],
        High=[11, 12],
        Low=[8, 9],
        Close=[10, 11],
        Volume=[100, 120],
        ts=[1, 2],
    )
    api.kbars.assert_called_once_with(
        "stock", start="2024-01-01", end="2024-01-02"
    )
    sleep.assert_called_once_with(0.1)


def _minute_ts(value: str) -> int:
    return pd.Timestamp(value).value


def test_aggregate_daily_collapses_minute_bars_into_session_ohlcv() -> None:
    kbars = KbarsData(
        Open=[100, 101, 99, 200],
        High=[102, 103, 100, 201],
        Low=[99, 100, 98, 199],
        Close=[101, 99.5, 99, 200.5],
        Volume=[10, 20, 30, 5],
        ts=[
            _minute_ts("2024-01-02 09:01"),
            _minute_ts("2024-01-02 09:02"),
            _minute_ts("2024-01-02 13:30"),
            _minute_ts("2024-01-03 09:01"),
        ],
    )

    daily = Retriever._aggregate_daily("2330", kbars)

    assert daily == KbarsData(
        Open=[100, 200],
        High=[103, 201],
        Low=[98, 199],
        Close=[99, 200.5],
        Volume=[60, 5],
        ts=[_minute_ts("2024-01-02 13:30"), _minute_ts("2024-01-03 09:01")],
    )


def test_aggregate_daily_orders_unsorted_bars_before_taking_open_and_close() -> None:
    kbars = KbarsData(
        Open=[105, 100],
        High=[106, 101],
        Low=[104, 99],
        Close=[105.5, 100.5],
        Volume=[1, 2],
        ts=[_minute_ts("2024-01-02 13:30"), _minute_ts("2024-01-02 09:01")],
    )

    daily = Retriever._aggregate_daily("2330", kbars)

    assert daily.Open == [100]
    assert daily.Close == [105.5]
    assert daily.High == [106]
    assert daily.Low == [99]


def test_aggregate_daily_keeps_missing_optional_ohlc_fields_empty() -> None:
    kbars = KbarsData(
        Close=[10, 11],
        Volume=[1, 2],
        ts=[_minute_ts("2024-01-02 09:01"), _minute_ts("2024-01-02 09:02")],
    )

    daily = Retriever._aggregate_daily("2330", kbars)

    assert daily == KbarsData(
        Close=[11],
        Volume=[3],
        ts=[_minute_ts("2024-01-02 09:02")],
    )


def test_aggregate_daily_rejects_mismatched_optional_field_lengths() -> None:
    kbars = KbarsData(
        Close=[10, 11],
        Volume=[1, 2],
        ts=[_minute_ts("2024-01-02 09:01"), _minute_ts("2024-01-02 09:02")],
        Open=[10],
    )

    with pytest.raises(ValueError, match="Open and timestamp counts do not match"):
        Retriever._aggregate_daily("2330", kbars)


def test_get_kbars_returns_daily_bars_from_minute_response(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    retriever = make_retriever(price_cache_path=tmp_path / "prices.sqlite3")
    monkeypatch.setattr(
        retriever,
        "retrieve_kbars",
        lambda *_: KbarsData(
            Open=[100, 101],
            High=[101, 103],
            Low=[99, 100],
            Close=[100.5, 102],
            Volume=[1000, 2500],
            ts=[
                _minute_ts("2024-01-08 09:01"),
                _minute_ts("2024-01-08 13:30"),
            ],
        ),
    )

    result = retriever.get_kbars("2330", datetime.date(2024, 1, 8), 1)

    assert result is not None
    assert result.Open == [100]
    assert result.High == [103]
    assert result.Low == [99]
    assert result.Close == [102]
    assert result.Volume == [3500]
    close_map = retriever.get_close_series_map({"2330": result})
    assert close_map["2330"].to_dict() == {"20240108": 102}


@pytest.mark.parametrize(
    ("now", "expected_closes"),
    [
        (datetime.datetime(2024, 1, 8, 10, 0), [100, 105]),
        (datetime.datetime(2024, 1, 8, 14, 30), [100, 100]),
        (datetime.datetime(2024, 1, 9, 9, 0), [100, 100]),
    ],
    ids=["intraday-not-cached", "after-close-cached", "next-day-cached"],
)
def test_get_kbars_does_not_cache_close_of_session_still_in_progress(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    now: datetime.datetime,
    expected_closes: list[float],
) -> None:
    retriever = make_retriever(price_cache_path=tmp_path / "prices.sqlite3")
    monkeypatch.setattr(retriever, "_current_time", lambda: now)
    ts = _minute_ts("2024-01-08 10:00")
    monkeypatch.setattr(
        retriever,
        "retrieve_kbars",
        Mock(
            side_effect=[
                KbarsData(Close=[100], Volume=[1], ts=[ts]),
                KbarsData(Close=[105], Volume=[1], ts=[ts]),
            ]
        ),
    )

    closes = [
        retriever.get_kbars("2330", datetime.date(2024, 1, 8), 1).Close[0]
        for _ in range(2)
    ]

    assert closes == expected_closes


def test_series_map_rejects_mismatched_value_and_timestamp_counts() -> None:
    kbars = {"2330": KbarsData(Close=[1, 2], Volume=[1, 2], ts=[1, 2], Open=[1])}

    with pytest.raises(ValueError, match="Open and timestamp counts do not match"):
        make_retriever().get_open_series_map(kbars)


def test_series_map_returns_empty_series_for_stock_without_bars() -> None:
    kbars = {"2330": KbarsData(Close=[], Volume=[], ts=[])}

    series = make_retriever().get_close_series_map(kbars)["2330"]

    assert series.empty


def _daily_quotes(session: datetime.date, rows: list[tuple[str, float]]) -> SimpleNamespace:
    return SimpleNamespace(
        Date=[session] * len(rows),
        Code=[code for code, _ in rows],
        Open=[close - 1 for _, close in rows],
        High=[close + 1 for _, close in rows],
        Low=[close - 2 for _, close in rows],
        Close=[close for _, close in rows],
        Volume=[1000] * len(rows),
    )


def _daily_quotes_retriever(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    responses: dict[datetime.date, object],
) -> tuple[Retriever, list[datetime.date]]:
    requested: list[datetime.date] = []

    def daily_quotes(date: datetime.date, timeout: int) -> object:
        assert timeout == Retriever.DAILY_QUOTES_TIMEOUT_MS
        requested.append(date)
        response = responses.get(date)
        if isinstance(response, Exception):
            raise response
        return response or SimpleNamespace(Date=[], Code=[])

    api = SimpleNamespace(
        contracts=fake_contracts({"2330": "stock"}),
        daily_quotes=daily_quotes,
    )
    monkeypatch.setattr("src.retriever.time.sleep", lambda _: None)
    return Retriever(api, price_cache_path=tmp_path / "prices.sqlite3"), requested


def test_get_daily_kbars_map_builds_daily_series_from_one_call_per_session(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    friday, monday = datetime.date(2024, 1, 5), datetime.date(2024, 1, 8)
    retriever, requested = _daily_quotes_retriever(
        monkeypatch,
        tmp_path,
        {
            friday: _daily_quotes(friday, [("2330", 590), ("2317", 100), ("9999", 1)]),
            monday: _daily_quotes(monday, [("2330", 600)]),
        },
    )

    result = retriever.get_daily_kbars_map(["2330", "2317"], monday, 1)

    # Newest session first, one call each.
    assert requested == [monday, friday]
    assert result is not None
    assert result["2330"] == KbarsData(
        Open=[589.0, 599.0],
        High=[591.0, 601.0],
        Low=[588.0, 598.0],
        Close=[590.0, 600.0],
        Volume=[1000.0, 1000.0],
        ts=[pd.Timestamp(friday).value, pd.Timestamp(monday).value],
    )
    assert result["2317"].Close == [100.0]
    assert "9999" not in result


def test_get_daily_kbars_map_ignores_rows_for_other_dates_and_falls_back(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # An API that ignores the date argument returns the same latest session.
    latest = datetime.date(2024, 1, 8)
    stale = _daily_quotes(latest, [("2330", 600)])
    retriever, _ = _daily_quotes_retriever(
        monkeypatch,
        tmp_path,
        {
            datetime.date(2024, 1, day): stale
            for day in (1, 2, 3, 4, 5, 8)
        },
    )

    assert retriever.get_daily_kbars_map(["2330"], latest, 5) is None
    assert "falling back to 1-minute kbars" in caplog.text


def test_get_daily_kbars_map_tolerates_failed_sessions_above_coverage(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    thursday, friday = datetime.date(2024, 1, 4), datetime.date(2024, 1, 5)
    retriever, _ = _daily_quotes_retriever(
        monkeypatch,
        tmp_path,
        {
            thursday: RuntimeError("timeout"),
            friday: _daily_quotes(friday, [("2330", 590)]),
        },
    )

    result = retriever.get_daily_kbars_map(["2330"], friday, 1)

    assert result is not None
    assert result["2330"].Close == [590.0]


def test_get_daily_kbars_map_keeps_first_seen_close(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monday = datetime.date(2024, 1, 8)
    retriever, _ = _daily_quotes_retriever(
        monkeypatch, tmp_path, {monday: _daily_quotes(monday, [("2330", 600)])}
    )
    retriever.get_daily_kbars_map(["2330"], monday, 0)
    retriever.api.daily_quotes = lambda date, timeout: _daily_quotes(monday, [("2330", 650)])

    result = retriever.get_daily_kbars_map(["2330"], monday, 0)

    assert result is not None
    assert result["2330"].Close == [600.0]


# --- daily_quotes cache -------------------------------------------------------

def _quotes_by_date(sessions: list[datetime.date], price: float = 100.0) -> dict:
    return {
        session: _daily_quotes(session, [("2330", price + i), ("2317", 50 + i)])
        for i, session in enumerate(sessions)
    }


WEEK_OF = [datetime.date(2024, 1, day) for day in (1, 2, 3, 4, 5, 8)]  # Mon..Mon


def test_daily_quotes_second_run_only_requests_new_sessions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    responses = _quotes_by_date(WEEK_OF)
    first, first_requests = _daily_quotes_retriever(monkeypatch, tmp_path, responses)
    first.get_daily_kbars_map(["2330"], datetime.date(2024, 1, 5), 4)

    second, second_requests = _daily_quotes_retriever(monkeypatch, tmp_path, responses)
    result = second.get_daily_kbars_map(["2330"], datetime.date(2024, 1, 8), 5)

    assert first_requests == WEEK_OF[4::-1]
    assert second_requests == [datetime.date(2024, 1, 8)]
    assert result is not None
    assert result["2330"].Close == [100.0, 101.0, 102.0, 103.0, 104.0, 105.0]


def test_daily_quotes_cache_holds_every_stock_and_holidays(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    responses = _quotes_by_date(WEEK_OF)
    holiday = datetime.date(2024, 1, 3)
    responses[holiday] = SimpleNamespace(Date=[], Code=[])
    first, _ = _daily_quotes_retriever(monkeypatch, tmp_path, responses)
    first.get_daily_kbars_map(["2330"], datetime.date(2024, 1, 8), 5)

    # A different stock list and the holiday are both served from the cache.
    second, requests = _daily_quotes_retriever(monkeypatch, tmp_path, responses)
    result = second.get_daily_kbars_map(["2317"], datetime.date(2024, 1, 8), 5)

    assert requests == []
    assert result is not None
    assert [pd.Timestamp(ts).date() for ts in result["2317"].ts] == [
        day for day in WEEK_OF if day != holiday
    ]


def test_daily_quotes_requests_a_recent_empty_session_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Right after the close the day's quotes may not be out yet; the empty
    # reply must not be kept as a holiday.
    friday, monday = datetime.date(2024, 1, 5), datetime.date(2024, 1, 8)
    responses = _quotes_by_date([friday, monday])
    monday_quotes = responses.pop(monday)
    retriever, requests = _daily_quotes_retriever(monkeypatch, tmp_path, responses)
    monkeypatch.setattr(retriever, "_current_time", lambda: datetime.datetime(2024, 1, 8, 14, 36))
    retriever.get_daily_kbars_map(["2330"], monday, 1)

    responses[monday] = monday_quotes
    monkeypatch.setattr(retriever, "_current_time", lambda: datetime.datetime(2024, 1, 9, 10, 0))
    result = retriever.get_daily_kbars_map(["2330"], monday, 1)
    retriever.get_daily_kbars_map(["2330"], monday, 1)

    assert requests == [monday, friday, monday]
    assert result is not None
    assert result["2330"].Close == [100.0, 101.0]


def test_daily_quotes_rechecks_a_recent_session_cached_without_data(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The cache written before this fix holds 2026-12-11 with no rows; asking
    # again repairs it, while older holidays stay cached.
    responses = _quotes_by_date(WEEK_OF)
    holiday, recent = datetime.date(2024, 1, 2), datetime.date(2024, 1, 5)
    retriever, requests = _daily_quotes_retriever(monkeypatch, tmp_path, responses)
    retriever._store_daily_quotes(holiday, [])
    retriever._store_daily_quotes(recent, [])
    for day in (datetime.date(2024, 1, 3), datetime.date(2024, 1, 4)):
        retriever._store_daily_quotes(day, [("2330", 1.0, 1.0, 1.0, 1.0, 1.0)])
    monkeypatch.setattr(retriever, "_current_time", lambda: datetime.datetime(2024, 1, 18, 17, 17))

    result = retriever.get_daily_kbars_map(["2330"], recent, 3)

    assert requests == [recent]
    assert result is not None
    assert pd.Timestamp(result["2330"].ts[-1]).date() == recent


def test_daily_quotes_does_not_cache_session_still_trading(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    responses = _quotes_by_date(WEEK_OF)
    retriever, requests = _daily_quotes_retriever(monkeypatch, tmp_path, responses)
    monkeypatch.setattr(retriever, "_current_time", lambda: datetime.datetime(2024, 1, 8, 10, 0))
    retriever.get_daily_kbars_map(["2330"], datetime.date(2024, 1, 8), 1)
    retriever.get_daily_kbars_map(["2330"], datetime.date(2024, 1, 8), 1)

    assert requests == [datetime.date(2024, 1, 8), datetime.date(2024, 1, 5),
                        datetime.date(2024, 1, 8)]


def test_daily_quotes_retries_failed_request(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    friday = datetime.date(2024, 1, 5)
    attempts: list[datetime.date] = []
    retriever, _ = _daily_quotes_retriever(monkeypatch, tmp_path, {})

    def flaky(date: datetime.date, timeout: int) -> object:
        attempts.append(date)
        if len(attempts) == 1:
            raise TimeoutError("Timeout 408")
        return _daily_quotes(date, [("2330", 590)])

    retriever.api.daily_quotes = flaky

    result = retriever.get_daily_kbars_map(["2330"], friday, 0)

    assert attempts == [friday, friday]
    assert result is not None and result["2330"].Close == [590.0]


def test_daily_quotes_stops_after_consecutive_failures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    retriever, _ = _daily_quotes_retriever(monkeypatch, tmp_path, {})
    calls: list[datetime.date] = []

    def down(date: datetime.date, timeout: int) -> object:
        calls.append(date)
        raise TimeoutError("Timeout 408")

    retriever.api.daily_quotes = down

    assert retriever.get_daily_kbars_map(["2330"], datetime.date(2024, 6, 28), 100) is None
    assert len(calls) == (
        Retriever.DAILY_QUOTES_MAX_CONSECUTIVE_FAILURES * Retriever.DAILY_QUOTES_ATTEMPTS
    )
    assert "failed 10 times in a row" in caplog.text


def test_daily_quotes_failure_streak_resets_after_success(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sessions = sorted(DateCalculator.get_workdays(datetime.date(2024, 6, 28), 30))
    # Every other session fails: never 10 in a row, so all are requested.
    responses: dict[datetime.date, object] = {
        session: (TimeoutError("x") if index % 2 else _daily_quotes(session, [("2330", 1.0)]))
        for index, session in enumerate(sessions)
    }
    retriever, requests = _daily_quotes_retriever(monkeypatch, tmp_path, responses)

    retriever.get_daily_kbars_map(["2330"], datetime.date(2024, 6, 28), 30)

    assert set(requests) == set(sessions)


def test_daily_quotes_logs_progress(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    sessions = sorted(DateCalculator.get_workdays(datetime.date(2024, 6, 28), 59))
    retriever, _ = _daily_quotes_retriever(monkeypatch, tmp_path, _quotes_by_date(sessions))

    with caplog.at_level("INFO", logger="src.retriever"):
        retriever.get_daily_kbars_map(["2330"], datetime.date(2024, 6, 28), 59)

    assert "daily_quotes: 0 of 60 sessions cached; requesting 60" in caplog.text
    progress = [line for line in caplog.text.splitlines() if "daily_quotes progress" in line]
    assert [line.split("progress: ")[1].split(" sessions")[0] for line in progress] == [
        "10/60", "20/60", "30/60", "40/60", "50/60", "60/60",
    ]
    assert progress[0].endswith("? MB traffic left)")


def test_daily_quotes_keeps_progress_when_run_is_cancelled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class Cancelled(BaseException):
        pass

    responses = _quotes_by_date(WEEK_OF)
    retriever, _ = _daily_quotes_retriever(monkeypatch, tmp_path, responses)
    answered: list[datetime.date] = []

    def cancelled_midway(date: datetime.date, timeout: int) -> object:
        if len(answered) == 2:
            raise Cancelled()
        answered.append(date)
        return responses[date]

    retriever.api.daily_quotes = cancelled_midway
    with pytest.raises(Cancelled):
        retriever.get_daily_kbars_map(["2330"], datetime.date(2024, 1, 8), 5)

    resumed, requests = _daily_quotes_retriever(monkeypatch, tmp_path, responses)
    resumed.get_daily_kbars_map(["2330"], datetime.date(2024, 1, 8), 5)

    assert answered == [datetime.date(2024, 1, 8), datetime.date(2024, 1, 5)]
    assert requests == [datetime.date(2024, 1, day) for day in (4, 3, 2, 1)]


def test_daily_quotes_skip_stocks_without_complete_prices(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Regression: NaN prices (no trades that day) were stored as NULL and
    # raised "NOT NULL constraint failed: daily_quotes.open".
    friday = datetime.date(2024, 1, 5)
    nan = float("nan")
    quotes = SimpleNamespace(
        Date=[friday] * 6,
        Code=["2330", "9999", "8888", "7777", "6666", "5555"],
        Open=[590, nan, None, 10, 0, 20],
        High=[595, nan, None, 11, 1, 21],
        Low=[585, nan, None, 9, 0, 19],
        Close=[592, nan, None, 10, 0, 20],
        Volume=[1000, 0, None, float("inf"), 5, -1],
    )
    retriever, _ = _daily_quotes_retriever(monkeypatch, tmp_path, {friday: quotes})

    result = retriever.get_daily_kbars_map(["2330", "9999", "8888"], friday, 0)

    assert result is not None
    assert list(result) == ["2330"]
    assert result["2330"].Close == [592.0]
    cached, requests = _daily_quotes_retriever(monkeypatch, tmp_path, {})
    assert cached.get_daily_kbars_map(["2330"], friday, 0)["2330"].Open == [590.0]
    assert requests == []


def test_daily_quotes_stop_when_daily_traffic_runs_low(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    sessions = sorted(DateCalculator.get_workdays(datetime.date(2024, 6, 28), 29))
    retriever, requests = _daily_quotes_retriever(monkeypatch, tmp_path, _quotes_by_date(sessions))
    remaining = iter([200, 40])  # MB left at the 10th and 20th session
    retriever.api.usage = lambda: SimpleNamespace(remaining_bytes=next(remaining) * 1024 * 1024)
    # A fake clock (one second per reading) keeps the logged elapsed time
    # independent of how fast the machine running the tests is.
    clock = iter(range(1000))
    monkeypatch.setattr("src.retriever.time.monotonic", lambda: next(clock))

    with caplog.at_level("INFO", logger="src.retriever"):
        result = retriever.get_daily_kbars_map(["2330"], datetime.date(2024, 6, 28), 29)

    assert len(requests) == 20
    # The newest 20 of 30 sessions (above coverage) are used now ...
    assert result is not None and len(result["2330"].Close) == 20
    assert "daily_quotes progress: 10/30 sessions (1 s, 200.0 MB traffic left)" in caplog.text
    assert "Stopping daily_quotes with 40.0 MB of Shioaji traffic left" in caplog.text
    # ... and the next run only fetches the 10 oldest ones.
    resumed, more = _daily_quotes_retriever(monkeypatch, tmp_path, _quotes_by_date(sessions))
    full = resumed.get_daily_kbars_map(["2330"], datetime.date(2024, 6, 28), 29)
    assert sorted(more) == sessions[:10]
    assert full is not None and len(full["2330"].Close) == 30


def test_daily_quotes_continue_when_usage_is_unavailable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sessions = sorted(DateCalculator.get_workdays(datetime.date(2024, 6, 28), 19))
    retriever, requests = _daily_quotes_retriever(monkeypatch, tmp_path, _quotes_by_date(sessions))

    def broken_usage() -> object:
        raise RuntimeError("usage endpoint down")

    retriever.api.usage = broken_usage

    assert retriever.get_daily_kbars_map(["2330"], datetime.date(2024, 6, 28), 19) is not None
    assert len(requests) == 20


def test_current_time_is_taiwan_time_on_a_utc_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    # 09:10 UTC on a GitHub runner is 17:10 in Taiwan, after the session closed.
    utc_now = datetime.datetime(2026, 11, 2, 9, 10, tzinfo=datetime.timezone.utc)

    class FakeDatetime(datetime.datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return utc_now.astimezone(tz)

    monkeypatch.setattr(
        "src.clock.datetime",
        SimpleNamespace(datetime=FakeDatetime, timezone=datetime.timezone),
    )
    retriever = make_retriever()

    assert retriever._current_time() == datetime.datetime(2026, 11, 2, 17, 10)
    assert retriever._is_final_session("20261102")
