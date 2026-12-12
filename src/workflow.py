"""Download, calculation, and analysis workflows plus the GUI handlers."""

from __future__ import annotations

import dataclasses
import datetime
import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, cast

import pandas as pd
import shioaji as sj
from tqdm import tqdm

from src.analysis import (
    AnalysisFrames,
    ReportContext,
    align_market_data_to_analysis_dates,
    reserved_strategy_names,
    run_analyze,
    validate_analysis_config,
)
from src.api import ApiManager
from src.clock import taipei_today
from src.constants import (
    CALCULATION_REPORT_FILENAME_SUFFIX,
    FILL_NEXT_OPEN,
    SHEET_CLOSE_PRICES,
    SHEET_FUNDAMENTALS,
    SHEET_HIGH_PRICES,
    SHEET_INCREASE_RATE,
    SHEET_LONG_TERM_RSI,
    SHEET_LOW_PRICES,
    SHEET_MACD_DIF,
    SHEET_MACD_HISTOGRAM,
    SHEET_MACD_SIGNAL,
    SHEET_OPEN_PRICES,
    SHEET_PRICE_ADJUSTMENTS,
    SHEET_SHORT_BIAS_RATIOS,
    SHEET_SHORT_TERM_RSI,
    SHEET_TARGET_PRICE_STRATEGY,
    SHEET_TARGET_PRICES,
    SHEET_VOLUME,
    SHEET_VOLUME_MOVING_AVERAGE,
    STOCK_DATA_FILENAME_SUFFIX,
    TARGET_PRICE_STRATEGIES,
)
from src.data_processor import DateCalculator, in_date_order, normalize_stock_code
from src.models import AnalysisConfig, FilteringConfig
from src.parser import (
    BiasAnalyzer,
    IncreaseRateAnalyzer,
    MACDAnalyzer,
    MovingAverageAnalyzer,
    RSIAnalyzer,
    TargetPriceAnalyzer,
    VolumeMovingAverageAnalyzer,
    describe_target_price,
    target_price_settings,
)
from src.paths import data_dir, dated_output
from src.price_adjustment import adjust_prices, adjustment_sheet, describe_adjustments
from src.report_generator import (
    CalculationReportBuilder,
    FundamentalsReportBuilder,
    StockDataReportBuilder,
)
from src.retriever import Retriever, default_price_cache_path
from src.rule_trial import TrialResult, TrialRules, run_rule_trial
from src.rules import (
    RULES_FILENAME,
    RuleError,
    buy_rule_sheets,
    buy_rule_values,
    load_rules,
    read_market_data,
    rule_vote_frames,
)
from src.sector_flow import load_sector_flows, update_stock_industries
from src.signal_report import (
    summarize_analyze_signals,
)
from src.statement_source import download_statements
from src.suggestion_history import load_suggestion_tracking, record_suggestions
from src.suggestions import build_trade_suggestions
from src.tracker import BottomRebound, MACDTracker, VolumeChipOscillationTracker
from src.trade_report import load_trade_history
from src.trading import (
    OrderRecommendation,
    OrderSession,
    OrderSetup,
    build_order_recommendations,
    connect_order_session,
    submit_stock_limit_order,
)
from src.us_market import (
    UsMarketMove,
    fetch_us_market_history,
    fetch_us_market_moves,
    headline,
)

logger = logging.getLogger(__name__)

_ANALYSIS_CONFIG_FIELDS = frozenset(
    field.name for field in dataclasses.fields(AnalysisConfig)
)


def build_analysis_config(**parameters: object) -> AnalysisConfig:
    """Return ``AnalysisConfig`` defaults overridden by non-``None`` parameters.

    Raises:
        TypeError: If a parameter is not an ``AnalysisConfig`` field.
    """
    unknown = set(parameters).difference(_ANALYSIS_CONFIG_FIELDS)
    if unknown:
        raise TypeError(
            "Unknown analysis parameters: " + ", ".join(sorted(unknown))
        )
    return dataclasses.replace(
        AnalysisConfig(),
        **cast(
            dict[str, Any],
            {key: value for key, value in parameters.items() if value is not None},
        ),
    )


