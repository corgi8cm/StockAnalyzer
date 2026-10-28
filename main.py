"""Stock Analyzer Main Application.

This module orchestrates the stock analysis workflow using cleaned architecture
and design patterns (Strategy, Factory, Builder, etc.).
"""

import datetime
import html
import json
import logging
import logging.config
import math
import os
from pathlib import Path

import pandas as pd
import shioaji as sj
from tqdm import tqdm

from src.constants import (
    ANALYZE_RESULT_FILENAME_SUFFIX,
    CALCULATION_REPORT_FILENAME_SUFFIX,
    SHEET_ANALYZE_RESULT,
    SHEET_CLOSE_PRICES,
    SHEET_FUNDAMENTALS,
    SHEET_INCREASE_RATE,
    SHEET_HIGH_PRICES,
    SHEET_LOW_PRICES,
    SHEET_LONG_TERM_RSI,
    SHEET_MACD_DIF,
    SHEET_MACD_HISTOGRAM,
    SHEET_MACD_SIGNAL,
    SHEET_OPEN_PRICES,
    SHEET_SHORT_BIAS_RATIOS,
    SHEET_SHORT_TERM_RSI,
    SHEET_VOLUME,
    SHEET_VOLUME_MOVING_AVERAGE,
    SIGNAL_CHARTS_FILENAME_SUFFIX,
    STOCK_DATA_FILENAME_SUFFIX,
)
from src.data_processor import DateCalculator
from src.models import (
    AnalysisConfig,
    FilteringConfig,
    StockCode,
    TradeSignal,
    TradeSummary,
)
from src.parser import (
    RSIAnalyzer, 
    MovingAverageAnalyzer, 
    BiasAnalyzer, 
    VolumeAnalyzer,
    IncreaseRateAnalyzer,
    MACDAnalyzer,
    VolumeMovingAverageAnalyzer,
)
from src.retriever import Retriever
from src.report_generator import (
    FundamentalsReportBuilder,
    StockDataReportBuilder,
    CalculationReportBuilder,
)
from src.api import ApiManager
from src.trading import (
    OrderRecommendation,
    OrderSession,
    OrderSetup,
    build_order_recommendations,
    connect_order_session,
    submit_stock_limit_order,
)
from src.tracker import (
    EvaluationVote,
    DrawdownRefill,
    BottomRebound,
    TopPullback,
    MACDTracker,
    VolumeChipOscillationTracker,
    Vote,
)

APP_VERSION = "4.0.0"

logger = logging.getLogger(__name__)


def configure_logging(config_path: Path | None = None) -> None:
    """Configure application logging from the JSON settings file."""
    path = config_path or Path(__file__).with_name("logging_config.json")
    with path.open("r", encoding="utf-8") as file:
        logging_config = json.load(file)
    logging.config.dictConfig(logging_config)


def _validate_analysis_config(config: AnalysisConfig) -> None:
    tracker_thresholds = (
        config.bottom_rebound_rsi_limit,
        config.bottom_rebound_vip_rsi_limit,
        config.bottom_rebound_bias_change_min,
        config.bottom_rebound_price_change_min,
        config.bottom_rebound_rsi_change_min,
        config.top_pullback_rsi_limit,
    )
    if (
        config.rsi_short_term_range <= 0
        or config.rsi_long_term_range <= 0
        or config.ma_short_term_range <= 0
        or config.macd_fast_period <= 0
        or config.macd_slow_period <= 0
        or config.macd_signal_period <= 0
        or config.macd_history_days <= 0
        or config.macd_confirmation_days <= 0
        or config.macd_opposite_signal_cooldown_days < 0
        or config.volume_chip_ma_days <= 0
        or config.volume_chip_low_days <= 0
        or config.volume_chip_low_mild_days < config.volume_chip_low_days
        or not math.isfinite(config.volume_chip_surge_ratio)
        or config.volume_chip_surge_ratio <= 0
        or not math.isfinite(config.volume_chip_volume_mild_ratio)
        or config.volume_chip_volume_mild_ratio <= 0
        or config.volume_chip_volume_mild_ratio >= config.volume_chip_surge_ratio
        or not all(
            math.isfinite(score) and score >= 0
            for score in (
                config.volume_chip_volume_high_score,
                config.volume_chip_volume_mild_score,
                config.volume_chip_low_high_score,
                config.volume_chip_low_mild_score,
                config.volume_chip_reversal_score,
                config.volume_chip_buy_score_threshold,
            )
        )
        or config.volume_chip_buy_score_threshold
        > (
            config.volume_chip_volume_high_score
            + config.volume_chip_low_high_score
            + config.volume_chip_reversal_score
        )
        or config.macd_fast_period >= config.macd_slow_period
        or not math.isfinite(config.drawdown_refill_trigger_ratio)
        or not 0 < config.drawdown_refill_trigger_ratio <= 1
        or not all(math.isfinite(value) for value in tracker_thresholds)
        or not 0 <= config.bottom_rebound_rsi_limit <= 100
        or not 0 <= config.bottom_rebound_vip_rsi_limit <= 100
        or not 0 <= config.top_pullback_rsi_limit <= 100
    ):
        raise ValueError(
            "技術指標週期及計算回溯天數須為正整數，"
            "成交量放大倍數須為正數，且 MACD 快線週期須小於慢線週期；"
            "拉回比例須介於 0（不含）與 1；"
            "RSI 門檻須介於 0 與 100；策略變化門檻須為有限數值。"
        )


