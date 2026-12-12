"""Report generation and DataFrame manipulation utilities."""

import logging
from pathlib import Path

import numpy as np
import pandas as pd

from src.constants import (
    CALCULATION_REPORT_FILENAME_SUFFIX,
    STOCK_DATA_FILENAME_SUFFIX,
)
from src.data_processor import CSVReader, NumericConverter, in_date_order
from src.paths import dated_output

logger: logging.Logger = logging.getLogger(__name__)


class FundamentalsReportBuilder:
    """Builder for fundamentals report (Builder Pattern)."""

    def __init__(self) -> None:
        """Initialize an empty report builder."""
        self.income_file: Path | None = None
        self.balance_file: Path | None = None
        self.cash_file: Path | None = None
        self.output_file: Path | None = None

    def set_income_file(self, path: Path) -> "FundamentalsReportBuilder":
        """Set income statement file path."""
        self.income_file = path
        return self

    def set_balance_file(self, path: Path) -> "FundamentalsReportBuilder":
        """Set balance sheet file path."""
        self.balance_file = path
        return self

    def set_cash_file(self, path: Path) -> "FundamentalsReportBuilder":
        """Set cash flow statement file path."""
        self.cash_file = path
        return self

    def set_output_file(self, path: Path) -> "FundamentalsReportBuilder":
        """Set output file path."""
        self.output_file = path
        return self

    def build(self) -> pd.DataFrame:
        """Build and generate the fundamentals report.

        Returns
        -------
        pd.DataFrame
            The fundamentals report dataframe.
        """
        if (
            self.income_file is None
            or self.balance_file is None
            or self.cash_file is None
        ):
            raise ValueError("Income, balance, and cash flow files must be set")

        output_df = self.build_from_frames(
            CSVReader.read_auto_encoding(self.income_file),
            CSVReader.read_auto_encoding(self.balance_file),
            CSVReader.read_auto_encoding(self.cash_file),
        )

        if self.output_file:
            output_df.to_excel(self.output_file, index=False)
            logger.info(f"Saved fundamentals report to {self.output_file}")

        return output_df

    @classmethod
    def build_from_frames(
        cls, df_inc: pd.DataFrame, df_bal: pd.DataFrame, df_cash: pd.DataFrame
    ) -> pd.DataFrame:
        """The fundamentals report of statements that are already read."""
        # Clean column names
        df_inc.columns = df_inc.columns.str.strip()
        df_bal.columns = df_bal.columns.str.strip()
        df_cash.columns = df_cash.columns.str.strip()

        # Extract income data
        inc_clean = cls._extract_income_data(df_inc)

        # Extract balance data
        bal_clean = cls._extract_balance_data(df_bal)

        # Extract cash data
        cash_clean = cls._extract_cash_data(df_cash)

        # Merge data
        df_financial = pd.merge(inc_clean, bal_clean, on="code", how="inner")
        df_financial = pd.merge(df_financial, cash_clean, on="code", how="inner")

        # Calculate financial metrics
        df_financial = cls._calculate_metrics(df_financial)

        # Prepare output
        return df_financial[
            [
                "code",
                "name",
                "eps",
                "operating_income",
                "operating_cash_flow",
                "ROE (%)",
                "ROIC (%)"
            ]
        ].copy()

    @staticmethod
    def _parent_share(df: pd.DataFrame, parent: str, total: str) -> pd.Series:
        """The ``parent`` column, or ``total`` where it is blank: companies
        without minority shareholders often file only the total."""
        values = df[parent]
        if total in df:
            blank = values.isna() | values.astype(str).str.strip().isin(("", "-", "--"))
            values = values.mask(blank, df[total])
        return NumericConverter.to_num(values)

    @staticmethod
    def _extract_income_data(df: pd.DataFrame) -> pd.DataFrame:
        """Extract and clean income statement data."""
        inc_clean = pd.DataFrame()
        inc_clean["code"] = df["公司代號"].astype(str).str.strip()
        inc_clean["name"] = df["公司名稱"].astype(str).str.strip()
        inc_clean["eps"] = NumericConverter.to_num(df["基本每股盈餘（元）"])
        inc_clean["operating_income"] = NumericConverter.to_num(df["營業利益（損失）"])
        inc_clean["pretax_income"] = NumericConverter.to_num(df["稅前淨利（淨損）"])
        inc_clean["tax_expense"] = NumericConverter.to_num(df["所得稅費用（利益）"])
        inc_clean["net_income_parent"] = FundamentalsReportBuilder._parent_share(
            df, "淨利（淨損）歸屬於母公司業主", "本期淨利（淨損）"
        )
        return inc_clean

    @staticmethod
    def _extract_balance_data(df: pd.DataFrame) -> pd.DataFrame:
        """Extract and clean balance sheet data."""
        bal_clean = pd.DataFrame()
        bal_clean["code"] = df["公司代號"].astype(str).str.strip()
        bal_clean["total_assets"] = NumericConverter.to_num(df["資產總計"])
        bal_clean["current_liabilities"] = NumericConverter.to_num(df["流動負債"])
        bal_clean["equity_parent"] = FundamentalsReportBuilder._parent_share(
            df, "歸屬於母公司業主之權益合計", "權益總計"
        )
        return bal_clean

    @staticmethod
    def _extract_cash_data(df: pd.DataFrame) -> pd.DataFrame:
        """Extract and clean cash flow statement data."""
        cash_clean = pd.DataFrame()
        cash_clean["code"] = df["公司代號"].astype(str).str.strip()
        cash_clean["operating_cash_flow"] = NumericConverter.to_num(df["營業活動之淨現金流入（流出）"])
        return cash_clean

    @staticmethod
    def _calculate_metrics(df: pd.DataFrame) -> pd.DataFrame:
        """Calculate ROE and ROIC metrics, rounded to 2 decimal places."""
        df["ROE (%)"] = np.where(
            df["equity_parent"] != 0,
            np.round((df["net_income_parent"] / df["equity_parent"]) * 100, 2),
            np.nan,
        )

        # Calculate tax rate
        tax_rate = np.where(
            df["pretax_income"] > 0,
            df["tax_expense"] / df["pretax_income"],
            0,
        )
        tax_rate = np.clip(tax_rate, 0, 0.5)

        # Calculate ROIC
        nopat = df["operating_income"] * (1 - tax_rate)
        ic = df["total_assets"] - df["current_liabilities"]
        df["ROIC (%)"] = np.where(
            ic > 0,
            np.round((nopat / ic) * 100, 2),
            np.nan,
        )

        return df