def run_get_data(
    api: sj.Shioaji,
    date: datetime.date | str,
    duration: int,
    df_codes: pd.DataFrame,
) -> bool:
    """Download daily OHLCV for ``df_codes`` and write the stock-data report.

    Daily quotes are fetched for all stocks at once; when the API cannot serve
    the requested range, each stock's 1-minute kbars are downloaded and merged
    into daily bars instead.

    Returns:
        Whether a stock data report was generated.
    """
    if isinstance(date, str):
        date = datetime.datetime.strptime(date, "%Y-%m-%d").date()

    df_codes = df_codes.copy()
    df_codes["code"] = [
        normalize_stock_code(code) or str(code) for code in df_codes["code"]
    ]
    codes = df_codes["code"].tolist()
    retriever = Retriever(api)
    logger.info(f"Updating {len(codes)} kbars stock code data for {duration} days...")

    kbars_dict = retriever.get_daily_kbars_map(codes, date, duration)
    if kbars_dict is None:
        kbars_dict = {}
        for code in tqdm(codes):
            logger.debug(f"Updating {code} kbars stock code data...")
            kbars = retriever.get_kbars(code, date, duration)
            if kbars is None:
                logger.warning(f"Failed to update kbars for {code}; skipping series.")
                continue
            kbars_dict[code] = kbars

    # Industries let the analysis chart the market's fund flow (src.sector_flow).
    try:
        saved = update_stock_industries(api, retriever.price_cache_path)
    except Exception:  # noqa: BLE001 - the chart is optional, the download is not
        logger.warning("無法更新股票產業分類，產業資金流向將沿用舊資料。", exc_info=True)
    else:
        logger.info("已更新 %s 檔股票的產業分類", saved)

    adjustments: pd.DataFrame | None = None
    try:
        prices = adjust_prices(kbars_dict, retriever.price_cache_path, date)
    except Exception:  # noqa: BLE001 - raw prices are better than no report
        logger.warning("無法還原除權息與分割，改用未還原的股價。", exc_info=True)
    else:
        kbars_dict = prices.kbars
        adjustments = adjustment_sheet(prices, dict(zip(df_codes["code"], df_codes["name"])))

    close_series_map = retriever.get_close_series_map(kbars_dict)
    volume_series_map = retriever.get_volume_series_map(kbars_dict)
    open_series_map = retriever.get_open_series_map(kbars_dict)
    high_series_map = retriever.get_high_series_map(kbars_dict)
    low_series_map = retriever.get_low_series_map(kbars_dict)

    if len(close_series_map) == 0 or len(volume_series_map) == 0:
        logger.error("Empty close or volume series map; no data to build DataFrames.")
        return False

    stock_report_builder = StockDataReportBuilder()
    stock_report_builder.set_code_name_map(
        dict(zip(df_codes["code"], df_codes["name"]))
    )
    stock_report_builder.register_sheet(SHEET_FUNDAMENTALS, df_codes)
    stock_report_builder.register_sheet(SHEET_CLOSE_PRICES, close_series_map)
    stock_report_builder.register_sheet(SHEET_VOLUME, volume_series_map)
    stock_report_builder.register_sheet(SHEET_OPEN_PRICES, open_series_map)
    stock_report_builder.register_sheet(SHEET_HIGH_PRICES, high_series_map)
    stock_report_builder.register_sheet(SHEET_LOW_PRICES, low_series_map)
    if adjustments is not None:
        stock_report_builder.register_sheet(SHEET_PRICE_ADJUSTMENTS, adjustments)
    stock_report_builder.build(date.strftime("%Y-%m-%d"))
    return True


