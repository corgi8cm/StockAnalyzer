import datetime
import logging
from datetime import date
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest
import requests

from src.data_processor import (
    CSVReader,
    DateCalculator,
    NumericConverter,
    StockCodeFetcher,
    StockFilter,
    in_date_order,
    normalize_stock_code,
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
        {"engine": "python", "encoding_errors": "replace"},
    )


def test_csv_reader_reads_real_big5_file(tmp_path: Path) -> None:
    path = tmp_path / "income.csv"
    path.write_bytes("公司代號,公司名稱\n2330,台積電\n".encode("cp950"))

    frame = CSVReader.read_auto_encoding(path)

    assert frame.columns.tolist() == ["公司代號", "公司名稱"]
    assert frame.loc[0, "公司名稱"] == "台積電"


def test_csv_reader_fallback_kwargs_are_accepted_by_pandas(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    path = tmp_path / "input.csv"
    path.write_text("value\n1\n", encoding="utf-8")
    real_read_csv = pd.read_csv
    calls: list[str] = []

    def failing_until_fallback(
        csv_path: Path, encoding: str, **kwargs: object
    ) -> pd.DataFrame:
        calls.append(encoding)
        if not kwargs:
            raise UnicodeDecodeError(encoding, bytes([0x80]), 0, 1, "invalid byte")
        return real_read_csv(csv_path, encoding=encoding, **kwargs)

    monkeypatch.setattr("src.data_processor.pd.read_csv", failing_until_fallback)

    frame = CSVReader.read_auto_encoding(path)

    assert frame["value"].tolist() == [1]
    assert calls == ["utf-8", "cp950", "big5", "latin1", "latin1"]


def test_csv_reader_propagates_file_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read_csv = Mock(side_effect=OSError("disk unavailable"))
    monkeypatch.setattr("src.data_processor.pd.read_csv", read_csv)

    with pytest.raises(OSError, match="disk unavailable"):
        CSVReader.read_auto_encoding(Path("input.csv"))

    assert read_csv.call_count == 1


def test_csv_reader_rejects_an_empty_csv(tmp_path: Path) -> None:
    empty_csv = tmp_path / "empty.csv"
    empty_csv.touch()

    with pytest.raises(pd.errors.EmptyDataError):
        CSVReader.read_auto_encoding(empty_csv)


def test_numeric_converter_handles_commas_dashes_and_invalid_values() -> None:
    converted = NumericConverter.to_num(
        pd.Series(["1,234", "--", "not-a-number", None])
    )

    assert converted.tolist() == [1234, 0, 0, 0]


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([], []),
        (["", "NaN", "inf", "-"], [0, 0, 0, 0]),
        (["1.25", "-2.5", "1,000.75"], [1.25, -2.5, 1000.75]),
    ],
)
def test_numeric_converter_handles_edge_values(
    values: list[str], expected: list[float]
) -> None:
    assert NumericConverter.to_num(pd.Series(values)).tolist() == expected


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
    get.assert_called_once_with("https://example.test/stocks", timeout=15)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"tables": []},
        {"tables": [{}, {}, {}, {}, {}, {}, {}, {}, {"data": None}]},
    ],
)
def test_stock_code_fetcher_rejects_unexpected_response_shapes(
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, object],
    caplog: pytest.LogCaptureFixture,
) -> None:
    response = Mock()
    response.json.return_value = payload
    response.text = '{"message": "unexpected response"}'
    monkeypatch.setattr(
        "src.data_processor.requests.get", Mock(return_value=response)
    )

    with caplog.at_level(logging.ERROR, logger="src.data_processor"):
        with pytest.raises(ValueError, match="unexpected format"):
            StockCodeFetcher.fetch_from_url("https://example.test/stocks")

    assert '{"message": "unexpected response"}' in caplog.text


def test_stock_code_fetcher_truncates_logged_response_content(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    response = Mock()
    response.json.return_value = {}
    response.text = "x" * (StockCodeFetcher.MAX_RESPONSE_LOG_LENGTH + 100)
    monkeypatch.setattr(
        "src.data_processor.requests.get", Mock(return_value=response)
    )

    with caplog.at_level(logging.ERROR, logger="src.data_processor"):
        with pytest.raises(ValueError, match="unexpected format"):
            StockCodeFetcher.fetch_from_url("https://example.test/stocks")

    assert "Response content (truncated)" in caplog.text
    assert "x" * StockCodeFetcher.MAX_RESPONSE_LOG_LENGTH in caplog.text
    assert "x" * (StockCodeFetcher.MAX_RESPONSE_LOG_LENGTH + 1) not in caplog.text


def test_stock_code_fetcher_propagates_http_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = Mock()
    response.raise_for_status.side_effect = requests.HTTPError("service unavailable")
    monkeypatch.setattr(
        "src.data_processor.requests.get", Mock(return_value=response)
    )

    with pytest.raises(requests.HTTPError, match="service unavailable"):
        StockCodeFetcher.fetch_from_url("https://example.test/stocks")


def test_stock_code_fetcher_skips_incomplete_rows_and_allows_empty_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = Mock()
    response.json.return_value = {
        "tables": [{}, {}, {}, {}, {}, {}, {}, {}, {"data": [["2330"]]}]
    }
    monkeypatch.setattr(
        "src.data_processor.requests.get", Mock(return_value=response)
    )

    assert StockCodeFetcher.fetch_from_url("https://example.test/stocks") == []


def test_stock_filter_does_not_duplicate_stock_matching_multiple_logics() -> None:
    stock = StockCode("2330", "TSMC")
    stock_filter = StockFilter()
    stock_filter.register_logic(lambda item: item.code.startswith("2"))
    stock_filter.register_logic(lambda item: item.name == "TSMC")

    assert stock_filter.filter([stock]) == [stock]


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


@pytest.mark.parametrize(
    ("date_string", "expected"),
    [
        ("20240131", date(2024, 1, 31)),
        ("2024-01-31", date(2024, 1, 31)),
        (" 20240131 ", date(2024, 1, 31)),
        ("2024-02-30", None),
        ("not-a-date", None),
    ],
)
def test_parse_date(date_string: str, expected: date | None) -> None:
    assert DateCalculator.parse_date(date_string) == expected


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


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (2330, "2330"),
        (2330.0, "2330"),
        (50, "0050"),
        (50.0, "0050"),
        ("50.0", "0050"),
        (" 0056 ", "0056"),
        ("00878", "00878"),
        ("2881A", "2881A"),
        ("", None),
        (None, None),
        (float("nan"), None),
    ],
)
def test_normalize_stock_code(value: object, expected: str | None) -> None:
    assert normalize_stock_code(value) == expected


@pytest.mark.parametrize(
    ("labels", "expected"),
    [
        ([20250812, 20250814, 20250813], [20250812, 20250813, 20250814]),
        (["2025-08-14", "2025-08-12"], ["2025-08-12", "2025-08-14"]),
        (
            [datetime.datetime(2025, 8, 14), datetime.date(2025, 8, 13)],
            [datetime.date(2025, 8, 13), datetime.datetime(2025, 8, 14)],
        ),
        (["d2", "d10", "d1"], ["d2", "d10", "d1"]),
    ],
)
def test_in_date_order_sorts_session_labels_and_keeps_other_labels(
    labels: list[object], expected: list[object]
) -> None:
    assert in_date_order(labels) == expected
