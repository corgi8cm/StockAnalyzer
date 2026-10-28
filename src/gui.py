"""Tkinter interface for the stock analysis workflows."""

from __future__ import annotations

import logging
import math
import queue
import threading
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
import tkinter as tk
from typing import Callable

import pandas as pd
import shioaji as sj

from src.constants import (
    API_KEY_FILENAME,
    DEFAULT_API_KEY_NAME,
    SHEET_BUY_SIGNALS,
    SHEET_SELL_SIGNALS,
)
from src.models import AnalysisConfig, TradeSignal
from src.tracker import (
    BottomRebound,
    DrawdownRefill,
    MACDTracker,
    TopPullback,
    VolumeChipOscillationTracker,
)
from src.trading import OrderRecommendation, OrderSession, OrderSetup

TRACKERS = (
    DrawdownRefill,
    BottomRebound,
    TopPullback,
    MACDTracker,
    VolumeChipOscillationTracker,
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


TRACKER_PARAMETER_FIELDS = {
    DrawdownRefill.NAME: (
        Field(
            "drawdown_refill_trigger_ratio",
            "拉回觸發比例（0.9 = 90%）",
            "decimal",
            default=str(AnalysisConfig().drawdown_refill_trigger_ratio),
            minimum=0.0,
            maximum=1.0,
        ),
    ),
    BottomRebound.NAME: (
        Field(
            "bottom_rebound_rsi_limit",
            "一般長期 RSI 上限",
            "decimal",
            default=str(AnalysisConfig().bottom_rebound_rsi_limit),
            minimum=0.0,
            maximum=100.0,
        ),
        Field(
            "bottom_rebound_vip_rsi_limit",
            "VIP 長期 RSI 上限",
            "decimal",
            default=str(AnalysisConfig().bottom_rebound_vip_rsi_limit),
            minimum=0.0,
            maximum=100.0,
        ),
        Field(
            "bottom_rebound_bias_change_min",
            "BIAS 變化下限",
            "decimal",
            default=str(AnalysisConfig().bottom_rebound_bias_change_min),
        ),
        Field(
            "bottom_rebound_price_change_min",
            "收盤價變化下限",
            "decimal",
            default=str(AnalysisConfig().bottom_rebound_price_change_min),
        ),
        Field(
            "bottom_rebound_rsi_change_min",
            "RSI 變化下限",
            "decimal",
            default=str(AnalysisConfig().bottom_rebound_rsi_change_min),
        ),
    ),
    TopPullback.NAME: (
        Field(
            "top_pullback_rsi_limit",
            "長期 RSI 賣出門檻",
            "decimal",
            default=str(AnalysisConfig().top_pullback_rsi_limit),
            minimum=0.0,
            maximum=100.0,
        ),
    ),
    MACDTracker.NAME: (
        Field(
            "macd_fast_period",
            "MACD 快線 EMA 週期",
            "number",
            default=str(AnalysisConfig().macd_fast_period),
        ),
        Field(
            "macd_slow_period",
            "MACD 慢線 EMA 週期",
            "number",
            default=str(AnalysisConfig().macd_slow_period),
        ),
        Field(
            "macd_signal_period",
            "MACD 訊號線 EMA 週期",
            "number",
            default=str(AnalysisConfig().macd_signal_period),
        ),
        Field(
            "macd_history_days",
            "MACD 計算回溯天數",
            "number",
            default=str(AnalysisConfig().macd_history_days),
        ),
        Field(
            "macd_confirmation_days",
            "MACD 交叉連續確認天數",
            "number",
            default=str(AnalysisConfig().macd_confirmation_days),
        ),
        Field(
            "macd_opposite_signal_cooldown_days",
            "MACD 訊號後反向冷卻天數",
            "number",
            default=str(AnalysisConfig().macd_opposite_signal_cooldown_days),
        ),
    ),
    VolumeChipOscillationTracker.NAME: (
        Field(
            "volume_chip_ma_days",
            "成交量均線週期",
            "number",
            default=str(AnalysisConfig().volume_chip_ma_days),
        ),
        Field(
            "volume_chip_low_days",
            "近期低點回溯天數",
            "number",
            default=str(AnalysisConfig().volume_chip_low_days),
        ),
        Field(
            "volume_chip_low_mild_days",
            "次低回溯天數",
            "number",
            default=str(AnalysisConfig().volume_chip_low_mild_days),
        ),
        Field(
            "volume_chip_surge_ratio",
            "成交量放大倍數",
            "decimal",
            default=str(AnalysisConfig().volume_chip_surge_ratio),
            minimum=0.000001,
        ),
        Field(
            "volume_chip_volume_mild_ratio",
            "一般放量倍數",
            "decimal",
            default=str(AnalysisConfig().volume_chip_volume_mild_ratio),
            minimum=0.000001,
        ),
        Field(
            "volume_chip_volume_high_score",
            "大量能分數",
            "decimal",
            default=str(AnalysisConfig().volume_chip_volume_high_score),
            minimum=0.0,
        ),
        Field(
            "volume_chip_volume_mild_score",
            "一般量能分數",
            "decimal",
            default=str(AnalysisConfig().volume_chip_volume_mild_score),
            minimum=0.0,
        ),
        Field(
            "volume_chip_low_high_score",
            "創近期新低分數",
            "decimal",
            default=str(AnalysisConfig().volume_chip_low_high_score),
            minimum=0.0,
        ),
        Field(
            "volume_chip_low_mild_score",
            "近期次低分數",
            "decimal",
            default=str(AnalysisConfig().volume_chip_low_mild_score),
            minimum=0.0,
        ),
        Field(
            "volume_chip_reversal_score",
            "K 線反轉型態分數",
            "decimal",
            default=str(AnalysisConfig().volume_chip_reversal_score),
            minimum=0.0,
        ),
        Field(
            "volume_chip_buy_score_threshold",
            "買進總分門檻",
            "decimal",
            default=str(AnalysisConfig().volume_chip_buy_score_threshold),
            minimum=0.0,
        ),
    ),
}


@dataclass(frozen=True)
class Form:
    title: str
    action: str
    description: str
    button: str
    fields: tuple[Field, ...]
    actions: tuple[tuple[str, str, tuple[str, ...]], ...] = ()


@dataclass
class HistoryPanel:
    frame: ttk.LabelFrame
    content: ttk.Frame
    tables: dict[tuple[str, str], ttk.Treeview]


@dataclass
class OrderReviewItem:
    recommendation: OrderRecommendation
    selected_var: tk.BooleanVar
    quantity_var: tk.StringVar
    lot_var: tk.StringVar


@dataclass(frozen=True)
class OrderSubmission:
    recommendation: OrderRecommendation
    quantity: int
    lot: str


@dataclass(frozen=True)
class OrderSubmissionOutcome:
    submission: OrderSubmission
    result: object | None = None
    error: str | None = None


@dataclass
class OrderReview:
    window: tk.Toplevel
    account: sj.Account
    rows: list[OrderReviewItem]
    submit_button: ttk.Button
    controls: list[ttk.Widget]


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
    ]
    records = [
        {
            "訊號日期": signal.signal_date,
            "股票代碼": signal.code,
            "股票名稱": signal.name,
            "訊號": signal.signal,
            "當日收盤價": signal.close_price,
            "相對最新收盤漲跌幅": signal.change_percent,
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
            "選取三份財報 CSV，一次產生完整基本面報表及依條件篩選後的股票清單。"
        ),
        button="產生報表並篩選",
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
    ),
    Form(
        title="下載、計算與分析",
        action="full_analysis",
        description=(
            "依序按下「下載」、「計算」、「分析」完成流程。各步驟會使用指定日期"
            "對應的報表檔案，儲存在程式目前工作資料夾；VIP 清單可選填。"
        ),
        button="下載",
        fields=(
            Field(
                "from_list",
                "股票清單",
                filetypes=(("Excel 活頁簿", "*.xlsx *.xls"),),
            ),
            Field("date", "資料日期 (YYYY-MM-DD)", "date", default=date.today().isoformat()),
            Field("data_duration", "K 線回溯天數", "number", default="60"),
            Field("calculate_duration", "技術指標回溯天數", "number", default="30"),
            Field(
                "rsi_short_term_range",
                "短期 RSI 週期",
                "number",
                default=str(AnalysisConfig().rsi_short_term_range),
            ),
            Field(
                "rsi_long_term_range",
                "長期 RSI 週期",
                "number",
                default=str(AnalysisConfig().rsi_long_term_range),
            ),
            Field(
                "ma_short_term_range",
                "移動平均週期",
                "number",
                default=str(AnalysisConfig().ma_short_term_range),
            ),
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
                default=str(
                    Path(__file__).resolve().parent.parent / API_KEY_FILENAME
                ),
            ),
            Field(
                "api_key_name",
                "憑證區段名稱",
                "text",
                default=DEFAULT_API_KEY_NAME,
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
                    "macd_fast_period",
                    "macd_slow_period",
                    "macd_signal_period",
                    "macd_history_days",
                    "volume_chip_ma_days",
                ),
            ),
            (
                "analyze",
                "分析",
                (
                    "date",
                    "vip",
                    "drawdown_refill_trigger_ratio",
                    "bottom_rebound_rsi_limit",
                    "bottom_rebound_vip_rsi_limit",
                    "bottom_rebound_bias_change_min",
                    "bottom_rebound_price_change_min",
                    "bottom_rebound_rsi_change_min",
                    "top_pullback_rsi_limit",
                    "macd_confirmation_days",
                    "macd_opposite_signal_cooldown_days",
                    "volume_chip_ma_days",
                    "volume_chip_low_days",
                    "volume_chip_low_mild_days",
                    "volume_chip_surge_ratio",
                    "volume_chip_volume_mild_ratio",
                    "volume_chip_volume_high_score",
                    "volume_chip_volume_mild_score",
                    "volume_chip_low_high_score",
                    "volume_chip_low_mild_score",
                    "volume_chip_reversal_score",
                    "volume_chip_buy_score_threshold",
                ),
            ),
        ),
    ),
)