def run_calculate(
    duration: int,
    date: str,
    df_fundamentals: pd.DataFrame,
    df_close_prices: pd.DataFrame,
    config: AnalysisConfig | None = None,
    df_volume: pd.DataFrame | None = None,
    df_high_prices: pd.DataFrame | None = None,
    df_low_prices: pd.DataFrame | None = None,
) -> None:
    """Calculate technical indicators and target prices for the last
    ``duration`` sessions.

    Target prices of a strategy that needs high and low prices are skipped
    when they are not provided.
    """
    date_obj = datetime.datetime.strptime(date, "%Y-%m-%d").date()
    stock_count = len(df_close_prices["code"])
    if stock_count == 0:
        logger.warning("No stock data to analyze. Skipping calculation.")
        return

    analysis_config = config or AnalysisConfig()
    validate_analysis_config(analysis_config)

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
        duration,
    )

    logger.info(
        "計算 %s 日移動平均；歷史=%s 日",
        analysis_config.ma_short_term_range,
        duration,
    )
    ma_analyzer = MovingAverageAnalyzer()
    ma_analyzer.set_close_prices(df_close_prices)
    df_short_ma = ma_analyzer.build(
        window_days=analysis_config.ma_short_term_range,
        history_days=duration,
    )

    logger.info("計算 BIAS（收盤價相對移動平均的偏離率）")
    bias_analyzer = BiasAnalyzer()
    bias_analyzer.set_close_prices(df_close_prices)
    bias_analyzer.set_day_avg(df_short_ma)
    df_bias_short = bias_analyzer.build()

    logger.info(
        "計算 MACD：快線 EMA=%s、慢線 EMA=%s、訊號線 EMA=%s；"
        "MACD 回溯=%s 日、輸出=%s 日",
        analysis_config.macd_fast_period,
        analysis_config.macd_slow_period,
        analysis_config.macd_signal_period,
        analysis_config.macd_history_days,
        duration,
    )
    macd_analyzer = MACDAnalyzer()
    macd_analyzer.set_close_prices(df_close_prices)
    available_macd_days = len(
        [
            column
            for column in df_close_prices.columns
            if column not in {"code", "name"}
        ]
    )
    if available_macd_days < analysis_config.macd_history_days:
        logger.warning(
            "MACD 設定回溯 %s 日，但輸入只有 %s 日 K 線；將使用全部可用資料",
            analysis_config.macd_history_days,
            available_macd_days,
        )
    df_macd_dif, df_macd_signal, df_macd_histogram = macd_analyzer.build(
        history_days=duration,
        fast_period=analysis_config.macd_fast_period,
        slow_period=analysis_config.macd_slow_period,
        signal_period=analysis_config.macd_signal_period,
        calculation_days=analysis_config.macd_history_days,
    )

    logger.info(
        "計算 %s 日漲勢比率",
        analysis_config.increase_rate_duration,
    )
    increase_rate_analyzer = IncreaseRateAnalyzer()
    increase_rate_analyzer.set_close_prices(df_close_prices)
    df_increase_rate = increase_rate_analyzer.build(
        analysis_config.increase_rate_duration
    )

    logger.info("匯出技術指標計算報表")
    builder = CalculationReportBuilder()
    builder.register_sheet(SHEET_FUNDAMENTALS, df_fundamentals)
    builder.register_sheet(SHEET_SHORT_TERM_RSI, df_short_rsi)
    builder.register_sheet(SHEET_LONG_TERM_RSI, df_long_rsi)
    builder.register_sheet(SHEET_SHORT_BIAS_RATIOS, df_bias_short)
    builder.register_sheet(SHEET_MACD_DIF, df_macd_dif)
    builder.register_sheet(SHEET_MACD_SIGNAL, df_macd_signal)
    builder.register_sheet(SHEET_MACD_HISTOGRAM, df_macd_histogram)
    if df_volume is not None:
        logger.info(
            "計算 %s 日成交量均量",
            analysis_config.volume_chip_ma_days,
        )
        volume_ma_analyzer = VolumeMovingAverageAnalyzer()
        df_volume_ma = volume_ma_analyzer.set_volume(df_volume).build(
            window_days=analysis_config.volume_chip_ma_days,
            history_days=duration,
        )
        builder.register_sheet(SHEET_VOLUME_MOVING_AVERAGE, df_volume_ma)
    builder.register_sheet(SHEET_INCREASE_RATE, df_increase_rate)

    strategy, target_days, target_multiple = target_price_settings(analysis_config)
    if strategy in TargetPriceAnalyzer.NEEDS_HIGH_LOW and (
        df_high_prices is None or df_low_prices is None
    ):
        logger.warning(
            "未提供最高價與最低價，略過%s目標價計算",
            TARGET_PRICE_STRATEGIES[strategy],
        )
    else:
        description = describe_target_price(analysis_config)
        logger.info("計算目標價：%s", description)
        df_target_prices = TargetPriceAnalyzer(
            df_close_prices, df_high_prices, df_low_prices
        ).build(strategy, duration, target_days, target_multiple)
        builder.register_sheet(SHEET_TARGET_PRICES, df_target_prices)
        builder.register_sheet(
            SHEET_TARGET_PRICE_STRATEGY,
            pd.DataFrame(
                {"策略": [TARGET_PRICE_STRATEGIES[strategy]], "說明": [description]}
            ),
        )
    builder.build(date_obj.strftime("%Y-%m-%d"))


