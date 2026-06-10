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

from src.models import StockCode, RetrieveOrder, AnalysisConfig, FilteringConfig
# from src.data_processor import CSVReader, DateCalculator, StockFilter
from src.parser import RSIAnalyzer, VolumeAnalyzer
from src.retriever import Retriever
from src.report_generator import (
    FundamentalsReportBuilder,
    RSIReportGenerator,
)
from src.config import ConfigLoader

# Setup logging
logging_config_path = Path(__file__).parent.joinpath("logging_config.json")
with logging_config_path.open("r", encoding="utf-8") as file:
    logging_config = json.load(file)

logging.config.dictConfig(logging_config)
logger = logging.getLogger(__name__)


def run_analyze(calculate_report, num):
    NotImplementedError(
        "Final analysis and filtering logic is not implemented yet. " + 
        "This will be the last step to produce the final stock recommendations based on the calculate report."
    )

def run_calculate_rsi(
    api: sj.Shioaji,
    duration: int,
    df_ranked,
) -> None:
    """Run technical analysis and generate report.
    
    Parameters
    ----------
    api : sj.Shioaji
        Shioaji API instance.
    duration : int
        RSI calculation duration in days.
    df_ranked : pd.DataFrame
        Ranked stocks dataframe.
    """
    analysis_config = AnalysisConfig()
    max_update_range = duration + analysis_config.rsi_long_term_range + 10  # Add buffer for long-term RSI calculation
    rsi_retrieve_order = RetrieveOrder(
        max_update_range=max_update_range,
        long_term_range=analysis_config.rsi_long_term_range,
        short_term_range=analysis_config.rsi_short_term_range,
        duration=duration,
    )
    # volume_retrieve_order = RetrieveOrder(
    #     max_update_range=max_update_range,
    #     long_term_range=analysis_config.volume_long_term_range,
    #     short_term_range=analysis_config.volume_short_term_range,
    #     duration=analysis_config.rsi_duration,
    # )
    

    retriever = Retriever(api)
    logger.info(f"Updating {len(df_ranked)} kbars stock code data for {max_update_range} days...")
    for c in tqdm(df_ranked["code"]):
        logger.debug(f"Updating {c} kbars stock code data...")
        retriever.update_kbars(str(c), datetime.date.today(), max_update_range)

    # Create analyzers
    rsi_analyzer = RSIAnalyzer(retriever)
    # volume_analyzer = VolumeAnalyzer(retriever)

    logger.info(f"Analyzing {len(df_ranked)} stock codes information...")
    for c in tqdm(df_ranked["code"]):
        rsi_analyzer.update(
            str(c),
            rsi_retrieve_order.long_term_range,
            rsi_retrieve_order.short_term_range,
            rsi_retrieve_order.duration,
        )
        # volume_analyzer.analyze(
        #     str(c),
        #     volume_retrieve_order.long_term_range,
        #     volume_retrieve_order.short_term_range,
        # )

    # Generate report
    logger.info(f"Generating report for {len(df_ranked)} target stock codes...")
    rsi_report = RSIReportGenerator().set_ranked_df(df_ranked)

    for c, n in zip(df_ranked["code"], df_ranked["name"]):
        short_rsi = rsi_analyzer.get_latest_rsi(str(c), False)
        long_rsi = rsi_analyzer.get_latest_rsi(str(c), True)
        if short_rsi is not None and long_rsi is not None:
            logger.info(f"{n}: {c} short-term RSI {short_rsi:.2f} long-term RSI {long_rsi:.2f}")

        history = rsi_analyzer.rsi_history.get(str(c), [])
        for item in history:
            rsi_report.add_rsi_result(
                str(c), n, item["date"], item["short_rsi"], item["long_rsi"]
            )

    # Build separate reports for short_rsi and long_rsi
    df_short_rsi = rsi_report.build_short_rsi()
    df_long_rsi = rsi_report.build_long_rsi()
    
    # Save to Excel with two sheets
    filename = f"{datetime.date.today()}_精選股票名單.xlsx"
    with pd.ExcelWriter(filename, engine="openpyxl") as writer:
        df_ranked.to_excel(writer, sheet_name="Fundamentals", index=False)
        df_short_rsi.to_excel(writer, sheet_name="Short Term RSI", index=False)
        df_long_rsi.to_excel(writer, sheet_name="Long Term RSI", index=False)
    logger.info(f"Saved calculate report to {filename}")  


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
        self._add_calculate_rsi_command()
        # self._add_analyze_command()
        self._add_fundamentals_command()
        return self.parser.parse_args()

    def _add_calculate_rsi_command(self) -> None:
        """Add 'calculate_rsi' subcommand for technical analysis."""
        cmd = self.subparsers.add_parser(
            "calculate_rsi",
            help="Run RSI calculation and generate report."
        )
        cmd.add_argument(
            "--fundamentals_report",
            required=True,
            help="Path to the fundamentals report Excel file.",
        )
        cmd.add_argument(
            "--duration",
            type=int,
            default=14,
            help="RSI calculation duration in days. Defaults to 14.",
        )
        cmd.add_argument(
            "--num",
            type=int,
            default=200,
            help="Number of top stocks to analyze. Defaults to 200.",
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
            "--num",
            type=int,
            default=200,
            help="Number of top stocks to output. Defaults to 200.",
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

    if args.command == "calculate_rsi":
        _handle_calculate_rsi(args)
    elif args.command == "analyze":
        run_analyze(args.calculate_report, args.num)
    elif args.command == "fundamentals":
        run_fundamentals_report(
            args.income,
            args.balance,
            args.cash,
            args.output,
        )


def _handle_calculate_rsi(args: argparse.Namespace) -> None:
    """Handle calculate_rsi command."""
    try:
        df_ranked = pd.read_excel(args.fundamentals_report)
        if df_ranked is None:
            return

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
        ).head(args.num)

        # Get API credentials
        key_path = Path(__file__).parent.parent.joinpath("api_key.yaml")
        config_loader = ConfigLoader()
        key = config_loader.get_api_key(key_path)

        api = sj.Shioaji()
        accounts = api.login(
            key["api_key"],
            key["secret_key"],
        )
        usage = api.usage()
        logger.info(
            f"已用 {usage.bytes / 1024 / 1024:.2f} MB / "
            f"上限 {usage.limit_bytes / 1024 / 1024:.0f} MB / "
            f"剩餘 {usage.remaining_bytes / 1024 / 1024:.2f} MB"
        )
        try:
            run_calculate_rsi(api, args.duration, df_ranked)
        finally:
            api.logout()
    except Exception as e:
        logger.error(f"Error during calculate_rsi: {e}", exc_info=True)


if __name__ == "__main__":
    main()

