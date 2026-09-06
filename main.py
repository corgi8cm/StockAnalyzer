"""Stock Analyzer Main Application.

This module orchestrates the stock analysis workflow using cleaned architecture
and design patterns (Strategy, Factory, Builder, etc.).
"""

import os
import argparse
import datetime
import json
import logging
import logging.config
import pandas as pd
import shioaji as sj
import pdb
from pathlib import Path
from tqdm import tqdm

from src.models import StockCode, AnalysisConfig, FilteringConfig
from src.data_processor import DateCalculator
from src.parser import (
    RSIAnalyzer, 
    MovingAverageAnalyzer, 
    BiasAnalyzer, 
    VolumeAnalyzer,
    IncreaseRateAnalyzer,
)
from src.retriever import Retriever, KbarsData
from src.report_generator import (
    FundamentalsReportBuilder,
    StockDataReportBuilder,
    CalculationReportBuilder,
)
from src.api import ApiManager

# Setup logging
logging_config_path = Path(__file__).parent.joinpath("logging_config.json")
with logging_config_path.open("r", encoding="utf-8") as file:
    logging_config = json.load(file)

logging.config.dictConfig(logging_config)
logger = logging.getLogger(__name__)


def run_analyze(
    date: str,
    df_fundamentals: pd.DataFrame,
    df_close_prices: pd.DataFrame,
    df_volume: pd.DataFrame,
    df_short_rsi: pd.DataFrame,
    df_long_rsi: pd.DataFrame,
    df_short_ma: pd.DataFrame,
    df_long_ma: pd.DataFrame,
    df_short_bias: pd.DataFrame,
    df_long_bias: pd.DataFrame,
    df_increase_rate: pd.DataFrame,
) -> None:
    """Run final analysis and generate recommendations.
    
    Parameters
    ----------
    df_fundamentals : pd.DataFrame
        Fundamentals data dataframe.
    df_close_prices : pd.DataFrame
        Close price data dataframe.
    df_volume : pd.DataFrame
        Volume data dataframe.
    df_short_rsi : pd.DataFrame
        Short-term RSI data dataframe.
    df_long_rsi : pd.DataFrame
        Long-term RSI data dataframe.
    df_short_ma : pd.DataFrame
        Short-term moving average data dataframe.
    df_long_ma : pd.DataFrame
        Long-term moving average data dataframe.
    df_increase_rate : pd.DataFrame
        Increase rate data dataframe.
    """
    date_obj = datetime.datetime.strptime(date, "%Y-%m-%d").date()
    series_results = []
    for long_rsi_row, short_bias_row, close_prices_row, increase_rate_row in zip(
        df_long_rsi.iterrows(), 
        df_short_bias.iterrows(),
        df_close_prices.iterrows(),
        df_increase_rate.iterrows(),
    ):
        index_long_rsi, long_rsi_data = long_rsi_row
        index_short_bias, short_bias_data = short_bias_row
        index_close_prices, close_prices_data = close_prices_row
        index_increase_rate, increase_rate_data = increase_rate_row

        data_cols = [c for c in long_rsi_data.index if c not in ["code", "name"]]

        code = long_rsi_data["code"]
        name = long_rsi_data["name"]

        analyze_dict = {}
        close_dict = {}
        close_diff_dict = {}
        prev_buy_diff_ratio_dict = {}
        rsi_data_dict = {}
        rsi_diff_dict = {}
        bias_data_dict = {}
        bias_diff_dict = {}
        increase_rate_dict = {}
        
        prev_close = None
        prev_rsi = None
        prev_short_bias = None
        prev_buy_close = None
        for common_i in data_cols:
            if prev_short_bias is None:
                analyze_dict[common_i] = "--"
                close_dict[common_i] = "--"
                close_diff_dict[common_i] = "--"
                if prev_buy_close is not None:
                    prev_buy_diff_ratio_dict[common_i] = round((close_prices_data[common_i] - prev_buy_close) / prev_buy_close, 2)
                else:
                    prev_buy_diff_ratio_dict[common_i] = "--"
                prev_close = close_prices_data[common_i]
                rsi_data_dict[common_i] = long_rsi_data[common_i]
                rsi_diff_dict[common_i] = "--"
                prev_rsi = long_rsi_data[common_i]
                bias_data_dict[common_i] = short_bias_data[common_i]
                bias_diff_dict[common_i] = "--"
                prev_short_bias = short_bias_data[common_i]
                prev_buy_close = None
                increase_rate_dict[common_i] = increase_rate_data[common_i]
                continue
            
            close_diff = close_prices_data[common_i] - prev_close
            rsi_diff = long_rsi_data[common_i] - prev_rsi
            short_bias_diff = short_bias_data[common_i] - prev_short_bias
            if prev_buy_close is not None:
                prev_buy_diff_ratio_dict[common_i] = round((close_prices_data[common_i] - prev_buy_close) / prev_buy_close, 2)
            else:
                prev_buy_diff_ratio_dict[common_i] = "--"
            if long_rsi_data[common_i] <= 30 and short_bias_diff > 0 and close_diff > 0 and rsi_diff > -10:
                analyze_dict[common_i] = "buy"
                prev_buy_close = close_prices_data[common_i]
                close_dict[common_i] = close_prices_data[common_i]
            elif prev_buy_close is not None and close_prices_data[common_i] < prev_buy_close * 0.9:
                analyze_dict[common_i] = "buy"
                prev_buy_close = close_prices_data[common_i]
                close_dict[common_i] = close_prices_data[common_i]
            elif long_rsi_data[common_i] >= 70 and short_bias_diff < 0:
                analyze_dict[common_i] = "sell"
                prev_buy_close = None
                close_dict[common_i] = close_prices_data[common_i]
            else:
                analyze_dict[common_i] = "--"
                close_dict[common_i] = "--"
            close_diff_dict[common_i] = close_diff
            rsi_data_dict[common_i] = long_rsi_data[common_i]
            rsi_diff_dict[common_i] = rsi_diff
            bias_data_dict[common_i] = short_bias_data[common_i]
            bias_diff_dict[common_i] = short_bias_diff
            increase_rate_dict[common_i] = increase_rate_data[common_i]
                
            prev_close = close_prices_data[common_i]
            prev_rsi = long_rsi_data[common_i]
            prev_short_bias = short_bias_data[common_i]

        s_analyze = pd.Series(analyze_dict, name=(code, name, "Evaluation"))
        s_close = pd.Series(close_dict, name=(code, name, "Close"))
        s_close_diff = pd.Series(close_diff_dict, name=(code, name, "Close diff"))
        s_prev_buy_diff_ratio = pd.Series(prev_buy_diff_ratio_dict, name=(code, name, "Previous Buy Diff Ratio"))
        s_rsi = pd.Series(rsi_data_dict, name=(code, name, "RSI"))
        s_rsi_diff = pd.Series(rsi_diff_dict, name=(code, name, "RSI diff"))
        s_bias = pd.Series(bias_data_dict, name=(code, name, "Bias"))
        s_bias_diff = pd.Series(bias_diff_dict, name=(code, name, "Bias diff"))
        s_increase_rate = pd.Series(increase_rate_dict, name=(code, name, "Up day Ratio"))
        series_results.append(s_analyze)
        series_results.append(s_close)
        series_results.append(s_close_diff)
        series_results.append(s_prev_buy_diff_ratio)
        series_results.append(s_rsi)
        series_results.append(s_rsi_diff)
        series_results.append(s_bias)
        series_results.append(s_bias_diff)
        series_results.append(s_increase_rate)

    df_analyze_result = pd.DataFrame(series_results)
    df_analyze_result.index.names = ["Code", "Name", "Description"]

    filename = f"{date_obj}_analyze_result.xlsx"
    with pd.ExcelWriter(filename, engine="openpyxl") as writer:
        df_analyze_result.to_excel(writer, sheet_name="Analyze Result", index=True)

    logger.info(f"Saved technical analysis report to {filename}")