def handle_fundamentals(
    fundamentals_report: Path,
    num: int,
) -> pd.DataFrame:
    """Read a fundamentals report and return its filtered, ranked top ``num``."""
    df_ranked = pd.read_excel(fundamentals_report)
    if df_ranked is None:
        raise ValueError(
            f"Failed to read fundamentals report from {fundamentals_report}"
        )
    return filter_fundamentals(df_ranked, num)


def filter_fundamentals(df_ranked: pd.DataFrame, num: int) -> pd.DataFrame:
    """Drop unprofitable stocks and rank the rest by ROIC, then ROE."""
    config = FilteringConfig()
    operating_income = df_ranked["operating_income"]
    operating_cash_flow = df_ranked["operating_cash_flow"]
    df_ranked = df_ranked[~((operating_income < 0) | (operating_cash_flow < 0))]
    df_ranked = df_ranked[
        df_ranked["operating_income"] > config.min_operating_income
    ]
    df_ranked = df_ranked[df_ranked["eps"] >= config.min_eps]
    df_ranked = df_ranked[df_ranked["ROE (%)"] >= config.min_roe]
    df_ranked = df_ranked[df_ranked["ROIC (%)"] >= config.min_roic]
    return df_ranked.sort_values(
        by=["ROIC (%)", "ROE (%)"], ascending=False
    ).head(num)


def run_fundamentals_report(
    file_income: str,
    file_balance: str,
    file_cash: str,
    output_filename: str,
) -> pd.DataFrame:
    """Build the fundamentals report from the three statement CSV files."""
    logger.info("Starting fundamentals report generation...")
    builder = FundamentalsReportBuilder()
    builder.set_income_file(Path(file_income))
    builder.set_balance_file(Path(file_balance))
    builder.set_cash_file(Path(file_cash))
    builder.set_output_file(Path(output_filename))
    output_df = builder.build()
    logger.info(
        "基本面報表已匯出：%s；共 %s 筆股票資料", output_filename, len(output_df)
    )
    return output_df


# ---------------------------------------------------------------------------
# GUI handlers. The GUI calls each with keyword arguments named after its form
# fields; strategy parameters arrive as ``**parameters`` (AnalysisConfig fields).
# ---------------------------------------------------------------------------


