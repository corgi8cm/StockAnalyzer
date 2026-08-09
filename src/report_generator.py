"""Report generation and DataFrame manipulation utilities."""

import logging
import numpy as np
import pandas as pd
import pdb
from pathlib import Path
from typing import Optional, List, Dict, Tuple

from src.models import AnalysisConfig
from src.data_processor import CSVReader, NumericConverter, DateCalculator

logger = logging.getLogger(__name__)


class FundamentalsReportBuilder:
    """Builder for fundamentals report (Builder Pattern)."""
    
    def __init__(self):
        self.income_file: Path = None
        self.balance_file: Path = None
        self.cash_file: Path = None
        self.output_file: Path = None
    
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
        if not self.income_file or not self.balance_file or not self.cash_file:
            raise ValueError("Income, balance, and cash flow files must be set")
        
        # Read files
        df_inc = CSVReader.read_auto_encoding(self.income_file)
        df_bal = CSVReader.read_auto_encoding(self.balance_file)
        df_cash = CSVReader.read_auto_encoding(self.cash_file)
        
        # Clean column names
        df_inc.columns = df_inc.columns.str.strip()
        df_bal.columns = df_bal.columns.str.strip()
        df_cash.columns = df_cash.columns.str.strip()
        
        # Extract income data
        inc_clean = self._extract_income_data(df_inc)
        
        # Extract balance data
        bal_clean = self._extract_balance_data(df_bal)
        
        # Extract cash data
        cash_clean = self._extract_cash_data(df_cash)
        
        # Merge data
        df_financial = pd.merge(inc_clean, bal_clean, on="code", how="inner")
        df_financial = pd.merge(df_financial, cash_clean, on="code", how="inner")
        
        # Calculate financial metrics
        df_financial = self._calculate_metrics(df_financial)
        
        # Prepare output
        output_df = df_financial[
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
        
        if self.output_file:
            output_df.to_excel(self.output_file, index=False)
            logger.info(f"Saved fundamentals report to {self.output_file}")
        
        return output_df
    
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
        inc_clean["net_income_parent"] = NumericConverter.to_num(df["淨利（淨損）歸屬於母公司業主"])
        return inc_clean
    
    @staticmethod
    def _extract_balance_data(df: pd.DataFrame) -> pd.DataFrame:
        """Extract and clean balance sheet data."""
        bal_clean = pd.DataFrame()
        bal_clean["code"] = df["公司代號"].astype(str).str.strip()
        bal_clean["total_assets"] = NumericConverter.to_num(df["資產總計"])
        bal_clean["current_liabilities"] = NumericConverter.to_num(df["流動負債"])
        bal_clean["equity_parent"] = NumericConverter.to_num(df["歸屬於母公司業主之權益合計"])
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
    
    def __init__(self):
        self.close_series_map: Dict[str, pd.Series] = None
        self.volume_series_map: Dict[str, pd.Series] = None
        self.df_ranked: pd.DataFrame = None
    
    def set_close_series_map(self, close_series_map: Dict[str, pd.Series]) -> "StockDataReportBuilder":
        """Set the close price series map."""
        self.close_series_map = close_series_map
        return self
    
    def set_volume_series_map(self, volume_series_map: Dict[str, pd.Series]) -> "StockDataReportBuilder":
        """Set the volume series map."""
        self.volume_series_map = volume_series_map
        return self
    
    def set_ranked_df(self, df: pd.DataFrame) -> "StockDataReportBuilder":
        """Set the ranked dataframe."""
        self.df_ranked = df.copy()
        return self
    
    def build(self, date: str):
        """Build the stock data report."""
        if not self.close_series_map or not self.volume_series_map or self.df_ranked is None:
            logger.warning("Close series, volume series, and ranked dataframe must be set")
        
        df_close = pd.DataFrame.from_dict(
            self.close_series_map, orient="index"
        ) if len(self.close_series_map) else pd.DataFrame()
        df_volume = pd.DataFrame.from_dict(
            self.volume_series_map, orient="index"
        ) if len(self.volume_series_map) else pd.DataFrame()

        # Ensure row order aligns with df_ranked
        ranked_codes_str = [str(x) for x in self.df_ranked["code"]]
        if not df_close.empty:
            df_close = df_close.reindex(ranked_codes_str)
        if not df_volume.empty:
            df_volume = df_volume.reindex(ranked_codes_str)

        # Add code and stock names columns so sheets align with Fundamentals
        if not df_close.empty:
            df_close.insert(0, "code", df_close.index)
        if not df_volume.empty:
            df_volume.insert(0, "code", df_volume.index)

        name_map = {
            str(c): n for c, n in zip(self.df_ranked["code"], self.df_ranked["name"]) 
        }
        if not df_close.empty:
            df_close.insert(
                1, "name", df_close["code"].map(lambda k: name_map.get(k, ""))
            )
        if not df_volume.empty:
            df_volume.insert(
                1, "name", df_volume["code"].map(lambda k: name_map.get(k, ""))
            )

        # Save to Excel named as requested
        filename = f"{date}_stock_data.xlsx"
        with pd.ExcelWriter(filename, engine="openpyxl") as writer:
            self.df_ranked.to_excel(writer, sheet_name="Fundamentals", index=False)
            df_close.to_excel(writer, sheet_name="Close Prices", index=False)
            df_volume.to_excel(writer, sheet_name="Volume", index=False)
        logger.info(f"Saved stock kbar data to {filename}")

    
class CalculationReportBuilder:
    """Builder for calculation report (Builder Pattern)."""
    
    def __init__(self):
        self.sheets: List[Tuple[str, pd.DataFrame]] = []

    def register_sheet(self, sheet_name: str, df: pd.DataFrame) -> "CalculationReportBuilder":
        """Register a sheet to be included in the final report."""
        self.sheets.append((sheet_name, df.copy()))
        return self

    def build(self, date: str) -> None:
        """Build the technical analysis report and save to Excel."""
        filename = f"{date}_calculate_report.xlsx"
        logger.info(f"Saving technical analysis reports to {filename}...")
        with pd.ExcelWriter(filename, engine="openpyxl") as writer:
            for sheet_name, df in self.sheets:
                if df is not None:
                    # Skip empty crossover sheets to keep the report clean
                    if "Crossovers" in sheet_name and df.empty:
                        continue
                    df.to_excel(writer, sheet_name=sheet_name, index=False)
        logger.info(f"Saved technical analysis report to {filename}")