class StockDataReportBuilder:
    """Builder for stock data report (Builder Pattern)."""

    def __init__(self) -> None:
        """Initialize an empty stock-data report builder."""
        self.code_name_map: dict[str, str] | None = None
        self.registered_sheets: dict[
            str, pd.DataFrame | dict[str, pd.Series]
        ] = {}

    def set_code_name_map(
        self,
        code_name_map: dict[str, str],
    ) -> "StockDataReportBuilder":
        """Set the mapping of stock codes to names."""
        self.code_name_map = code_name_map.copy()
        return self

    def register_sheet(
        self,
        sheet_name: str,
        data: pd.DataFrame | dict[str, pd.Series],
    ) -> "StockDataReportBuilder":
        """Register a sheet to be included in the final report."""
        if sheet_name in self.registered_sheets:
            raise ValueError(f"Sheet '{sheet_name}' is already registered.")
        if isinstance(data, pd.DataFrame):
            self.registered_sheets[sheet_name] = data.copy()
            return self

        for code, series in data.items():
            if not isinstance(series, pd.Series):
                raise ValueError(
                    f"Expected a pandas Series for {code}, got {type(series)}"
                )
        self.registered_sheets[sheet_name] = data.copy()
        return self

    def build(self, date: str) -> Path:
        """Write the stock data report and return its path."""
        if self.code_name_map is None:
            raise ValueError("Code-name mapping must be set before building the report")

        output_path = dated_output(date, STOCK_DATA_FILENAME_SUFFIX)
        with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
            for sheet_name, data in self.registered_sheets.items():
                if isinstance(data, pd.DataFrame):
                    df = data.copy()
                else:
                    df = pd.DataFrame.from_dict(data, orient="index")
                    # The union of the stocks' dates puts a session the first
                    # stock lacks at the end, so put the sessions back in order.
                    df = df.reindex(
                        index=list(self.code_name_map),
                        columns=in_date_order(df.columns),
                    )
                    df.insert(0, "code", df.index)
                    df.insert(1, "name", df["code"].map(self.code_name_map))
                df.to_excel(writer, sheet_name=sheet_name, index=False)
        logger.info("Saved stock kbar data to %s", output_path)
        return output_path


class CalculationReportBuilder:
    """Builder for calculation report (Builder Pattern)."""

    def __init__(self) -> None:
        """Initialize an empty calculation report builder."""
        self.sheets: list[tuple[str, pd.DataFrame]] = []

    def register_sheet(
        self,
        sheet_name: str,
        df: pd.DataFrame,
    ) -> "CalculationReportBuilder":
        """Register a sheet to be included in the final report."""
        if any(name == sheet_name for name, _ in self.sheets):
            raise ValueError(f"Sheet '{sheet_name}' is already registered.")
        self.sheets.append((sheet_name, df.copy()))
        return self

    def build(self, date: str) -> Path:
        """Write the technical analysis report and return its path."""
        output_path = dated_output(date, CALCULATION_REPORT_FILENAME_SUFFIX)
        logger.info("Saving technical analysis reports to %s...", output_path)
        with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
            for sheet_name, df in self.sheets:
                if df is not None:
                    # Skip empty crossover sheets to keep the report clean
                    if "Crossovers" in sheet_name and df.empty:
                        continue
                    df.to_excel(writer, sheet_name=sheet_name, index=False)
        logger.info("Saved technical analysis report to %s", output_path)
        return output_path