def generate_fundamentals_and_filter(
    income: str,
    balance: str,
    cash: str,
    num: int,
    fundamentals_output: str,
    stock_list_output: str,
) -> None:
    fundamentals_path, stock_list_path = _fundamentals_outputs(
        fundamentals_output, stock_list_output
    )
    fundamentals = run_fundamentals_report(
        income, balance, cash, str(fundamentals_path)
    )
    _write_stock_list(fundamentals, num, stock_list_path)


def download_fundamentals_and_filter(
    num: int, fundamentals_output: str, stock_list_output: str
) -> None:
    """The same from the newest statements of all listed and OTC companies."""
    fundamentals_path, stock_list_path = _fundamentals_outputs(
        fundamentals_output, stock_list_output
    )
    statements = download_statements()
    fundamentals = FundamentalsReportBuilder.build_from_frames(
        statements.income, statements.balance, statements.cash
    )
    fundamentals.insert(2, "市場", fundamentals["code"].map(statements.markets))
    fundamentals.insert(3, "財報季度", statements.quarter.label)
    fundamentals.to_excel(fundamentals_path, index=False)
    logger.info(
        "%s 基本面報表已匯出：%s；共 %s 家公司",
        statements.quarter.label, fundamentals_path, len(fundamentals),
    )
    _write_stock_list(fundamentals, num, stock_list_path)


def _fundamentals_outputs(fundamentals_output: str, stock_list_output: str) -> tuple[Path, Path]:
    fundamentals_path, stock_list_path = Path(fundamentals_output), Path(stock_list_output)
    if fundamentals_path.resolve() == stock_list_path.resolve():
        raise ValueError("基本面報表與篩選清單必須使用不同的輸出檔案。")
    return fundamentals_path, stock_list_path


def _write_stock_list(fundamentals: pd.DataFrame, num: int, stock_list_path: Path) -> None:
    ranked = filter_fundamentals(fundamentals, num)
    with pd.ExcelWriter(stock_list_path, engine="openpyxl") as writer:
        ranked.to_excel(writer, sheet_name=SHEET_FUNDAMENTALS, index=False)
    logger.info("Saved %s filtered stocks to %s", len(ranked), stock_list_path)


def _stock_data_path(date: str) -> str:
    return str(dated_output(date, STOCK_DATA_FILENAME_SUFFIX))


def _calculation_report_path(date: str) -> str:
    return str(dated_output(date, CALCULATION_REPORT_FILENAME_SUFFIX))


def _read_optional_sheet(path: str, sheet_name: str) -> pd.DataFrame | None:
    """``sheet_name`` of the workbook at ``path``, or ``None`` without it."""
    try:
        return pd.read_excel(path, sheet_name=sheet_name)
    except ValueError:
        return None


def _download(
    from_list: str,
    date: str,
    data_duration: int,
    api_key: str,
    api_key_name: str,
) -> None:
    logger.info(
        "步驟 1/3：下載日 K 線；股票清單=%s、日期=%s、回溯=%s 日",
        from_list,
        date,
        data_duration,
    )
    codes = pd.read_excel(from_list)
    api_manager = ApiManager()
    api = api_manager.login(Path(api_key), api_key_name)
    try:
        if not run_get_data(api, date, data_duration, codes):
            raise RuntimeError("沒有取得任何股票資料，因此未產生報表。")
    finally:
        # The data is already saved (or the download already failed, and that
        # error is the one to report), so a failed logout is only logged.
        try:
            api_manager.logout()
        except Exception:  # noqa: BLE001 - see above
            logger.warning("下載後登出 Shioaji 失敗", exc_info=True)


