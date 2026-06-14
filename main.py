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

from src.data_processor import DateCalculator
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


def run_analyze(calculate_report: str) -> None:
    raise NotImplementedError("Analyze functionality is not implemented yet.")


def _build_rsi_crossovers(
    df_short: pd.DataFrame,
    df_long: pd.DataFrame,
    close_prices: dict,
) -> pd.DataFrame:
    """Build RSI crossover rows from short-term and long-term RSI sheets."""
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
                "previous_short_rsi",
                "previous_long_rsi",
                "short_rsi",
                "long_rsi",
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
                    crossover_close_price = close_prices.get(code_name[0], {}).get(date)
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
                        "previous_short_rsi": round(prev_short, 2),
                        "previous_long_rsi": round(prev_long, 2),
                        "short_rsi": round(curr_short, 2),
                        "long_rsi": round(curr_long, 2),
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


def _build_daily_close_map(retriever: Retriever, codes: pd.Series) -> dict:
    """Build a lookup map for daily close prices by stock code and date."""
    close_map: dict[str, dict[str, float]] = {}
    for code in codes.astype(str).unique():
        kbar = retriever.kbars.get(str(code))
        if kbar is None:
            continue

        daily_closes: dict[str, float] = {}
        for ts, close in zip(kbar.ts, kbar.Close):
            date_key = DateCalculator.timestamp_to_date(ts).replace("-", "")
            daily_closes[date_key] = close

        if daily_closes:
            close_map[str(code)] = daily_closes
    return close_map


def run_calculate(
    api: sj.Shioaji,
    duration: int,
    date: datetime.date | str,
    df_ranked,
) -> None:
    """Run technical analysis and generate report.
    
    Parameters
    ----------
    api : sj.Shioaji
        Shioaji API instance.
    duration : int
        RSI calculation duration in days.
    date : datetime.date or str
        End date for kbar retrieval.
    df_ranked : pd.DataFrame
        Ranked stocks dataframe.
    """
    if isinstance(date, str):
        date = datetime.datetime.strptime(date, "%Y-%m-%d").date()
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
        retriever.update_kbars(str(c), date, max_update_range)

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

    close_price_map = _build_daily_close_map(retriever, df_ranked["code"])
    df_crossovers = _build_rsi_crossovers(df_short_rsi, df_long_rsi, close_price_map)
    if df_crossovers.empty:
        logger.info("No RSI crossover signals found in the report.")
    else:
        logger.info(f"Found {len(df_crossovers)} RSI crossover records.")


    # Save to Excel
    filename = f"{date.strftime('%Y-%m-%d')}_股票計算結果.xlsx"
    with pd.ExcelWriter(filename, engine="openpyxl") as writer:
        df_ranked.to_excel(writer, sheet_name="Fundamentals", index=False)
        df_short_rsi.to_excel(writer, sheet_name="Short Term RSI", index=False)
        df_long_rsi.to_excel(writer, sheet_name="Long Term RSI", index=False)
        df_crossovers.to_excel(writer, sheet_name="RSI Crossovers", index=False)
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
        self._add_calculate_command()
        self._add_analyze_command()
        self._add_fundamentals_command()
        return self.parser.parse_args()

    def _add_calculate_command(self) -> None:
        """Add 'calculate' subcommand for technical analysis."""
        cmd = self.subparsers.add_parser(
            "calculate",
            help="Run calculation and generate report."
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
        cmd.add_argument(
            "--date",
            type=str,
            default=datetime.date.today().strftime("%Y-%m-%d"),
            help="Date for analysis. Defaults to today.",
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

    if args.command == "calculate":
        try:
            df_ranked = handle_calculate(args)
        except Exception as e:
            logger.error(f"Error during calculate: {e}", exc_info=True)
            return

        key_path = Path(__file__).parent.parent.joinpath("api_key.yaml")
        api = get_api(key_path)
        try:
            run_calculate(api, args.duration, args.date, df_ranked)
        except Exception as e:
            logger.error(f"Error during calculate: {e}", exc_info=True)
        finally:
            api.logout()
    elif args.command == "analyze":
        run_analyze(args.calculate_report)
    elif args.command == "fundamentals":
        run_fundamentals_report(
            args.income,
            args.balance,
            args.cash,
            args.output,
        )

def get_api(key_path: Path) -> sj.Shioaji:
    # Get API credentials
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
    return api

def handle_calculate(args: argparse.Namespace) -> pd.DataFrame:
    """Handle calculate command."""
    df_ranked = pd.read_excel(args.fundamentals_report)
    if df_ranked is None:
        raise ValueError(
            f"Failed to read fundamentals report from {args.fundamentals_report}"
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
    ).head(args.num)
    return df_ranked


if __name__ == "__main__":
    main()

