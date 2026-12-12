"""Per-stock strategy evaluation and the analysis-result report."""

import dataclasses
import datetime
import logging
import math
from collections.abc import Mapping, Sequence
from typing import cast

import pandas as pd

from src.allocation import allocation_settings_sheet
from src.analyze_result import (
    TARGET_PRICE_DESCRIPTION,
)
from src.backtest import (
    backtest_settings_sheet,
)
from src.constants import (
    ANALYSIS_REPORT_FILENAME_SUFFIX,
    ANALYZE_RESULT_FILENAME_SUFFIX,
    SHEET_ALLOCATION_SETTINGS,
    SHEET_ANALYZE_RESULT,
    SHEET_BACKTEST_SETTINGS,
    SHEET_SECTOR_FLOW,
    TARGET_PRICE_STRATEGIES,
)
from src.data_processor import in_date_order, normalize_stock_code
from src.models import AnalysisConfig
from src.paths import dated_output
from src.rules import RuleTracker, vote_of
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
    config.allocation  # noqa: B018 - and the allocation settings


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


# Report rows that are not strategies; custom strategies cannot use them.
_RESERVED_ROW_NAMES = ("Evaluation", "Close", "Open", TARGET_PRICE_DESCRIPTION)


def reserved_strategy_names() -> list[str]:
    """Names a custom strategy cannot take."""
    return [*_RESERVED_ROW_NAMES, *(tracker.NAME for tracker in TRACKER_CLASSES)]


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
    rule_votes: Mapping[str, pd.Series] | None = None,
) -> list[pd.Series]:
    """Build the analysis rows for one stock.

    ``inputs`` maps :class:`DailyBar` field names to the stock's row of that
    input (``code``, ``name`` and one value per date); ``long_rsi``, ``bias``
    and ``close`` are required. Bottom Rebound uses the day-over-day change
    of ``short_rsi`` and, without it, the long-term RSI change. Without
    ``enabled_trackers``, every strategy whose inputs are present runs.
    ``rule_votes`` maps each custom strategy (see :mod:`src.rules`) to its
    votes by date (1 BUY, -1 SELL, otherwise HOLD); they vote after the
    built-in strategies.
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

    close_row = inputs["close"]
    # Oldest first: the trackers step through the sessions in this order, and
    # reports calculated before 4.17.0 could list a session out of order.
    data_cols = in_date_order(
        column for column in close_row.index if column not in ["code", "name"]
    )
    for rule_name, votes in (rule_votes or {}).items():
        if rule_name in _RESERVED_ROW_NAMES or rule_name in selected_names:
            raise ValueError(f"自訂策略名稱不可與內建策略或報表欄位同名：{rule_name}")
        active_trackers.append(
            RuleTracker(rule_name, [vote_of(votes.get(column)) for column in data_cols])
        )
    evaluation_vote = EvaluationVote().register(active_trackers)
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


@dataclasses.dataclass(frozen=True)
class AnalysisFrames:
    """The per-stock inputs of :func:`run_analyze`.

    Each frame has ``code`` and ``name`` columns and one column per analysis
    date, for the same stocks and dates as ``long_rsi``. Fields are named
    after the :class:`DailyBar` fields they feed, plus ``target_price``.
    Open prices alone only fill backtested trades; the other Volume & Chip
    Oscillation inputs and the MACD inputs come in complete groups.
    """

    long_rsi: pd.DataFrame
    bias: pd.DataFrame
    close: pd.DataFrame
    short_rsi: pd.DataFrame | None = None
    macd_dif: pd.DataFrame | None = None
    macd_signal: pd.DataFrame | None = None
    macd_histogram: pd.DataFrame | None = None
    open: pd.DataFrame | None = None
    high: pd.DataFrame | None = None
    low: pd.DataFrame | None = None
    volume: pd.DataFrame | None = None
    volume_ma: pd.DataFrame | None = None
    # Adds a Target Price row after each stock's Close (and Open) row.
    target_price: pd.DataFrame | None = None

    def provided(self) -> dict[str, pd.DataFrame]:
        """The frames given, by field name, in field order."""
        return {
            field.name: frame
            for field in dataclasses.fields(self)
            if (frame := getattr(self, field.name)) is not None
        }


_FRAME_LABELS = {
    "long_rsi": "長期 RSI",
    "bias": "短期 BIAS",
    "close": "收盤價",
    "short_rsi": "短期 RSI",
    "macd_dif": "MACD DIF",
    "macd_signal": "MACD Signal",
    "macd_histogram": "MACD Histogram",
    "open": "開盤價",
    "high": "最高價",
    "low": "最低價",
    "volume": "成交量",
    "volume_ma": "成交量均線",
    "target_price": "目標價",
}


@dataclasses.dataclass(frozen=True)
class ReportContext:
    """What the HTML signal report shows besides the analysis itself.

    ``us_market_moves`` is shown at the top and ``us_market_history`` next to
    every signal (see :func:`generate_signal_html_report`).
    ``target_price_method`` describes how the target prices were calculated,
    ``sector_flows`` adds the industry fund-flow chart and sheet, and
    ``suggestion_tracking`` how earlier suggestions turned out;
    ``price_note`` says whether prices are adjusted (:mod:`src.price_adjustment`).
    """

    us_market_moves: list[UsMarketMove] | None = None
    us_market_history: UsMarketHistory | None = None
    target_price_method: str | None = None
    sector_flows: Sequence[SectorFlowReport] | None = None
    suggestion_tracking: SuggestionTracking | None = None
    price_note: str | None = None


def _check_frame_groups(
    provided: Mapping[str, pd.DataFrame], enabled_trackers: list[str] | None
) -> None:
    for group, message in _INPUT_GROUPS:
        # Open prices alone are fine: they only fill backtested trades.
        if (group & provided.keys()) - {"open"} and not group <= provided.keys():
            raise ValueError(message)
    for tracker in TRACKER_CLASSES:
        if (
            tracker.NAME in _MISSING_INPUT_MESSAGES
            and tracker.NAME in (enabled_trackers or [])
            and not tracker.REQUIRED_FIELDS <= provided.keys()
        ):
            raise ValueError(_MISSING_INPUT_MESSAGES[tracker.NAME])


def run_analyze(
    date: str,
    frames: AnalysisFrames,
    df_vip: pd.DataFrame | None = None,
    config: AnalysisConfig | None = None,
    enabled_trackers: list[str] | None = None,
    context: ReportContext | None = None,
    rule_votes: Mapping[str, pd.DataFrame] | None = None,
    extra_sheets: Mapping[str, pd.DataFrame] | None = None,
) -> TradeSuggestions:
    """Evaluate selected trackers, write analysis and signal reports, and
    return the trade suggestions shown in the report.

    ``rule_votes`` holds each custom strategy's votes, shaped like
    ``frames.long_rsi`` (see :func:`src.rules.rule_vote_frames`);
    ``extra_sheets`` are saved in the analysis workbook as they are (the
    custom buy-suggestion rules, see :func:`src.rules.buy_rule_sheets`).
    """
    date_obj = datetime.datetime.strptime(date, "%Y-%m-%d").date()
    config = config or AnalysisConfig()
    context = context or ReportContext()
    validate_analysis_config(config)
    provided = frames.provided()
    long_rsi_rows, date_columns = _rows_by_stock_code(frames.long_rsi, _FRAME_LABELS["long_rsi"])
    rows_by_field = {"long_rsi": long_rsi_rows}
    for field, frame in provided.items():
        if field != "long_rsi":
            rows_by_field[field], _ = _rows_by_stock_code(
                frame,
                _FRAME_LABELS[field],
                expected_codes=set(long_rsi_rows.index),
                expected_dates=date_columns,
            )
    if frames.short_rsi is None and BottomRebound.NAME in (
        enabled_trackers or [BottomRebound.NAME]
    ):
        logger.warning(
            "未提供短期 RSI；Bottom Rebound 的 RSI 變化改用長期 RSI 計算。"
        )
    _check_frame_groups(provided, enabled_trackers)
    rule_rows = {
        name: _rows_by_stock_code(
            frame,
            f"自訂策略「{name}」",
            expected_codes=set(long_rsi_rows.index),
            expected_dates=date_columns,
        )[0]
        for name, frame in (rule_votes or {}).items()
    }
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

    # Strategy inputs; open prices count only with the rest of their group.
    volume_chip = next(group for group, _ in _INPUT_GROUPS if "open" in group)
    rows_by_input = {
        field: rows
        for field, rows in rows_by_field.items()
        if field in _BAR_FIELDS and (field not in volume_chip or volume_chip <= provided.keys())
    }
    open_price_rows = rows_by_field.get("open")
    target_price_rows = rows_by_field.get("target_price")
    for code in long_rsi_rows.index:
        stock_series = build_stock_analysis_series(
            {field: rows.loc[code] for field, rows in rows_by_input.items()},
            is_vip=code in vip_codes,
            config=config,
            enabled_trackers=enabled_trackers,
            rule_votes={name: rows.loc[code] for name, rows in rule_rows.items()},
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
        us_market_moves=context.us_market_moves,
        us_market_history=context.us_market_history,
    )
    filename = dated_output(date_obj, ANALYZE_RESULT_FILENAME_SUFFIX)
    with pd.ExcelWriter(filename, engine="openpyxl") as writer:
        df_analyze_result.to_excel(
            writer, sheet_name=SHEET_ANALYZE_RESULT, index=True
        )
        for sheet_name, sheet in report_sheets.items():
            sheet.to_excel(writer, sheet_name=sheet_name, index=False)
        backtest_settings_sheet(backtest).to_excel(
            writer, sheet_name=SHEET_BACKTEST_SETTINGS, index=False
        )
        allocation_settings_sheet(config.allocation).to_excel(
            writer, sheet_name=SHEET_ALLOCATION_SETTINGS, index=False
        )
        for sheet_name, sheet in (extra_sheets or {}).items():
            sheet.to_excel(writer, sheet_name=sheet_name, index=False)
        if context.sector_flows:
            sector_flow_sheet(context.sector_flows).to_excel(
                writer, sheet_name=SHEET_SECTOR_FLOW, index=False
            )

    logger.info(f"Saved technical analysis report to {filename}")
    report_filename = dated_output(date_obj, ANALYSIS_REPORT_FILENAME_SUFFIX)
    # Read back from the workbook, like the GUI and the daily email.
    suggestions = build_trade_suggestions(filename)
    generate_signal_html_report(
        df_analyze_result,
        report_filename,
        us_market_moves=context.us_market_moves,
        us_market_history=context.us_market_history,
        target_price_method=context.target_price_method,
        backtest=backtest,
        sector_flows=context.sector_flows,
        suggestions=suggestions,
        suggestion_tracking=context.suggestion_tracking,
        price_note=context.price_note,
    )
    logger.info("Saved the analysis report to %s", report_filename)
    return suggestions