def _calculate(date: str, calculate_duration: int, config: AnalysisConfig) -> None:
    logger.info("步驟 2/3：計算技術指標；歷史=%s 日", calculate_duration)
    stock_data = _stock_data_path(date)
    fundamentals = pd.read_excel(stock_data, sheet_name=SHEET_FUNDAMENTALS)
    close_prices = pd.read_excel(stock_data, sheet_name=SHEET_CLOSE_PRICES)
    volume = pd.read_excel(stock_data, sheet_name=SHEET_VOLUME)
    if close_prices.empty:
        raise ValueError("股票資料沒有任何股票，無法計算技術指標。")
    high_low: dict[str, pd.DataFrame] = {}
    if config.target_price_strategy in TargetPriceAnalyzer.NEEDS_HIGH_LOW:
        high_low = {
            "df_high_prices": pd.read_excel(stock_data, sheet_name=SHEET_HIGH_PRICES),
            "df_low_prices": pd.read_excel(stock_data, sheet_name=SHEET_LOW_PRICES),
        }
    run_calculate(
        calculate_duration,
        date,
        fundamentals,
        close_prices,
        config=config,
        df_volume=volume,
        **high_low,
    )


def _analyze(
    date: str,
    vip: str | None,
    config: AnalysisConfig,
    enabled_trackers: list[str],
) -> None:
    logger.info(
        "步驟 3/3：分析買賣訊號；VIP 清單=%s、啟用策略=%s",
        "已啟用" if vip else "未使用",
        "、".join(enabled_trackers) if enabled_trackers else "無",
    )
    stock_data = _stock_data_path(date)
    calculation_report = _calculation_report_path(date)
    vip_data = pd.read_excel(vip, sheet_name=SHEET_FUNDAMENTALS) if vip else None
    long_rsi = pd.read_excel(calculation_report, sheet_name=SHEET_LONG_TERM_RSI)
    short_bias = pd.read_excel(
        calculation_report, sheet_name=SHEET_SHORT_BIAS_RATIOS
    )
    analysis_dates = [
        column for column in long_rsi.columns if column not in {"code", "name"}
    ]
    close_prices = align_market_data_to_analysis_dates(
        pd.read_excel(stock_data, sheet_name=SHEET_CLOSE_PRICES),
        "收盤價",
        analysis_dates,
    )

    optional_data: dict[str, pd.DataFrame] = {}
    if BottomRebound.NAME in enabled_trackers:
        optional_data["short_rsi"] = pd.read_excel(
            calculation_report, sheet_name=SHEET_SHORT_TERM_RSI
        )
    if MACDTracker.NAME in enabled_trackers:
        for key, sheet_name in (
            ("macd_dif", SHEET_MACD_DIF),
            ("macd_signal", SHEET_MACD_SIGNAL),
            ("macd_histogram", SHEET_MACD_HISTOGRAM),
        ):
            optional_data[key] = pd.read_excel(
                calculation_report, sheet_name=sheet_name
            )
    if VolumeChipOscillationTracker.NAME in enabled_trackers:
        for key, sheet_name, label in (
            ("open", SHEET_OPEN_PRICES, "開盤價"),
            ("high", SHEET_HIGH_PRICES, "最高價"),
            ("low", SHEET_LOW_PRICES, "最低價"),
            ("volume", SHEET_VOLUME, "成交量"),
        ):
            optional_data[key] = align_market_data_to_analysis_dates(
                pd.read_excel(stock_data, sheet_name=sheet_name),
                label,
                analysis_dates,
            )
        optional_data["volume_ma"] = pd.read_excel(
            calculation_report, sheet_name=SHEET_VOLUME_MOVING_AVERAGE
        )
    if config.backtest_fill == FILL_NEXT_OPEN and "open" not in optional_data:
        try:
            open_prices = pd.read_excel(stock_data, sheet_name=SHEET_OPEN_PRICES)
        except ValueError:
            logger.warning("股票資料沒有 %s 工作表，無法以隔日開盤價成交。", SHEET_OPEN_PRICES)
        else:
            optional_data["open"] = align_market_data_to_analysis_dates(
                open_prices, "開盤價", analysis_dates
            )

    # Calculation reports written before target prices existed have neither sheet.
    target_prices = _read_optional_sheet(calculation_report, SHEET_TARGET_PRICES)
    target_price_method: str | None = None
    if target_prices is not None:
        optional_data["target_price"] = align_market_data_to_analysis_dates(
            target_prices, "目標價", analysis_dates
        )
        strategy = _read_optional_sheet(calculation_report, SHEET_TARGET_PRICE_STRATEGY)
        if strategy is not None and "說明" in strategy.columns and not strategy.empty:
            target_price_method = str(strategy["說明"].iloc[0])

    # One fetch covers the previous US session of every analysis date.
    report_date = datetime.datetime.strptime(date, "%Y-%m-%d").date()
    signal_dates = [
        parsed
        for parsed in (DateCalculator.parse_date(str(column)) for column in analysis_dates)
        if parsed is not None
    ]
    us_market_history = fetch_us_market_history(
        min(signal_dates, default=report_date), report_date
    )
    us_market_moves = us_market_history.moves_before(report_date)
    logger.info("前一交易日%s", headline(us_market_moves))
    price_cache = default_price_cache_path()
    sector_flows = load_sector_flows(price_cache, report_date)
    # Earlier days' suggestions only; this run's are recorded below.
    suggestion_tracking = load_suggestion_tracking(price_cache, report_date)

    custom_rules = _custom_rules(stock_data, analysis_dates)
    suggestions = run_analyze(
        date,
        AnalysisFrames(long_rsi=long_rsi, bias=short_bias, close=close_prices, **optional_data),
        vip_data,
        config=dataclasses.replace(config, backtest_exit_rule=custom_rules.exit_rule),
        enabled_trackers=enabled_trackers,
        context=ReportContext(
            us_market_moves=us_market_moves,
            us_market_history=us_market_history,
            target_price_method=target_price_method,
            sector_flows=sector_flows,
            suggestion_tracking=suggestion_tracking,
            price_note=describe_adjustments(
                _read_optional_sheet(stock_data, SHEET_PRICE_ADJUSTMENTS)
            ),
        ),
        rule_votes=custom_rules.votes,
        extra_sheets=custom_rules.sheets,
    )
    record_suggestions(price_cache, report_date, suggestions)