def run_get_data(
    api: sj.Shioaji,
    date: datetime.date | str,
    duration: int,
    df_codes: pd.DataFrame,
) -> None:
    """Retrieve stock data from Shioaji API.
    
    Parameters
    ----------
    api : sj.Shioaji
        Shioaji API instance.
    date : datetime.date or str
        Date for data retrieval.
    duration : int
        Duration for data retrieval in days.
    df_codes : pd.DataFrame
        DataFrame containing stock codes.
    """
    if isinstance(date, str):
        date = datetime.datetime.strptime(date, "%Y-%m-%d").date()

    retriever = Retriever(api)
    logger.info(f"Updating {len(df_codes)} kbars stock code data for {duration} days...")

    # Collect close price and volume series per stock (keyed by string stock code)
    kbars_dict = {}
    worksdays = DateCalculator.get_workdays(date, duration)
    for c in tqdm(df_codes["code"]):
        code_str = str(c)
        logger.debug(f"Updating {code_str} kbars stock code data...")
        kbars = KbarsData(Close=[], Volume=[], ts=[])
        for current_date in worksdays[::20]:
            n = duration if duration <= 20 else 20
            kbars_ = retriever.get_kbars(code_str, current_date, n)
            if kbars_ is None:
                logger.warning(f"Failed to update kbars for {code_str}; skipping series.")
                break
            kbars.Close = kbars_.Close + kbars.Close
            kbars.Volume = kbars_.Volume + kbars.Volume
            kbars.ts = kbars_.ts + kbars.ts
        
        if len(kbars.Close) == 0:
            continue
        kbars_dict[code_str] = kbars

    # Convert nanosecond timestamps to date strings
    close_series_map = retriever.get_close_series_map(kbars_dict)
    volume_series_map = retriever.get_volume_series_map(kbars_dict)

    # Build DataFrames with stocks as rows (aligned to df_ranked) and dates as columns
    if len(close_series_map) == 0 or len(volume_series_map) == 0:
        logger.error("Empty close or volume series map; no data to build DataFrames.")
        return

    stock_report_builder = StockDataReportBuilder()
    stock_report_builder.set_close_series_map(close_series_map)
    stock_report_builder.set_volume_series_map(volume_series_map)
    stock_report_builder.set_ranked_df(df_codes)
    stock_report_builder.build(date.strftime("%Y-%m-%d"))