def _build_stock_analysis_series(
    long_rsi_data: pd.Series,
    short_bias_data: pd.Series,
    close_prices_data: pd.Series,
    is_vip: bool = False,
    config: AnalysisConfig | None = None,
    enabled_trackers: list[str] | None = None,
    macd_dif_data: pd.Series | None = None,
    macd_signal_data: pd.Series | None = None,
    macd_histogram_data: pd.Series | None = None,
    open_prices_data: pd.Series | None = None,
    high_prices_data: pd.Series | None = None,
    low_prices_data: pd.Series | None = None,
    volume_data: pd.Series | None = None,
    volume_moving_average_data: pd.Series | None = None,
) -> list[pd.Series]:
    """Build the analysis rows for one stock."""
    config = config or AnalysisConfig()
    _validate_analysis_config(config)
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
    bottom_rebound_tracker.long_rsi_restriction = (
        config.bottom_rebound_vip_rsi_limit
        if is_vip
        else config.bottom_rebound_rsi_limit
    )
    bottom_rebound_tracker.bias_diff_restriction = (
        config.bottom_rebound_bias_change_min
    )
    bottom_rebound_tracker.close_diff_restriction = (
        config.bottom_rebound_price_change_min
    )
    bottom_rebound_tracker.rsi_diff_restriction = (
        config.bottom_rebound_rsi_change_min
    )
    top_pullback_tracker = TopPullback()
    top_pullback_tracker.long_rsi_restriction = config.top_pullback_rsi_limit
    macd_data = (
        macd_dif_data,
        macd_signal_data,
        macd_histogram_data,
    )
    if any(data is not None for data in macd_data) and not all(
        data is not None for data in macd_data
    ):
        raise ValueError("MACD 分析資料必須同時提供 DIF、Signal 與 Histogram。")
    macd_tracker = MACDTracker(
        config.macd_confirmation_days,
        config.macd_opposite_signal_cooldown_days,
    )
    volume_chip_tracker = VolumeChipOscillationTracker(
        config.volume_chip_low_days,
        config.volume_chip_surge_ratio,
        config.volume_chip_low_mild_days,
        config.volume_chip_volume_mild_ratio,
        config.volume_chip_volume_high_score,
        config.volume_chip_volume_mild_score,
        config.volume_chip_low_high_score,
        config.volume_chip_low_mild_score,
        config.volume_chip_reversal_score,
        config.volume_chip_buy_score_threshold,
    )
    volume_chip_data = (
        open_prices_data,
        high_prices_data,
        low_prices_data,
        volume_data,
        volume_moving_average_data,
    )
    if any(data is not None for data in volume_chip_data) and not all(
        data is not None for data in volume_chip_data
    ):
        raise ValueError(
            "成交量與籌碼震盪分析資料必須同時提供 Open、High、Low、Volume 與 Volume MA。"
        )
    trackers_by_name = {
        tracker.NAME: tracker
        for tracker in (
            drawdown_refill_tracker,
            bottom_rebound_tracker,
            top_pullback_tracker,
            macd_tracker,
            volume_chip_tracker,
        )
    }
    selected_names = (
        [
            DrawdownRefill.NAME,
            BottomRebound.NAME,
            TopPullback.NAME,
            *(
                [MACDTracker.NAME]
                if all(data is not None for data in macd_data)
                else []
            ),
            *(
                [VolumeChipOscillationTracker.NAME]
                if all(data is not None for data in volume_chip_data)
                else []
            ),
        ]
        if enabled_trackers is None
        else enabled_trackers
    )
    unknown_trackers = set(selected_names).difference(trackers_by_name)
    if unknown_trackers:
        raise ValueError(
            "未知的買賣策略：" + "、".join(sorted(unknown_trackers))
        )
    if len(selected_names) != len(set(selected_names)):
        raise ValueError("買賣策略清單不可包含重複項目。")
    if MACDTracker.NAME in selected_names and not all(
        data is not None for data in macd_data
    ):
        raise ValueError("啟用 MACD 策略時必須提供 DIF、Signal 與 Histogram。")
    if (
        VolumeChipOscillationTracker.NAME in selected_names
        and not all(data is not None for data in volume_chip_data)
    ):
        raise ValueError(
            "啟用成交量與籌碼震盪策略時必須提供 Open、High、Low、Volume 與 Volume MA。"
        )
    active_trackers = [trackers_by_name[name] for name in selected_names]
    has_drawdown_refill = drawdown_refill_tracker.NAME in selected_names
    has_bottom_rebound = bottom_rebound_tracker.NAME in selected_names
    drawdown_refill_tracker.diff_ratio = config.drawdown_refill_trigger_ratio
    evaluation_vote = EvaluationVote().register(active_trackers)

    result_dicts = {
        "Evaluation": {},
        "Close": {},
        **{
            name: {}
            for name in (
                bottom_rebound_tracker.NAME,
                drawdown_refill_tracker.NAME,
                top_pullback_tracker.NAME,
                macd_tracker.NAME,
                volume_chip_tracker.NAME,
            )
            if name in selected_names
        },
    }

    for column in data_cols:
        for tracker in active_trackers:
            if tracker is drawdown_refill_tracker:
                drawdown_refill_tracker.close_prices_data = close_prices_data[column]
                if (
                    not has_bottom_rebound
                    and drawdown_refill_tracker.previous_buy_prices is None
                ):
                    drawdown_refill_tracker.previous_buy_prices = close_prices_data[
                        column
                    ]
            elif tracker is bottom_rebound_tracker:
                bottom_rebound_tracker.update(
                    long_rsi_data[column],
                    short_bias_data[column],
                    close_prices_data[column],
                    long_rsi_data[column],
                )
            elif tracker is top_pullback_tracker:
                top_pullback_tracker.update(
                    long_rsi_data[column],
                    short_bias_data[column],
                )
            elif tracker is macd_tracker:
                assert (
                    macd_dif_data is not None
                    and macd_signal_data is not None
                    and macd_histogram_data is not None
                )
                macd_tracker.update(
                    float(macd_dif_data[column]),
                    float(macd_signal_data[column]),
                    float(macd_histogram_data[column]),
                    float(close_prices_data[column]),
                )
            elif tracker is volume_chip_tracker:
                assert (
                    open_prices_data is not None
                    and high_prices_data is not None
                    and low_prices_data is not None
                    and volume_data is not None
                    and volume_moving_average_data is not None
                )
                volume_chip_tracker.update(
                    float(open_prices_data[column]),
                    float(high_prices_data[column]),
                    float(low_prices_data[column]),
                    float(close_prices_data[column]),
                    float(volume_data[column]),
                    float(volume_moving_average_data[column]),
                )

        evaluation = evaluation_vote.evaluate()
        if (
            MACDTracker.NAME in selected_names
            and macd_tracker.evaluate() is Vote.SELL
        ):
            evaluation = Vote.SELL
        result_dicts["Evaluation"][column] = evaluation.value
        result_dicts["Close"][column] = close_prices_data[column]
        for tracker in active_trackers:
            result_dicts[tracker.NAME][column] = tracker.evaluate().value

        if has_drawdown_refill and evaluation == Vote.BUY:
            drawdown_refill_tracker.previous_buy_prices = close_prices_data[column]

    return [
        pd.Series(values, name=(code, name, description))
        for description, values in result_dicts.items()
    ]


def _rows_by_stock_code(
    frame: pd.DataFrame,
    label: str,
    expected_codes: set[str] | None = None,
    expected_dates: set[object] | None = None,
) -> tuple[dict[str, pd.Series], set[object]]:
    """Index one analysis input by stock code and validate its shape."""
    required_columns = {"code", "name"}
    missing_columns = required_columns.difference(frame.columns)
    if missing_columns:
        raise ValueError(
            f"{label} 缺少必要欄位：" + "、".join(sorted(missing_columns))
        )

    date_columns = set(frame.columns).difference(required_columns)
    if not date_columns:
        raise ValueError(f"{label} 沒有任何日期資料欄位。")
    if expected_dates is not None and date_columns != expected_dates:
        raise ValueError(f"{label} 的日期欄位與其他分析資料不一致。")

    rows: dict[str, pd.Series] = {}
    for _, row in frame.iterrows():
        code = _format_stock_code(row["code"])
        if code in rows:
            raise ValueError(f"{label} 包含重複股票代號：{code}。")
        rows[code] = row

    if expected_codes is not None and rows.keys() != expected_codes:
        missing = expected_codes.difference(rows)
        unexpected = rows.keys() - expected_codes
        details = []
        if missing:
            details.append("缺少 " + "、".join(sorted(missing)))
        if unexpected:
            details.append("多出 " + "、".join(sorted(unexpected)))
        raise ValueError(f"{label} 股票代號不一致（{'；'.join(details)}）。")

    return rows, date_columns


def _align_close_prices_to_analysis_dates(
    close_prices: pd.DataFrame,
    analysis_dates: list[object],
) -> pd.DataFrame:
    """Keep only close-price dates present in the technical analysis report."""
    return _align_market_data_to_analysis_dates(
        close_prices, "收盤價", analysis_dates
    )


def _align_market_data_to_analysis_dates(
    market_data: pd.DataFrame,
    label: str,
    analysis_dates: list[object],
) -> pd.DataFrame:
    """Keep only market-data dates present in the technical analysis report."""
    required_columns = {"code", "name"}
    missing_columns = required_columns.difference(market_data.columns)
    if missing_columns:
        raise ValueError(
            f"{label}缺少必要欄位：" + "、".join(sorted(missing_columns))
        )

    missing_dates = [
        date_column
        for date_column in analysis_dates
        if date_column not in market_data.columns
    ]
    if missing_dates:
        raise ValueError(
            f"{label}缺少分析期間日期欄位："
            + "、".join(str(date_column) for date_column in missing_dates)
        )

    return market_data.loc[:, ["code", "name", *analysis_dates]]


