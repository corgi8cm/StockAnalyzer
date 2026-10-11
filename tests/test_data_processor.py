from datetime import date
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest

from src.data_processor import (
    CSVReader,
    DateCalculator,
    NumericConverter,
    StockCodeFetcher,
    StockFilter,
)
from src.models import StockCode


def test_csv_reader_uses_first_working_encoding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = pd.DataFrame({"value": [1]})
    calls: list[str] = []

    def fake_read_csv(path: Path, encoding: str, **kwargs: object) -> pd.DataFrame:
        calls.append(encoding)
        if encoding != "cp950":
            raise UnicodeDecodeError(encoding, b"\x80", 0, 1, "invalid byte")
        return expected

    monkeypatch.setattr("src.data_processor.pd.read_csv", fake_read_csv)

    assert CSVReader.read_auto_encoding(Path("input.csv")) is expected
    assert calls == ["utf-8", "cp950"]


def test_csv_reader_uses_replacement_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = pd.DataFrame({"value": [1]})
    calls: list[tuple[str, dict[str, object]]] = []

    def fake_read_csv(
        path: Path, encoding: str, **kwargs: object
    ) -> pd.DataFrame:
        calls.append((encoding, kwargs))
        if len(calls) < 5:
            raise UnicodeDecodeError(encoding, b"\x80", 0, 1, "invalid byte")
        return expected

    monkeypatch.setattr("src.data_processor.pd.read_csv", fake_read_csv)

    assert CSVReader.read_auto_encoding(Path("input.csv")) is expected
    assert calls[-1] == (
        "latin1",
        {"engine": "python", "errors": "replace"},
    )


def test_numeric_converter_handles_commas_dashes_and_invalid_values() -> None:
    converted = NumericConverter.to_num(
        pd.Series(["1,234", "--", "not-a-number", None])
    )

    assert converted.tolist() == [1234, 0, 0, 0]


def test_stock_code_fetcher_parses_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = Mock()
    response.json.return_value = {
        "tables": [{}, {}, {}, {}, {}, {}, {}, {}, {"data": [["2330", "TSMC"]]}]
    }
    get = Mock(return_value=response)
    monkeypatch.setattr("src.data_processor.requests.get", get)

    assert StockCodeFetcher.fetch_from_url("https://example.test/stocks") == [
        StockCode("2330", "TSMC")
    ]
    get.assert_called_once_with("https://example.test/stocks")


@pytest.mark.parametrize(
    ("start_date", "workdays", "expected"),
    [
        (date(2024, 1, 8), 1, date(2024, 1, 5)),
        (date(2024, 1, 8), 3, date(2024, 1, 3)),
        (date(2024, 1, 8), 0, date(2024, 1, 8)),
    ],
)
def test_get_workdays_before(
    start_date: date, workdays: int, expected: date
) -> None:
    assert DateCalculator.get_workdays_before(start_date, workdays) == expected


def test_get_workdays_returns_start_date_then_prior_workdays() -> None:
    assert DateCalculator.get_workdays(date(2024, 1, 8), 3) == [
        date(2024, 1, 8),
        date(2024, 1, 5),
        date(2024, 1, 4),
        date(2024, 1, 3),
    ]


def test_timestamp_to_date_converts_nanoseconds() -> None:
    timestamp = pd.Timestamp("2024-01-02").value

    assert DateCalculator.timestamp_to_date(timestamp) == "2024-01-02"


def test_stock_filter_applies_registered_logic() -> None:
    stocks = [
        StockCode("2330", "TSMC"),
        StockCode("0050", "ETF"),
        StockCode("2317", "Hon Hai"),
    ]
    stock_filter = StockFilter()
    stock_filter.register_logic(lambda stock: stock.code.startswith("23"))

    assert stock_filter.filter(stocks) == [stocks[0], stocks[2]]


def test_stock_filter_without_logic_returns_empty_list() -> None:
    assert StockFilter().filter([StockCode("2330", "TSMC")]) == []
