"""Stock Analyzer Main Application.

This module orchestrates the stock analysis workflow using cleaned architecture
and design patterns (Strategy, Factory, Builder, etc.).
"""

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
# from src.data_processor import CSVReader, DateCalculator, StockFilter
from src.parser import RSIAnalyzer, BiasAnalyzer, VolumeAnalyzer
from src.retriever import Retriever
from src.report_generator import (
    FundamentalsReportBuilder,
    RSIReportGenerator,
)
from src.utils import (
    build_nday_average_sheet,
    build_daily_close_map,
    build_ma_crossovers,
    build_rsi_crossovers,
)
from src.api import ApiManager

# Setup logging
logging_config_path = Path(__file__).parent.joinpath("logging_config.json")
with logging_config_path.open("r", encoding="utf-8") as file:
    logging_config = json.load(file)

logging.config.dictConfig(logging_config)
logger = logging.getLogger(__name__)


def run_analyze(
    df_fundamentals: pd.DataFrame,
    df_close_prices: pd.DataFrame,
    df_volume: pd.DataFrame,
    df_short_rsi: pd.DataFrame,
    df_long_rsi: pd.DataFrame,
    df_rsi_crossovers: pd.DataFrame,
    df_short_ma: pd.DataFrame,
    df_long_ma: pd.DataFrame,
    df_ma_crossovers: pd.DataFrame,
) -> None:
    latest_date = df_close_prices.columns[-1]
    df_close_prices_ = df_close_prices.set_index("code")
    df_short_ma_ = df_short_ma.set_index("code")
    df_long_ma_ = df_long_ma.set_index("code")
    bias_analyzer = BiasAnalyzer(
        df_close_prices_,
        df_short_ma_,
        df_long_ma_
    )
    bias_short = bias_analyzer.get_short_bias_ratio()
    bias_long = bias_analyzer.get_long_bias_ratio()

    df_bias_short = pd.DataFrame.from_dict(
        bias_short, orient="index", columns=["Short Bias Ratio"]
    )
    df_bias_short.index = df_bias_short.index.astype(str)
    df_bias_long = pd.DataFrame.from_dict(
        bias_long, orient="index", columns=["Long Bias Ratio"]
    )
    df_bias_long.index = df_bias_long.index.astype(str)

    ranked_codes_str = [str(x) for x in df_close_prices["code"]]
    if not df_bias_short.empty:
        df_bias_short = df_bias_short.reindex(ranked_codes_str)
    if not df_bias_long.empty:
        df_bias_long = df_bias_long.reindex(ranked_codes_str)

    # Add code and stock names columns so sheets align with Fundamentals
    if not df_bias_short.empty:
        df_bias_short.insert(0, "code", df_bias_short.index)
    if not df_bias_long.empty:
        df_bias_long.insert(0, "code", df_bias_long.index)

    if "name" in df_close_prices.columns:
        name_map = {
            str(c): n for c, n in zip(df_close_prices["code"], df_close_prices["name"]) 
        }
        if not df_bias_short.empty:
            df_bias_short.insert(
                1, "name", df_bias_short["code"].map(lambda k: name_map.get(k, ""))
            )
        if not df_bias_long.empty:
            df_bias_long.insert(
                1, "name", df_bias_long["code"].map(lambda k: name_map.get(k, ""))
            )

    filename = f"{datetime.datetime.strptime(latest_date, '%Y%m%d').strftime('%Y-%m-%d')}_analyze_report.xlsx"
    with pd.ExcelWriter(filename, engine="openpyxl") as writer:
        df_fundamentals.to_excel(writer, sheet_name="Fundamentals", index=False)
        if not df_bias_short.empty:
            df_bias_short.to_excel(writer, sheet_name="Short Bias Ratios", index=False)
        if not df_bias_long.empty:
            df_bias_long.to_excel(writer, sheet_name="Long Bias Ratios", index=False)
    logger.info(f"Saved stock kbar data to {filename}")


