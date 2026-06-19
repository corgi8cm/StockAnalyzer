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
    

class RSIReportBuilder:
    """Generates RSI analysis reports (Builder-like pattern)."""
    
    def __init__(self):
        self.df_rsi_history: pd.DataFrame = None
        self.df_ranked: pd.DataFrame = None
        self.close_price_map: Dict[str, Dict[str, float]] = {}
    
    def set_ranked_df(self, df: pd.DataFrame) -> "RSIReportBuilder":
        """Set the ranked dataframe."""
        self.df_ranked = df.copy()
        return self

    def set_rsi_history(self, df: pd.DataFrame) -> "RSIReportBuilder":
        """Set the RSI history dataframe."""
        self.df_rsi_history = df.copy()
        return self

    def set_close_price_map(self, close_price_map: Dict[str, Dict[str, float]]) -> "RSIReportBuilder":
        """Set the close price map for crossover price calculation."""
        self.close_price_map = close_price_map
        return self

    def build_rsi_crossovers(
        self, df_short: pd.DataFrame, df_long: pd.DataFrame
    ) -> pd.DataFrame:
        """Internal logic to calculate RSI Golden/Death crosses."""
        if df_short.empty or df_long.empty:
            return pd.DataFrame()

        short_indexed = df_short.set_index(["code", "name"])
        long_indexed = df_long.set_index(["code", "name"])
        date_columns = [col for col in df_short.columns if col not in ["code", "name"]]
        
        crossover_rows = []
        for code_name, short_row in short_indexed.iterrows():
            if code_name not in long_indexed.index:
                continue

            long_row = long_indexed.loc[code_name]
            prev_short, prev_long, prev_crossover_close = None, None, None

            for date in date_columns:
                curr_short = short_row[date]
                curr_long = long_row[date]
                if pd.isna(curr_short) or pd.isna(curr_long):
                    continue

                if prev_short is not None and prev_long is not None:
                    prev_diff = prev_short - prev_long
                    curr_diff = curr_short - curr_long

                    crossover_type = None
                    if prev_diff < 0 and curr_diff >= 0:
                        crossover_type = "Golden Cross"
                    elif prev_diff > 0 and curr_diff <= 0:
                        crossover_type = "Death Cross"

                    if crossover_type:
                        close_price = self.close_price_map.loc[int(code_name[0])].get(date)
                        close_diff, close_pct = "--", "--"
                        
                        if close_price is not None and prev_crossover_close is not None:
                            close_diff = round(close_price - prev_crossover_close, 2)
                            if prev_crossover_close != 0:
                                close_pct = round((close_diff / prev_crossover_close) * 100, 2)

                        crossover_rows.append({
                            "code": code_name[0],
                            "name": code_name[1],
                            "crossover_date": date,
                            "crossover_type": crossover_type,
                            "previous_short_rsi": round(prev_short, 2),
                            "previous_long_rsi": round(prev_long, 2),
                            "short_rsi": round(curr_short, 2),
                            "long_rsi": round(curr_long, 2),
                            "crossover_close_price": round(close_price, 2) if close_price else "--",
                            "crossover_close_diff": close_diff,
                            "crossover_close_pct_change": close_pct,
                        })
                        if close_price:
                            prev_crossover_close = close_price

                prev_short, prev_long = curr_short, curr_long

        return pd.DataFrame(crossover_rows)
    
    def build_short_rsi(self) -> pd.DataFrame:
        return self._build_pivoted_rsi("short_rsi")
    
    def build_long_rsi(self) -> pd.DataFrame:
        return self._build_pivoted_rsi("long_rsi")

    def _build_pivoted_rsi(self, value_col: str) -> pd.DataFrame:
        """Pivots the history DataFrame for a specific RSI type."""
        if self.df_rsi_history is None or self.df_ranked is None:
            return pd.DataFrame()
            
        history = self.df_rsi_history.copy()
        history["date"] = pd.to_datetime(history["date"], format="%Y%m%d", errors="coerce").dt.strftime("%Y%m%d")
        
        pivot = history.pivot_table(
            index=["code", "name"],
            columns="date",
            values=value_col,
            aggfunc="first",
        ).reset_index()
        
        pivot["code"] = pivot["code"].astype(str)
        ranked = self.df_ranked[["code", "name"]].copy()
        ranked["code"] = ranked["code"].astype(str)
        
        merged = ranked.merge(pivot, on=["code", "name"], how="left")
        numeric_cols = merged.select_dtypes(include=["float64", "float32"]).columns
        merged[numeric_cols] = merged[numeric_cols].round(2)
        return merged