class _QueueLogHandler(logging.Handler):
    def __init__(self, messages: queue.Queue[tuple[str, str]]) -> None:
        super().__init__()
        self.messages = messages

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.put(("log", self.format(record)))


class StockAnalyzerGUI:
    """Desktop interface that runs application workflows off the UI thread."""

    def __init__(
        self,
        handlers: dict[str, Callable[..., object]],
        app_version: str,
    ) -> None:
        self.handlers = handlers
        self.app_version = app_version
        self.root = tk.Tk()
        self.root.title("Stock Analyzer｜台股分析工具")
        self.root.geometry("1280x900")
        self.root.minsize(1080, 760)
        self.root.protocol("WM_DELETE_WINDOW", self._close)

        self.messages: queue.Queue[tuple[str, object]] = queue.Queue()
        self.fields: dict[str, dict[str, tuple[Field, tk.StringVar]]] = {}
        self.field_error_vars: dict[str, tk.StringVar] = {}
        self.strategy_vars: dict[str, dict[str, tk.BooleanVar]] = {}
        self.run_buttons: list[ttk.Button] = []
        self.running = False
        self.history_file_var = tk.StringVar()
        self.history_signals: list[TradeSignal] | None = None
        self.closed_history: HistoryPanel
        self.open_history: HistoryPanel
        self.history_button: ttk.Button
        self.export_history_button: ttk.Button
        self.order_session: OrderSession | None = None
        self.order_recommendations: list[OrderRecommendation] = []
        self.order_accounts: dict[str, sj.Account] = {}
        self.order_review: OrderReview | None = None
        self.order_api_key_var = tk.StringVar(
            value=str(
                Path(__file__).resolve().parent.parent / API_KEY_FILENAME
            )
        )
        self.order_api_key_name_var = tk.StringVar(value=DEFAULT_API_KEY_NAME)
        self.order_report_var = tk.StringVar()
        self.order_simulation_var = tk.BooleanVar(value=True)
        self.order_ca_path_var = tk.StringVar()
        self.order_ca_password_var = tk.StringVar()
        self.order_person_id_var = tk.StringVar()
        self.order_account_var = tk.StringVar()
        self.order_mode_label_var = tk.StringVar(value="尚未登入")
        self.order_buy_table: ttk.Treeview
        self.order_sell_table: ttk.Treeview
        self.order_connect_button: ttk.Button
        self.order_submit_button: ttk.Button
        self.order_logout_button: ttk.Button

        self.log_widget: scrolledtext.ScrolledText
        self.progress_bar: ttk.Progressbar
        self.status_var = tk.StringVar(value="就緒")
        self._build()

        self.log_handler = _QueueLogHandler(self.messages)
        self.log_handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s  %(message)s", "%H:%M:%S")
        )
        logging.getLogger().addHandler(self.log_handler)
        self.root.after(100, self._drain_messages)

    def run(self) -> None:
        self.root.mainloop()

    def _build(self) -> None:
        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("TLabel", font=("Segoe UI", 12), foreground="#172033")
        style.configure(
            "TButton",
            font=("Segoe UI", 11, "bold"),
            padding=(12, 8),
        )
        style.configure(
            "TEntry",
            font=("Segoe UI", 12),
            padding=(8, 6),
        )
        style.configure(
            "TCheckbutton",
            font=("Segoe UI", 12),
            padding=(4, 4),
        )
        style.configure(
            "TRadiobutton",
            font=("Segoe UI", 12),
            padding=(4, 4),
        )
        style.configure(
            "History.Treeview",
            font=("Segoe UI", 13),
            rowheight=38,
        )
        style.configure(
            "History.Treeview.Heading",
            font=("Segoe UI", 13, "bold"),
            padding=(12, 10),
        )
        style.configure(
            "History.TLabelframe.Label",
            font=("Segoe UI", 14, "bold"),
        )
        style.configure(
            "TNotebook.Tab",
            font=("Segoe UI", 12, "bold"),
            padding=(18, 12),
        )
        style.configure(
            "TLabelframe.Label",
            font=("Segoe UI", 12, "bold"),
        )
        style.configure(
            "Primary.TButton",
            background="#0057b8",
            foreground="#ffffff",
            borderwidth=0,
            padding=(18, 12),
            font=("Segoe UI", 13, "bold"),
        )
        style.map(
            "Primary.TButton",
            background=[
                ("disabled", "#64748b"),
                ("pressed", "#003f87"),
                ("active", "#004a9f"),
            ],
            foreground=[
                ("disabled", "#ffffff"),
                ("!disabled", "#ffffff"),
            ],
        )

        container = ttk.Frame(self.root, padding=(26, 22))
        container.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            container,
            text="Stock Analyzer",
            font=("Segoe UI", 26, "bold"),
        ).pack(anchor=tk.W)
        ttk.Label(
            container,
            text=f"Version {self.app_version}",
            foreground="#334155",
            font=("Segoe UI", 11),
        ).pack(anchor=tk.W, pady=(2, 6))
        ttk.Label(
            container,
            text="選擇工作流程、指定檔案後執行。處理期間仍可查看即時紀錄。",
            foreground="#334155",
            font=("Segoe UI", 12),
        ).pack(anchor=tk.W, pady=(2, 18))

        self.notebook = ttk.Notebook(container)
        self.notebook.pack(fill=tk.BOTH, expand=True)
        for form in FORMS:
            self._add_form(form)
        self._add_history_tab()
        self._add_order_tab()

        footer = ttk.Frame(container)
        footer.pack(fill=tk.X, pady=(16, 7))
        ttk.Label(footer, text="執行紀錄", font=("Segoe UI", 12, "bold")).pack(
            side=tk.LEFT
        )
        ttk.Label(
            footer,
            textvariable=self.status_var,
            foreground="#334155",
            font=("Segoe UI", 11),
        ).pack(side=tk.RIGHT)
        self.progress_bar = ttk.Progressbar(
            footer,
            mode="indeterminate",
            length=140,
        )
        self.progress_bar.pack(side=tk.RIGHT, padx=(12, 0))
        self.log_widget = scrolledtext.ScrolledText(
            container,
            height=9,
            wrap=tk.WORD,
            state=tk.DISABLED,
            font=("Consolas", 10),
        )
        self.log_widget.pack(fill=tk.BOTH, expand=False)

    def _add_form(self, form: Form) -> None:
        action = form.action
        tab = ttk.Frame(self.notebook, padding=(26, 24))
        self.notebook.add(tab, text=form.title)
        footer = ttk.Frame(tab)
        footer.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        actions = form.actions or (
            (action, form.button, tuple(field.key for field in form.fields)),
        )
        for action_name, button_text, _ in reversed(actions):
            button = ttk.Button(
                footer,
                text=button_text,
                command=lambda action=action_name: self._start(action),
                style="Primary.TButton",
            )
            button.pack(side=tk.RIGHT, padx=(10, 0))
            self.run_buttons.append(button)

        content_canvas = tk.Canvas(tab, highlightthickness=0)
        scrollbar = ttk.Scrollbar(
            tab, orient=tk.VERTICAL, command=content_canvas.yview
        )
        content_canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        content_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        content = ttk.Frame(content_canvas)
        content_window = content_canvas.create_window(
            (0, 0), window=content, anchor=tk.NW
        )
        content.bind(
            "<Configure>",
            lambda _: content_canvas.configure(
                scrollregion=content_canvas.bbox("all")
            ),
        )
        content_canvas.bind(
            "<Configure>",
            lambda event: content_canvas.itemconfigure(
                content_window, width=event.width
            ),
        )
        content_canvas.bind(
            "<MouseWheel>",
            lambda event: content_canvas.yview_scroll(
                int(-event.delta / 120), "units"
            ),
        )
        ttk.Label(
            content,
            text=form.description,
            wraplength=850,
            foreground="#334155",
        ).pack(anchor=tk.W, pady=(0, 18))

        fields_frame = ttk.Frame(content)
        fields_frame.pack(fill=tk.X)
        form_fields: dict[str, tuple[Field, tk.StringVar]] = {}
        for index, field in enumerate(form.fields):
            row, column = divmod(index, 2)
            grid_column = column * 2
            variable = tk.StringVar(value=field.default)
            form_fields[field.key] = (field, variable)
            field_frame = ttk.Frame(fields_frame)
            field_frame.grid(
                row=row,
                column=grid_column,
                sticky=tk.EW,
                padx=(0, 16),
                pady=8,
            )
            self._create_inline_field(field_frame, field, variable)
        fields_frame.columnconfigure(0, weight=1)
        fields_frame.columnconfigure(1, weight=1)
        if action == "full_analysis":
            form_fields.update(self._add_strategy_controls(content, "analyze"))

        for action_name, _, field_keys in actions:
            self.fields[action_name] = {
                key: form_fields[key] for key in field_keys
            }

        if action == "full_analysis":
            self._add_analysis_guide(content)
        self._bind_mousewheel_to_widget_tree(content, content_canvas)

    @staticmethod
    def _bind_mousewheel_to_widget_tree(
        widget: tk.Misc,
        canvas: tk.Canvas,
    ) -> None:
        widget.bind(
            "<MouseWheel>",
            lambda event: canvas.yview_scroll(
                int(-event.delta / 120) * 5, "units"
            ),
            add="+",
        )
        for child in widget.winfo_children():
            StockAnalyzerGUI._bind_mousewheel_to_widget_tree(child, canvas)

    def _add_strategy_controls(
        self, parent: ttk.Frame, action: str
    ) -> dict[str, tuple[Field, tk.StringVar]]:
        variables: dict[str, tk.BooleanVar] = {}
        parameter_fields: dict[str, tuple[Field, tk.StringVar]] = {}
        strategies_frame = ttk.LabelFrame(
            parent, text="分析策略", padding=(10, 8)
        )
        strategies_frame.pack(fill=tk.X, pady=(10, 0))
        for index, tracker in enumerate(TRACKERS):
            variable = tk.BooleanVar(value=True)
            variables[tracker.NAME] = variable
            ttk.Checkbutton(
                strategies_frame,
                text=f"啟用 {tracker.NAME}",
                variable=variable,
            ).grid(
                row=0,
                column=index,
                sticky=tk.W,
                padx=(0, 12),
            )

        parameters_frame = ttk.Frame(strategies_frame)
        parameters_expanded = tk.BooleanVar(value=False)
        parameters_frame.grid(
            row=2,
            column=0,
            columnspan=len(TRACKERS),
            sticky=tk.EW,
            pady=(4, 0),
        )
        parameters_frame.grid_remove()
        toggle_button = ttk.Button(
            strategies_frame,
            text="顯示策略參數 ▸",
            command=lambda: self._toggle_tracker_parameters(
                parameters_frame, toggle_button, parameters_expanded
            ),
        )
        toggle_button.grid(
            row=1, column=0, columnspan=3, sticky=tk.W, pady=(8, 0)
        )
        for column in range(len(TRACKERS)):
            strategies_frame.columnconfigure(column, weight=1)

        for tracker in TRACKERS:
            strategy_frame = ttk.LabelFrame(
                parameters_frame, text=tracker.NAME, padding=(10, 8)
            )
            strategy_frame.pack(fill=tk.X, pady=(8, 0))
            for row, field in enumerate(
                TRACKER_PARAMETER_FIELDS[tracker.NAME], start=1
            ):
                variable = tk.StringVar(value=field.default)
                parameter_fields[field.key] = (field, variable)
                field_frame = ttk.Frame(strategy_frame)
                field_frame.grid(
                    row=row,
                    column=0,
                    columnspan=2,
                    sticky=tk.EW,
                    padx=(0, 12),
                    pady=4,
                )
                self._create_inline_field(
                    field_frame, field, variable, width=16
                )
            if tracker is DrawdownRefill:
                description = (
                    "若未啟用底部反彈，拉回策略會以分析區間第一日收盤價"
                    "作為初始參考價。"
                )
                ttk.Label(
                    strategy_frame,
                    text=description,
                    foreground="#334155",
                ).grid(
                    row=1,
                    column=2,
                    columnspan=2,
                    sticky=tk.W,
                    padx=(16, 0),
                )
            elif tracker is VolumeChipOscillationTracker:
                ttk.Label(
                    strategy_frame,
                    text=(
                        "僅產生買進訊號：收盤創近期低點、成交量高於均量倍數，"
                        "且收紅或出現下影線。"
                    ),
                    foreground="#334155",
                    wraplength=520,
                ).grid(
                    row=len(TRACKER_PARAMETER_FIELDS[tracker.NAME]) + 1,
                    column=0,
                    columnspan=4,
                    sticky=tk.W,
                    padx=(0, 0),
                    pady=(4, 0),
                )
        self.strategy_vars[action] = variables
        return parameter_fields

    def _create_inline_field(
        self,
        parent: ttk.Frame,
        field: Field,
        variable: tk.StringVar,
        width: int | None = None,
    ) -> ttk.Entry:
        ttk.Label(parent, text=field.label).pack(anchor=tk.W)
        input_frame = ttk.Frame(parent)
        input_frame.pack(fill=tk.X, pady=(2, 0))
        entry = ttk.Entry(input_frame, textvariable=variable, width=width or 28)
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        if field.kind in {"file", "save"}:
            ttk.Button(
                input_frame,
                text="瀏覽…",
                command=lambda: self._browse(field, variable),
            ).pack(side=tk.LEFT, padx=(6, 0))

        error_var = tk.StringVar()
        self.field_error_vars[field.key] = error_var
        ttk.Label(
            parent,
            textvariable=error_var,
            foreground="#b91c1c",
            font=("Segoe UI", 11, "bold"),
            wraplength=420,
            justify=tk.LEFT,
        ).pack(anchor=tk.W)
        touched = False

        def update_error(*_: object) -> None:
            if touched:
                error_var.set(
                    _field_validation_error(field, variable.get()) or ""
                )

        def mark_touched(_: tk.Event[tk.Misc]) -> None:
            nonlocal touched
            touched = True
            update_error()

        variable.trace_add("write", update_error)
        entry.bind("<KeyRelease>", mark_touched)
        entry.bind("<FocusOut>", mark_touched)
        entry.bind("<<Paste>>", mark_touched)
        entry.bind("<<Cut>>", mark_touched)
        return entry

    @staticmethod
    def _toggle_tracker_parameters(
        parameters_frame: ttk.Frame,
        toggle_button: ttk.Button,
        expanded: tk.BooleanVar,
    ) -> None:
        if expanded.get():
            parameters_frame.grid_remove()
            expanded.set(False)
            toggle_button.configure(text="顯示策略參數 ▸")
        else:
            parameters_frame.grid()
            expanded.set(True)
            toggle_button.configure(text="隱藏策略參數 ▾")

    def _add_analysis_guide(self, parent: ttk.Frame) -> None:
        config = AnalysisConfig()
        rebound = BottomRebound()
        vip_rebound = BottomRebound()
        vip_rebound.set_vip(True)
        pullback = TopPullback()
        guide = (
            "計算步驟\n"
            f"1. 依指定日期下載股票清單中的日 K 線；下載回溯天數使用上方「K 線回溯天數」。\n"
            "2. 短期／長期 RSI 與移動平均週期可於上方自訂；計算歷史天數"
            "使用「技術指標回溯天數」。\n"
            "3. 依指定週期計算移動平均，並計算 BIAS："
            "(收盤價 − 移動平均) ÷ 移動平均 × 100%。\n"
            f"4. 計算近 {config.increase_rate_duration} 日漲勢比率，"
            "以期間內上漲日數比例表示；此欄位寫入計算報表，但不參與買賣投票。\n"
            "5. 匯出 Fundamentals、短期／長期 RSI、BIAS、漲勢比率至計算報表；"
            "短期 RSI 與漲勢比率僅列入報表，不參與買賣投票。\n\n"
            "MACD 快線、慢線、訊號線週期及回溯天數可在下方策略參數中調整；"
            "預設 EMA(5)、EMA(13)、EMA(4)，計算 DIF、Signal、"
            "Histogram=(DIF−Signal)×2，並寫入計算報表。\n"
            "MACD 交叉需連續維持指定交易日才確認；預設 3 日，且相同方向不重複發訊號，"
            "直到相反方向訊號出現。\n"
            "買賣條件（比較每個交易日的指標變化；各策略門檻可在下方策略參數中調整）\n"
            "• 買入策略：收盤價低於前次買入價的上方「拉回觸發比例」；"
            f"或符合底部反彈條件：長期 RSI ≤ "
            f"{rebound.long_rsi_restriction:g}（VIP ≤ "
            f"{vip_rebound.long_rsi_restriction:g}）、BIAS 上升、收盤價上升，"
            f"且 RSI 變化 > {rebound.rsi_diff_restriction:g}。\n"
            f"• 賣出策略：長期 RSI ≥ {pullback.long_rsi_restriction:g} 且 BIAS 下降。\n"
            "• MACD 短波段：DIF 上穿／下穿 Signal 需連續確認指定天數才買入／賣出；"
            "買入仍須符合 DIF 零軸條件。柱狀體轉弱或持有滿 20 日仍可觸發賣出。\n"
            "• 最終訊號：MACD 持倉退出訊號優先賣出；其餘買入策略與賣出策略分別投票，"
            "買入票數較多為買入，"
            "賣出票數較多為賣出；"
            "票數相同或皆無訊號時為觀望（--）。VIP 清單只放寬底部反彈的長期 RSI 門檻。"
        )
        details = ttk.LabelFrame(parent, text="計算與分析說明", padding=(10, 8))
        details.pack(fill=tk.X, pady=(14, 0))
        ttk.Label(
            details,
            text=guide,
            justify=tk.LEFT,
            wraplength=1000,
            foreground="#172033",
            font=("Segoe UI", 12),
        ).pack(anchor=tk.W, fill=tk.X)

    def _add_history_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=(26, 24))
        self.notebook.add(tab, text="買賣紀錄查詢")
        ttk.Label(
            tab,
            text=(
                "選擇 analyze 產生的分析結果活頁簿。每支股票只整理最新一段連續的"
                "買入或賣出訊號：買入列於左側，賣出列於右側；每支股票各自使用一個表格。"
            ),
            wraplength=850,
            foreground="#334155",
        ).pack(anchor=tk.W, pady=(0, 14))

        file_row = ttk.Frame(tab)
        file_row.pack(fill=tk.X, pady=(0, 12))
        ttk.Label(file_row, text="分析結果檔案").pack(side=tk.LEFT, padx=(0, 14))
        ttk.Entry(file_row, textvariable=self.history_file_var).pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )
        ttk.Button(
            file_row,
            text="瀏覽…",
            command=self._browse_history_file,
        ).pack(side=tk.LEFT, padx=(8, 0))
        self.history_button = ttk.Button(
            file_row,
            text="載入並整理",
            command=self._load_history,
            style="Primary.TButton",
        )
        self.history_button.pack(side=tk.LEFT, padx=(8, 0))
        self.run_buttons.append(self.history_button)
        self.export_history_button = ttk.Button(
            file_row,
            text="輸出整理結果",
            command=self._export_history,
            state=tk.DISABLED,
        )
        self.export_history_button.pack(side=tk.LEFT, padx=(8, 0))
        self.run_buttons.append(self.export_history_button)

        signal_buttons = ttk.Frame(tab)
        signal_buttons.pack(fill=tk.X, pady=(0, 10))
        self.history_signal_buttons = {
            "BUY": ttk.Button(
                signal_buttons,
                text="最近連續買入訊號",
                command=lambda: self._show_history_panel("BUY"),
            ),
            "SELL": ttk.Button(
                signal_buttons,
                text="最近連續賣出訊號",
                command=lambda: self._show_history_panel("SELL"),
            ),
        }
        self.history_signal_buttons["BUY"].pack(side=tk.LEFT, padx=(0, 8))
        self.history_signal_buttons["SELL"].pack(side=tk.LEFT)

        results_frame = ttk.Frame(tab)
        results_frame.pack(fill=tk.BOTH, expand=True)
        results_frame.rowconfigure(0, weight=1)
        results_frame.columnconfigure(0, weight=1)
        results_frame.columnconfigure(1, weight=1)
        self.closed_history = self._create_history_panel(
            results_frame, "最近連續買入訊號", 0
        )
        self.open_history = self._create_history_panel(
            results_frame, "最近連續賣出訊號", 1
        )
        self._show_history_panel("BUY")

    def _show_history_panel(self, signal: str) -> None:
        panels = {
            "BUY": self.closed_history,
            "SELL": self.open_history,
        }
        selected_panel = panels[signal]
        for panel in panels.values():
            if panel is selected_panel:
                panel.frame.grid(
                    row=0,
                    column=0,
                    columnspan=2,
                    sticky=tk.NSEW,
                    padx=4,
                    pady=5,
                )
            else:
                panel.frame.grid_remove()
        for button_signal, button in self.history_signal_buttons.items():
            button.configure(
                style=(
                    "Primary.TButton"
                    if button_signal == signal
                    else "TButton"
                )
            )

    def _add_order_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=(26, 24))
        self.notebook.add(tab, text="下單建議")
        ttk.Label(
            tab,
            text=(
                "依分析結果最新一段連續訊號計算建議限價：買入取收盤價最低值，"
                "賣出取最高值。每筆委託均需逐筆確認；預設使用模擬模式。"
            ),
            wraplength=950,
            foreground="#334155",
        ).pack(anchor=tk.W, pady=(0, 12))

        credentials = ttk.LabelFrame(
            tab, text="憑證與分析檔案", padding=(14, 12)
        )
        credentials.pack(fill=tk.X, pady=(4, 0))
        self._add_order_file_row(
            credentials,
            row=0,
            label="API 憑證 YAML",
            variable=self.order_api_key_var,
            browse_command=lambda: self._browse_order_file(
                self.order_api_key_var,
                "選擇 API 憑證 YAML",
                (("YAML 檔案", "*.yaml *.yml"),),
            ),
        )
        ttk.Label(credentials, text="憑證區段名稱").grid(
            row=1, column=0, sticky=tk.W, padx=(0, 10), pady=4
        )
        ttk.Entry(
            credentials, textvariable=self.order_api_key_name_var, width=28
        ).grid(row=1, column=1, sticky=tk.W, pady=4)
        self._add_order_file_row(
            credentials,
            row=2,
            label="分析結果 XLSX",
            variable=self.order_report_var,
            browse_command=lambda: self._browse_order_file(
                self.order_report_var,
                "選擇分析結果活頁簿",
                (("Excel 活頁簿", "*.xlsx"),),
            ),
        )
        self.order_simulation_check = ttk.Checkbutton(
            credentials,
            text="模擬模式（預設開啟；關閉後會連線正式帳戶）",
            variable=self.order_simulation_var,
            command=self._confirm_live_order_mode,
        )
        self.order_simulation_check.grid(
            row=3, column=0, columnspan=3, sticky=tk.W, pady=(6, 4)
        )
        ttk.Label(credentials, text="CA 憑證檔（正式模式）").grid(
            row=4, column=0, sticky=tk.W, padx=(0, 10), pady=4
        )
        ttk.Entry(credentials, textvariable=self.order_ca_path_var).grid(
            row=4, column=1, sticky=tk.EW, pady=4
        )
        ttk.Button(
            credentials,
            text="瀏覽…",
            command=lambda: self._browse_order_file(
                self.order_ca_path_var,
                "選擇 CA 憑證檔",
                (("憑證檔案", "*.pfx *.p12 *.pem"), ("所有檔案", "*.*")),
            ),
        ).grid(row=4, column=2, padx=(6, 0), pady=4)
        ttk.Label(credentials, text="CA 憑證密碼").grid(
            row=5, column=0, sticky=tk.W, padx=(0, 10), pady=4
        )
        ttk.Entry(
            credentials,
            textvariable=self.order_ca_password_var,
            show="*",
            width=28,
        ).grid(row=5, column=1, sticky=tk.W, pady=4)
        ttk.Label(credentials, text="身分證字號").grid(
            row=6, column=0, sticky=tk.W, padx=(0, 10), pady=4
        )
        ttk.Entry(
            credentials, textvariable=self.order_person_id_var, width=28
        ).grid(row=6, column=1, sticky=tk.W, pady=4)
        credentials.columnconfigure(1, weight=1)

        controls = ttk.Frame(tab)
        controls.pack(fill=tk.X, pady=(10, 8))
        self.order_connect_button = ttk.Button(
            controls,
            text="登入並載入建議",
            command=self._load_order_setup,
            style="Primary.TButton",
        )
        self.order_connect_button.pack(side=tk.LEFT)
        ttk.Label(
            controls, textvariable=self.order_mode_label_var
        ).pack(side=tk.LEFT, padx=(12, 0))
        ttk.Label(controls, text="證券帳戶").pack(
            side=tk.LEFT, padx=(20, 8)
        )
        self.order_account_combo = ttk.Combobox(
            controls,
            textvariable=self.order_account_var,
            state="readonly",
            width=42,
        )
        self.order_account_combo.pack(side=tk.LEFT)
        self.order_logout_button = ttk.Button(
            controls,
            text="登出",
            command=self._logout_order_session,
            state=tk.DISABLED,
        )
        self.order_logout_button.pack(side=tk.RIGHT)
        self.order_submit_button = ttk.Button(
            controls,
            text="審核並批次送出",
            command=self._start_order_review,
            state=tk.DISABLED,
            style="Primary.TButton",
        )
        self.order_submit_button.pack(side=tk.RIGHT, padx=(0, 8))

        results = ttk.Frame(tab)
        results.pack(fill=tk.BOTH, expand=True)
        results.columnconfigure(0, weight=1)
        results.columnconfigure(1, weight=1)
        results.rowconfigure(0, weight=1)
        self.order_buy_table = self._create_order_recommendation_table(
            results, "建議買入", 0
        )
        self.order_sell_table = self._create_order_recommendation_table(
            results, "建議賣出", 1
        )
        ttk.Label(
            tab,
            text="委託固定採限價 ROD；整股數量以張輸入，盤中零股以股輸入。"
            "正式模式另需 CA 憑證，密碼只供本次連線使用。",
            foreground="#334155",
        ).pack(anchor=tk.W, pady=(8, 0))

    @staticmethod
    def _add_order_file_row(
        parent: ttk.Frame,
        row: int,
        label: str,
        variable: tk.StringVar,
        browse_command: Callable[[], None],
    ) -> None:
        ttk.Label(parent, text=label).grid(
            row=row, column=0, sticky=tk.W, padx=(0, 10), pady=4
        )
        ttk.Entry(parent, textvariable=variable).grid(
            row=row, column=1, sticky=tk.EW, pady=4
        )
        ttk.Button(parent, text="瀏覽…", command=browse_command).grid(
            row=row, column=2, padx=(6, 0), pady=4
        )

    @staticmethod
    def _create_order_recommendation_table(
        parent: ttk.Frame,
        title: str,
        column: int,
    ) -> ttk.Treeview:
        frame = ttk.LabelFrame(parent, text=title, padding=(8, 6))
        frame.grid(row=0, column=column, sticky=tk.NSEW, padx=4, pady=4)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        columns = (
            ("code", "股票代碼", 90),
            ("name", "股票名稱", 130),
            ("price", "建議價格", 110),
            ("count", "連續訊號數", 100),
        )
        table = ttk.Treeview(
            frame,
            columns=tuple(item[0] for item in columns),
            show="headings",
            height=8,
        )
        for column_name, heading, width in columns:
            table.heading(column_name, text=heading)
            table.column(
                column_name,
                width=width,
                minwidth=70,
                anchor=tk.CENTER,
                stretch=True,
            )
        table.grid(row=0, column=0, sticky=tk.NSEW)
        scrollbar = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=table.yview)
        table.configure(yscrollcommand=scrollbar.set)
        scrollbar.grid(row=0, column=1, sticky=tk.NS)
        return table

    def _browse_order_file(
        self,
        variable: tk.StringVar,
        title: str,
        filetypes: tuple[tuple[str, str], ...],
    ) -> None:
        path = filedialog.askopenfilename(title=title, filetypes=filetypes)
        if path:
            variable.set(path)

    def _confirm_live_order_mode(self) -> None:
        if self.order_simulation_var.get():
            return
        confirmed = messagebox.askyesno(
            "正式下單模式",
            "已選擇正式模式。載入帳戶後可送出真實限價委託；"
            "每筆委託仍會在送出前要求確認。要繼續嗎？",
            parent=self.root,
        )
        if not confirmed:
            self.order_simulation_var.set(True)

    def _load_order_setup(self) -> None:
        if self.running:
            return
        if self.order_session is not None:
            messagebox.showerror(
                "帳戶已登入",
                "請先登出目前的下單帳戶，再載入其他檔案或切換模式。",
                parent=self.root,
            )
            return

        try:
            api_key = _parse_field_value(
                Field("api_key", "API 憑證 YAML"),
                self.order_api_key_var.get(),
            )
            key_name = _parse_field_value(
                Field("api_key_name", "憑證區段名稱", "text"),
                self.order_api_key_name_var.get(),
            )
            report_path = _parse_field_value(
                Field(
                    "analyze_report",
                    "分析結果活頁簿",
                    filetypes=(("Excel 活頁簿", "*.xlsx"),),
                ),
                self.order_report_var.get(),
            )
            values: dict[str, object] = {
                "api_key": api_key,
                "api_key_name": key_name,
                "analyze_report": report_path,
                "simulation": self.order_simulation_var.get(),
            }
            if not self.order_simulation_var.get():
                values["ca_path"] = _parse_field_value(
                    Field("ca_path", "CA 憑證檔"),
                    self.order_ca_path_var.get(),
                )
                ca_password = self.order_ca_password_var.get()
                person_id = self.order_person_id_var.get().strip()
                if not ca_password:
                    raise ValueError("請填寫「CA 憑證密碼」。")
                if not person_id:
                    raise ValueError("請填寫「身分證字號」。")
                values["ca_password"] = ca_password
                values["person_id"] = person_id
        except ValueError as error:
            messagebox.showerror("輸入無效", str(error), parent=self.root)
            return

        handler = self.handlers.get("order_setup")
        if handler is None:
            messagebox.showerror(
                "設定錯誤", "未設定下單建議與帳戶連線功能。", parent=self.root
            )
            return
        if not self.order_simulation_var.get() and not messagebox.askyesno(
            "確認正式模式",
            "將使用正式模式連線。仍須逐筆確認委託才會送出；"
            "請確認 API 與 CA 憑證屬於預期帳戶。",
            parent=self.root,
        ):
            return

        self._set_running("登入帳戶並讀取分析結果…")
        self.order_ca_password_var.set("")
        self.messages.put(
            (
                "log",
                "連線下單帳戶並載入分析結果"
                f"（{'模擬' if values['simulation'] else '正式'}模式）",
            )
        )
        threading.Thread(
            target=self._run_order_setup,
            args=(handler, values),
            daemon=True,
        ).start()

    def _run_order_setup(
        self,
        handler: Callable[..., object],
        values: dict[str, object],
    ) -> None:
        try:
            result = handler(**values)
        except Exception as error:
            logging.getLogger(__name__).exception(
                "Failed to prepare brokerage order session."
            )
            self.messages.put(("error", str(error)))
        else:
            self.messages.put(("order_setup_success", result))

    def _populate_order_recommendations(
        self,
        recommendations: list[OrderRecommendation],
    ) -> None:
        for table in (self.order_buy_table, self.order_sell_table):
            for item in table.get_children():
                table.delete(item)
        for recommendation in recommendations:
            table = (
                self.order_buy_table
                if recommendation.action == "BUY"
                else self.order_sell_table
            )
            table.insert(
                "",
                tk.END,
                values=(
                    recommendation.code,
                    recommendation.name,
                    format(recommendation.price, ",.10g"),
                    recommendation.signal_count,
                ),
            )

    def _logout_order_session(self) -> None:
        if self.running or self.order_session is None:
            return
        handler = self.handlers.get("logout_order_session")
        if handler is None:
            messagebox.showerror(
                "設定錯誤", "未設定下單帳戶登出功能。", parent=self.root
            )
            return
        self._set_running("登出下單帳戶…")
        self.messages.put(("log", "登出下單帳戶"))
        threading.Thread(
            target=self._run_order_logout,
            args=(handler, self.order_session),
            daemon=True,
        ).start()

    def _run_order_logout(
        self,
        handler: Callable[..., object],
        session: OrderSession,
    ) -> None:
        try:
            handler(session=session)
        except Exception as error:
            logging.getLogger(__name__).exception(
                "Failed to log out of brokerage order session."
            )
            self.messages.put(("error", str(error)))
        else:
            self.messages.put(("order_logout_success", None))

    def _start_order_review(self) -> None:
        if self.running:
            return
        if self.order_session is None:
            messagebox.showerror(
                "尚未登入", "請先登入並載入分析結果。", parent=self.root
            )
            return
        if not self.order_recommendations:
            messagebox.showinfo(
                "沒有委託建議",
                "分析結果中沒有可供整理的買入或賣出訊號。",
                parent=self.root,
            )
            return
        account = self.order_accounts.get(self.order_account_var.get())
        if account is None:
            messagebox.showerror(
                "未選擇帳戶", "請選擇要使用的證券帳戶。", parent=self.root
            )
            return

        window = tk.Toplevel(self.root)
        window.title("批次審核委託")
        window.transient(self.root)
        window.geometry("980x620")
        window.minsize(800, 420)
        window.grab_set()
        body = ttk.Frame(window, padding=(16, 12))
        body.pack(fill=tk.BOTH, expand=True)
        mode = "模擬" if self.order_session.simulation else "正式"
        ttk.Label(
            body,
            text=f"{mode}模式｜帳戶：{self.order_account_var.get()}",
            font=("Segoe UI", 12, "bold"),
        ).pack(anchor=tk.W, pady=(0, 4))
        ttk.Label(
            body,
            text="勾選要送出的項目，逐列調整數量與單位；送出前會再次確認完整清單。",
            foreground="#334155",
        ).pack(anchor=tk.W, pady=(0, 10))

        table = ttk.Frame(body)
        table.pack(fill=tk.BOTH, expand=True)
        canvas = tk.Canvas(table, highlightthickness=0)
        scrollbar = ttk.Scrollbar(table, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        rows_frame = ttk.Frame(canvas)
        rows_window = canvas.create_window(
            (0, 0), window=rows_frame, anchor=tk.NW
        )
        rows_frame.bind(
            "<Configure>",
            lambda _: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(
                rows_window, width=event.width
            ),
        )
        canvas.bind(
            "<MouseWheel>",
            lambda event: canvas.yview_scroll(
                int(-event.delta / 120), "units"
            ),
        )

        headers = (
            ("", 0),
            ("方向", 1),
            ("股票代碼", 2),
            ("名稱", 3),
            ("建議限價", 4),
            ("訊號數", 5),
            ("數量", 6),
            ("委託單位", 7),
        )
        for label, column in headers:
            ttk.Label(
                rows_frame, text=label, font=("Segoe UI", 11, "bold")
            ).grid(row=0, column=column, sticky=tk.W, padx=4, pady=5)
        rows_frame.columnconfigure(3, weight=1)

        rows: list[OrderReviewItem] = []
        controls: list[ttk.Widget] = []
        for row_index, recommendation in enumerate(
            self.order_recommendations, start=1
        ):
            selected_var = tk.BooleanVar(value=False)
            quantity_var = tk.StringVar(value="1")
            lot_var = tk.StringVar(value="Common")
            rows.append(
                OrderReviewItem(
                    recommendation=recommendation,
                    selected_var=selected_var,
                    quantity_var=quantity_var,
                    lot_var=lot_var,
                )
            )
            checkbox = ttk.Checkbutton(rows_frame, variable=selected_var)
            checkbox.grid(row=row_index, column=0, padx=4, pady=3)
            controls.append(checkbox)
            values = (
                "買入" if recommendation.action == "BUY" else "賣出",
                recommendation.code,
                recommendation.name,
                f"{recommendation.price:,.10g}",
                str(recommendation.signal_count),
            )
            for column, value in enumerate(values, start=1):
                ttk.Label(rows_frame, text=value).grid(
                    row=row_index, column=column, sticky=tk.W, padx=4, pady=3
                )
            quantity_entry = ttk.Entry(
                rows_frame, textvariable=quantity_var, width=8
            )
            quantity_entry.grid(row=row_index, column=6, padx=4, pady=3)
            controls.append(quantity_entry)
            lot_combo = ttk.Combobox(
                rows_frame,
                textvariable=lot_var,
                values=("Common", "IntradayOdd"),
                state="readonly",
                width=14,
            )
            lot_combo.grid(row=row_index, column=7, padx=4, pady=3)
            controls.append(lot_combo)

        selected_count_var = tk.StringVar()

        def update_selection_count(*_: object) -> None:
            selected_count = sum(row.selected_var.get() for row in rows)
            selected_count_var.set(
                f"已選取 {selected_count} / {len(rows)} 筆"
            )

        for row in rows:
            row.selected_var.trace_add("write", update_selection_count)
        update_selection_count()
        selection_controls = ttk.Frame(body)
        selection_controls.pack(fill=tk.X, pady=(8, 0))
        select_all_button = ttk.Button(
            selection_controls,
            text="全選",
            command=lambda: self._set_order_review_selection(rows, True),
        )
        select_all_button.pack(side=tk.LEFT)
        controls.append(select_all_button)
        deselect_all_button = ttk.Button(
            selection_controls,
            text="全不選",
            command=lambda: self._set_order_review_selection(rows, False),
        )
        deselect_all_button.pack(side=tk.LEFT, padx=(6, 12))
        controls.append(deselect_all_button)
        ttk.Label(
            selection_controls,
            textvariable=selected_count_var,
            foreground="#334155",
        ).pack(side=tk.LEFT)

        buttons = ttk.Frame(body)
        buttons.pack(fill=tk.X, pady=(12, 0))
        submit_button = ttk.Button(
            buttons,
            text="送出勾選委託",
            command=self._submit_reviewed_orders,
            style="Primary.TButton",
        )
        submit_button.pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(
            buttons, text="取消", command=self._cancel_order_review
        ).pack(side=tk.RIGHT)
        self.order_review = OrderReview(
            window=window,
            account=account,
            rows=rows,
            submit_button=submit_button,
            controls=controls,
        )
        window.protocol("WM_DELETE_WINDOW", self._cancel_order_review)

    @staticmethod
    def _set_order_review_selection(
        rows: list[OrderReviewItem],
        selected: bool,
    ) -> None:
        for row in rows:
            row.selected_var.set(selected)

    @staticmethod
    def _get_selected_order_submissions(
        review: OrderReview,
    ) -> list[OrderSubmission]:
        submissions: list[OrderSubmission] = []
        for row in review.rows:
            if not row.selected_var.get():
                continue
            recommendation = row.recommendation
            try:
                quantity = int(row.quantity_var.get().strip())
            except ValueError as exc:
                raise ValueError(
                    f"股票 {recommendation.code} 的委託數量必須是正整數。"
                ) from exc
            if quantity <= 0:
                raise ValueError(
                    f"股票 {recommendation.code} 的委託數量必須大於 0。"
                )
            lot = row.lot_var.get()
            if lot not in {"Common", "IntradayOdd"}:
                raise ValueError(
                    f"股票 {recommendation.code} 的委託單位無效。"
                )
            submissions.append(
                OrderSubmission(recommendation, quantity, lot)
            )
        if not submissions:
            raise ValueError("請至少勾選一筆委託。")
        return submissions

    def _submit_reviewed_orders(self) -> None:
        review = self.order_review
        session = self.order_session
        if self.running or review is None or session is None:
            return
        try:
            submissions = self._get_selected_order_submissions(review)
        except ValueError as error:
            messagebox.showerror(
                "委託資料無效", str(error), parent=review.window
            )
            return

        mode = "模擬" if session.simulation else "正式"
        order_lines = [
            f"{'買入' if item.recommendation.action == 'BUY' else '賣出'} "
            f"{item.recommendation.code}｜{item.recommendation.name}，"
            f"{item.quantity}{'張' if item.lot == 'Common' else '股'}，"
            f"限價 {item.recommendation.price:,.10g}"
            for item in submissions
        ]
        if not messagebox.askyesno(
            f"確認{mode}批次委託",
            f"即將送出 {len(submissions)} 筆{mode}限價 ROD 委託：\n\n"
            + "\n".join(order_lines)
            + "\n\n送出後每筆委託將分別回報結果。確認送出？",
            parent=review.window,
        ):
            return

        handler = self.handlers.get("place_order")
        if handler is None:
            messagebox.showerror(
                "設定錯誤", "未設定下單功能。", parent=review.window
            )
            return

        self._set_running(f"送出批次委託（{len(submissions)} 筆）…")
        review.submit_button.configure(state=tk.DISABLED)
        for control in review.controls:
            control.configure(state=tk.DISABLED)
        self.messages.put(("log", f"送出批次委託：{len(submissions)} 筆"))
        threading.Thread(
            target=self._run_order_submission,
            args=(handler, session, review.account, submissions),
            daemon=True,
        ).start()

    def _run_order_submission(
        self,
        handler: Callable[..., object],
        session: OrderSession,
        account: sj.Account,
        submissions: list[OrderSubmission],
    ) -> None:
        outcomes: list[OrderSubmissionOutcome] = []
        for submission in submissions:
            try:
                result = handler(
                    session=session,
                    account=account,
                    recommendation=submission.recommendation,
                    quantity=submission.quantity,
                    order_lot=submission.lot,
                )
            except Exception as error:
                logging.getLogger(__name__).exception(
                    "Brokerage order submission failed for %s.",
                    submission.recommendation.code,
                )
                outcomes.append(
                    OrderSubmissionOutcome(submission, error=str(error))
                )
            else:
                outcomes.append(
                    OrderSubmissionOutcome(submission, result=result)
                )
        self.messages.put(("order_batch_submit_complete", outcomes))

    def _cancel_order_review(self) -> None:
        if self.order_review is None or self.running:
            return
        self.order_review.window.destroy()
        self.order_review = None

    def _browse_history_file(self) -> None:
        path = filedialog.askopenfilename(
            title="選擇分析結果檔案",
            filetypes=(("Excel 活頁簿", "*.xlsx *.xls"),),
        )
        if path:
            self.history_file_var.set(path)

    def _load_history(self) -> None:
        if self.running:
            return
        path = self.history_file_var.get().strip()
        if not path:
            messagebox.showerror(
                "資料不完整", "請選擇分析結果檔案。", parent=self.root
            )
            return
        if not Path(path).is_file():
            messagebox.showerror(
                "找不到檔案",
                f"分析結果檔案不存在：\n{path}",
                parent=self.root,
            )
            return
        handler = self.handlers.get("trade_history")
        if handler is None:
            messagebox.showerror(
                "設定錯誤", "未設定買賣紀錄整理功能。", parent=self.root
            )
            return

        self._set_running("讀取分析結果…")
        self.history_signals = None
        self._clear_history_panel(self.closed_history)
        self._clear_history_panel(self.open_history)
        self.export_history_button.configure(state=tk.DISABLED)
        self.messages.put(("log", f"讀取分析結果：{path}"))
        threading.Thread(
            target=self._run_history,
            args=(handler, path),
            daemon=True,
        ).start()

    def _run_history(
        self, handler: Callable[..., object], path: str
    ) -> None:
        try:
            rows = handler(path)
        except Exception as error:
            logging.getLogger(__name__).exception(
                "Failed to summarize analyze report: %s", path
            )
            self.messages.put(("error", str(error)))
        else:
            self.messages.put(("history_success", rows))

    def _export_history(self) -> None:
        if self.running or self.history_signals is None:
            return
        path = filedialog.asksaveasfilename(
            title="輸出買賣紀錄整理結果",
            defaultextension=".xlsx",
            filetypes=(("Excel 活頁簿", "*.xlsx"),),
        )
        if not path:
            return

        self._set_running("輸出整理結果…")
        self.messages.put(("log", f"輸出買賣紀錄整理結果：{path}"))
        threading.Thread(
            target=self._run_history_export,
            args=(Path(path), list(self.history_signals)),
            daemon=True,
        ).start()

    def _run_history_export(
        self,
        path: Path,
        signals: list[TradeSignal],
    ) -> None:
        try:
            _write_trade_history_report(path, signals)
        except Exception as error:
            logging.getLogger(__name__).exception(
                "Failed to export trade history report: %s", path
            )
            self.messages.put(("error", str(error)))
        else:
            self.messages.put(("history_export_success", str(path)))

    def _browse(self, field: Field, variable: tk.StringVar) -> None:
        if field.kind == "save":
            path = filedialog.asksaveasfilename(
                title=f"選擇{field.label}",
                initialfile=Path(variable.get() or field.default).name,
                defaultextension=".xlsx",
                filetypes=field.filetypes or (("Excel 活頁簿", "*.xlsx"),),
            )
        else:
            path = filedialog.askopenfilename(
                title=f"選擇{field.label}",
                filetypes=field.filetypes,
            )
        if path:
            variable.set(path)

    def _start(self, action: str) -> None:
        if self.running:
            return
        values: dict[str, object] = {}
        error_vars = getattr(self, "field_error_vars", {})
        for key, (field, variable) in self.fields[action].items():
            try:
                values[key] = _parse_field_value(field, variable.get())
            except ValueError as error:
                error_var = error_vars.get(key)
                if error_var is not None:
                    error_var.set(str(error))
                messagebox.showerror("輸入無效", str(error), parent=self.root)
                return
            error_var = error_vars.get(key)
            if error_var is not None:
                error_var.set("")

        if action in self.strategy_vars:
            values["enabled_trackers"] = [
                name
                for name, variable in self.strategy_vars[action].items()
                if variable.get()
            ]

        if action not in self.handlers:
            messagebox.showerror("設定錯誤", f"未設定「{action}」工作流程。", parent=self.root)
            return
        self._set_running("執行中…")
        self.messages.put(("log", f"開始執行：{action}"))
        threading.Thread(
            target=self._run_handler,
            args=(action, values),
            daemon=True,
        ).start()

    def _run_handler(self, action: str, values: dict[str, object]) -> None:
        try:
            self.handlers[action](**values)
        except Exception as error:
            logging.getLogger(__name__).exception("GUI workflow failed: %s", action)
            self.messages.put(("error", str(error)))
        else:
            self.messages.put(("success", "工作流程已執行完畢。"))

    def _drain_messages(self) -> None:
        while True:
            try:
                kind, message = self.messages.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                self._append_log(str(message))
            elif kind == "error":
                self._append_log(f"錯誤：{message}")
                self._finish("執行失敗")
                messagebox.showerror("執行失敗", message, parent=self.root)
            elif kind == "success":
                self._append_log(str(message))
                self._finish("完成")
                messagebox.showinfo("完成", message, parent=self.root)
            elif kind == "order_setup_success":
                if not isinstance(message, OrderSetup):
                    self._append_log("錯誤：下單連線回傳格式不正確。")
                    self._finish("執行失敗")
                    messagebox.showerror(
                        "資料格式錯誤",
                        "下單連線回傳格式不正確。",
                        parent=self.root,
                    )
                    continue
                if not all(
                    isinstance(item, OrderRecommendation)
                    for item in message.recommendations
                ):
                    message.session.logout()
                    self._append_log("錯誤：下單建議資料格式不正確。")
                    self._finish("執行失敗")
                    messagebox.showerror(
                        "資料格式錯誤",
                        "下單建議資料格式不正確，已登出帳戶。",
                        parent=self.root,
                    )
                    continue
                if not message.session.accounts:
                    message.session.logout()
                    self._append_log("錯誤：登入結果沒有證券帳戶。")
                    self._finish("執行失敗")
                    messagebox.showerror(
                        "帳戶錯誤",
                        "登入結果沒有證券帳戶，已登出帳戶。",
                        parent=self.root,
                    )
                    continue
                self.order_session = message.session
                self.order_recommendations = list(message.recommendations)
                self.order_accounts.clear()
                account_labels = []
                for account in message.session.accounts:
                    label = self._order_account_label(account)
                    while label in self.order_accounts:
                        label += " "
                    self.order_accounts[label] = account
                    account_labels.append(label)
                self.order_account_combo.configure(values=account_labels)
                self.order_account_var.set(account_labels[0])
                self._populate_order_recommendations(
                    self.order_recommendations
                )
                mode = "模擬" if message.session.simulation else "正式"
                buy_count = sum(
                    item.action == "BUY"
                    for item in self.order_recommendations
                )
                sell_count = len(self.order_recommendations) - buy_count
                self._finish(
                    f"{mode}帳戶已連線；買入建議 {buy_count} 檔、"
                    f"賣出建議 {sell_count} 檔"
                )
                self.order_mode_label_var.set(f"{mode}帳戶已登入")
                self._append_log(
                    f"{mode}帳戶登入完成；載入 {len(self.order_recommendations)} "
                    "筆股票建議。"
                )
                messagebox.showinfo(
                    "下單建議已載入",
                    f"{mode}模式已登入，買入建議 {buy_count} 檔、"
                    f"賣出建議 {sell_count} 檔。",
                    parent=self.root,
                )
            elif kind == "order_logout_success":
                self.order_session = None
                self.order_recommendations.clear()
                self.order_accounts.clear()
                self.order_account_combo.configure(values=())
                self.order_account_var.set("")
                self._populate_order_recommendations([])
                self.order_mode_label_var.set("尚未登入")
                self.order_simulation_check.state(["!disabled"])
                self._finish("已登出下單帳戶")
                self._append_log("已登出下單帳戶。")
                messagebox.showinfo(
                    "登出完成", "下單帳戶已登出。", parent=self.root
                )
            elif kind == "order_batch_submit_complete":
                if not isinstance(message, list) or not all(
                    isinstance(item, OrderSubmissionOutcome)
                    for item in message
                ):
                    self._finish("委託結果格式錯誤")
                    messagebox.showerror(
                        "委託錯誤",
                        "批次委託結果格式不正確，請檢查券商委託狀態。",
                        parent=self.root,
                    )
                    continue
                succeeded = 0
                failed = 0
                for outcome in message:
                    submission = outcome.submission
                    recommendation = submission.recommendation
                    action = "買入" if recommendation.action == "BUY" else "賣出"
                    unit = "張" if submission.lot == "Common" else "股"
                    if outcome.error is not None:
                        failed += 1
                        self._append_log(
                            f"{action}委託失敗：{recommendation.code} "
                            f"{submission.quantity}{unit}；{outcome.error}"
                        )
                    else:
                        succeeded += 1
                        result_text = self._order_result_description(
                            outcome.result
                        )
                        self._append_log(
                            f"{action}委託已送出：{recommendation.code} "
                            f"{submission.quantity}{unit} "
                            f"@ {recommendation.price:,.10g}；{result_text}"
                        )
                if self.order_review is not None:
                    self.order_review.window.destroy()
                    self.order_review = None
                status = (
                    f"批次委託完成：成功 {succeeded} 筆、失敗 {failed} 筆"
                )
                self._finish(status)
                details = "\n".join(
                    f"{outcome.submission.recommendation.code}："
                    f"{'失敗 - ' + outcome.error if outcome.error else '已送出'}"
                    for outcome in message
                )
                if failed:
                    messagebox.showwarning(
                        "批次委託結果",
                        f"已送出 {succeeded} 筆，失敗 {failed} 筆。\n\n"
                        f"{details}",
                        parent=self.root,
                    )
                else:
                    messagebox.showinfo(
                        "批次委託完成",
                        f"全部 {succeeded} 筆委託均已送出。\n\n{details}",
                        parent=self.root,
                    )
            elif kind == "history_success":
                if not isinstance(message, list):
                    self._append_log("錯誤：分析結果整理器回傳格式不正確。")
                    self._finish("執行失敗")
                    continue
                if not all(isinstance(row, TradeSignal) for row in message):
                    self._append_log("錯誤：分析結果整理器回傳的訊號資料格式不正確。")
                    self._finish("執行失敗")
                    continue
                try:
                    self._populate_trade_history(
                        self.closed_history, self.open_history, message
                    )
                except ValueError as error:
                    self._append_log(f"錯誤：{error}")
                    self._finish("執行失敗")
                    messagebox.showerror(
                        "資料格式錯誤", str(error), parent=self.root
                    )
                    continue
                self.history_signals = list(message)
                buy_count = sum(row.signal == "BUY" for row in message)
                sell_count = sum(row.signal == "SELL" for row in message)
                status = (
                    f"載入完成，買入 {buy_count} 筆、賣出 {sell_count} 筆"
                    if message
                    else "查無買賣訊號"
                )
                notification = (
                    f"買入訊號 {buy_count} 筆、賣出訊號 {sell_count} 筆；"
                    "每支股票各自顯示於對應表格。"
                )
                self._finish(status)
                self._append_log(notification)
                messagebox.showinfo(
                    "整理完成",
                    notification,
                    parent=self.root,
                )
            elif kind == "history_export_success":
                self._finish("匯出完成")
                self._append_log(f"買賣紀錄整理結果已輸出：{message}")
                messagebox.showinfo(
                    "輸出完成",
                    f"買賣紀錄整理結果已輸出：\n{message}",
                    parent=self.root,
                )
        self.root.after(100, self._drain_messages)

    @staticmethod
    def _order_account_label(account: sj.Account) -> str:
        values = [
            str(getattr(account, "username", "")).strip(),
            str(getattr(account, "broker_id", "")).strip(),
            str(getattr(account, "account_id", "")).strip(),
        ]
        return " | ".join(value for value in values if value) or "證券帳戶"

    @staticmethod
    def _order_result_description(result: object) -> str:
        status = getattr(result, "status", None)
        order_id = getattr(status, "id", None)
        if order_id is None:
            order_id = getattr(status, "order_id", None)
        if order_id:
            return f"委託編號 {order_id}"
        return f"券商回覆：{result!s}"

    def _append_log(self, message: str) -> None:
        self.log_widget.configure(state=tk.NORMAL)
        self.log_widget.insert(tk.END, f"{message}\n")
        self.log_widget.see(tk.END)
        self.log_widget.configure(state=tk.DISABLED)

    @staticmethod
    def _populate_trade_history(
        closed_history: HistoryPanel,
        open_history: HistoryPanel,
        signals: list[TradeSignal],
    ) -> None:
        panels_by_signal = {
            "BUY": closed_history,
            "SELL": open_history,
        }
        for signal in signals:
            panel = panels_by_signal.get(signal.signal)
            if panel is None:
                raise ValueError(f"未知的買賣訊號「{signal.signal}」。")
            stock_key = (signal.code, signal.name)
            history = panel.tables.get(stock_key)
            if history is None:
                history = StockAnalyzerGUI._create_stock_history_table(
                    panel.content, signal
                )
                panel.tables[stock_key] = history
            history.insert(
                "",
                tk.END,
                values=(
                    signal.signal_date,
                    signal.signal,
                    format(signal.close_price, ",.10g"),
                    f"{signal.change_percent:+.2f}%",
                ),
                tags=(
                    "positive"
                    if signal.change_percent > 0
                    else "negative"
                    if signal.change_percent < 0
                    else "neutral",
                ),
            )

    @staticmethod
    def _clear_history_panel(panel: HistoryPanel) -> None:
        for child in panel.content.winfo_children():
            child.destroy()
        panel.tables.clear()

    def _create_history_panel(
        self,
        parent: ttk.Frame,
        title: str,
        column: int,
    ) -> HistoryPanel:
        table = ttk.LabelFrame(
            parent,
            text=title,
            padding=(10, 8),
            style="History.TLabelframe",
        )
        table.grid(row=0, column=column, sticky=tk.NSEW, padx=4, pady=5)
        table.rowconfigure(0, weight=1)
        table.columnconfigure(0, weight=1)
        canvas = tk.Canvas(table, highlightthickness=0)
        scrollbar = ttk.Scrollbar(
            table, orient=tk.VERTICAL, command=canvas.yview
        )
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.grid(row=0, column=0, sticky=tk.NSEW)
        scrollbar.grid(row=0, column=1, sticky=tk.NS)
        content = ttk.Frame(canvas)
        content_window = canvas.create_window(
            (0, 0), window=content, anchor=tk.NW
        )
        content.bind(
            "<Configure>",
            lambda _: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(content_window, width=event.width),
        )
        return HistoryPanel(frame=table, content=content, tables={})

    @staticmethod
    def _create_stock_history_table(
        parent: ttk.Frame,
        signal: TradeSignal,
    ) -> ttk.Treeview:
        table = ttk.LabelFrame(
            parent,
            text=f"{signal.code}｜{signal.name}",
            padding=(6, 5),
            style="History.TLabelframe",
        )
        table.pack(fill=tk.X, expand=True, pady=(0, 8))
        table.columnconfigure(0, weight=1)
        columns = (
            ("date", "訊號日期", 120),
            ("signal", "訊號", 80),
            ("price", "當日收盤價", 120),
            ("change", "相對最新收盤漲跌幅", 160),
        )
        history = ttk.Treeview(
            table,
            columns=tuple(column[0] for column in columns),
            show="headings",
            style="History.Treeview",
        )
        history.tag_configure("positive", foreground="#c62828")
        history.tag_configure("negative", foreground="#2e7d32")
        for column_name, heading, width in columns:
            history.heading(column_name, text=heading)
            history.column(
                column_name,
                width=width,
                minwidth=70,
                anchor=tk.CENTER,
                stretch=True,
            )
        history.grid(row=0, column=0, sticky=tk.NSEW)
        scroll_history = lambda event: parent.master.yview_scroll(
            int(-event.delta / 120) * 5, "units"
        )
        table.bind("<MouseWheel>", scroll_history)
        history.bind("<MouseWheel>", scroll_history)
        return history

    def _set_running(self, status: str) -> None:
        self.running = True
        self.status_var.set(status)
        progress_bar = getattr(self, "progress_bar", None)
        if progress_bar is not None:
            progress_bar.start(10)
        for button in self.run_buttons:
            button.configure(state=tk.DISABLED)

    def _finish(self, status: str) -> None:
        self.running = False
        self.status_var.set(status)
        progress_bar = getattr(self, "progress_bar", None)
        if progress_bar is not None:
            progress_bar.stop()
        for button in self.run_buttons:
            button.configure(state=tk.NORMAL)
        self.export_history_button.configure(
            state=(
                tk.NORMAL
                if self.history_signals is not None
                else tk.DISABLED
            )
        )
        if hasattr(self, "order_session"):
            self._update_order_controls()

    def _update_order_controls(self) -> None:
        connected = self.order_session is not None
        self.order_connect_button.configure(
            state=tk.DISABLED if connected else tk.NORMAL
        )
        self.order_account_combo.configure(
            state="readonly" if connected else tk.DISABLED
        )
        self.order_logout_button.configure(
            state=tk.NORMAL if connected else tk.DISABLED
        )
        self.order_submit_button.configure(
            state=(
                tk.NORMAL
                if connected and self.order_recommendations
                else tk.DISABLED
            )
        )
        self.order_simulation_check.state(
            ["disabled"] if connected else ["!disabled"]
        )

    def _close(self) -> None:
        if self.running:
            messagebox.showwarning(
                "工作流程執行中",
                "請等待目前的工作流程完成後再關閉視窗。",
                parent=self.root,
            )
            return
        if self.order_session is not None:
            try:
                self.order_session.logout()
            except Exception as error:
                logging.getLogger(__name__).exception(
                    "Failed to log out before closing the application."
                )
                if not messagebox.askyesno(
                    "登出失敗",
                    f"無法確認帳戶已登出：{error}\n仍要關閉程式嗎？",
                    parent=self.root,
                ):
                    return
        logging.getLogger().removeHandler(self.log_handler)
        self.root.destroy()


def launch_gui(
    handlers: dict[str, Callable[..., object]],
    app_version: str,
) -> None:
    StockAnalyzerGUI(handlers, app_version).run()
