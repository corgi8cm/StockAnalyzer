"""Form definitions and input validation for the desktop GUI."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

from src.clock import taipei_today
from src.constants import (
    DEFAULT_API_KEY_NAME,
    FILL_PRICE_MODES,
    MAX_SLIPPAGE_PERCENT,
    SHEET_BUY_SIGNALS,
    SHEET_SELL_SIGNALS,
    TARGET_PRICE_STRATEGIES,
)
from src.models import AnalysisConfig, TradeSignal
from src.paths import default_api_key_name, default_api_key_path
from src.tracker import (
    BottomRebound,
    DrawdownRefill,
    MACDTracker,
    TopPullback,
    Tracker,
    VolumeChipOscillationTracker,
)

TRACKERS: tuple[type[Tracker], ...] = (
    DrawdownRefill,
    BottomRebound,
    TopPullback,
    MACDTracker,
    VolumeChipOscillationTracker,
)

# Strategies left unchecked by default in the GUI and skipped by the daily
# report; they can still be enabled in the GUI.
DEFAULT_DISABLED_TRACKERS = frozenset({MACDTracker.NAME})
DEFAULT_ENABLED_TRACKERS = tuple(
    tracker.NAME for tracker in TRACKERS if tracker.NAME not in DEFAULT_DISABLED_TRACKERS
)


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str = "file"
    required: bool = True
    default: str = ""
    filetypes: tuple[tuple[str, str], ...] = (("所有檔案", "*.*"),)
    minimum: float | None = None
    maximum: float | None = None
    # ``(value, label)`` pairs of a ``choice`` field; the form shows labels.
    choices: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class FormSection:
    """A titled box of form fields used by one workflow step.

    ``step`` is the action whose fields these are, or ``""`` for fields
    every action of the form uses.
    """

    title: str
    description: str
    step: str
    keys: tuple[str, ...]


@dataclass(frozen=True)
class Form:
    title: str
    action: str
    description: str
    button: str
    fields: tuple[Field, ...]
    actions: tuple[tuple[str, str, tuple[str, ...]], ...] = ()
    # When given, the fields are shown in these boxes instead of one grid.
    sections: tuple[FormSection, ...] = ()


_DEFAULT_CONFIG = AnalysisConfig()


def _config_field(
    key: str,
    label: str,
    kind: str = "number",
    minimum: float | None = None,
    maximum: float | None = None,
) -> Field:
    """Return a field whose default comes from ``AnalysisConfig``."""
    return Field(
        key,
        label,
        kind,
        default=str(getattr(_DEFAULT_CONFIG, key)),
        minimum=minimum,
        maximum=maximum,
    )


TRACKER_PARAMETER_FIELDS = {
    DrawdownRefill.NAME: (
        _config_field(
            "drawdown_refill_trigger_ratio",
            "拉回觸發比例（0.9 = 90%）",
            "decimal",
            minimum=0.0,
            maximum=1.0,
        ),
    ),
    BottomRebound.NAME: (
        _config_field(
            "bottom_rebound_rsi_limit",
            "一般長期 RSI 上限",
            "decimal",
            minimum=0.0,
            maximum=100.0,
        ),
        _config_field(
            "bottom_rebound_vip_rsi_limit",
            "VIP 長期 RSI 上限",
            "decimal",
            minimum=0.0,
            maximum=100.0,
        ),
        _config_field("bottom_rebound_bias_change_min", "BIAS 變化下限", "decimal"),
        _config_field("bottom_rebound_price_change_min", "收盤價變化下限", "decimal"),
        _config_field("bottom_rebound_rsi_change_min", "短期 RSI 變化下限", "decimal"),
    ),
    TopPullback.NAME: (
        _config_field(
            "top_pullback_rsi_limit",
            "長期 RSI 賣出門檻",
            "decimal",
            minimum=0.0,
            maximum=100.0,
        ),
    ),
    MACDTracker.NAME: (
        _config_field("macd_fast_period", "MACD 快線 EMA 週期"),
        _config_field("macd_slow_period", "MACD 慢線 EMA 週期"),
        _config_field("macd_signal_period", "MACD 訊號線 EMA 週期"),
        _config_field("macd_history_days", "MACD 計算回溯天數"),
        _config_field("macd_confirmation_days", "MACD 交叉連續確認天數"),
        _config_field(
            "macd_opposite_signal_cooldown_days", "MACD 訊號後反向冷卻天數"
        ),
    ),
    VolumeChipOscillationTracker.NAME: (
        _config_field("volume_chip_ma_days", "成交量均線週期"),
        _config_field("volume_chip_low_days", "近期低點回溯天數"),
        _config_field("volume_chip_low_mild_days", "次低回溯天數"),
        _config_field(
            "volume_chip_surge_ratio", "成交量放大倍數", "decimal", minimum=0.000001
        ),
        _config_field(
            "volume_chip_volume_mild_ratio", "一般放量倍數", "decimal", minimum=0.000001
        ),
        _config_field("volume_chip_volume_high_score", "大量能分數", "decimal", minimum=0.0),
        _config_field("volume_chip_volume_mild_score", "一般量能分數", "decimal", minimum=0.0),
        _config_field("volume_chip_low_high_score", "創近期新低分數", "decimal", minimum=0.0),
        _config_field("volume_chip_low_mild_score", "近期次低分數", "decimal", minimum=0.0),
        _config_field("volume_chip_reversal_score", "K 線反轉型態分數", "decimal", minimum=0.0),
        _config_field(
            "volume_chip_buy_score_threshold", "買進總分門檻", "decimal", minimum=0.0
        ),
    ),
}

TARGET_PRICE_FIELDS = (
    Field(
        "target_price_strategy",
        "目標價策略",
        "choice",
        default=TARGET_PRICE_STRATEGIES[_DEFAULT_CONFIG.target_price_strategy],
        choices=tuple(TARGET_PRICE_STRATEGIES.items()),
    ),
    _config_field("target_price_atr_days", "ATR 週期"),
    _config_field(
        "target_price_atr_multiple", "ATR 倍數", "decimal", minimum=0.000001
    ),
    _config_field("target_price_high_days", "最高價回溯天數"),
    _config_field("target_price_bollinger_days", "布林通道週期"),
    _config_field(
        "target_price_bollinger_std", "標準差倍數", "decimal", minimum=0.000001
    ),
)
TARGET_PRICE_PARAMETER_KEYS = tuple(field.key for field in TARGET_PRICE_FIELDS)
# Parameters each target-price strategy uses; the form shows and submits
# only the selected strategy's, so the others keep their defaults.
TARGET_PRICE_STRATEGY_PARAMETERS = {
    "atr": ("target_price_atr_days", "target_price_atr_multiple"),
    "recent_high": ("target_price_high_days",),
    "bollinger": ("target_price_bollinger_days", "target_price_bollinger_std"),
}


def target_price_strategy_value(raw_value: str) -> str | None:
    """The strategy value of a form entry (a label or value), or ``None``."""
    value = raw_value.strip()
    for strategy, label in TARGET_PRICE_STRATEGIES.items():
        if value in {strategy, label}:
            return strategy
    return None


def inactive_target_price_keys(raw_strategy: str) -> set[str]:
    """Parameter keys of the strategies other than ``raw_strategy``; empty
    when it is not a known strategy, so every field is still validated."""
    strategy = target_price_strategy_value(raw_strategy)
    if strategy is None:
        return set()
    return {
        key
        for name, keys in TARGET_PRICE_STRATEGY_PARAMETERS.items()
        if name != strategy
        for key in keys
    }
BACKTEST_FIELDS = (
    Field(
        "backtest_fill",
        "成交價",
        "choice",
        default=FILL_PRICE_MODES[_DEFAULT_CONFIG.backtest_fill],
        choices=tuple(FILL_PRICE_MODES.items()),
    ),
    _config_field(
        "backtest_slippage_percent",
        "滑價（每邊 %）",
        "decimal",
        minimum=0.0,
        maximum=MAX_SLIPPAGE_PERCENT,
    ),
)
BACKTEST_PARAMETER_KEYS = tuple(field.key for field in BACKTEST_FIELDS)
ALLOCATION_FIELDS = (
    _config_field("allocation_cash", "可用資金（元）", "decimal", minimum=1.0),
    _config_field("allocation_amount_per_buy", "每筆買進金額（元）", "decimal", minimum=1.0),
)
ALLOCATION_PARAMETER_KEYS = tuple(field.key for field in ALLOCATION_FIELDS)

# Strategy parameters consumed while calculating indicators; every other
# tracker parameter (plus the volume-average period) is used by analysis.
CALCULATION_PARAMETER_KEYS = (
    "macd_fast_period",
    "macd_slow_period",
    "macd_signal_period",
    "macd_history_days",
    "volume_chip_ma_days",
)
ANALYSIS_PARAMETER_KEYS = tuple(
    field.key
    for fields in TRACKER_PARAMETER_FIELDS.values()
    for field in fields
    if field.key not in CALCULATION_PARAMETER_KEYS[:-1]
)


def _write_trade_history_report(
    path: Path,
    signals: list[TradeSignal],
) -> None:
    """Write loaded buy and sell signals to separate Excel worksheets."""
    columns = [
        "訊號日期",
        "股票代碼",
        "股票名稱",
        "訊號",
        "當日收盤價",
        "相對最新收盤漲跌幅",
        "判斷策略",
        "前一交易日美股",
    ]
    records = [
        {
            "訊號日期": signal.signal_date,
            "股票代碼": signal.code,
            "股票名稱": signal.name,
            "訊號": signal.signal,
            "當日收盤價": signal.close_price,
            "相對最新收盤漲跌幅": signal.change_percent,
            "判斷策略": signal.strategies,
            "前一交易日美股": signal.us_market,
        }
        for signal in signals
    ]
    report = pd.DataFrame(records, columns=columns)
    with pd.ExcelWriter(path) as writer:
        report.loc[report["訊號"] == "BUY"].to_excel(
            writer, sheet_name=SHEET_BUY_SIGNALS, index=False
        )
        report.loc[report["訊號"] == "SELL"].to_excel(
            writer, sheet_name=SHEET_SELL_SIGNALS, index=False
        )


def _parse_field_value(
    field: Field,
    raw_value: str,
) -> str | int | float | None:
    """Parse a form value and validate field-specific constraints."""
    value = raw_value.strip()
    if not value:
        if field.required:
            raise ValueError(f"請填寫「{field.label}」。")
        return None

    if field.kind == "choice":
        for choice_value, choice_label in field.choices:
            if value in {choice_label, choice_value}:
                return choice_value
        raise ValueError(f"「{field.label}」的選項無效：{value}")
    if field.kind == "file" and not Path(value).is_file():
        raise ValueError(f"「{field.label}」指定的檔案不存在：\n{value}")
    if field.kind == "save" and not Path(value).parent.is_dir():
        raise ValueError(
            f"「{field.label}」的輸出資料夾不存在：\n{Path(value).parent}"
        )
    if field.kind in {"number", "decimal"}:
        try:
            number = int(value) if field.kind == "number" else float(value)
        except ValueError as exc:
            expected = "正整數" if field.kind == "number" else "數值"
            raise ValueError(f"「{field.label}」必須是有效的{expected}。") from exc

        if not math.isfinite(number):
            raise ValueError(f"「{field.label}」必須是有限數值。")
        if field.minimum is not None and number < field.minimum:
            raise ValueError(f"「{field.label}」必須大於或等於 {field.minimum:g}。")
        if field.maximum is not None and number > field.maximum:
            raise ValueError(f"「{field.label}」必須小於或等於 {field.maximum:g}。")
        if field.kind == "number" and number <= 0:
            raise ValueError(f"「{field.label}」必須大於 0。")
        if (
            field.key == "drawdown_refill_trigger_ratio"
            and number <= 0
        ):
            raise ValueError(f"「{field.label}」必須大於 0。")
        if field.key in {
            "volume_chip_surge_ratio",
            "volume_chip_volume_mild_ratio",
        } and number <= 0:
            raise ValueError(f"「{field.label}」必須大於 0。")
        return number
    if field.kind == "date":
        try:
            datetime.strptime(value, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError(
                "日期格式無效，請以 YYYY-MM-DD 格式輸入有效日期。"
            ) from exc
    return value


def _field_validation_error(field: Field, raw_value: str) -> str | None:
    """Return a field's validation message without interrupting editing."""
    try:
        _parse_field_value(field, raw_value)
    except ValueError as error:
        return str(error)
    return None


