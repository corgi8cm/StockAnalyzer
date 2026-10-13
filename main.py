"""Stock Analyzer Main Application.

This module orchestrates the stock analysis workflow using cleaned architecture
and design patterns (Strategy, Factory, Builder, etc.).
"""

import os
import sys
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
from src.parser import (
    RSIAnalyzer, 
    MovingAverageAnalyzer, 
    BiasAnalyzer, 
    VolumeAnalyzer,
    IncreaseRateAnalyzer,
)
from src.retriever import Retriever
from src.report_generator import (
    FundamentalsReportBuilder,
    StockDataReportBuilder,
    CalculationReportBuilder,
)
from src.api import ApiManager
from src.tracker import (
    EvaluationVote,
    DrawdownRefill,
    BottomRebound,
    TopPullback,
    Vote,
)

# Setup logging
logging_config_path = Path(__file__).parent.joinpath("logging_config.json")
with logging_config_path.open("r", encoding="utf-8") as file:
    logging_config = json.load(file)

logging.config.dictConfig(logging_config)
logger = logging.getLogger(__name__)


def _build_stock_analysis_series(
    long_rsi_data: pd.Series,
    short_bias_data: pd.Series,
    close_prices_data: pd.Series,
    is_vip: bool = False,
) -> list[pd.Series]:
    """Build the analysis rows for one stock."""
    data_cols = [
        column
        for column in long_rsi_data.index
        if column not in ["code", "name"]
    ]
    code = long_rsi_data["code"]
    name = long_rsi_data["name"]

    drawdown_refill_tracker = DrawdownRefill()
    bottom_rebound_tracker = BottomRebound()
    bottom_rebound_tracker.set_vip(is_vip)
    top_pullback_tracker = TopPullback()
    evaluation_vote = EvaluationVote().register([
        drawdown_refill_tracker,
        bottom_rebound_tracker,
        top_pullback_tracker,
    ])

    result_dicts = {
        "Evaluation": {},
        "Close": {},
        bottom_rebound_tracker.NAME: {},
        drawdown_refill_tracker.NAME: {},
        top_pullback_tracker.NAME: {},
    }

    for column in data_cols:
        drawdown_refill_tracker.close_prices_data = close_prices_data[column]
        bottom_rebound_tracker.update(
            long_rsi_data[column],
            short_bias_data[column],
            close_prices_data[column],
            long_rsi_data[column],
        )
        top_pullback_tracker.update(
            long_rsi_data[column],
            short_bias_data[column]
        )

        result_dicts["Evaluation"][column] = evaluation_vote.evaluate().value
        result_dicts["Close"][column] = close_prices_data[column]
        result_dicts[drawdown_refill_tracker.NAME][column] = drawdown_refill_tracker.evaluate().value
        result_dicts[bottom_rebound_tracker.NAME][column] = bottom_rebound_tracker.evaluate().value
        result_dicts[top_pullback_tracker.NAME][column] = top_pullback_tracker.evaluate().value

        if evaluation_vote.evaluate() == Vote.BUY:
            drawdown_refill_tracker.previous_buy_prices = close_prices_data[column]
        evaluation_vote.erase()

    return [
        pd.Series(values, name=(code, name, description))
        for description, values in result_dicts.items()
    ]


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
    df_vip: pd.DataFrame | None = None,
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
    df_vip : pd.DataFrame, optional
        VIP stock list dataframe. If provided, stocks in this list will have 
        less restrictive purchasing requirements
    """
    date_obj = datetime.datetime.strptime(date, "%Y-%m-%d").date()
    series_results = []

    for long_rsi_row, short_bias_row, close_prices_row, increase_rate_row in zip(
        df_long_rsi.iterrows(), 
        df_short_bias.iterrows(),
        df_close_prices.iterrows(),
        df_increase_rate.iterrows(),
    ):
        is_vip = long_rsi_row[1]["code"] in df_vip["code"].values if df_vip is not None else False
        _, long_rsi_data = long_rsi_row
        _, short_bias_data = short_bias_row
        _, close_prices_data = close_prices_row
        _, increase_rate_data = increase_rate_row
        series_results.extend(
            _build_stock_analysis_series(
                long_rsi_data,
                short_bias_data,
                close_prices_data,
                is_vip=is_vip,
            )
        )

    df_analyze_result = pd.DataFrame(series_results)
    df_analyze_result.index.names = ["Code", "Name", "Description"]

    filename = f"{date_obj}_analyze_result.xlsx"
    with pd.ExcelWriter(filename, engine="openpyxl") as writer:
        df_analyze_result.to_excel(writer, sheet_name="Analyze Result", index=True)

    logger.info(f"Saved technical analysis report to {filename}")


def summarize_analyze_report(
    analyze_data_file: str | Path,
) -> list[tuple[str, str, str, str, str]]:
    """Return the latest uninterrupted same-direction signal streak per stock."""
    report = pd.read_excel(analyze_data_file, sheet_name="Analyze Result")
    required_columns = {"Code", "Name", "Description"}
    missing_columns = required_columns.difference(report.columns)
    if missing_columns:
        raise ValueError(
            "分析報表缺少必要欄位：" + "、".join(sorted(missing_columns))
        )

    date_columns: list[tuple[datetime.date, str]] = []
    for column in report.columns:
        if column in required_columns:
            continue
        column_text = str(column).strip()
        for date_format in ("%Y%m%d", "%Y-%m-%d"):
            try:
                parsed_date = datetime.datetime.strptime(
                    column_text, date_format
                ).date()
            except ValueError:
                continue
            date_columns.append((parsed_date, column))
            break
    if not date_columns:
        raise ValueError("分析報表中找不到有效的日期欄位。")
    date_columns.sort(key=lambda item: item[0])

    report = report.copy()
    report[["Code", "Name"]] = report[["Code", "Name"]].ffill()
    report = report.dropna(subset=["Code", "Name", "Description"])
    summaries: list[tuple[str, str, str, str, str]] = []

    for (code, name), stock_rows in report.groupby(
        ["Code", "Name"], sort=False, dropna=True
    ):
        evaluations = stock_rows.loc[
            stock_rows["Description"].eq("Evaluation")
        ]
        closes = stock_rows.loc[stock_rows["Description"].eq("Close")]
        if evaluations.empty or closes.empty:
            raise ValueError(f"股票 {code} 缺少 Evaluation 或 Close 資料列。")

        events: list[tuple[datetime.date, str, str]] = []
        evaluation = evaluations.iloc[0]
        for event_date, column in date_columns:
            signal = str(evaluation[column]).strip().lower()
            if signal in {"buy", "sell"}:
                events.append((event_date, signal, column))

        if not events:
            continue

        latest_signal = events[-1][1]
        latest_streak: list[tuple[datetime.date, str, str]] = []
        for event in reversed(events):
            if event[1] != latest_signal:
                break
            latest_streak.append(event)

        action = "買入" if latest_signal == "buy" else "賣出"
        for event in reversed(latest_streak):
            event_date, column = event[0], event[2]
            close_price = closes.iloc[0][column]
            if pd.isna(close_price):
                formatted_close = "—"
            elif isinstance(close_price, (int, float)):
                formatted_close = format(close_price, ",.10g")
            else:
                formatted_close = str(close_price)
            summaries.append(
                (
                    _format_stock_code(code),
                    str(name),
                    action,
                    event_date.isoformat(),
                    formatted_close,
                )
            )

    return summaries


def _format_stock_code(code: object) -> str:
    """Avoid displaying Excel numeric stock codes with a trailing .0."""
    if isinstance(code, (int, float)) and float(code).is_integer():
        return str(int(code))
    return str(code)


def run_get_data(
    api: sj.Shioaji,
    date: datetime.date | str,
    duration: int,
    df_codes: pd.DataFrame,
) -> bool:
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

    Returns
    -------
    bool
        Whether a stock data report was generated.
    """
    if isinstance(date, str):
        date = datetime.datetime.strptime(date, "%Y-%m-%d").date()

    retriever = Retriever(api)
    logger.info(f"Updating {len(df_codes)} kbars stock code data for {duration} days...")

    # Collect close price and volume series per stock (keyed by string stock code)
    kbars_dict = {}
    for c in tqdm(df_codes["code"]):
        code_str = str(c)
        logger.debug(f"Updating {code_str} kbars stock code data...")
        kbars = retriever.get_kbars(code_str, date, duration)
        if kbars is None:
            logger.warning(f"Failed to update kbars for {code_str}; skipping series.")
            continue
        kbars_dict[code_str] = kbars

    # Convert nanosecond timestamps to date strings
    close_series_map = retriever.get_close_series_map(kbars_dict)
    volume_series_map = retriever.get_volume_series_map(kbars_dict)

    # Build DataFrames with stocks as rows (aligned to df_ranked) and dates as columns
    if len(close_series_map) == 0 or len(volume_series_map) == 0:
        logger.error("Empty close or volume series map; no data to build DataFrames.")
        return False

    stock_report_builder = StockDataReportBuilder()
    code_name_map = {
        str(row["code"]): row["name"] for _, row in df_codes.iterrows()
    }
    stock_report_builder.set_code_name_map(code_name_map)
    stock_report_builder.register_sheet("Fundamentals", df_codes)
    stock_report_builder.register_sheet("Close Prices", close_series_map)
    stock_report_builder.register_sheet("Volume", volume_series_map)
    stock_report_builder.build(date.strftime("%Y-%m-%d"))
    return True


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
    df_ranked = df_ranked[
        df_ranked["operating_income"] > config.min_operating_income
    ]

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
        cmd.add_argument(
            "--vip",
            required=False,
            help="Path to the VIP stock list Excel file. The stocks in the list " \
            "has less restrictive purchasing requirements. If not provided, " \
            "all stocks will be treated equally.",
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


def _launch_gui() -> None:
    """Launch the desktop interface with handlers for each workflow."""
    from src.gui import launch_gui

    def generate_fundamentals(
        income: str, balance: str, cash: str, output: str
    ) -> None:
        run_fundamentals_report(income, balance, cash, output)

    def filter_stock_list(
        fundamentals_report: str, num: int, output: str
    ) -> None:
        ranked = handle_fundamentals(Path(fundamentals_report), num)
        with pd.ExcelWriter(output, engine="openpyxl") as writer:
            ranked.to_excel(writer, sheet_name="Fundamentals", index=False)
        logger.info("Saved %s filtered stocks to %s", len(ranked), output)

    def get_stock_data(
        from_list: str,
        date: str,
        duration: int,
        api_key: str,
        api_key_name: str,
    ) -> None:
        codes = pd.read_excel(from_list)
        api_manager = ApiManager()
        api_manager.login(Path(api_key), api_key_name)
        try:
            if not run_get_data(api_manager.get_api(), date, duration, codes):
                raise RuntimeError("沒有取得任何股票資料，因此未產生報表。")
        finally:
            api_manager.logout()

    def calculate_report(stock_data: str, duration: int) -> None:
        fundamentals = pd.read_excel(stock_data, sheet_name="Fundamentals")
        close_prices = pd.read_excel(stock_data, sheet_name="Close Prices")
        if close_prices.empty:
            raise ValueError("股票資料沒有任何股票，無法計算技術指標。")
        date_str = os.path.basename(stock_data).split("_")[0]
        run_calculate(duration, date_str, fundamentals, close_prices)

    def analyze_stocks(
        calculate_report: str, stock_data: str, vip: str | None
    ) -> None:
        vip_data = (
            pd.read_excel(vip, sheet_name="Fundamentals") if vip else None
        )
        fundamentals = pd.read_excel(stock_data, sheet_name="Fundamentals")
        close_prices = pd.read_excel(stock_data, sheet_name="Close Prices")
        volume = pd.read_excel(stock_data, sheet_name="Volume")
        short_rsi = pd.read_excel(calculate_report, sheet_name="Short Term RSI")
        long_rsi = pd.read_excel(calculate_report, sheet_name="Long Term RSI")
        short_bias = pd.read_excel(
            calculate_report, sheet_name="Short Bias Ratios"
        )
        increase_rate = pd.read_excel(
            calculate_report, sheet_name="Increase Rate"
        )
        date_str = os.path.basename(stock_data).split("_")[0]
        run_analyze(
            date_str,
            fundamentals,
            close_prices,
            volume,
            short_rsi,
            long_rsi,
            None,
            None,
            short_bias,
            None,
            increase_rate,
            vip_data,
        )

    def run_full_analysis(
        from_list: str,
        date: str,
        data_duration: int,
        calculate_duration: int,
        vip: str | None,
        api_key: str,
        api_key_name: str,
    ) -> None:
        stock_data = f"{date}_stock_data.xlsx"
        calculation_report = f"{date}_calculate_report.xlsx"
        logger.info("Step 1/3: downloading stock data...")
        get_stock_data(
            from_list, date, data_duration, api_key, api_key_name
        )
        logger.info("Step 2/3: calculating technical indicators...")
        calculate_report(stock_data, calculate_duration)
        logger.info("Step 3/3: analyzing buy/sell signals...")
        analyze_stocks(calculation_report, stock_data, vip)

    launch_gui(
        {
            "fundamentals": generate_fundamentals,
            "filter": filter_stock_list,
            "full_analysis": run_full_analysis,
            "trade_history": summarize_analyze_report,
        }
    )


def main() -> None:
    """Main entry point for the application."""
    args = ArgumentManager().parse_args()

    if args.command == "version":
        print("Stock Analyzer version 3.3.2")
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
        df_vip = None
        if args.vip is not None:
            df_vip = pd.read_excel(args.vip, sheet_name="Fundamentals")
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
            df_vip,
        )
    elif args.command == "fundamentals":
        run_fundamentals_report(
            args.income,
            args.balance,
            args.cash,
            args.output,
        )


if __name__ == "__main__":
    if len(sys.argv) == 1:
        _launch_gui()
    else:
        main()
