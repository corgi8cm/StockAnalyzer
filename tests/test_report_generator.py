from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.report_generator import (
    CalculationReportBuilder,
    FundamentalsReportBuilder,
    StockDataReportBuilder,
)


def write_fundamentals_csv_files(directory: Path) -> tuple[Path, Path, Path]:
    income = directory / "income.csv"
    balance = directory / "balance.csv"
    cash = directory / "cash.csv"
    pd.DataFrame(
        {
            " 公司代號 ": [" 2330 "],
            "公司名稱": [" TSMC "],
            "基本每股盈餘（元）": ["10.5"],
            "營業利益（損失）": ["100"],
            "稅前淨利（淨損）": ["200"],
            "所得稅費用（利益）": ["20"],
            "淨利（淨損）歸屬於母公司業主": ["50"],
        }
    ).to_csv(income, index=False)
    pd.DataFrame(
        {
            "公司代號": ["2330"],
            "資產總計": ["1,000"],
            "流動負債": ["200"],
            "歸屬於母公司業主之權益合計": ["500"],
        }
    ).to_csv(balance, index=False)
    pd.DataFrame(
        {
            "公司代號": ["2330"],
            "營業活動之淨現金流入（流出）": ["300"],
        }
    ).to_csv(cash, index=False)
    return income, balance, cash


def test_fundamentals_report_builder_requires_input_files() -> None:
    with pytest.raises(ValueError, match="Income, balance, and cash flow files"):
        FundamentalsReportBuilder().build()


def test_fundamentals_report_builder_merges_calculates_and_exports(
    tmp_path: Path,
) -> None:
    income, balance, cash = write_fundamentals_csv_files(tmp_path)
    output = tmp_path / "fundamentals.xlsx"
    builder = FundamentalsReportBuilder()
    assert builder.set_income_file(income) is builder
    assert builder.set_balance_file(balance) is builder
    assert builder.set_cash_file(cash) is builder
    assert builder.set_output_file(output) is builder

    result = builder.build()

    assert result.to_dict(orient="records") == [
        {
            "code": "2330",
            "name": "TSMC",
            "eps": 10.5,
            "operating_income": 100,
            "operating_cash_flow": 300,
            "ROE (%)": 10.0,
            "ROIC (%)": 11.25,
        }
    ]
    assert output.exists()
    saved = pd.read_excel(output)
    saved["code"] = saved["code"].astype(str)
    pd.testing.assert_frame_equal(saved, result, check_dtype=False)


def test_fundamentals_metrics_handle_zero_equity_and_nonpositive_capital() -> None:
    source = pd.DataFrame(
        {
            "equity_parent": [0, 100],
            "net_income_parent": [10, 10],
            "pretax_income": [0, 100],
            "tax_expense": [0, 80],
            "operating_income": [10, 10],
            "total_assets": [100, 50],
            "current_liabilities": [50, 50],
        }
    )

    result = FundamentalsReportBuilder._calculate_metrics(source)

    assert np.isnan(result.loc[0, "ROE (%)"])
    assert result.loc[0, "ROIC (%)"] == 20
    assert result.loc[1, "ROE (%)"] == 10
    assert np.isnan(result.loc[1, "ROIC (%)"])


def test_stock_data_report_builder_writes_registered_sheets_in_code_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    ranked = pd.DataFrame(
        {"code": [2330, 2317], "name": ["TSMC", "Hon Hai"]}
    )
    close_map = {
        "2317": pd.Series({"2024-01-01": 100}),
        "2330": pd.Series({"2024-01-01": 500}),
    }
    volume_map = {
        "2317": pd.Series({"2024-01-01": 10}),
        "2330": pd.Series({"2024-01-01": 50}),
    }
    builder = StockDataReportBuilder()
    assert builder.set_code_name_map(
        {"2330": "TSMC", "2317": "Hon Hai"}
    ) is builder
    assert builder.register_sheet("Fundamentals", ranked) is builder
    assert builder.register_sheet("Close Prices", close_map) is builder
    assert builder.register_sheet("Volume", volume_map) is builder
    ranked.loc[0, "name"] = "changed after setter"

    builder.build("2024-01-02")

    output = tmp_path / "output" / "2024-01-02_stock_data.xlsx"
    assert output.exists()
    with pd.ExcelFile(output) as workbook:
        fundamentals = pd.read_excel(workbook, sheet_name="Fundamentals")
        closes = pd.read_excel(workbook, sheet_name="Close Prices")
        volumes = pd.read_excel(workbook, sheet_name="Volume")
    assert fundamentals["name"].tolist() == ["TSMC", "Hon Hai"]
    assert closes[["code", "name"]].values.tolist() == [
        [2330, "TSMC"],
        [2317, "Hon Hai"],
    ]
    assert closes["2024-01-01"].tolist() == [500, 100]
    assert volumes["2024-01-01"].tolist() == [50, 10]


def test_calculation_report_builder_copies_data_and_skips_empty_crossovers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    data = pd.DataFrame({"code": ["2330"], "value": [1]})
    empty = pd.DataFrame()
    builder = CalculationReportBuilder()
    assert builder.register_sheet("Fundamentals", data) is builder
    builder.register_sheet("Empty Crossovers", empty)
    data.loc[0, "value"] = 2

    builder.build("2024-01-02")

    output = tmp_path / "output" / "2024-01-02_calculate_report.xlsx"
    assert output.exists()
    with pd.ExcelFile(output) as workbook:
        assert workbook.sheet_names == ["Fundamentals"]
        result = pd.read_excel(workbook, sheet_name="Fundamentals")
    assert result["value"].tolist() == [1]


def test_stock_data_report_builder_keeps_sessions_in_date_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The first stock missed a session, which pandas would append last.
    monkeypatch.chdir(tmp_path)
    close_map = {
        "2317": pd.Series({"20250812": 100, "20250814": 102}),
        "2330": pd.Series({"20250812": 500, "20250813": 501, "20250814": 502}),
    }
    builder = StockDataReportBuilder().set_code_name_map({"2317": "Hon Hai", "2330": "TSMC"})
    builder.register_sheet("Close Prices", close_map)

    builder.build("2025-08-14")

    closes = pd.read_excel(tmp_path / "output" / "2025-08-14_stock_data.xlsx")
    assert [str(column) for column in closes.columns] == [
        "code", "name", "20250812", "20250813", "20250814",
    ]
    assert closes.iloc[1, 2:].tolist() == [500, 501, 502]