def run_analyze(
    date: str,
    df_long_rsi: pd.DataFrame,
    df_short_bias: pd.DataFrame,
    df_close_prices: pd.DataFrame,
    df_vip: pd.DataFrame | None = None,
    config: AnalysisConfig | None = None,
    enabled_trackers: list[str] | None = None,
    df_macd_dif: pd.DataFrame | None = None,
    df_macd_signal: pd.DataFrame | None = None,
    df_macd_histogram: pd.DataFrame | None = None,
    df_open_prices: pd.DataFrame | None = None,
    df_high_prices: pd.DataFrame | None = None,
    df_low_prices: pd.DataFrame | None = None,
    df_volume: pd.DataFrame | None = None,
    df_volume_moving_average: pd.DataFrame | None = None,
) -> None:
    """Evaluate selected trackers and write analysis and signal reports."""
    date_obj = datetime.datetime.strptime(date, "%Y-%m-%d").date()
    config = config or AnalysisConfig()
    _validate_analysis_config(config)
    long_rsi_rows, date_columns = _rows_by_stock_code(
        df_long_rsi, "長期 RSI"
    )
    short_bias_rows, _ = _rows_by_stock_code(
        df_short_bias,
        "短期 BIAS",
        expected_codes=set(long_rsi_rows),
        expected_dates=date_columns,
    )
    close_price_rows, _ = _rows_by_stock_code(
        df_close_prices,
        "收盤價",
        expected_codes=set(long_rsi_rows),
        expected_dates=date_columns,
    )
    volume_chip_frames = (
        df_open_prices,
        df_high_prices,
        df_low_prices,
        df_volume,
        df_volume_moving_average,
    )
    if any(frame is not None for frame in volume_chip_frames) and not all(
        frame is not None for frame in volume_chip_frames
    ):
        raise ValueError(
            "成交量與籌碼震盪分析資料必須同時提供 Open、High、Low、Volume 與 Volume MA。"
        )
    if (
        VolumeChipOscillationTracker.NAME in (enabled_trackers or [])
        and not all(frame is not None for frame in volume_chip_frames)
    ):
        raise ValueError(
            "啟用成交量與籌碼震盪策略時必須提供 Open、High、Low、Volume 與 Volume MA。"
        )
    volume_chip_rows: tuple[dict[str, pd.Series], ...] | None = None
    if all(frame is not None for frame in volume_chip_frames):
        labels = (
            "開盤價",
            "最高價",
            "最低價",
            "成交量",
            "成交量均線",
        )
        volume_chip_rows = tuple(
            _rows_by_stock_code(
                frame,
                label,
                expected_codes=set(long_rsi_rows),
                expected_dates=date_columns,
            )[0]
            for frame, label in zip(volume_chip_frames, labels)
            if frame is not None
        )
    macd_frames = (df_macd_dif, df_macd_signal, df_macd_histogram)
    if any(frame is not None for frame in macd_frames) and not all(
        frame is not None for frame in macd_frames
    ):
        raise ValueError("MACD 分析資料必須同時提供 DIF、Signal 與 Histogram。")
    if MACDTracker.NAME in (enabled_trackers or []) and not all(
        frame is not None for frame in macd_frames
    ):
        raise ValueError("啟用 MACD 策略時必須提供 DIF、Signal 與 Histogram。")
    macd_rows: tuple[
        dict[str, pd.Series],
        dict[str, pd.Series],
        dict[str, pd.Series],
    ] | None = None
    if (
        df_macd_dif is not None
        and df_macd_signal is not None
        and df_macd_histogram is not None
    ):
        macd_rows = (
            _rows_by_stock_code(
                df_macd_dif,
                "MACD DIF",
                expected_codes=set(long_rsi_rows),
                expected_dates=date_columns,
            )[0],
            _rows_by_stock_code(
                df_macd_signal,
                "MACD Signal",
                expected_codes=set(long_rsi_rows),
                expected_dates=date_columns,
            )[0],
            _rows_by_stock_code(
                df_macd_histogram,
                "MACD Histogram",
                expected_codes=set(long_rsi_rows),
                expected_dates=date_columns,
            )[0],
        )
    if df_vip is not None:
        if "code" not in df_vip.columns:
            raise ValueError("VIP 股票清單缺少 code 欄位。")
        vip_codes = {
            _format_stock_code(code)
            for code in df_vip["code"].dropna()
        }
    else:
        vip_codes = set()

    series_results: list[pd.Series] = []
    logger.info(
        "開始逐日評估 %s 檔股票的買賣訊號；VIP 條件=%s",
        len(long_rsi_rows),
        "套用於清單內股票" if df_vip is not None else "未使用",
    )

    for code, long_rsi_data in long_rsi_rows.items():
        short_bias_data = short_bias_rows[code]
        close_prices_data = close_price_rows[code]
        series_results.extend(
            _build_stock_analysis_series(
                long_rsi_data,
                short_bias_data,
                close_prices_data,
                is_vip=code in vip_codes,
                config=config,
                enabled_trackers=enabled_trackers,
                macd_dif_data=macd_rows[0][code] if macd_rows else None,
                macd_signal_data=macd_rows[1][code] if macd_rows else None,
                macd_histogram_data=macd_rows[2][code] if macd_rows else None,
                open_prices_data=(
                    volume_chip_rows[0][code] if volume_chip_rows else None
                ),
                high_prices_data=(
                    volume_chip_rows[1][code] if volume_chip_rows else None
                ),
                low_prices_data=(
                    volume_chip_rows[2][code] if volume_chip_rows else None
                ),
                volume_data=(
                    volume_chip_rows[3][code] if volume_chip_rows else None
                ),
                volume_moving_average_data=(
                    volume_chip_rows[4][code] if volume_chip_rows else None
                ),
            )
        )

    df_analyze_result = pd.DataFrame(series_results)
    df_analyze_result.index.names = ["Code", "Name", "Description"]

    filename = f"{date_obj}{ANALYZE_RESULT_FILENAME_SUFFIX}"
    with pd.ExcelWriter(filename, engine="openpyxl") as writer:
        df_analyze_result.to_excel(
            writer, sheet_name=SHEET_ANALYZE_RESULT, index=True
        )

    logger.info(f"Saved technical analysis report to {filename}")
    chart_filename = f"{date_obj}{SIGNAL_CHARTS_FILENAME_SUFFIX}"
    generate_signal_html_report(df_analyze_result, chart_filename)
    logger.info("Saved buy/sell signal charts to %s", chart_filename)


