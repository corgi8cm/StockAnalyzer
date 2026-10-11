import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from src.retriever import KbarsData, Retriever


def make_retriever(stocks: dict[str, object] | None = None) -> Retriever:
    api = SimpleNamespace(
        Contracts=SimpleNamespace(Stocks=stocks if stocks is not None else {"2330": "stock"})
    )
    return Retriever(api)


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
        )
    }

    close = retriever.get_close_series_map(kbars)["2330"]
    volume = retriever.get_volume_series_map(kbars)["2330"]

    assert close.index.tolist() == ["20240101", "20240102", "20240103"]
    assert close.tolist() == [10, 20, 30]
    assert volume.index.tolist() == close.index.tolist()
    assert volume.tolist() == [100, 200, 300]


def test_get_kbars_computes_range_and_warns_on_stale_data(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    retriever = make_retriever()
    kbars = KbarsData(
        Close=[100],
        Volume=[20],
        ts=[pd.Timestamp("2024-01-04").value],
    )
    retrieve = Mock(return_value=kbars)
    monkeypatch.setattr(retriever, "retrieve_kbars", retrieve)

    result = retriever.get_kbars("2330", datetime.date(2024, 1, 8), 1)

    assert result is kbars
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


def test_retrieve_kbars_calls_api_and_converts_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = Mock()
    api.kbars.return_value = SimpleNamespace(
        Close=[10, 11], Volume=[100, 120], ts=[1, 2]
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

    assert result == KbarsData(Close=[10, 11], Volume=[100, 120], ts=[1, 2])
    api.kbars.assert_called_once_with(
        "stock", start="2024-01-01", end="2024-01-02"
    )
    sleep.assert_called_once_with(0.1)