FORMS = (
    Form(
        title="基本面報表與股票清單",
        action="fundamentals",
        description=(
            "按「下載最新財報並篩選」會從公開資訊觀測站下載上市與上櫃公司最新一季的"
            "損益表、資產負債表與現金流量表（約半分鐘），產生完整基本面報表，"
            "以及依條件篩選後的股票清單。金融業的報表格式不同，不列入。"
        ),
        button="下載最新財報並篩選",
        fields=(
            Field("income", "損益表 CSV"),
            Field("balance", "資產負債表 CSV"),
            Field("cash", "現金流量表 CSV"),
            Field("num", "最多保留股票數", "number", default="200"),
            Field(
                "fundamentals_output",
                "基本面報表輸出",
                "save",
                default="fundamentals_report.xlsx",
            ),
            Field(
                "stock_list_output",
                "篩選清單輸出",
                "save",
                default="filtered_fundamentals.xlsx",
            ),
        ),
        sections=(
            FormSection(
                "篩選與輸出",
                "保留營業利益超過 1 億元，且營業現金流、EPS、ROE、ROIC 都不為負的公司，再依 ROIC、ROE 排序。",
                "",
                ("num", "fundamentals_output", "stock_list_output"),
            ),
            FormSection(
                "使用自己的 CSV（選用）",
                "無法自動下載，或想看其他季度時使用：選好三份同一季的 CSV，再按「使用 CSV 篩選」。",
                "",
                ("income", "balance", "cash"),
            ),
        ),
        actions=(
            (
                "fundamentals",
                "使用 CSV 篩選",
                ("income", "balance", "cash", "num", "fundamentals_output", "stock_list_output"),
            ),
            (
                "download_fundamentals",
                "下載最新財報並篩選",
                ("num", "fundamentals_output", "stock_list_output"),
            ),
        ),
    ),
    Form(
        title="下載、計算與分析",
        action="full_analysis",
        description=(
            "依序按下「下載」、「計算」、「分析」完成流程。各步驟會使用指定日期"
            "對應的報表檔案，儲存在視窗上方的工作資料夾；下方設定依使用的步驟分區。"
        ),
        button="下載",
        fields=(
            Field(
                "from_list",
                "股票清單",
                filetypes=(("Excel 活頁簿", "*.xlsx *.xls"),),
            ),
            Field("date", "資料日期 (YYYY-MM-DD)", "date", default=taipei_today().isoformat()),
            Field("data_duration", "K 線回溯天數", "number", default="650"),
            Field("calculate_duration", "技術指標回溯天數", "number", default="540"),
            _config_field("rsi_short_term_range", "短期 RSI 週期"),
            _config_field("rsi_long_term_range", "長期 RSI 週期"),
            _config_field("ma_short_term_range", "移動平均週期"),
            Field(
                "vip",
                "VIP 股票清單 (選填)",
                required=False,
                filetypes=(("Excel 活頁簿", "*.xlsx *.xls"),),
            ),
            Field(
                "api_key",
                "API 憑證 YAML",
                filetypes=(("YAML 檔案", "*.yaml *.yml"),),
                default=str(default_api_key_path()),
            ),
            Field(
                "api_key_name",
                "憑證區段名稱",
                "text",
                default=default_api_key_name() or DEFAULT_API_KEY_NAME,
            ),
            *BACKTEST_FIELDS,
            *ALLOCATION_FIELDS,
        ),
        sections=(
            FormSection(
                "共用設定",
                "資料日期決定各步驟讀寫的檔案，下載、計算與分析都會使用。",
                "",
                ("date",),
            ),
            FormSection(
                "下載設定",
                "「下載」使用：依股票清單以 Shioaji API 下載回溯期間的日 K 線。",
                "download_data",
                ("from_list", "data_duration", "api_key", "api_key_name"),
            ),
            FormSection(
                "計算設定",
                "「計算」使用：技術指標的回溯期間與 RSI、移動平均週期；"
                "目標價與各策略的指標參數在下方設定。",
                "calculate",
                (
                    "calculate_duration",
                    "rsi_short_term_range",
                    "rsi_long_term_range",
                    "ma_short_term_range",
                ),
            ),
            FormSection(
                "分析設定",
                "「分析」使用：VIP 清單可選填。成交價與滑價只影響交易績效、勝率與"
                "買賣建議，不影響買賣訊號；滑價讓每筆買進多付、賣出少收所填的百分比。"
                "可用資金與每筆買進金額決定報告「今日資金配置」買哪幾檔、各幾股。",
                "analyze",
                ("vip", *BACKTEST_PARAMETER_KEYS, *ALLOCATION_PARAMETER_KEYS),
            ),
        ),
        actions=(
            (
                "download_data",
                "下載",
                ("from_list", "date", "data_duration", "api_key", "api_key_name"),
            ),
            (
                "calculate",
                "計算",
                (
                    "date",
                    "calculate_duration",
                    "rsi_short_term_range",
                    "rsi_long_term_range",
                    "ma_short_term_range",
                    *CALCULATION_PARAMETER_KEYS,
                    *TARGET_PRICE_PARAMETER_KEYS,
                ),
            ),
            (
                "analyze",
                "分析",
                (
                    "date",
                    "vip",
                    *ANALYSIS_PARAMETER_KEYS,
                    *BACKTEST_PARAMETER_KEYS,
                    *ALLOCATION_PARAMETER_KEYS,
                ),
            ),
        ),
    ),
)
