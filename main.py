"""Stock Analyzer Main Application.

This module orchestrates the stock analysis workflow using cleaned architecture
and design patterns (Strategy, Factory, Builder, etc.).
"""

import os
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

APP_VERSION = "3.4.2"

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
    logger.info(
        "開始逐日評估 %s 檔股票的買賣訊號；VIP 條件=%s",
        len(df_long_rsi),
        "套用於清單內股票" if df_vip is not None else "未使用",
    )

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

    logger.info(
        "計算 RSI：股票 %s 檔；短期=%s 日、長期=%s 日、歷史=%s 日",
        stock_count,
        analysis_config.rsi_short_term_range,
        analysis_config.rsi_long_term_range,
        duration,
    )
    rsi_analyzer = RSIAnalyzer()
    rsi_analyzer.set_close_prices(df_close_prices)
    df_long_rsi, df_short_rsi = rsi_analyzer.build(
        analysis_config.rsi_long_term_range,
        analysis_config.rsi_short_term_range,
        duration
    )
    
    logger.info(
        "計算 %s 日移動平均；歷史=%s 日",
        analysis_config.ma_short_term_range,
        duration,
    )
    ma_analyzer = MovingAverageAnalyzer()
    ma_analyzer.set_close_prices(df_close_prices)
    df_5day_avg = ma_analyzer.build(
        window_days=analysis_config.ma_short_term_range,
        history_days=duration,
    )
    
    logger.info("計算 BIAS（收盤價相對移動平均的偏離率）")
    bias_analyzer = BiasAnalyzer()
    bias_analyzer.set_close_prices(df_close_prices)
    bias_analyzer.set_day_avg(df_5day_avg)
    df_bias_short = bias_analyzer.build()

    logger.info(
        "計算 %s 日漲勢比率",
        analysis_config.increase_rate_duration,
    )
    increase_rate_analyzer = IncreaseRateAnalyzer()
    increase_rate_analyzer.set_close_prices(df_close_prices)
    df_increase_rate = increase_rate_analyzer.build(analysis_config.increase_rate_duration)
    
    logger.info("匯出技術指標計算報表")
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

    return _filter_fundamentals(df_ranked, num)


def _filter_fundamentals(df_ranked: pd.DataFrame, num: int) -> pd.DataFrame:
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
) -> pd.DataFrame:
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

    Returns
    -------
    pd.DataFrame
        Generated fundamentals data.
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
    return output_df


def _launch_gui() -> None:
    """Launch the desktop interface with handlers for each workflow."""
    from src.gui import launch_gui

    def generate_fundamentals_and_filter(
        income: str,
        balance: str,
        cash: str,
        num: int,
        fundamentals_output: str,
        stock_list_output: str,
    ) -> None:
        fundamentals_path = Path(fundamentals_output)
        stock_list_path = Path(stock_list_output)
        if fundamentals_path.resolve() == stock_list_path.resolve():
            raise ValueError("基本面報表與篩選清單必須使用不同的輸出檔案。")
        fundamentals = run_fundamentals_report(
            income, balance, cash, str(fundamentals_path)
        )
        ranked = _filter_fundamentals(fundamentals, num)
        with pd.ExcelWriter(stock_list_path, engine="openpyxl") as writer:
            ranked.to_excel(writer, sheet_name="Fundamentals", index=False)
        logger.info(
            "Saved %s filtered stocks to %s", len(ranked), stock_list_path
        )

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
        logger.info(
            "步驟 1/3：下載日 K 線；股票清單=%s、日期=%s、回溯=%s 日",
            from_list,
            date,
            data_duration,
        )
        get_stock_data(
            from_list, date, data_duration, api_key, api_key_name
        )
        logger.info(
            "步驟 2/3：計算技術指標；歷史=%s 日",
            calculate_duration,
        )
        calculate_report(stock_data, calculate_duration)
        logger.info(
            "步驟 3/3：分析買賣訊號；VIP 清單=%s",
            "已啟用" if vip else "未使用",
        )
        analyze_stocks(calculation_report, stock_data, vip)
        logger.info("%s 完整分析流程完成", date)

    launch_gui(
        {
            "fundamentals": generate_fundamentals_and_filter,
            "full_analysis": run_full_analysis,
            "trade_history": summarize_analyze_report,
        },
        APP_VERSION,
    )


def main() -> None:
    """Open the desktop GUI."""
    _launch_gui()


if __name__ == "__main__":
    main()
