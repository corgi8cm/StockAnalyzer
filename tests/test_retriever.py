import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pandas as pd
import pytest

from src.retriever import KbarsData, Retriever


def make_retriever(
    stocks: dict[str, object] | None = None,
    price_cache_path: Path | None = None,
) -> Retriever:
    api = SimpleNamespace(
        Contracts=SimpleNamespace(Stocks=stocks if stocks is not None else {"2330": "stock"})
    )
    return Retriever(api, price_cache_path=price_cache_path)


def test_retriever_requires_stock_contracts() -> None:
    api = SimpleNamespace(Contracts=SimpleNamespace(Stocks=None))

    with pytest.raises(ValueError, match="Stock contract not found"):
        Retriever(api)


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
        SimpleNamespace(Contracts=SimpleNamespace(Stocks={"2330": "stock"}))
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
