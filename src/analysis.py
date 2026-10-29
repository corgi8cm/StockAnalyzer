"""Per-stock strategy evaluation and the analysis-result report."""

import datetime
import logging
import math
from collections.abc import Sequence
from typing import Any

import pandas as pd

from src.constants import (
    ANALYZE_RESULT_FILENAME_SUFFIX,
    SHEET_ANALYZE_RESULT,
    SIGNAL_CHARTS_FILENAME_SUFFIX,
)
from src.data_processor import normalize_stock_code
from src.models import AnalysisConfig
from src.signal_report import generate_signal_html_report
from src.tracker import (
    BottomRebound,
    DrawdownRefill,
    EvaluationVote,
    MACDTracker,
    TopPullback,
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


def build_stock_analysis_series(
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
    short_rsi_data: pd.Series | None = None,
) -> list[pd.Series]:
    """Build the analysis rows for one stock.

    Bottom Rebound compares the long-term RSI with its threshold and uses the
    day-over-day change of ``short_rsi_data``; without short-term RSI data it
    falls back to the long-term RSI change.
    """
    config = config or AnalysisConfig()
    rsi_change_data = (
        short_rsi_data if short_rsi_data is not None else long_rsi_data
    )
    validate_analysis_config(config)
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

    result_dicts: dict[str, dict[object, object]] = {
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
                # Seed the baseline with the first valid close; a missing first
                # session (suspension, new listing) must not pin it to NaN.
                if (
                    not has_bottom_rebound
                    and drawdown_refill_tracker.previous_buy_prices is None
                    and is_valid_price(close_prices_data[column])
                ):
                    drawdown_refill_tracker.previous_buy_prices = close_prices_data[
                        column
                    ]
            elif tracker is bottom_rebound_tracker:
                bottom_rebound_tracker.update(
                    long_rsi_data[column],
                    short_bias_data[column],
                    close_prices_data[column],
                    rsi_change_data[column],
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

        if (
            has_drawdown_refill
            and evaluation == Vote.BUY
            and is_valid_price(close_prices_data[column])
        ):
            drawdown_refill_tracker.previous_buy_prices = close_prices_data[column]

    return [
        pd.Series(values, name=(code, name, description))
        for description, values in result_dicts.items()
    ]


def is_valid_price(value: Any) -> bool:
    """Return whether ``value`` is a finite, positive price."""
    price = pd.to_numeric(value, errors="coerce")
    return bool(pd.notna(price) and math.isfinite(float(price)) and price > 0)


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

    date_columns: set[object] = {
        column for column in frame.columns if column not in required_columns
    }
    if not date_columns:
        raise ValueError(f"{label} 沒有任何日期資料欄位。")
    if expected_dates is not None and date_columns != expected_dates:
        raise ValueError(f"{label} 的日期欄位與其他分析資料不一致。")

    rows: dict[str, pd.Series] = {}
    for _, row in frame.iterrows():
        code = normalize_stock_code(row["code"]) or str(row["code"])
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
) -> None:
    """Evaluate selected trackers and write analysis and signal reports.

    ``us_market_moves`` is shown at the top of the HTML signal report and
    ``us_market_history`` next to every signal (see
    :func:`generate_signal_html_report`).
    """
    date_obj = datetime.datetime.strptime(date, "%Y-%m-%d").date()
    config = config or AnalysisConfig()
    validate_analysis_config(config)
    long_rsi_rows, date_columns = _rows_by_stock_code(
        df_long_rsi, "長期 RSI"
    )
    short_rsi_rows: dict[str, pd.Series] | None = None
    if df_short_rsi is not None:
        short_rsi_rows, _ = _rows_by_stock_code(
            df_short_rsi,
            "短期 RSI",
            expected_codes=set(long_rsi_rows),
            expected_dates=date_columns,
        )
    elif BottomRebound.NAME in (enabled_trackers or [BottomRebound.NAME]):
        logger.warning(
            "未提供短期 RSI；Bottom Rebound 的 RSI 變化改用長期 RSI 計算。"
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

    for code, long_rsi_data in long_rsi_rows.items():
        short_bias_data = short_bias_rows[code]
        close_prices_data = close_price_rows[code]
        series_results.extend(
            build_stock_analysis_series(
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
                short_rsi_data=short_rsi_rows[code] if short_rsi_rows else None,
            )
        )

    df_analyze_result = pd.DataFrame(series_results)
    df_analyze_result.index.names = ["Code", "Name", "Description"]

    # Signal details, trades and performance (the same data as the HTML
    # charts) are saved as extra sheets for Excel and the GUI.
    report_sheets = build_report_sheets(
        stock_analyses_from_report(
            df_analyze_result.reset_index(), "產生報表", strict=False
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

    logger.info(f"Saved technical analysis report to {filename}")
    chart_filename = f"{date_obj}{SIGNAL_CHARTS_FILENAME_SUFFIX}"
    generate_signal_html_report(
        df_analyze_result,
        chart_filename,
        us_market_moves=us_market_moves,
        us_market_history=us_market_history,
    )
    logger.info("Saved buy/sell signal charts to %s", chart_filename)