class MAReportBuilder:
    """Builder for MA analysis report (Builder Pattern)."""
    
    def __init__(self):
        self.df_ranked: Optional[pd.DataFrame] = None
        self.close_price_map: Dict[str, Dict[str, float]] = {}
    
    def set_ranked_df(self, df: pd.DataFrame) -> "MAReportBuilder":
        """Set the ranked dataframe."""
        self.df_ranked = df.copy()
        return self

    def set_close_price_map(self, close_price_map: Dict[str, Dict[str, float]]) -> "MAReportBuilder":
        """Set the close price map for crossover price calculation."""
        self.close_price_map = close_price_map
        return self

    def build_nday_average_sheet(
        self, 
        window_days: int,
        history_days: int = 14,
    ) -> pd.DataFrame:
        """Build a n-day rolling average worksheet for ranked stocks."""
        rows = []
        all_dates = set()

        for _, row in self.df_ranked[["code", "name"]].iterrows():
            code = str(row["code"])
            name = row["name"]
            closes = self.close_price_map.loc[int(code)]
            if len(closes) == 0:
                rows.append({"code": code, "name": name})
                continue

            sorted_dates = sorted(closes.keys())
            values = [closes[date] for date in sorted_dates[:-1]]
            rolling = {}
            for idx in range(window_days - 1, len(values)):
                date_key = sorted_dates[idx]
                window = values[idx - window_days + 1 : idx + 1]
                rolling[date_key] = round(sum(window) / window_days, 2)

            if rolling:
                latest_dates = sorted(rolling.keys())[-history_days:]
                for date_key in latest_dates:
                    all_dates.add(date_key)
                row_data = {"code": code, "name": name}
                row_data.update({date_key: rolling[date_key] for date_key in latest_dates})
            else:
                row_data = {"code": code, "name": name}

            rows.append(row_data)

        date_columns = sorted(all_dates)
        columns = ["code", "name"] + date_columns
        date_columns = sorted(all_dates)
        columns = ["code", "name"] + date_columns
        df = pd.DataFrame(rows, columns=columns)
        numeric_columns = df.select_dtypes(include=["float64", "float32"]).columns
        df[numeric_columns] = df[numeric_columns].round(2)
        return df

    def build_ma_crossovers(self, df_short: pd.DataFrame, df_long: pd.DataFrame) -> pd.DataFrame:
        """Internal logic to calculate MA Golden/Death crosses."""
        """Build crossover rows between short-term and long-term moving averages."""
        def normalize(df: pd.DataFrame) -> pd.DataFrame:
            df = df.copy()
            df["code"] = df["code"].astype(str)
            df["name"] = df["name"].astype(str)
            date_cols = [col for col in df.columns if col not in ["code", "name"]]
            sorted_cols = sorted(date_cols, key=lambda x: str(x))
            return df[["code", "name"] + sorted_cols]

        df_short = normalize(df_short)
        df_long = normalize(df_long)

        short_indexed = df_short.set_index(["code", "name"])
        long_indexed = df_long.set_index(["code", "name"])

        date_columns = [col for col in df_short.columns if col not in ["code", "name"]]
        if not date_columns:
            return pd.DataFrame(
                columns=[
                    "code",
                    "name",
                    "crossover_date",
                    "crossover_type",
                    "previous_short_ma",
                    "previous_long_ma",
                    "short_ma",
                    "long_ma",
                    "previous_diff",
                    "current_diff",
                    "crossover_close_price",
                    "previous_crossover_close_price",
                    "crossover_close_diff",
                    "crossover_close_pct_change",
                ]
            )

        crossover_rows = []
        for code_name, short_row in short_indexed.iterrows():
            if code_name not in long_indexed.index:
                continue

            long_row = long_indexed.loc[code_name]
            prev_short = None
            prev_long = None
            prev_crossover_close = None

            for date in date_columns:
                if date not in short_row.index or date not in long_row.index:
                    continue

                curr_short = short_row[date]
                curr_long = long_row[date]
                if pd.isna(curr_short) or pd.isna(curr_long):
                    continue

                if prev_short is not None and prev_long is not None:
                    previous_diff = prev_short - prev_long
                    current_diff = curr_short - curr_long

                    if previous_diff < 0 and current_diff >= 0:
                        crossover_type = "Golden Cross"
                    elif previous_diff > 0 and current_diff <= 0:
                        crossover_type = "Death Cross"
                    else:
                        crossover_type = None

                    if crossover_type is not None:
                        crossover_close_price = self.close_price_map.loc[int(code_name[0])].get(date)
                        previous_close = prev_crossover_close
                        close_diff = None
                        close_pct_change = None
                        if crossover_close_price is not None and previous_close is not None:
                            close_diff = round(crossover_close_price - previous_close, 2)
                            if previous_close != 0:
                                close_pct_change = round((close_diff / previous_close) * 100, 2)

                        crossover_rows.append({
                            "code": code_name[0],
                            "name": code_name[1],
                            "crossover_date": date,
                            "crossover_type": crossover_type,
                            "previous_short_ma": round(prev_short, 2),
                            "previous_long_ma": round(prev_long, 2),
                            "short_ma": round(curr_short, 2),
                            "long_ma": round(curr_long, 2),
                            "previous_diff": round(previous_diff, 2),
                            "current_diff": round(current_diff, 2),
                            "crossover_close_price": round(crossover_close_price, 2)
                            if crossover_close_price is not None
                            else "--",
                            "previous_crossover_close_price": round(previous_close, 2)
                            if previous_close is not None
                            else "--",
                            "crossover_close_diff": close_diff if close_diff is not None else "--",
                            "crossover_close_pct_change": close_pct_change
                            if close_pct_change is not None
                            else "--",
                        })

                        if crossover_close_price is not None:
                            prev_crossover_close = crossover_close_price

                prev_short = curr_short
                prev_long = curr_long

        return pd.DataFrame(crossover_rows)