def generate_signal_html_report(
    analyze_results: pd.DataFrame,
    output_file: str | Path,
) -> Path:
    """Write a dependency-free HTML report with close-price signal markers."""
    required_index_names = {"Code", "Name", "Description"}
    if not required_index_names.issubset(analyze_results.index.names):
        raise ValueError("分析結果索引必須包含 Code、Name 與 Description。")

    date_columns: list[tuple[datetime.date, str]] = []
    for column in analyze_results.columns:
        parsed_date = DateCalculator.parse_date(str(column))
        if parsed_date is not None:
            date_columns.append((parsed_date, column))
    date_columns.sort(key=lambda item: item[0])
    if not date_columns:
        raise ValueError("分析結果中找不到有效的日期欄位。")

    report = analyze_results.reset_index()
    pages: list[str] = []
    stock_groups = report.groupby(["Code", "Name"], sort=False, dropna=True)
    for (code, name), stock_rows in stock_groups:
        evaluations = stock_rows.loc[
            stock_rows["Description"].eq("Evaluation")
        ]
        closes = stock_rows.loc[stock_rows["Description"].eq("Close")]
        if evaluations.empty or closes.empty:
            raise ValueError(f"股票 {code} 缺少 Evaluation 或 Close 資料列。")
        evaluation = evaluations.iloc[0]
        close = closes.iloc[0]
        prices: list[tuple[datetime.date, float]] = []
        markers: list[tuple[datetime.date, float, str]] = []
        for event_date, column in date_columns:
            price = pd.to_numeric(close[column], errors="coerce")
            if pd.notna(price) and math.isfinite(float(price)):
                prices.append((event_date, float(price)))
                signal = str(evaluation[column]).strip().lower()
                if signal in {"buy", "sell"}:
                    markers.append((event_date, float(price), signal))
        if not markers:
            continue
        if not prices:
            raise ValueError(f"股票 {code} 有買賣訊號，但沒有可繪製的收盤價。")

        left, right, top, bottom = 92, 736, 24, 260
        price_values = [price for _, price in prices]
        low, high = min(price_values), max(price_values)
        span = high - low or max(abs(high) * 0.05, 1)
        low -= span * 0.08
        high += span * 0.08
        last_index = max(len(date_columns) - 1, 1)
        y_axis_ticks = [
            low + (high - low) * index / 4
            for index in range(5)
        ]

        def format_price(value: float) -> str:
            return f"{value:,.2f}".rstrip("0").rstrip(".")

        y_axis = []
        for tick in y_axis_ticks:
            y = bottom - (bottom - top) * (tick - low) / (high - low)
            y_axis.append(
                f'<line x1="{left}" y1="{y:.1f}" x2="{right}" '
                f'y2="{y:.1f}" stroke="#e3e7ed"/>'
                f'<text class="y-axis-label" x="{left - 8}" y="{y + 4:.1f}" '
                f'text-anchor="end" fill="#586174" font-size="11">'
                f"{format_price(tick)}</text>"
            )

        def point(index: int, price: float) -> tuple[float, float]:
            x = left + (right - left) * index / last_index
            y = bottom - (bottom - top) * (price - low) / (high - low)
            return x, y

        date_positions = {
            event_date: index
            for index, (event_date, _) in enumerate(date_columns)
        }
        polyline = " ".join(
            f"{point(date_positions[event_date], price)[0]:.1f},"
            f"{point(date_positions[event_date], price)[1]:.1f}"
            for event_date, price in prices
        )
        signal_markers = []
        for event_date, price, signal in markers:
            x, y = point(date_positions[event_date], price)
            color = "#16803c" if signal == "buy" else "#c0392b"
            label = "BUY" if signal == "buy" else "SELL"
            signal_markers.append(
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6" '
                f'fill="{color}" stroke="white" stroke-width="2"/>'
                f'<text x="{x:.1f}" y="{y - 12:.1f}" text-anchor="middle" '
                f'fill="{color}" font-size="11" font-weight="bold">{label}</text>'
            )
        title = html.escape(
            f"{_format_stock_code(code)} | {name}", quote=True
        )
        first_label = date_columns[0][0].isoformat()
        last_label = date_columns[-1][0].isoformat()
        pages.append(
            f"<section><h2>{title}</h2>"
            f'<svg viewBox="0 0 800 300" role="img" '
            f'aria-label="{title} 收盤價及買賣訊號">'
            f'{"".join(y_axis)}'
            f'<line x1="{left}" y1="{top}" x2="{left}" y2="{bottom}" '
            'stroke="#ccd2da"/>'
            f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" '
            'stroke="#ccd2da"/>'
            f'<polyline points="{polyline}" fill="none" stroke="#496a9c" '
            'stroke-width="2.5" stroke-linejoin="round"/>'
            f'{"".join(signal_markers)}'
            f'<text x="64" y="286" fill="#586174" font-size="11">'
            f"{first_label}</text>"
            f'<text x="736" y="286" text-anchor="end" fill="#586174" '
            f'font-size="11">{last_label}</text></svg></section>'
        )

    content = "".join(pages) or "<p>此分析結果沒有買入或賣出訊號。</p>"
    document = (
        "<!doctype html><html lang=\"zh-Hant\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<title>買賣訊號圖表</title><style>"
        "body{font:15px system-ui,sans-serif;color:#202733;max-width:1000px;"
        "margin:24px auto;padding:0 16px;background:#f5f7fa}"
        "section{background:#fff;border:1px solid #dce1e8;border-radius:8px;"
        "margin:16px 0;padding:12px 18px}h1{font-size:24px}h2{font-size:18px}"
        "svg{display:block;width:100%;height:auto}"
        "</style></head><body><h1>買賣訊號圖表</h1>"
        "<p>綠色 BUY 與紅色 SELL 標記代表訊號發生日收盤價。</p>"
        f"{content}</body></html>"
    )
    path = Path(output_file)
    path.write_text(document, encoding="utf-8")
    return path


