"""Per-stock strategy evaluation and the analysis-result report."""

import dataclasses
import datetime
import logging
import math
from collections.abc import Mapping, Sequence
from typing import cast

import pandas as pd

from src.analyze_result import (
    TARGET_PRICE_DESCRIPTION,
)
from src.backtest import (
    backtest_settings_sheet,
)
from src.constants import (
    ANALYSIS_REPORT_FILENAME_SUFFIX,
    ANALYZE_RESULT_FILENAME_SUFFIX,
    SHEET_ANALYZE_RESULT,
    SHEET_BACKTEST_SETTINGS,
    SHEET_SECTOR_FLOW,
    TARGET_PRICE_STRATEGIES,
)
from src.data_processor import normalize_stock_code
from src.models import AnalysisConfig
from src.sector_flow import SectorFlowReport, sector_flow_sheet
from src.signal_report import (
    generate_signal_html_report,
)
from src.suggestion_history import SuggestionTracking
from src.suggestions import TradeSuggestions, build_trade_suggestions
from src.tracker import (
    BottomRebound,
    DailyBar,
    DrawdownRefill,
    EvaluationVote,
    MACDTracker,
    TopPullback,
    Tracker,
    VolumeChipOscillationTracker,
    Vote,
)
from src.trade_report import build_report_sheets, stock_analyses_from_report
from src.us_market import UsMarketHistory, UsMarketMove

logger = logging.getLogger(__name__)


def validate_analysis_config(config: AnalysisConfig) -> None:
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
    if config.target_price_strategy not in TARGET_PRICE_STRATEGIES:
        raise ValueError(f"未知的目標價策略：{config.target_price_strategy}")
    if (
        config.target_price_atr_days <= 0
        or config.target_price_high_days <= 0
        or config.target_price_bollinger_days <= 0
        or not all(
            math.isfinite(value) and value > 0
            for value in (
                config.target_price_atr_multiple,
                config.target_price_bollinger_std,
            )
        )
    ):
        raise ValueError("目標價的天數須為正整數，倍數須為正數。")
    config.backtest  # noqa: B018 - building it validates the fill settings


# Inputs that are only provided together, with the error raised when a run
# provides some of them.
_INPUT_GROUPS: tuple[tuple[frozenset[str], str], ...] = (
    (
        frozenset({"macd_dif", "macd_signal", "macd_histogram"}),
        "MACD 分析資料必須同時提供 DIF、Signal 與 Histogram。",
    ),
    (
        frozenset({"open", "high", "low", "volume", "volume_ma"}),
        "成交量與籌碼震盪分析資料必須同時提供 Open、High、Low、Volume 與 Volume MA。",
    ),
)
_MISSING_INPUT_MESSAGES = {
    MACDTracker.NAME: "啟用 MACD 策略時必須提供 DIF、Signal 與 Histogram。",
    VolumeChipOscillationTracker.NAME: (
        "啟用成交量與籌碼震盪策略時必須提供 Open、High、Low、Volume 與 Volume MA。"
    ),
}
_BAR_FIELDS = frozenset(field.name for field in dataclasses.fields(DailyBar))
REQUIRED_INPUTS = frozenset({"long_rsi", "bias", "close"})
# Every strategy, in report-row order.
TRACKER_CLASSES: tuple[type[Tracker], ...] = (
    BottomRebound,
    DrawdownRefill,
    TopPullback,
    MACDTracker,
    VolumeChipOscillationTracker,
)


def build_trackers(
    config: AnalysisConfig, is_vip: bool, selected_names: Sequence[str]
) -> list[Tracker]:
    """The ``selected_names`` strategies configured from ``config``, in
    report-row order."""
    bottom_rebound = BottomRebound()
    bottom_rebound.set_vip(is_vip)
    bottom_rebound.long_rsi_restriction = (
        config.bottom_rebound_vip_rsi_limit
        if is_vip
        else config.bottom_rebound_rsi_limit
    )
    bottom_rebound.bias_diff_restriction = config.bottom_rebound_bias_change_min
    bottom_rebound.close_diff_restriction = config.bottom_rebound_price_change_min
    bottom_rebound.rsi_diff_restriction = config.bottom_rebound_rsi_change_min

    drawdown_refill = DrawdownRefill(
        seed_reference=BottomRebound.NAME not in selected_names
    )
    drawdown_refill.diff_ratio = config.drawdown_refill_trigger_ratio

    top_pullback = TopPullback()
    top_pullback.long_rsi_restriction = config.top_pullback_rsi_limit

    trackers: list[Tracker] = [
        bottom_rebound,
        drawdown_refill,
        top_pullback,
        MACDTracker(
            config.macd_confirmation_days,
            config.macd_opposite_signal_cooldown_days,
        ),
        VolumeChipOscillationTracker(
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
        ),
    ]
    return [tracker for tracker in trackers if tracker.NAME in selected_names]