class BiasReportBuilder:
    """Builder for Bias analysis report (Builder Pattern)."""
    
    def __init__(self):
        self.df_ranked: Optional[pd.DataFrame] = None
        self.df_bias_short: Optional[pd.DataFrame] = None
        self.df_bias_long: Optional[pd.DataFrame] = None

    def set_bias_short(self, df: pd.DataFrame) -> "BiasReportBuilder":
        """Set the short-term BIAS dataframe."""
        self.df_bias_short = df.copy()
        return self
    
    def set_bias_long(self, df: pd.DataFrame) -> "BiasReportBuilder":
        """Set the long-term BIAS dataframe."""
        self.df_bias_long = df.copy()
        return self
    
    def build_bias(self, long: bool = False) -> pd.DataFrame:
        """Build the bias report."""
        if long:
            df_bias = self.df_bias_long
        else:
            df_bias = self.df_bias_short

        df_bias.index = df_bias.index.astype(str)

        ranked_codes_str = [str(x) for x in self.df_ranked["code"]]
        if not df_bias.empty:
            df_bias = df_bias.reindex(ranked_codes_str)
        
        # Add code and stock names columns so sheets align with Fundamentals
        if not df_bias.empty:
            df_bias.insert(0, "code", df_bias.index)
        
        if "name" in self.df_ranked.columns:
            name_map = {
                str(c): n for c, n in zip(self.df_ranked["code"], self.df_ranked["name"]) 
            }
            if not df_bias.empty:
                df_bias.insert(
                    1, "name", df_bias["code"].map(lambda k: name_map.get(k, ""))
                )
        return df_bias


class TechnicalAnalysisReportBuilder:
    """Builder for technical analysis report (Builder Pattern)."""
    
    def __init__(self):
        self.df_fundamentals: Optional[pd.DataFrame] = None
        self.df_short_rsi: Optional[pd.DataFrame] = None
        self.df_long_rsi: Optional[pd.DataFrame] = None
        self.df_rsi_crossovers: Optional[pd.DataFrame] = None
        self.df_short_ma: Optional[pd.DataFrame] = None
        self.df_long_ma: Optional[pd.DataFrame] = None
        self.df_ma_crossovers: Optional[pd.DataFrame] = None
        self.df_short_bias: Optional[pd.DataFrame] = None
        self.df_long_bias: Optional[pd.DataFrame] = None

    def set_fundamentals(self, df: pd.DataFrame) -> "TechnicalAnalysisReportBuilder":
        """Set fundamentals dataframe."""
        self.df_fundamentals = df
        return self

    def set_rsi_data(
        self, df_short: pd.DataFrame, df_long: pd.DataFrame, df_crossovers: pd.DataFrame
    ) -> "TechnicalAnalysisReportBuilder":
        """Set RSI analysis dataframes."""
        self.df_short_rsi = df_short
        self.df_long_rsi = df_long
        self.df_rsi_crossovers = df_crossovers
        return self

    def set_ma_data(
        self, df_short: pd.DataFrame, df_long: pd.DataFrame, df_crossovers: pd.DataFrame
    ) -> "TechnicalAnalysisReportBuilder":
        """Set MA analysis dataframes."""
        self.df_short_ma = df_short
        self.df_long_ma = df_long
        self.df_ma_crossovers = df_crossovers
        return self
    
    def set_bias_data(
        self, df_short: pd.DataFrame, df_long: pd.DataFrame
    ) -> "TechnicalAnalysisReportBuilder":
        self.df_short_bias = df_short
        self.df_long_bias = df_long
        return self

    def build(self, date: str) -> None:
        """Build the technical analysis report and save to Excel."""
        filename = f"{date}_calculate_report.xlsx"
        logger.info(f"Saving technical analysis reports to {filename}...")
        with pd.ExcelWriter(filename, engine="openpyxl") as writer:
            sheets = [
                ("Fundamentals", self.df_fundamentals),
                ("Short Term RSI", self.df_short_rsi),
                ("Long Term RSI", self.df_long_rsi),
                ("RSI Crossovers", self.df_rsi_crossovers),
                # ("Short MA", self.df_short_ma),
                # ("Long MA", self.df_long_ma),
                # ("MA Crossovers", self.df_ma_crossovers),
                ("Short Bias Ratios", self.df_short_bias),
                # ("Long Bias Ratios", self.df_long_bias),
            ]
            for sheet_name, df in sheets:
                if df is not None:
                    # Skip empty crossover sheets to keep the report clean
                    if "Crossovers" in sheet_name and df.empty:
                        continue
                    df.to_excel(writer, sheet_name=sheet_name, index=False)
        logger.info(f"Saved technical analysis report to {filename}")