def summarize_analyze_report(
    analyze_data_file: str | Path,
) -> list[TradeSummary]:
    """Pair BUY entries with SELL exits and mark any open long at latest close.

    Holding sessions count valid close-price observations inclusively from entry
    through exit or mark date. Returns are gross and exclude fees and taxes.
    """
    report = pd.read_excel(
        analyze_data_file, sheet_name=SHEET_ANALYZE_RESULT
    )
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
        parsed_date = DateCalculator.parse_date(str(column))
        if parsed_date is not None:
            date_columns.append((parsed_date, column))
    if not date_columns:
        raise ValueError("分析報表中找不到有效的日期欄位。")
    date_columns.sort(key=lambda item: item[0])
    if len({event_date for event_date, _ in date_columns}) != len(date_columns):
        raise ValueError("分析報表包含重複的日期欄位，無法配對交易。")

    report = report.copy()
    report[["Code", "Name"]] = report[["Code", "Name"]].ffill()
    report = report.dropna(subset=["Code", "Name", "Description"])
    summaries: list[TradeSummary] = []

    for (code, name), stock_rows in report.groupby(
        ["Code", "Name"], sort=False, dropna=True
    ):
        evaluations = stock_rows.loc[
            stock_rows["Description"].eq("Evaluation")
        ]
        closes = stock_rows.loc[stock_rows["Description"].eq("Close")]
        if evaluations.empty or closes.empty:
            raise ValueError(f"股票 {code} 缺少 Evaluation 或 Close 資料列。")

        evaluation = evaluations.iloc[0]
        close = closes.iloc[0]
        prices_by_column: dict[str, float] = {}
        for _, column in date_columns:
            value = pd.to_numeric(close[column], errors="coerce")
            if (
                pd.notna(value)
                and math.isfinite(float(value))
                and float(value) > 0
            ):
                prices_by_column[column] = float(value)

        trading_dates = [
            (event_date, column)
            for event_date, column in date_columns
            if event_date.weekday() < 5 and column in prices_by_column
        ]
        latest_observation = next(
            (
                (event_date, column, prices_by_column[column])
                for event_date, column in reversed(trading_dates)
            ),
            None,
        )
        if latest_observation is None:
            has_signals = any(
                str(evaluation[column]).strip().lower() in {"buy", "sell"}
                for _, column in date_columns
            )
            if has_signals:
                raise ValueError(
                    f"股票 {code} 有買賣訊號，但沒有有效收盤價可計算績效。"
                )
            continue

        def add_trade(
            entry_date: datetime.date,
            entry_price: float,
            end_date: datetime.date,
            end_price: float,
            status: str,
        ) -> None:
            sessions = sum(
                1
                for session_date, _ in trading_dates
                if entry_date <= session_date <= end_date
            )
            if sessions == 0:
                raise ValueError(
                    f"股票 {code} 的交易區間沒有有效收盤價資料。"
                )
            summaries.append(
                TradeSummary(
                    code=_format_stock_code(code),
                    name=str(name),
                    status=status,
                    entry_date=entry_date.isoformat(),
                    entry_price=entry_price,
                    end_date=end_date.isoformat(),
                    end_price=end_price,
                    return_percent=(end_price / entry_price - 1) * 100,
                    holding_sessions=sessions,
                )
            )

        open_position: tuple[datetime.date, float] | None = None
        for event_date, column in date_columns:
            signal = str(evaluation[column]).strip().lower()
            if signal not in {"buy", "sell"}:
                continue
            if event_date.weekday() >= 5 or column not in prices_by_column:
                raise ValueError(
                    f"股票 {code} 在 {event_date.isoformat()} 有"
                    f"{'買入' if signal == 'buy' else '賣出'}訊號，"
                    "但沒有有效收盤價。"
                )
            price = prices_by_column[column]
            if signal == "buy":
                if open_position is None:
                    open_position = (event_date, price)
                continue
            if open_position is None:
                logger.warning(
                    "Ignoring unmatched SELL signal for stock %s on %s",
                    code,
                    event_date,
                )
                continue

            entry_date, entry_price = open_position
            add_trade(
                entry_date,
                entry_price,
                event_date,
                price,
                "已平倉",
            )
            open_position = None

        if open_position is not None:
            entry_date, entry_price = open_position
            end_date, _, end_price = latest_observation
            if end_date < entry_date:
                raise ValueError(
                    f"股票 {code} 的最新收盤價早於買入日期。"
                )
            add_trade(
                entry_date,
                entry_price,
                end_date,
                end_price,
                "持倉中",
            )

    return summaries


def summarize_analyze_signals(
    analyze_data_file: str | Path,
) -> list[TradeSignal]:
    """Return each stock's latest consecutive run of BUY or SELL signals."""
    report = pd.read_excel(
        analyze_data_file, sheet_name=SHEET_ANALYZE_RESULT
    )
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
        parsed_date = DateCalculator.parse_date(str(column))
        if parsed_date is not None:
            date_columns.append((parsed_date, column))
    if not date_columns:
        raise ValueError("分析報表中找不到有效的日期欄位。")
    date_columns.sort(key=lambda item: item[0])
    if len({event_date for event_date, _ in date_columns}) != len(date_columns):
        raise ValueError("分析報表包含重複的日期欄位，無法整理訊號。")

    report = report.copy()
    report[["Code", "Name"]] = report[["Code", "Name"]].ffill()
    report = report.dropna(subset=["Code", "Name", "Description"])
    signals: list[TradeSignal] = []

    for (code, name), stock_rows in report.groupby(
        ["Code", "Name"], sort=False, dropna=True
    ):
        evaluations = stock_rows.loc[
            stock_rows["Description"].eq("Evaluation")
        ]
        closes = stock_rows.loc[stock_rows["Description"].eq("Close")]
        if evaluations.empty or closes.empty:
            raise ValueError(f"股票 {code} 缺少 Evaluation 或 Close 資料列。")

        evaluation = evaluations.iloc[0]
        close = closes.iloc[0]
        prices_by_column: dict[str, float] = {}
        for event_date, column in date_columns:
            price = pd.to_numeric(close[column], errors="coerce")
            if (
                event_date.weekday() < 5
                and pd.notna(price)
                and math.isfinite(float(price))
                and float(price) > 0
            ):
                prices_by_column[column] = float(price)
        latest_close = next(
            (
                prices_by_column[column]
                for event_date, column in reversed(date_columns)
                if event_date.weekday() < 5 and column in prices_by_column
            ),
            None,
        )
        if latest_close is None:
            has_signals = any(
                str(evaluation[column]).strip().upper() in {"BUY", "SELL"}
                for _, column in date_columns
            )
            if has_signals:
                raise ValueError(
                    f"股票 {code} 有買賣訊號，但沒有有效收盤價可計算漲跌幅。"
                )
            continue

        stock_signals: list[TradeSignal] = []
        for event_date, column in date_columns:
            signal = str(evaluation[column]).strip().upper()
            if signal not in {"BUY", "SELL"}:
                continue
            price = prices_by_column.get(column)
            if event_date.weekday() >= 5 or price is None:
                raise ValueError(
                    f"股票 {code} 在 {event_date.isoformat()} 有"
                    f"{'買入' if signal == 'BUY' else '賣出'}訊號，"
                    "但沒有有效收盤價。"
                )
            stock_signals.append(
                TradeSignal(
                    code=_format_stock_code(code),
                    name=str(name),
                    signal=signal,
                    signal_date=event_date.isoformat(),
                    close_price=price,
                    change_percent=(latest_close - price) / latest_close * 100,
                )
            )

        if stock_signals:
            latest_signal = stock_signals[-1].signal
            for signal in reversed(stock_signals):
                if signal.signal != latest_signal:
                    break
                signals.append(signal)

    return signals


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

    # Collect each OHLCV series per stock, keyed by string stock code.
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
    open_series_map = retriever.get_open_series_map(kbars_dict)
    high_series_map = retriever.get_high_series_map(kbars_dict)
    low_series_map = retriever.get_low_series_map(kbars_dict)

    # Build DataFrames with stocks as rows (aligned to df_ranked) and dates as columns
    if len(close_series_map) == 0 or len(volume_series_map) == 0:
        logger.error("Empty close or volume series map; no data to build DataFrames.")
        return False

    stock_report_builder = StockDataReportBuilder()
    code_name_map = {
        str(row["code"]): row["name"] for _, row in df_codes.iterrows()
    }
    stock_report_builder.set_code_name_map(code_name_map)
    stock_report_builder.register_sheet(SHEET_FUNDAMENTALS, df_codes)
    stock_report_builder.register_sheet(SHEET_CLOSE_PRICES, close_series_map)
    stock_report_builder.register_sheet(SHEET_VOLUME, volume_series_map)
    stock_report_builder.register_sheet(SHEET_OPEN_PRICES, open_series_map)
    stock_report_builder.register_sheet(SHEET_HIGH_PRICES, high_series_map)
    stock_report_builder.register_sheet(SHEET_LOW_PRICES, low_series_map)
    stock_report_builder.build(date.strftime("%Y-%m-%d"))
    return True