def run_calculate(
    duration: int,
    date: str,
    df_fundamentals: pd.DataFrame,
    df_close_prices: pd.DataFrame,
) -> None:
    """Run technical analysis and generate report.
    
    Parameters
    ----------
    duration : int
        RSI calculation duration in days.
    date : str
        Date for data retrieval.
    df_fundamentals : pd.DataFrame
        Fundamentals data dataframe.
    df_close_prices : pd.DataFrame
        Close price data dataframe.
    """
    # Parse and validate inputs
    date_obj = datetime.datetime.strptime(date, "%Y-%m-%d").date()
    stock_count = len(df_close_prices["code"])
    if stock_count == 0:
        logger.warning("No stock data to analyze. Skipping calculation.")
        return
    
    analysis_config = AnalysisConfig()

    # Calculate RSI
    logger.info(f"Analyzing {stock_count} stock codes for RSI...")
    rsi_analyzer = RSIAnalyzer()
    rsi_analyzer.set_close_prices(df_close_prices)
    df_long_rsi, df_short_rsi = rsi_analyzer.build(
        analysis_config.rsi_long_term_range,
        analysis_config.rsi_short_term_range,
        duration
    )
    
    # Calculate moving averages
    ma_analyzer = MovingAverageAnalyzer()
    ma_analyzer.set_close_prices(df_close_prices)
    df_5day_avg = ma_analyzer.build(window_days=5, history_days=duration)
    
    # Calculate bias ratios
    bias_analyzer = BiasAnalyzer()
    bias_analyzer.set_close_prices(df_close_prices)
    bias_analyzer.set_day_avg(df_5day_avg)
    df_bias_short = bias_analyzer.build()

    # Calculate increase rate
    increase_rate_analyzer = IncreaseRateAnalyzer()
    increase_rate_analyzer.set_close_prices(df_close_prices)
    df_increase_rate = increase_rate_analyzer.build(analysis_config.increase_rate_duration)
    
    # Step 5: Save all reports to Excel using Builder pattern
    builder = CalculationReportBuilder()
    builder.register_sheet("Fundamentals", df_fundamentals)
    builder.register_sheet("Short Term RSI", df_short_rsi)
    builder.register_sheet("Long Term RSI", df_long_rsi)
    # builder.register_sheet("RSI Crossovers", df_rsi_crossovers)
    # builder.register_sheet("Short MA", df_short_ma)
    # builder.register_sheet("Long MA", df_long_ma)
    # builder.register_sheet("MA Crossovers", df_ma_crossovers)
    builder.register_sheet("Short Bias Ratios", df_bias_short)
    # builder.register_sheet("Long Bias Ratios", df_long_bias)
    builder.register_sheet("Increase Rate", df_increase_rate)
    builder.build(date_obj.strftime('%Y-%m-%d'))