@dataclasses.dataclass(frozen=True)
class _CustomRules:
    """The working folder's rules.yaml applied to the stock data."""

    votes: dict[str, pd.DataFrame] = dataclasses.field(default_factory=dict)
    sheets: dict[str, pd.DataFrame] = dataclasses.field(default_factory=dict)
    exit_rule: str = ""


def _custom_rules(stock_data: str, analysis_dates: Sequence[object]) -> _CustomRules:
    """Votes of the custom strategies, the values of the buy-suggestion
    rules and the exit rule in the working folder's rules.yaml; a part that
    cannot be used is logged and left out."""
    path = data_dir() / RULES_FILENAME
    try:
        rule_set = load_rules(path, reserved_strategy_names())
    except RuleError as exc:
        logger.error("自訂規則未使用：%s", exc)
        return _CustomRules()
    errors = list(rule_set.errors)
    votes: dict[str, pd.DataFrame] = {}
    sheets: dict[str, pd.DataFrame] = {}
    if rule_set.strategies or rule_set.buy_suggestions:
        data = read_market_data(stock_data)
        if rule_set.strategies:
            try:
                votes, missing = rule_vote_frames(rule_set.strategies, data, analysis_dates)
                errors += missing
            except RuleError as exc:
                errors.append(str(exc))
        if rule_set.buy_suggestions and analysis_dates:
            latest = in_date_order(analysis_dates)[-1]
            try:
                sheets = buy_rule_sheets(
                    rule_set.buy_suggestions,
                    buy_rule_values(rule_set.buy_suggestions, data, latest),
                )
            except RuleError as exc:
                errors.append(str(exc))
    for error in errors:
        logger.error("自訂規則未使用：%s", error)
    exit_rule = rule_set.exit_rule.text if rule_set.exit_rule else ""
    if exit_rule:
        logger.info("回測出場條件：%s", exit_rule)
    if votes:
        logger.info("自訂策略：%s", "、".join(votes))
    if sheets and rule_set.buy_suggestions:
        rules = rule_set.buy_suggestions
        logger.info(
            "買入建議自訂規則：篩選=%s；排序=%s",
            rules.filter.text if rules.filter else "無",
            rules.rank.text if rules.rank else "無（依波動度）",
        )
    return _CustomRules(votes, sheets, exit_rule)