def build_stock_analysis_series(
    inputs: Mapping[str, pd.Series],
    is_vip: bool = False,
    config: AnalysisConfig | None = None,
    enabled_trackers: list[str] | None = None,
) -> list[pd.Series]:
    """Build the analysis rows for one stock.

    ``inputs`` maps :class:`DailyBar` field names to the stock's row of that
    input (``code``, ``name`` and one value per date); ``long_rsi``, ``bias``
    and ``close`` are required. Bottom Rebound uses the day-over-day change
    of ``short_rsi`` and, without it, the long-term RSI change. Without
    ``enabled_trackers``, every strategy whose inputs are present runs.
    """
    config = config or AnalysisConfig()
    validate_analysis_config(config)
    unknown_inputs = inputs.keys() - _BAR_FIELDS
    if unknown_inputs:
        raise ValueError("未知的分析資料：" + "、".join(sorted(unknown_inputs)))
    missing_inputs = REQUIRED_INPUTS - inputs.keys()
    if missing_inputs:
        raise ValueError("缺少必要分析資料：" + "、".join(sorted(missing_inputs)))
    for group, message in _INPUT_GROUPS:
        if group & inputs.keys() and not group <= inputs.keys():
            raise ValueError(message)
    if "short_rsi" not in inputs:
        inputs = {**inputs, "short_rsi": inputs["long_rsi"]}

    selected_names = (
        [
            tracker.NAME
            for tracker in TRACKER_CLASSES
            if tracker.REQUIRED_FIELDS <= inputs.keys()
        ]
        if enabled_trackers is None
        else enabled_trackers
    )
    unknown_trackers = set(selected_names).difference(
        tracker.NAME for tracker in TRACKER_CLASSES
    )
    if unknown_trackers:
        raise ValueError(
            "未知的買賣策略：" + "、".join(sorted(unknown_trackers))
        )
    if len(selected_names) != len(set(selected_names)):
        raise ValueError("買賣策略清單不可包含重複項目。")
    active_trackers = build_trackers(config, is_vip, selected_names)
    for tracker in active_trackers:
        if not tracker.REQUIRED_FIELDS <= inputs.keys():
            raise ValueError(
                _MISSING_INPUT_MESSAGES.get(
                    tracker.NAME, f"啟用 {tracker.NAME} 策略時缺少必要分析資料。"
                )
            )
    evaluation_vote = EvaluationVote().register(active_trackers)

    close_row = inputs["close"]
    data_cols = [
        column for column in close_row.index if column not in ["code", "name"]
    ]
    result_dicts: dict[str, dict[object, object]] = {
        "Evaluation": {},
        "Close": {},
        **{tracker.NAME: {} for tracker in active_trackers},
    }
    # One float array per input; blanks and non-numbers become NaN.
    values_by_field = {
        field: pd.to_numeric(row[data_cols], errors="coerce").to_numpy(dtype=float)
        for field, row in inputs.items()
    }
    for index, column in enumerate(data_cols):
        bar = DailyBar(
            **{field: float(values[index]) for field, values in values_by_field.items()}
        )
        for tracker in active_trackers:
            tracker.update(bar)

        evaluation = evaluation_vote.evaluate()
        if any(
            tracker.SELL_OVERRIDES_VOTE and tracker.evaluate() is Vote.SELL
            for tracker in active_trackers
        ):
            evaluation = Vote.SELL
        result_dicts["Evaluation"][column] = evaluation.value
        result_dicts["Close"][column] = close_row[column]
        for tracker in active_trackers:
            result_dicts[tracker.NAME][column] = tracker.evaluate().value
            tracker.record_evaluation(evaluation, bar)

    code = inputs["long_rsi"]["code"]
    name = inputs["long_rsi"]["name"]
    return [
        pd.Series(values, name=(code, name, description))
        for description, values in result_dicts.items()
    ]


def _price_series(row: pd.Series, like: pd.Series, description: str) -> pd.Series:
    """``row``'s values on ``like``'s dates, named like ``like`` but with
    ``description``."""
    code, name, _ = cast(tuple[object, object, object], like.name)
    return pd.Series(
        {column: row[column] for column in like.index},
        name=(code, name, description),
    )