def handle_fundamentals(
    fundamentals_report: Path, 
    num: int,
) -> pd.DataFrame:
    """
    Handle fundamentals report. The returned dataframe is filtered and ranked.
    The first and second columns are stock code and name, followed by financial 
    metrics.
        
    Parameters
    ----------
    fundamentals_report : Path
        Path to the fundamentals report Excel file.
    num : int
        Number of top stocks to include.

    Returns
    -------
    pd.DataFrame
        Filtered and ranked stocks dataframe.
    """
    df_ranked = pd.read_excel(fundamentals_report)
    if df_ranked is None:
        raise ValueError(
            f"Failed to read fundamentals report from {fundamentals_report}"
        )

    # Apply filtering criteria
    config = FilteringConfig()
    # Remove stocks that are unprofitable and have negative cash flow
    operating_income = df_ranked["operating_income"]
    operating_cash_flow = df_ranked["operating_cash_flow"]

    df_ranked = df_ranked[~((operating_income < 0) | (operating_cash_flow < 0))]

    # Filter out stocks with very low operating income
    df_ranked = df_ranked[operating_income.abs() > config.min_operating_income] 

    df_ranked = df_ranked[df_ranked["eps"] >= config.min_eps]
    df_ranked = df_ranked[df_ranked["ROE (%)"] >= config.min_roe]
    df_ranked = df_ranked[df_ranked["ROIC (%)"] >= config.min_roic]
    df_ranked = df_ranked.sort_values(
        by=["ROIC (%)", "ROE (%)"], ascending=False
    ).head(num)
    return df_ranked
    

def run_fundamentals_report(
    file_income: str,
    file_balance: str,
    file_cash: str,
    output_filename: str,
) -> None:
    """Generate fundamentals report from income and balance sheets.
    
    Parameters
    ----------
    file_income : str
        Path to income statement CSV.
    file_balance : str
        Path to balance sheet CSV.
    file_cash : str
        Path to cash flow statement CSV.
    output_filename : str
        Output Excel filename.
    """
    logger.info("Starting fundamentals report generation...")
    
    builder = FundamentalsReportBuilder()
    builder.set_income_file(Path(file_income))
    builder.set_balance_file(Path(file_balance))
    builder.set_cash_file(Path(file_cash))
    builder.set_output_file(Path(output_filename))
    
    output_df = builder.build()
    
    logger.info(f"Generated {len(output_df)} stock records")
    print(f"\n🎉 基本面報表已匯出：{output_filename}")
    print(f"共產生 {len(output_df)} 筆股票資料。")