def us_market(taiwan_date: str | None = None) -> list[UsMarketMove]:
    """Previous-US-session index moves for ``taiwan_date`` (default today in Taiwan)."""
    target = (
        datetime.datetime.strptime(taiwan_date, "%Y-%m-%d").date()
        if taiwan_date
        else taipei_today()
    )
    return fetch_us_market_moves(target)


def download_data(
    from_list: str,
    date: str,
    data_duration: int,
    api_key: str,
    api_key_name: str,
) -> None:
    _download(from_list, date, data_duration, api_key, api_key_name)


def calculate(date: str, calculate_duration: int, **parameters: object) -> None:
    _calculate(date, calculate_duration, build_analysis_config(**parameters))


def analyze(
    date: str,
    vip: str | None,
    enabled_trackers: list[str],
    **parameters: object,
) -> None:
    _analyze(date, vip, build_analysis_config(**parameters), enabled_trackers)


def run_full_analysis(
    from_list: str,
    date: str,
    data_duration: int,
    calculate_duration: int,
    enabled_trackers: list[str],
    vip: str | None,
    api_key: str,
    api_key_name: str,
    **parameters: object,
) -> None:
    config = build_analysis_config(**parameters)
    _download(from_list, date, data_duration, api_key, api_key_name)
    _calculate(date, calculate_duration, config)
    _analyze(date, vip, config, enabled_trackers)
    logger.info("%s 完整分析流程完成", date)


def prepare_orders(
    api_key: str,
    api_key_name: str,
    analyze_report: str,
    simulation: bool,
    ca_path: str | None = None,
    ca_password: str | None = None,
    person_id: str | None = None,
) -> OrderSetup:
    recommendations = build_order_recommendations(
        summarize_analyze_signals(analyze_report)
    )
    session = connect_order_session(
        api_key,
        api_key_name,
        simulation,
        ca_path=ca_path,
        ca_password=ca_password,
        person_id=person_id,
    )
    return OrderSetup(session, recommendations)


def place_order(
    session: OrderSession,
    account: sj.Account,
    recommendation: OrderRecommendation,
    quantity: int,
    order_lot: str,
) -> sj.Trade:
    return submit_stock_limit_order(
        session, account, recommendation, quantity, order_lot
    )


def logout_order_session(session: OrderSession) -> None:
    session.logout()


def try_rule(analyze_file: str, buy: str = "", sell: str = "", exit_rule: str = "") -> TrialResult:
    """Try formulas on an analysis result (see :func:`run_rule_trial`)."""
    return run_rule_trial(analyze_file, TrialRules(buy, sell, exit_rule), progress=logger.info)


def build_handlers() -> dict[str, Callable[..., object]]:
    """Return the GUI action handlers keyed by action name."""
    return {
        "fundamentals": generate_fundamentals_and_filter,
        "download_fundamentals": download_fundamentals_and_filter,
        "full_analysis": run_full_analysis,
        "download_data": download_data,
        "calculate": calculate,
        "analyze": analyze,
        "trade_history": load_trade_history,
        "trade_suggestions": build_trade_suggestions,
        "rule_trial": try_rule,
        "order_setup": prepare_orders,
        "place_order": place_order,
        "logout_order_session": logout_order_session,
        "us_market": us_market,
    }