def run_get_data(
    api: sj.Shioaji,
    date: datetime.date | str,
    duration: int,
    df_ranked: pd.DataFrame,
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
    df_ranked : pd.DataFrame
        Ranked stocks dataframe.
    """
    if isinstance(date, str):
        date = datetime.datetime.strptime(date, "%Y-%m-%d").date()

    retriever = Retriever(api)
    logger.info(f"Updating {len(df_ranked)} kbars stock code data for {duration} days...")

    # Collect close price and volume series per stock (keyed by string stock code)
    for c in tqdm(df_ranked["code"]):
        code_str = str(c)
        logger.debug(f"Updating {code_str} kbars stock code data...")
        success = retriever.update_kbars(code_str, date, duration)
        if not success:
            logger.warning(f"Failed to update kbars for {code_str}; skipping series.")
            continue
        

    # Convert nanosecond timestamps to date strings
    close_series_map = retriever.get_close_series_map()
    volume_series_map = retriever.get_volume_series_map()

    # Build DataFrames with stocks as rows (aligned to df_ranked) and dates as columns
    if len(close_series_map) == 0 or len(volume_series_map) == 0:
        logger.error("Empty close or volume series map; no data to build DataFrames.")
        return

    df_close = pd.DataFrame.from_dict(
        close_series_map, orient="index"
    ) if len(close_series_map) else pd.DataFrame()
    df_volume = pd.DataFrame.from_dict(
        volume_series_map, orient="index"
    ) if len(volume_series_map) else pd.DataFrame()

    # Ensure row order aligns with df_ranked
    ranked_codes_str = [str(x) for x in df_ranked["code"]]
    if not df_close.empty:
        df_close = df_close.reindex(ranked_codes_str)
    if not df_volume.empty:
        df_volume = df_volume.reindex(ranked_codes_str)

    # Add code and stock names columns so sheets align with Fundamentals
    if not df_close.empty:
        df_close.insert(0, "code", df_close.index)
    if not df_volume.empty:
        df_volume.insert(0, "code", df_volume.index)

    if "name" in df_ranked.columns:
        name_map = {
            str(c): n for c, n in zip(df_ranked["code"], df_ranked["name"]) 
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
        df_ranked.to_excel(writer, sheet_name="Fundamentals", index=False)
        if not df_close.empty:
            df_close.to_excel(writer, sheet_name="Close Prices", index=False)
        if not df_volume.empty:
            df_volume.to_excel(writer, sheet_name="Volume", index=False)
    logger.info(f"Saved stock kbar data to {filename}")


def _parse_date_str(date: str | datetime.date) -> datetime.date:
    """Parse date string to date object.
    
    Parameters
    ----------
    date : str or datetime.date
        Date string or object.
        
    Returns
    -------
    datetime.date
        Parsed date object.
    """
    if isinstance(date, datetime.date):
        return date
    return datetime.datetime.strptime(date, "%Y-%m-%d").date()


def _build_close_price_map(df_close_prices: pd.DataFrame) -> dict[str, dict]:
    """Convert close prices dataframe to dictionary format.
    
    Parameters
    ----------
    df_close_prices : pd.DataFrame
        Close price data dataframe with date columns.
        
    Returns
    -------
    dict
        Dictionary mapping code to {date -> close price}.
    """
    close_price_map = {}
    date_cols = [col for col in df_close_prices.columns if col not in ["code", "name"]]
    
    for code in df_close_prices.index:
        code_str = str(code)
        close_dict = {}
        for col in date_cols:
            val = df_close_prices.loc[code, col]
            if pd.notna(val):
                close_dict[col] = val
        if close_dict:
            close_price_map[code_str] = close_dict
    
    return close_price_map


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
    date_obj = _parse_date_str(date)
    if len(df_close_prices) == 0:
        logger.warning("No stock data to analyze. Skipping calculation.")
        return
    
    analysis_config = AnalysisConfig()
    stock_count = len(df_close_prices)

    # Step 1: Update RSI analysis
    logger.info(f"Analyzing {stock_count} stock codes for RSI...")
    rsi_analyzer = RSIAnalyzer(df_close_prices)
    rsi_analyzer.update(
        analysis_config.rsi_long_term_range,
        analysis_config.rsi_short_term_range,
        duration
    )

    # Step 2: Collect RSI results
    rsi_report = RSIReportGenerator().set_ranked_df(df_fundamentals)
    rsi_records_count = 0
    
    for c, n in zip(df_close_prices.index, df_close_prices["name"]):
        code_str = str(c)
        short_rsi = rsi_analyzer.get_latest_rsi(code_str, False)
        long_rsi = rsi_analyzer.get_latest_rsi(code_str, True)
        
        if short_rsi is not None and long_rsi is not None:
            logger.debug(f"{n} ({c}): short-term RSI {short_rsi:.2f}, long-term RSI {long_rsi:.2f}")

        history = rsi_analyzer.rsi_history.get(code_str, [])
        for item in history:
            rsi_report.add_rsi_result(
                code_str, n, item["date"], item["short_rsi"], item["long_rsi"]
            )
            rsi_records_count += 1

    # Step 3: Build RSI reports
    df_short_rsi = rsi_report.build_short_rsi()
    df_long_rsi = rsi_report.build_long_rsi()
    logger.info(f"Generated {rsi_records_count} RSI history records")

    # Step 4: Prepare data for crossover and MA analysis
    close_price_map = _build_close_price_map(df_close_prices)
    
    # Step 5: Build crossover and MA reports
    logger.info("Building technical signal reports...")
    df_crossovers = build_rsi_crossovers(df_short_rsi, df_long_rsi, close_price_map)
    df_5day_avg = build_nday_average_sheet(close_price_map, df_fundamentals, window_days=5)
    df_30day_avg = build_nday_average_sheet(close_price_map, df_fundamentals, window_days=30)
    df_ma_crossovers = build_ma_crossovers(df_5day_avg, df_30day_avg, close_price_map)

    # Log signal summary
    signal_summary = []
    if not df_crossovers.empty:
        signal_summary.append(f"RSI crossovers: {len(df_crossovers)}")
    if not df_ma_crossovers.empty:
        signal_summary.append(f"MA crossovers: {len(df_ma_crossovers)}")
    
    if signal_summary:
        logger.info(f"Technical signals found: {', '.join(signal_summary)}")
    else:
        logger.info("No technical signals found in the report.")

    # Step 6: Save all reports to Excel
    filename = f"{date_obj.strftime('%Y-%m-%d')}_calculate_report.xlsx"
    logger.info(f"Saving reports to {filename}...")
    
    with pd.ExcelWriter(filename, engine="openpyxl") as writer:
        df_fundamentals.to_excel(writer, sheet_name="Fundamentals", index=False)
        df_short_rsi.to_excel(writer, sheet_name="Short Term RSI", index=False)
        df_long_rsi.to_excel(writer, sheet_name="Long Term RSI", index=False)
        if not df_crossovers.empty:
            df_crossovers.to_excel(writer, sheet_name="RSI Crossovers", index=False)
        df_5day_avg.to_excel(writer, sheet_name="Short MA", index=False)
        df_30day_avg.to_excel(writer, sheet_name="Long MA", index=False)
        if not df_ma_crossovers.empty:
            df_ma_crossovers.to_excel(writer, sheet_name="MA Crossovers", index=False)
    
    logger.info(f"Saved calculate report to {filename}")  


def handle_fundamentals(fundamentals_report: Path, num: int) -> pd.DataFrame:
    """Handle fundamentals report."""
    df_ranked = pd.read_excel(fundamentals_report)
    if df_ranked is None:
        raise ValueError(
            f"Failed to read fundamentals report from {fundamentals_report}"
        )


    # Apply filtering criteria
    config = FilteringConfig()
    # Remove stocks that are unprofitable and have negative cash flow
    df_ranked = df_ranked[
        ~((df_ranked["operating_income"] < 0) & 
            (df_ranked["operating_cash_flow"] < 0))
    ]

    # Filter out stocks with very low operating income
    df_ranked = df_ranked[
        df_ranked["operating_income"].abs() > config.min_operating_income
    ] 

    df_ranked = df_ranked[df_ranked["eps"] >= config.min_eps]
    df_ranked = df_ranked[df_ranked["ROE (%)"] >= config.min_roe]
    df_ranked = df_ranked[df_ranked["ROIC (%)"] >= config.min_roic]
    df_ranked = df_ranked.sort_values(
        by=["ROIC (%)", "ROE (%)"],
        ascending=False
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
        self._add_get_data_command()
        self._add_calculate_command()
        self._add_analyze_command()
        self._add_fundamentals_command()
        return self.parser.parse_args()

    def _add_get_data_command(self) -> None:
        """Add 'get_data' subcommand for retrieving stock data."""
        cmd = self.subparsers.add_parser(
            "get_data",
            help="Retrieve stock data from Shioaji API."
        )
        cmd.add_argument(
            "--fundamentals_report",
            required=True,
            help="Path to the fundamentals report Excel file.",
        )
        cmd.add_argument(
            "--date",
            type=str,
            default=datetime.date.today().strftime("%Y-%m-%d"),
            help="Date for data retrieval. Defaults to today.",
        )
        cmd.add_argument(
            "--num",
            type=int,
            default=200,
            help="Number of top stocks to analyze. Defaults to 200.",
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
        cmd.add_argument(
            "--date",
            type=str,
            default=datetime.date.today().strftime("%Y-%m-%d"),
            help="Date for data retrieval. Defaults to today.",
        )
        cmd.add_argument(
            "--duration",
            type=int,
            default=14,
            help="RSI calculation duration in days. Defaults to 14.",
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

    if args.command == "get_data":
        try:
            df_ranked = handle_fundamentals(args.fundamentals_report, args.num)
        except Exception as e:
            logger.error(
                f"Error during fundamentals handling: {e}", exc_info=True
            )
            return

        api_mgr = ApiManager()
        key_path = Path(__file__).parent.parent.joinpath("api_key.yaml")
        api_mgr.login(key_path)
        try:
            run_get_data(api_mgr.get_api(), args.date, args.duration, df_ranked)
        except Exception as e:
            logger.error(f"Error during get_data: {e}", exc_info=True)
        finally:
            api_mgr.logout()
    elif args.command == "calculate":
        df_fundamentals = pd.read_excel(args.stock_data, sheet_name="Fundamentals")
        df_close_prices = pd.read_excel(args.stock_data, sheet_name="Close Prices")
        df_volume = pd.read_excel(args.stock_data, sheet_name="Volume")
        
        # Set code as index for proper DataFrame access
        df_close_prices = df_close_prices.set_index("code")
        df_volume = df_volume.set_index("code")
        
        try:
            run_calculate(
                args.duration, 
                args.date, 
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
        df_rsi_crossovers = pd.read_excel(
            args.calculate_report, sheet_name="RSI Crossovers"
        )
        df_short_ma = pd.read_excel(
            args.calculate_report, sheet_name="Short MA"
        )
        df_long_ma = pd.read_excel(
            args.calculate_report, sheet_name="Long MA"
        )
        df_ma_crossovers = pd.read_excel(
            args.calculate_report, sheet_name="MA Crossovers"
        )
        run_analyze(
            df_fundamentals,
            df_close_prices,
            df_volume,
            df_short_rsi,
            df_long_rsi,
            df_rsi_crossovers,
            df_short_ma,
            df_long_ma,
            df_ma_crossovers,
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