class ArgumentManager:
    """Manages command-line arguments (Command Pattern)."""
    
    def __init__(self) -> None:
        self.parser = argparse.ArgumentParser(
            description="Stock analyzer CLI: Analyze stocks using technical and fundamental analysis."
        )
        self.subparsers = self.parser.add_subparsers(dest="command", required=True)

    def parse_args(self) -> argparse.Namespace:
        """Parse command-line arguments."""
        self._add_version_command()
        self._add_get_list_from_fundamentals_command()
        self._add_get_data_command()
        self._add_calculate_command()
        self._add_analyze_command()
        self._add_fundamentals_command()
        return self.parser.parse_args()

    def _add_version_command(self) -> None:
        """Add 'version' subcommand for displaying the version."""
        self.subparsers.add_parser(
            "version",
            help="Display the version of the application."
        )

    def _add_get_list_from_fundamentals_command(self) -> None:
        """Add 'get_list_from_fundamentals' subcommand for retrieving stock list from fundamentals."""
        cmd = self.subparsers.add_parser(
            "get_list_from_fundamentals",
            help="Retrieve stock list from fundamentals report."
        )
        cmd.add_argument(
            "--fundamentals_report",
            required=True,
            help="Path to the fundamentals report Excel file."
        )
        cmd.add_argument(
            "--num",
            type=int,
            default=200,
            help="Number of top stocks to include. Defaults to 200."
        )

    def _add_get_data_command(self) -> None:
        """Add 'get_data' subcommand for retrieving stock data."""
        cmd = self.subparsers.add_parser(
            "get_data",
            help="Retrieve stock data from Shioaji API."
        )
        cmd.add_argument(
            "--from_list",
            type=str,
            required=True,
            default=None,
            help="List of stocks to analyze.",
        )
        cmd.add_argument(
            "--date",
            type=str,
            default=datetime.date.today().strftime("%Y-%m-%d"),
            help="Date for data retrieval. Defaults to today.",
        )
        cmd.add_argument(
            "--duration",
            type=int,
            default=60,
            help="Duration for data retrieval in days. Defaults to 60.",
        )
        
    def _add_calculate_command(self) -> None:
        """Add 'calculate' subcommand for technical analysis."""
        cmd = self.subparsers.add_parser(
            "calculate",
            help="Run calculation and generate report."
        )
        cmd.add_argument(
            "--stock_data",
            required=True,
            help="Path to the stock data Excel file.",
        )
        # cmd.add_argument(
        #     "--fundamentals_report",
        #     required=True,
        #     help="Path to the fundamentals report Excel file.",
        # )
        cmd.add_argument(
            "--num",
            type=int,
            default=200,
            help="Number of top stocks to analyze. Defaults to 200.",
        )
        cmd.add_argument(
            "--duration",
            type=int,
            default=30,
            help="RSI calculation duration in days. Defaults to 30.",
        )

    def _add_analyze_command(self) -> None:
        """Add 'analyze' subcommand for final analysis."""
        cmd = self.subparsers.add_parser(
            "analyze",
            help="Filter and analyze stocks for final recommendations."
        )
        cmd.add_argument(
            "--calculate_report",
            required=True,
            help="Path to the calculate report Excel file.",
        )
        cmd.add_argument(
            "--stock_data",
            required=True,
            help="Path to the stock data Excel file.",
        )

    def _add_fundamentals_command(self) -> None:
        """Add 'fundamentals' subcommand for generating fundamentals report."""
        cmd = self.subparsers.add_parser(
            "fundamentals",
            help="Generate fundamentals report from CSV files."
        )
        cmd.add_argument(
            "--income",
            required=True,
            help="Path to income statement CSV."
        )
        cmd.add_argument(
            "--balance",
            required=True,
            help="Path to balance sheet CSV."
        )
        cmd.add_argument(
            "--cash",
            required=True,
            help="Path to cash flow statement CSV."
        )
        cmd.add_argument(
            "--output",
            default="fundamentals_report.xlsx",
            help="Output filename for the fundamentals report.",
        )