def _rows_by_stock_code(
    frame: pd.DataFrame,
    label: str,
    expected_codes: set[str] | None = None,
    expected_dates: set[object] | None = None,
) -> tuple[pd.DataFrame, set[object]]:
    """Index one analysis input by normalized stock code and validate its
    shape; each row keeps its ``code`` and ``name`` columns."""
    required_columns = {"code", "name"}
    missing_columns = required_columns.difference(frame.columns)
    if missing_columns:
        raise ValueError(
            f"{label} 缺少必要欄位：" + "、".join(sorted(missing_columns))
        )

    date_columns: set[object] = {
        column for column in frame.columns if column not in required_columns
    }
    if not date_columns:
        raise ValueError(f"{label} 沒有任何日期資料欄位。")
    if expected_dates is not None and date_columns != expected_dates:
        raise ValueError(f"{label} 的日期欄位與其他分析資料不一致。")

    codes = [
        normalize_stock_code(code) or str(code) for code in frame["code"].tolist()
    ]
    rows = frame.set_axis(pd.Index(codes), axis=0)
    duplicated = rows.index[rows.index.duplicated()]
    if len(duplicated):
        raise ValueError(f"{label} 包含重複股票代號：{duplicated[0]}。")

    row_codes = set(codes)
    if expected_codes is not None and row_codes != expected_codes:
        missing = expected_codes.difference(row_codes)
        unexpected = row_codes - expected_codes
        details = []
        if missing:
            details.append("缺少 " + "、".join(sorted(missing)))
        if unexpected:
            details.append("多出 " + "、".join(sorted(unexpected)))
        raise ValueError(f"{label} 股票代號不一致（{'；'.join(details)}）。")

    return rows, date_columns


