"""Report generation and DataFrame manipulation utilities."""

import logging
import numpy as np
import pandas as pd
from pathlib import Path
from datetime import datetime
from typing import Optional, List, Dict

from src.models import StockCode, AnalysisConfig
from src.data_processor import CSVReader, NumericConverter, DateCalculator

logger = logging.getLogger(__name__)


class FundamentalsReportBuilder:
    """Builder for fundamentals report (Builder Pattern)."""
    
    def __init__(self):
        self.income_file: Optional[Path] = None
        self.balance_file: Optional[Path] = None
        self.cash_file: Optional[Path] = None
        self.output_file: Optional[Path] = None
    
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


class StockRanker:
    """Ranks stocks based on financial metrics."""
    
    @staticmethod
    def rank(df: pd.DataFrame, sort_columns: List[str] = None) -> pd.DataFrame:
        """Rank stocks by financial metrics.
        
        Parameters
        ----------
        df : pd.DataFrame
            Input dataframe with stock data.
        sort_columns : List[str], optional
            Columns to sort by. Defaults to ROIC, ROE, EPS.
            
        Returns
        -------
        pd.DataFrame
            Ranked dataframe.
        """
        if sort_columns is None:
            sort_columns = ["ROIC (%)", "ROE (%)", "eps"]
        
        df["ROE (%)"] = pd.to_numeric(df.get("ROE (%)"), errors="coerce")
        df["ROIC (%)"] = pd.to_numeric(df.get("ROIC (%)"), errors="coerce")
        df["eps"] = pd.to_numeric(df.get("eps"), errors="coerce")
        
        return df.sort_values(by=sort_columns, ascending=False)


class RSIReportGenerator:
    """Generates RSI analysis reports (Builder-like pattern)."""
    
    def __init__(self):
        self.rsi_daily_rows: List[Dict] = []
        self.df_ranked: Optional[pd.DataFrame] = None
    
    def add_rsi_result(self, code: str, name: str, date: str, short_rsi: float, long_rsi: float) -> "RSIReportGenerator":
        """Add RSI result to report."""
        self.rsi_daily_rows.append({
            "code": str(code),
            "name": name,
            "date": date,
            "short_rsi": short_rsi,
            "long_rsi": long_rsi,
        })
        return self
    
    def set_ranked_df(self, df: pd.DataFrame) -> "RSIReportGenerator":
        """Set the ranked dataframe."""
        self.df_ranked = df.copy()
        return self
    
    def build(self) -> pd.DataFrame:
        """Build the RSI report.
        
        Returns
        -------
        pd.DataFrame
            The merged dataframe with RSI data.
        """
        if not self.rsi_daily_rows or self.df_ranked is None:
            logger.warning("No RSI data to build report")
            return self.df_ranked
        
        rsi_daily_df = pd.DataFrame(self.rsi_daily_rows)
        rsi_daily_df["date"] = pd.to_datetime(
            rsi_daily_df["date"], format="%Y-%m-%d", errors="coerce"
        ).dt.strftime("%Y%m%d")
        
        rsi_pivot = rsi_daily_df.pivot_table(
            index=["code", "name"],
            columns="date",
            values=["short_rsi", "long_rsi"],
            aggfunc="first",
        )
        
        rsi_pivot.columns = [
            f"{date} {'Short RSI' if metric == 'short_rsi' else 'Long RSI'}"
            for metric, date in rsi_pivot.columns
        ]
        rsi_pivot = rsi_pivot.reset_index()
        rsi_pivot["code"] = rsi_pivot["code"].astype(str)
        self.df_ranked["code"] = self.df_ranked["code"].astype(str)
        
        return self.df_ranked.merge(rsi_pivot, on=["code", "name"], how="left")


class AnalysisReportFilter:
    """Filters analysis reports based on criteria."""
    
    def __init__(self, df: pd.DataFrame, config: AnalysisConfig):
        self.df = df
        self.config = config
    
    def apply_filters(self) -> pd.DataFrame:
        """Apply filtering criteria to dataframe.
        
        Returns
        -------
        pd.DataFrame
            Filtered dataframe.
        """
        before_count = len(self.df)
        
        # Apply filters
        self.df["Volume Ratio"] = pd.to_numeric(self.df.get("Volume Ratio"), errors="coerce")
        self.df["Short RSI"] = pd.to_numeric(self.df.get("Short RSI"), errors="coerce")
        
        filtered = self.df[
            (self.df["Volume Ratio"] >= self.config.volume_ratio_threshold) &
            (self.df["Short RSI"].between(self.config.short_rsi_min, self.config.short_rsi_max))
        ]
        
        after_count = len(filtered)
        logger.info(
            f"Filtered from {before_count} to {after_count} rows using "
            f"Volume Ratio>={self.config.volume_ratio_threshold} and "
            f"Short RSI {self.config.short_rsi_min}-{self.config.short_rsi_max}"
        )
        
        return filtered


class ExcelWriter:
    """Writes dataframes to Excel files."""
    
    @staticmethod
    def write(df: pd.DataFrame, filename: str, output_dir: Optional[Path] = None) -> Path:
        """Write dataframe to Excel file.
        
        Parameters
        ----------
        df : pd.DataFrame
            Dataframe to write.
        filename : str
            Output filename.
        output_dir : Path, optional
            Output directory. Defaults to current directory.
            
        Returns
        -------
        Path
            Path to the created file.
        """
        if output_dir is None:
            output_dir = Path.cwd()
        
        output_path = output_dir / filename
        
        try:
            df.to_excel(output_path, index=False)
            logger.info(f"Saved report to {output_path}")
            return output_path
        except Exception as e:
            logger.error(f"Failed to write report: {e}")
            raise