def main() -> None:
    """Main entry point for the application."""
    args = ArgumentManager().parse_args()

    if args.command == "version":
        print("Stock Analyzer version 2.0.0")
    elif args.command == "get_list_from_fundamentals":
        try:
            df_ranked = handle_fundamentals(
                args.fundamentals_report, 
                args.num,
            )
        except Exception as e:
            logger.error(
                f"Error during fundamentals handling: {e}", exc_info=True
            )
            return

        filename = f"filtered_fundamentals.xlsx"
        with pd.ExcelWriter(filename, engine="openpyxl") as writer:
            df_ranked.to_excel(writer, sheet_name="Fundamentals", index=False)

    elif args.command == "get_data":
        df_codes = pd.read_excel(args.from_list)

        api_mgr = ApiManager()
        key_path = Path(__file__).parent.parent.joinpath("api_key.yaml")
        api_mgr.login(key_path)
        try:
            run_get_data(api_mgr.get_api(), args.date, args.duration, df_codes)
        except Exception as e:
            logger.error(f"Error during get_data: {e}", exc_info=True)
        finally:
            api_mgr.logout()
    elif args.command == "calculate":
        df_fundamentals = pd.read_excel(args.stock_data, sheet_name="Fundamentals")
        df_close_prices = pd.read_excel(args.stock_data, sheet_name="Close Prices")
        df_volume = pd.read_excel(args.stock_data, sheet_name="Volume")
        
        pure_filename = os.path.basename(args.stock_data)

        date_str = pure_filename.split("_")[0]
        
        try:
            run_calculate(
                args.duration, 
                date_str, 
                df_fundamentals, 
                df_close_prices
            )
        except Exception as e:
            logger.error(f"Error during calculate: {e}", exc_info=True)
    elif args.command == "analyze":
        df_fundamentals = pd.read_excel(args.stock_data, sheet_name="Fundamentals")
        df_close_prices = pd.read_excel(args.stock_data, sheet_name="Close Prices")
        df_volume = pd.read_excel(args.stock_data, sheet_name="Volume")

        df_short_rsi = pd.read_excel(
            args.calculate_report, sheet_name="Short Term RSI"
        )
        df_long_rsi = pd.read_excel(
            args.calculate_report, sheet_name="Long Term RSI"
        )
        df_short_ma = None
        # df_short_ma = pd.read_excel(
        #     args.calculate_report, sheet_name="Short MA"
        # )
        df_long_ma = None
        # df_long_ma = pd.read_excel(
        #     args.calculate_report, sheet_name="Long MA"
        # )
        df_short_bias = pd.read_excel(
            args.calculate_report, sheet_name="Short Bias Ratios"
        )
        df_long_bias = None
        # df_long_bias = pd.read_excel(
        #     args.calculate_report, sheet_name="Long Bias Ratios"
        # )
        df_increase_rate = pd.read_excel(
            args.calculate_report, sheet_name="Increase Rate"
        )

        pure_filename = os.path.basename(args.stock_data)

        date_str = pure_filename.split("_")[0]

        run_analyze(
            date_str,
            df_fundamentals,
            df_close_prices,
            df_volume,
            df_short_rsi,
            df_long_rsi,
            df_short_ma,
            df_long_ma,
            df_short_bias,
            df_long_bias,
            df_increase_rate,
        )
    elif args.command == "fundamentals":
        run_fundamentals_report(
            args.income,
            args.balance,
            args.cash,
            args.output,
        )


if __name__ == "__main__":
    main()