def align_market_data_to_analysis_dates(
    market_data: pd.DataFrame,
    label: str,
    analysis_dates: Sequence[object],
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
    df_short_rsi: pd.DataFrame | None = None,
    us_market_moves: list[UsMarketMove] | None = None,
    us_market_history: UsMarketHistory | None = None,
    df_target_prices: pd.DataFrame | None = None,
    target_price_method: str | None = None,
    sector_flows: Sequence[SectorFlowReport] | None = None,
    suggestion_tracking: SuggestionTracking | None = None,
) -> TradeSuggestions:
    """Evaluate selected trackers, write analysis and signal reports, and
    return the trade suggestions shown in the report.

    ``us_market_moves`` is shown at the top of the HTML signal report and
    ``us_market_history`` next to every signal (see
    :func:`generate_signal_html_report`). ``df_target_prices`` adds a
    Target Price row after each stock's Close (and Open) row, and
    ``target_price_method`` describes how it was calculated. ``sector_flows``
    adds the industry fund-flow chart and sheet, and ``suggestion_tracking``
    how earlier suggestions turned out.
    """
    date_obj = datetime.datetime.strptime(date, "%Y-%m-%d").date()
    config = config or AnalysisConfig()
    validate_analysis_config(config)
    long_rsi_rows, date_columns = _rows_by_stock_code(
        df_long_rsi, "長期 RSI"
    )
    short_rsi_rows: pd.DataFrame | None = None
    if df_short_rsi is not None:
        short_rsi_rows, _ = _rows_by_stock_code(
            df_short_rsi,
            "短期 RSI",
            expected_codes=set(long_rsi_rows.index),
            expected_dates=date_columns,
        )
    elif BottomRebound.NAME in (enabled_trackers or [BottomRebound.NAME]):
        logger.warning(
            "未提供短期 RSI；Bottom Rebound 的 RSI 變化改用長期 RSI 計算。"
        )
    short_bias_rows, _ = _rows_by_stock_code(
        df_short_bias,
        "短期 BIAS",
        expected_codes=set(long_rsi_rows.index),
        expected_dates=date_columns,
    )
    close_price_rows, _ = _rows_by_stock_code(
        df_close_prices,
        "收盤價",
        expected_codes=set(long_rsi_rows.index),
        expected_dates=date_columns,
    )
    volume_chip_frames = (
        df_open_prices,
        df_high_prices,
        df_low_prices,
        df_volume,
        df_volume_moving_average,
    )
    # Open prices alone are fine: they only fill backtested trades.
    if any(frame is not None for frame in volume_chip_frames[1:]) and not all(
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
    open_price_rows: pd.DataFrame | None = None
    if df_open_prices is not None:
        open_price_rows, _ = _rows_by_stock_code(
            df_open_prices,
            "開盤價",
            expected_codes=set(long_rsi_rows.index),
            expected_dates=date_columns,
        )
    volume_chip_rows: tuple[pd.DataFrame, ...] | None = None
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
                expected_codes=set(long_rsi_rows.index),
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
    macd_rows: tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame] | None = None
    if (
        df_macd_dif is not None
        and df_macd_signal is not None
        and df_macd_histogram is not None
    ):
        macd_rows = (
            _rows_by_stock_code(
                df_macd_dif,
                "MACD DIF",
                expected_codes=set(long_rsi_rows.index),
                expected_dates=date_columns,
            )[0],
            _rows_by_stock_code(
                df_macd_signal,
                "MACD Signal",
                expected_codes=set(long_rsi_rows.index),
                expected_dates=date_columns,
            )[0],
            _rows_by_stock_code(
                df_macd_histogram,
                "MACD Histogram",
                expected_codes=set(long_rsi_rows.index),
                expected_dates=date_columns,
            )[0],
        )
    target_price_rows: pd.DataFrame | None = None
    if df_target_prices is not None:
        target_price_rows, _ = _rows_by_stock_code(
            df_target_prices,
            "目標價",
            expected_codes=set(long_rsi_rows.index),
            expected_dates=date_columns,
        )
    if df_vip is not None:
        if "code" not in df_vip.columns:
            raise ValueError("VIP 股票清單缺少 code 欄位。")
        vip_codes = {
            normalize_stock_code(code)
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

    rows_by_input: dict[str, pd.DataFrame] = {
        "long_rsi": long_rsi_rows,
        "bias": short_bias_rows,
        "close": close_price_rows,
    }
    if short_rsi_rows is not None:
        rows_by_input["short_rsi"] = short_rsi_rows
    if macd_rows is not None:
        rows_by_input.update(
            zip(("macd_dif", "macd_signal", "macd_histogram"), macd_rows)
        )
    if volume_chip_rows is not None:
        rows_by_input.update(
            zip(("open", "high", "low", "volume", "volume_ma"), volume_chip_rows)
        )
    for code in long_rsi_rows.index:
        stock_series = build_stock_analysis_series(
            {field: rows.loc[code] for field, rows in rows_by_input.items()},
            is_vip=code in vip_codes,
            config=config,
            enabled_trackers=enabled_trackers,
        )
        # After Evaluation and Close: Open (read by next-open fills), then
        # Target Price, each labelled like the Close row.
        price_rows: list[pd.Series] = []
        if open_price_rows is not None:
            price_rows.append(
                _price_series(open_price_rows.loc[code], stock_series[1], "Open")
            )
        if target_price_rows is not None:
            price_rows.append(
                pd.Series(
                    target_price_rows.loc[code].drop(["code", "name"]),
                    name=(
                        long_rsi_rows.loc[code, "code"],
                        long_rsi_rows.loc[code, "name"],
                        TARGET_PRICE_DESCRIPTION,
                    ),
                )
            )
        stock_series[2:2] = price_rows
        series_results.extend(stock_series)

    df_analyze_result = pd.DataFrame(series_results)
    df_analyze_result.index.names = ["Code", "Name", "Description"]

    # Signal details, trades and performance (the same data as the HTML
    # charts) are saved as extra sheets for Excel and the GUI.
    backtest = config.backtest
    report_sheets = build_report_sheets(
        stock_analyses_from_report(
            df_analyze_result.reset_index(), "產生報表", strict=False, backtest=backtest
        ),
        us_market_moves=us_market_moves,
        us_market_history=us_market_history,
    )
    filename = f"{date_obj}{ANALYZE_RESULT_FILENAME_SUFFIX}"
    with pd.ExcelWriter(filename, engine="openpyxl") as writer:
        df_analyze_result.to_excel(
            writer, sheet_name=SHEET_ANALYZE_RESULT, index=True
        )
        for sheet_name, sheet in report_sheets.items():
            sheet.to_excel(writer, sheet_name=sheet_name, index=False)
        backtest_settings_sheet(backtest).to_excel(
            writer, sheet_name=SHEET_BACKTEST_SETTINGS, index=False
        )
        if sector_flows:
            sector_flow_sheet(sector_flows).to_excel(
                writer, sheet_name=SHEET_SECTOR_FLOW, index=False
            )

    logger.info(f"Saved technical analysis report to {filename}")
    report_filename = f"{date_obj}{ANALYSIS_REPORT_FILENAME_SUFFIX}"
    # Read back from the workbook, like the GUI and the daily email.
    suggestions = build_trade_suggestions(filename)
    generate_signal_html_report(
        df_analyze_result,
        report_filename,
        us_market_moves=us_market_moves,
        us_market_history=us_market_history,
        target_price_method=target_price_method,
        backtest=backtest,
        sector_flows=sector_flows,
        suggestions=suggestions,
        suggestion_tracking=suggestion_tracking,
    )
    logger.info("Saved the analysis report to %s", report_filename)
    return suggestions