def run_calculate(
    duration: int,
    date: str,
    df_fundamentals: pd.DataFrame,
    df_close_prices: pd.DataFrame,
    config: AnalysisConfig | None = None,
    df_volume: pd.DataFrame | None = None,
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
    config : AnalysisConfig, optional
        Indicator period settings. Defaults to AnalysisConfig values.
    """
    # Parse and validate inputs
    date_obj = datetime.datetime.strptime(date, "%Y-%m-%d").date()
    stock_count = len(df_close_prices["code"])
    if stock_count == 0:
        logger.warning("No stock data to analyze. Skipping calculation.")
        return
    
    analysis_config = config or AnalysisConfig()
    _validate_analysis_config(analysis_config)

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
    df_increase_rate = increase_rate_analyzer.build(analysis_config.increase_rate_duration)
    
    logger.info("匯出技術指標計算報表")
    builder = CalculationReportBuilder()
    builder.register_sheet(SHEET_FUNDAMENTALS, df_fundamentals)
    builder.register_sheet(SHEET_SHORT_TERM_RSI, df_short_rsi)
    builder.register_sheet(SHEET_LONG_TERM_RSI, df_long_rsi)
    # builder.register_sheet("RSI Crossovers", df_rsi_crossovers)
    # builder.register_sheet("Short MA", df_short_ma)
    # builder.register_sheet("Long MA", df_long_ma)
    # builder.register_sheet("MA Crossovers", df_ma_crossovers)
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
    # builder.register_sheet("Long Bias Ratios", df_long_bias)
    builder.register_sheet(SHEET_INCREASE_RATE, df_increase_rate)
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
            ranked.to_excel(
                writer, sheet_name=SHEET_FUNDAMENTALS, index=False
            )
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
        api = api_manager.login(Path(api_key), api_key_name)
        try:
            if not run_get_data(api, date, duration, codes):
                raise RuntimeError("沒有取得任何股票資料，因此未產生報表。")
        finally:
            api_manager.logout()

    def calculate_report(
        stock_data: str, duration: int, config: AnalysisConfig
    ) -> None:
        fundamentals = pd.read_excel(
            stock_data, sheet_name=SHEET_FUNDAMENTALS
        )
        close_prices = pd.read_excel(
            stock_data, sheet_name=SHEET_CLOSE_PRICES
        )
        volume = pd.read_excel(stock_data, sheet_name=SHEET_VOLUME)
        if close_prices.empty:
            raise ValueError("股票資料沒有任何股票，無法計算技術指標。")
        date_str = os.path.basename(stock_data).split("_")[0]
        run_calculate(
            duration,
            date_str,
            fundamentals,
            close_prices,
            config=config,
            df_volume=volume,
        )

    def analyze_stocks(
        calculate_report: str,
        stock_data: str,
        vip: str | None,
        config: AnalysisConfig,
        enabled_trackers: list[str],
    ) -> None:
        vip_data = (
            pd.read_excel(vip, sheet_name=SHEET_FUNDAMENTALS) if vip else None
        )
        close_prices = pd.read_excel(
            stock_data, sheet_name=SHEET_CLOSE_PRICES
        )
        long_rsi = pd.read_excel(
            calculate_report, sheet_name=SHEET_LONG_TERM_RSI
        )
        short_bias = pd.read_excel(
            calculate_report, sheet_name=SHEET_SHORT_BIAS_RATIOS
        )
        macd_data: dict[str, pd.DataFrame] = {}
        volume_chip_data: dict[str, pd.DataFrame] = {}
        if MACDTracker.NAME in enabled_trackers:
            macd_data = {
                "df_macd_dif": pd.read_excel(
                    calculate_report, sheet_name=SHEET_MACD_DIF
                ),
                "df_macd_signal": pd.read_excel(
                    calculate_report, sheet_name=SHEET_MACD_SIGNAL
                ),
                "df_macd_histogram": pd.read_excel(
                    calculate_report, sheet_name=SHEET_MACD_HISTOGRAM
                ),
            }
        if VolumeChipOscillationTracker.NAME in enabled_trackers:
            volume_chip_data = {
                "df_open_prices": pd.read_excel(
                    stock_data, sheet_name=SHEET_OPEN_PRICES
                ),
                "df_high_prices": pd.read_excel(
                    stock_data, sheet_name=SHEET_HIGH_PRICES
                ),
                "df_low_prices": pd.read_excel(
                    stock_data, sheet_name=SHEET_LOW_PRICES
                ),
                "df_volume": pd.read_excel(
                    stock_data, sheet_name=SHEET_VOLUME
                ),
                "df_volume_moving_average": pd.read_excel(
                    calculate_report,
                    sheet_name=SHEET_VOLUME_MOVING_AVERAGE,
                ),
            }
        analysis_dates = [
            column
            for column in long_rsi.columns
            if column not in {"code", "name"}
        ]
        close_prices = _align_close_prices_to_analysis_dates(
            close_prices, analysis_dates
        )
        for key in (
            "df_open_prices",
            "df_high_prices",
            "df_low_prices",
            "df_volume",
        ):
            if key in volume_chip_data:
                sheet_label = {
                    "df_open_prices": "開盤價",
                    "df_high_prices": "最高價",
                    "df_low_prices": "最低價",
                    "df_volume": "成交量",
                }[key]
                volume_chip_data[key] = _align_market_data_to_analysis_dates(
                    volume_chip_data[key], sheet_label, analysis_dates
                )
        date_str = os.path.basename(stock_data).split("_")[0]
        run_analyze(
            date_str,
            long_rsi,
            short_bias,
            close_prices,
            vip_data,
            config=config,
            enabled_trackers=enabled_trackers,
            **macd_data,
            **volume_chip_data,
        )

    def build_analysis_config(
        rsi_short_term_range: int | None = None,
        rsi_long_term_range: int | None = None,
        ma_short_term_range: int | None = None,
        drawdown_refill_trigger_ratio: float | None = None,
        bottom_rebound_rsi_limit: float | None = None,
        bottom_rebound_vip_rsi_limit: float | None = None,
        bottom_rebound_bias_change_min: float | None = None,
        bottom_rebound_price_change_min: float | None = None,
        bottom_rebound_rsi_change_min: float | None = None,
        top_pullback_rsi_limit: float | None = None,
        macd_fast_period: int | None = None,
        macd_slow_period: int | None = None,
        macd_signal_period: int | None = None,
        macd_history_days: int | None = None,
        macd_confirmation_days: int | None = None,
        macd_opposite_signal_cooldown_days: int | None = None,
        volume_chip_ma_days: int | None = None,
        volume_chip_low_days: int | None = None,
        volume_chip_surge_ratio: float | None = None,
        volume_chip_low_mild_days: int | None = None,
        volume_chip_volume_mild_ratio: float | None = None,
        volume_chip_volume_high_score: float | None = None,
        volume_chip_volume_mild_score: float | None = None,
        volume_chip_low_high_score: float | None = None,
        volume_chip_low_mild_score: float | None = None,
        volume_chip_reversal_score: float | None = None,
        volume_chip_buy_score_threshold: float | None = None,
    ) -> AnalysisConfig:
        defaults = AnalysisConfig()
        return AnalysisConfig(
            rsi_short_term_range=(
                defaults.rsi_short_term_range
                if rsi_short_term_range is None
                else rsi_short_term_range
            ),
            rsi_long_term_range=(
                defaults.rsi_long_term_range
                if rsi_long_term_range is None
                else rsi_long_term_range
            ),
            ma_short_term_range=(
                defaults.ma_short_term_range
                if ma_short_term_range is None
                else ma_short_term_range
            ),
            drawdown_refill_trigger_ratio=(
                defaults.drawdown_refill_trigger_ratio
                if drawdown_refill_trigger_ratio is None
                else drawdown_refill_trigger_ratio
            ),
            bottom_rebound_rsi_limit=(
                defaults.bottom_rebound_rsi_limit
                if bottom_rebound_rsi_limit is None
                else bottom_rebound_rsi_limit
            ),
            bottom_rebound_vip_rsi_limit=(
                defaults.bottom_rebound_vip_rsi_limit
                if bottom_rebound_vip_rsi_limit is None
                else bottom_rebound_vip_rsi_limit
            ),
            bottom_rebound_bias_change_min=(
                defaults.bottom_rebound_bias_change_min
                if bottom_rebound_bias_change_min is None
                else bottom_rebound_bias_change_min
            ),
            bottom_rebound_price_change_min=(
                defaults.bottom_rebound_price_change_min
                if bottom_rebound_price_change_min is None
                else bottom_rebound_price_change_min
            ),
            bottom_rebound_rsi_change_min=(
                defaults.bottom_rebound_rsi_change_min
                if bottom_rebound_rsi_change_min is None
                else bottom_rebound_rsi_change_min
            ),
            top_pullback_rsi_limit=(
                defaults.top_pullback_rsi_limit
                if top_pullback_rsi_limit is None
                else top_pullback_rsi_limit
            ),
            macd_fast_period=(
                defaults.macd_fast_period
                if macd_fast_period is None
                else macd_fast_period
            ),
            macd_slow_period=(
                defaults.macd_slow_period
                if macd_slow_period is None
                else macd_slow_period
            ),
            macd_signal_period=(
                defaults.macd_signal_period
                if macd_signal_period is None
                else macd_signal_period
            ),
            macd_history_days=(
                defaults.macd_history_days
                if macd_history_days is None
                else macd_history_days
            ),
            macd_confirmation_days=(
                defaults.macd_confirmation_days
                if macd_confirmation_days is None
                else macd_confirmation_days
            ),
            macd_opposite_signal_cooldown_days=(
                defaults.macd_opposite_signal_cooldown_days
                if macd_opposite_signal_cooldown_days is None
                else macd_opposite_signal_cooldown_days
            ),
            volume_chip_ma_days=(
                defaults.volume_chip_ma_days
                if volume_chip_ma_days is None
                else volume_chip_ma_days
            ),
            volume_chip_low_days=(
                defaults.volume_chip_low_days
                if volume_chip_low_days is None
                else volume_chip_low_days
            ),
            volume_chip_surge_ratio=(
                defaults.volume_chip_surge_ratio
                if volume_chip_surge_ratio is None
                else volume_chip_surge_ratio
            ),
            volume_chip_low_mild_days=(
                defaults.volume_chip_low_mild_days
                if volume_chip_low_mild_days is None
                else volume_chip_low_mild_days
            ),
            volume_chip_volume_mild_ratio=(
                defaults.volume_chip_volume_mild_ratio
                if volume_chip_volume_mild_ratio is None
                else volume_chip_volume_mild_ratio
            ),
            volume_chip_volume_high_score=(
                defaults.volume_chip_volume_high_score
                if volume_chip_volume_high_score is None
                else volume_chip_volume_high_score
            ),
            volume_chip_volume_mild_score=(
                defaults.volume_chip_volume_mild_score
                if volume_chip_volume_mild_score is None
                else volume_chip_volume_mild_score
            ),
            volume_chip_low_high_score=(
                defaults.volume_chip_low_high_score
                if volume_chip_low_high_score is None
                else volume_chip_low_high_score
            ),
            volume_chip_low_mild_score=(
                defaults.volume_chip_low_mild_score
                if volume_chip_low_mild_score is None
                else volume_chip_low_mild_score
            ),
            volume_chip_reversal_score=(
                defaults.volume_chip_reversal_score
                if volume_chip_reversal_score is None
                else volume_chip_reversal_score
            ),
            volume_chip_buy_score_threshold=(
                defaults.volume_chip_buy_score_threshold
                if volume_chip_buy_score_threshold is None
                else volume_chip_buy_score_threshold
            ),
        )

    def download_only(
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
        get_stock_data(from_list, date, data_duration, api_key, api_key_name)

    def calculate_only(
        date: str,
        calculate_duration: int,
        rsi_short_term_range: int,
        rsi_long_term_range: int,
        ma_short_term_range: int,
        macd_fast_period: int = AnalysisConfig().macd_fast_period,
        macd_slow_period: int = AnalysisConfig().macd_slow_period,
        macd_signal_period: int = AnalysisConfig().macd_signal_period,
        macd_history_days: int = AnalysisConfig().macd_history_days,
        volume_chip_ma_days: int = AnalysisConfig().volume_chip_ma_days,
    ) -> None:
        config = build_analysis_config(
            rsi_short_term_range=rsi_short_term_range,
            rsi_long_term_range=rsi_long_term_range,
            ma_short_term_range=ma_short_term_range,
            macd_fast_period=macd_fast_period,
            macd_slow_period=macd_slow_period,
            macd_signal_period=macd_signal_period,
            macd_history_days=macd_history_days,
            volume_chip_ma_days=volume_chip_ma_days,
        )
        logger.info("步驟 2/3：計算技術指標；歷史=%s 日", calculate_duration)
        calculate_report(
            f"{date}{STOCK_DATA_FILENAME_SUFFIX}", calculate_duration, config
        )

    def analyze_only(
        date: str,
        vip: str | None,
        drawdown_refill_trigger_ratio: float,
        bottom_rebound_rsi_limit: float,
        bottom_rebound_vip_rsi_limit: float,
        bottom_rebound_bias_change_min: float,
        bottom_rebound_price_change_min: float,
        bottom_rebound_rsi_change_min: float,
        top_pullback_rsi_limit: float,
        enabled_trackers: list[str],
        macd_confirmation_days: int = AnalysisConfig().macd_confirmation_days,
        macd_opposite_signal_cooldown_days: int = (
            AnalysisConfig().macd_opposite_signal_cooldown_days
        ),
        volume_chip_ma_days: int = AnalysisConfig().volume_chip_ma_days,
        volume_chip_low_days: int = AnalysisConfig().volume_chip_low_days,
        volume_chip_low_mild_days: int = (
            AnalysisConfig().volume_chip_low_mild_days
        ),
        volume_chip_surge_ratio: float = (
            AnalysisConfig().volume_chip_surge_ratio
        ),
        volume_chip_volume_mild_ratio: float = (
            AnalysisConfig().volume_chip_volume_mild_ratio
        ),
        volume_chip_volume_high_score: float = (
            AnalysisConfig().volume_chip_volume_high_score
        ),
        volume_chip_volume_mild_score: float = (
            AnalysisConfig().volume_chip_volume_mild_score
        ),
        volume_chip_low_high_score: float = (
            AnalysisConfig().volume_chip_low_high_score
        ),
        volume_chip_low_mild_score: float = (
            AnalysisConfig().volume_chip_low_mild_score
        ),
        volume_chip_reversal_score: float = (
            AnalysisConfig().volume_chip_reversal_score
        ),
        volume_chip_buy_score_threshold: float = (
            AnalysisConfig().volume_chip_buy_score_threshold
        ),
    ) -> None:
        config = build_analysis_config(
            drawdown_refill_trigger_ratio=drawdown_refill_trigger_ratio,
            bottom_rebound_rsi_limit=bottom_rebound_rsi_limit,
            bottom_rebound_vip_rsi_limit=bottom_rebound_vip_rsi_limit,
            bottom_rebound_bias_change_min=bottom_rebound_bias_change_min,
            bottom_rebound_price_change_min=bottom_rebound_price_change_min,
            bottom_rebound_rsi_change_min=bottom_rebound_rsi_change_min,
            top_pullback_rsi_limit=top_pullback_rsi_limit,
            macd_confirmation_days=macd_confirmation_days,
            macd_opposite_signal_cooldown_days=(
                macd_opposite_signal_cooldown_days
            ),
            volume_chip_ma_days=volume_chip_ma_days,
            volume_chip_low_days=volume_chip_low_days,
            volume_chip_low_mild_days=volume_chip_low_mild_days,
            volume_chip_surge_ratio=volume_chip_surge_ratio,
            volume_chip_volume_mild_ratio=volume_chip_volume_mild_ratio,
            volume_chip_volume_high_score=volume_chip_volume_high_score,
            volume_chip_volume_mild_score=volume_chip_volume_mild_score,
            volume_chip_low_high_score=volume_chip_low_high_score,
            volume_chip_low_mild_score=volume_chip_low_mild_score,
            volume_chip_reversal_score=volume_chip_reversal_score,
            volume_chip_buy_score_threshold=volume_chip_buy_score_threshold,
        )
        logger.info(
            "步驟 3/3：分析買賣訊號；VIP 清單=%s、啟用策略=%s",
            "已啟用" if vip else "未使用",
            "、".join(enabled_trackers) if enabled_trackers else "無",
        )
        analyze_stocks(
            f"{date}{CALCULATION_REPORT_FILENAME_SUFFIX}",
            f"{date}{STOCK_DATA_FILENAME_SUFFIX}",
            vip,
            config,
            enabled_trackers,
        )

    def prepare_orders(
        api_key: str,
        api_key_name: str,
        analyze_report: str,
        simulation: bool,
        ca_path: str | None = None,
        ca_password: str | None = None,
        person_id: str | None = None,
    ) -> OrderSetup:
        signals = summarize_analyze_signals(analyze_report)
        recommendations = build_order_recommendations(signals)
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
    ) -> "sj.Trade":
        return submit_stock_limit_order(
            session,
            account,
            recommendation,
            quantity,
            order_lot,
        )

    def logout_order_session(session: OrderSession) -> None:
        session.logout()

    def run_full_analysis(
        from_list: str,
        date: str,
        data_duration: int,
        calculate_duration: int,
        rsi_short_term_range: int,
        rsi_long_term_range: int,
        ma_short_term_range: int,
        drawdown_refill_trigger_ratio: float,
        enabled_trackers: list[str],
        vip: str | None,
        api_key: str,
        api_key_name: str,
        bottom_rebound_rsi_limit: float | None = None,
        bottom_rebound_vip_rsi_limit: float | None = None,
        bottom_rebound_bias_change_min: float | None = None,
        bottom_rebound_price_change_min: float | None = None,
        bottom_rebound_rsi_change_min: float | None = None,
        top_pullback_rsi_limit: float | None = None,
        macd_confirmation_days: int = AnalysisConfig().macd_confirmation_days,
        macd_fast_period: int = AnalysisConfig().macd_fast_period,
        macd_slow_period: int = AnalysisConfig().macd_slow_period,
        macd_signal_period: int = AnalysisConfig().macd_signal_period,
        macd_history_days: int = AnalysisConfig().macd_history_days,
        macd_opposite_signal_cooldown_days: int = (
            AnalysisConfig().macd_opposite_signal_cooldown_days
        ),
        volume_chip_ma_days: int = AnalysisConfig().volume_chip_ma_days,
        volume_chip_low_days: int = AnalysisConfig().volume_chip_low_days,
        volume_chip_low_mild_days: int = (
            AnalysisConfig().volume_chip_low_mild_days
        ),
        volume_chip_surge_ratio: float = (
            AnalysisConfig().volume_chip_surge_ratio
        ),
        volume_chip_volume_mild_ratio: float = (
            AnalysisConfig().volume_chip_volume_mild_ratio
        ),
        volume_chip_volume_high_score: float = (
            AnalysisConfig().volume_chip_volume_high_score
        ),
        volume_chip_volume_mild_score: float = (
            AnalysisConfig().volume_chip_volume_mild_score
        ),
        volume_chip_low_high_score: float = (
            AnalysisConfig().volume_chip_low_high_score
        ),
        volume_chip_low_mild_score: float = (
            AnalysisConfig().volume_chip_low_mild_score
        ),
        volume_chip_reversal_score: float = (
            AnalysisConfig().volume_chip_reversal_score
        ),
        volume_chip_buy_score_threshold: float = (
            AnalysisConfig().volume_chip_buy_score_threshold
        ),
    ) -> None:
        config = build_analysis_config(
            rsi_short_term_range=rsi_short_term_range,
            rsi_long_term_range=rsi_long_term_range,
            ma_short_term_range=ma_short_term_range,
            drawdown_refill_trigger_ratio=drawdown_refill_trigger_ratio,
            bottom_rebound_rsi_limit=bottom_rebound_rsi_limit,
            bottom_rebound_vip_rsi_limit=bottom_rebound_vip_rsi_limit,
            bottom_rebound_bias_change_min=bottom_rebound_bias_change_min,
            bottom_rebound_price_change_min=bottom_rebound_price_change_min,
            bottom_rebound_rsi_change_min=bottom_rebound_rsi_change_min,
            top_pullback_rsi_limit=top_pullback_rsi_limit,
            macd_confirmation_days=macd_confirmation_days,
            macd_opposite_signal_cooldown_days=(
                macd_opposite_signal_cooldown_days
            ),
            volume_chip_ma_days=volume_chip_ma_days,
            volume_chip_low_days=volume_chip_low_days,
            volume_chip_low_mild_days=volume_chip_low_mild_days,
            volume_chip_surge_ratio=volume_chip_surge_ratio,
            volume_chip_volume_mild_ratio=volume_chip_volume_mild_ratio,
            volume_chip_volume_high_score=volume_chip_volume_high_score,
            volume_chip_volume_mild_score=volume_chip_volume_mild_score,
            volume_chip_low_high_score=volume_chip_low_high_score,
            volume_chip_low_mild_score=volume_chip_low_mild_score,
            volume_chip_reversal_score=volume_chip_reversal_score,
            volume_chip_buy_score_threshold=volume_chip_buy_score_threshold,
            macd_fast_period=macd_fast_period,
            macd_slow_period=macd_slow_period,
            macd_signal_period=macd_signal_period,
            macd_history_days=macd_history_days,
        )
        stock_data = f"{date}{STOCK_DATA_FILENAME_SUFFIX}"
        calculation_report = f"{date}{CALCULATION_REPORT_FILENAME_SUFFIX}"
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
        calculate_report(stock_data, calculate_duration, config)
        logger.info(
            "步驟 3/3：分析買賣訊號；VIP 清單=%s、啟用策略=%s",
            "已啟用" if vip else "未使用",
            "、".join(enabled_trackers) if enabled_trackers else "無",
        )
        analyze_stocks(
            calculation_report,
            stock_data,
            vip,
            config,
            enabled_trackers,
        )
        logger.info("%s 完整分析流程完成", date)

    launch_gui(
        {
            "fundamentals": generate_fundamentals_and_filter,
            "full_analysis": run_full_analysis,
            "download_data": download_only,
            "calculate": calculate_only,
            "analyze": analyze_only,
            "trade_history": summarize_analyze_signals,
            "order_setup": prepare_orders,
            "place_order": place_order,
            "logout_order_session": logout_order_session,
        },
        APP_VERSION,
    )


def main() -> None:
    """Open the desktop GUI."""
    configure_logging()
    _launch_gui()


if __name__ == "__main__":
    main()
