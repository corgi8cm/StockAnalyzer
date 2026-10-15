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

from src.models import AnalysisConfig, TradeSignal
from src.tracker import BottomRebound, DrawdownRefill, TopPullback

TRACKERS = (DrawdownRefill, BottomRebound, TopPullback)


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
    content: ttk.Frame
    tables: dict[tuple[str, str], ttk.Treeview]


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
            writer, sheet_name="買入訊號", index=False
        )
        report.loc[report["訊號"] == "SELL"].to_excel(
            writer, sheet_name="賣出訊號", index=False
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
        return number
    if field.kind == "date":
        try:
            datetime.strptime(value, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError(
                "日期格式無效，請以 YYYY-MM-DD 格式輸入有效日期。"
            ) from exc
    return value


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
                default=str(Path(__file__).resolve().parent.parent / "api_key.yaml"),
            ),
            Field("api_key_name", "憑證區段名稱", "text", default="SecondKey"),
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
        self.strategy_vars: dict[str, dict[str, tk.BooleanVar]] = {}
        self.run_buttons: list[ttk.Button] = []
        self.running = False
        self.history_file_var = tk.StringVar()
        self.history_signals: list[TradeSignal] | None = None
        self.closed_history: HistoryPanel
        self.open_history: HistoryPanel
        self.history_button: ttk.Button
        self.export_history_button: ttk.Button

        self.log_widget: scrolledtext.ScrolledText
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
        if "vista" not in style.theme_names() and "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure(
            "History.Treeview",
            font=("Segoe UI", 12),
            rowheight=34,
        )
        style.configure(
            "History.Treeview.Heading",
            font=("Segoe UI", 12, "bold"),
            padding=(10, 8),
        )
        style.configure(
            "History.TLabelframe.Label",
            font=("Segoe UI", 13, "bold"),
        )

        container = ttk.Frame(self.root, padding=(20, 16))
        container.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            container,
            text="Stock Analyzer",
            font=("Segoe UI", 22, "bold"),
        ).pack(anchor=tk.W)
        ttk.Label(
            container,
            text=f"Version {self.app_version}",
            foreground="#586174",
        ).pack(anchor=tk.W, pady=(0, 4))
        ttk.Label(
            container,
            text="選擇工作流程、指定檔案後執行。處理期間仍可查看即時紀錄。",
            foreground="#586174",
        ).pack(anchor=tk.W, pady=(2, 14))

        self.notebook = ttk.Notebook(container)
        self.notebook.pack(fill=tk.BOTH, expand=True)
        for form in FORMS:
            self._add_form(form)
        self._add_history_tab()

        footer = ttk.Frame(container)
        footer.pack(fill=tk.X, pady=(12, 5))
        ttk.Label(footer, text="執行紀錄", font=("Segoe UI", 10, "bold")).pack(
            side=tk.LEFT
        )
        ttk.Label(footer, textvariable=self.status_var, foreground="#586174").pack(
            side=tk.RIGHT
        )
        self.log_widget = scrolledtext.ScrolledText(
            container,
            height=9,
            wrap=tk.WORD,
            state=tk.DISABLED,
            font=("Consolas", 9),
        )
        self.log_widget.pack(fill=tk.BOTH, expand=False)

    def _add_form(self, form: Form) -> None:
        action = form.action
        tab = ttk.Frame(self.notebook, padding=(22, 20))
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
            )
            button.pack(side=tk.RIGHT, padx=(8, 0))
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
            foreground="#586174",
        ).pack(anchor=tk.W, pady=(0, 18))

        fields_frame = ttk.Frame(content)
        fields_frame.pack(fill=tk.X)
        form_fields: dict[str, tuple[Field, tk.StringVar]] = {}
        for index, field in enumerate(form.fields):
            row, column = divmod(index, 2)
            grid_column = column * 3
            variable = tk.StringVar(value=field.default)
            form_fields[field.key] = (field, variable)
            ttk.Label(fields_frame, text=field.label).grid(
                row=row, column=grid_column, sticky=tk.W, padx=(0, 10), pady=6
            )
            entry = ttk.Entry(fields_frame, textvariable=variable)
            entry.grid(
                row=row, column=grid_column + 1, sticky=tk.EW, pady=6
            )
            if field.kind in {"file", "save"}:
                ttk.Button(
                    fields_frame,
                    text="瀏覽…",
                    command=lambda field=field, variable=variable: self._browse(
                        field, variable
                    ),
                ).grid(row=row, column=grid_column + 2, padx=(6, 12), pady=6)
        fields_frame.columnconfigure(1, weight=1)
        fields_frame.columnconfigure(4, weight=1)
        if action == "full_analysis":
            form_fields.update(self._add_strategy_controls(content, "analyze"))

        for action_name, _, field_keys in actions:
            self.fields[action_name] = {
                key: form_fields[key] for key in field_keys
            }

        if action == "full_analysis":
            self._add_analysis_guide(content)

    def _add_strategy_controls(
        self, parent: ttk.Frame, action: str
    ) -> dict[str, tuple[Field, tk.StringVar]]:
        variables: dict[str, tk.BooleanVar] = {}
        parameter_fields: dict[str, tuple[Field, tk.StringVar]] = {}
        for tracker in TRACKERS:
            strategy_frame = ttk.LabelFrame(
                parent, text=tracker.NAME, padding=(10, 8)
            )
            strategy_frame.pack(fill=tk.X, pady=(10, 0))
            variable = tk.BooleanVar(value=True)
            variables[tracker.NAME] = variable
            ttk.Checkbutton(
                strategy_frame,
                text=f"啟用 {tracker.NAME}",
                variable=variable,
            ).grid(row=0, column=0, columnspan=4, sticky=tk.W, pady=(0, 4))
            for row, field in enumerate(
                TRACKER_PARAMETER_FIELDS[tracker.NAME], start=1
            ):
                variable = tk.StringVar(value=field.default)
                parameter_fields[field.key] = (field, variable)
                ttk.Label(strategy_frame, text=field.label).grid(
                    row=row, column=0, sticky=tk.W, padx=(0, 12), pady=4
                )
                ttk.Entry(
                    strategy_frame, textvariable=variable, width=16
                ).grid(row=row, column=1, sticky=tk.W, pady=4)
            if tracker is DrawdownRefill:
                description = (
                    "若未啟用底部反彈，拉回策略會以分析區間第一日收盤價"
                    "作為初始參考價。"
                )
                ttk.Label(
                    strategy_frame,
                    text=description,
                    foreground="#586174",
                ).grid(
                    row=1,
                    column=2,
                    columnspan=2,
                    sticky=tk.W,
                    padx=(16, 0),
                )
        self.strategy_vars[action] = variables
        return parameter_fields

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
            "買賣條件（比較每個交易日的指標變化；各策略門檻可在上方個別調整）\n"
            "• 買入策略：收盤價低於前次買入價的上方「拉回觸發比例」；"
            f"或符合底部反彈條件：長期 RSI ≤ "
            f"{rebound.long_rsi_restriction:g}（VIP ≤ "
            f"{vip_rebound.long_rsi_restriction:g}）、BIAS 上升、收盤價上升，"
            f"且 RSI 變化 > {rebound.rsi_diff_restriction:g}。\n"
            f"• 賣出策略：長期 RSI ≥ {pullback.long_rsi_restriction:g} 且 BIAS 下降。\n"
            "• 最終訊號：買入策略與賣出策略分別投票；買入票數較多為買入，"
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
            foreground="#303846",
        ).pack(anchor=tk.W, fill=tk.X)

    def _add_history_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=(22, 20))
        self.notebook.add(tab, text="買賣紀錄查詢")
        ttk.Label(
            tab,
            text=(
                "選擇 analyze 產生的分析結果活頁簿。每支股票只整理最新一段連續的"
                "買入或賣出訊號：買入列於左側，賣出列於右側；每支股票各自使用一個表格。"
            ),
            wraplength=850,
            foreground="#586174",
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

        self.running = True
        self.history_signals = None
        self.status_var.set("讀取分析結果…")
        for button in self.run_buttons:
            button.configure(state=tk.DISABLED)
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

        self.running = True
        self.status_var.set("輸出整理結果…")
        for button in self.run_buttons:
            button.configure(state=tk.DISABLED)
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
        for key, (field, variable) in self.fields[action].items():
            try:
                values[key] = _parse_field_value(field, variable.get())
            except ValueError as error:
                messagebox.showerror("輸入無效", str(error), parent=self.root)
                return

        if action in self.strategy_vars:
            values["enabled_trackers"] = [
                name
                for name, variable in self.strategy_vars[action].items()
                if variable.get()
            ]

        if action not in self.handlers:
            messagebox.showerror("設定錯誤", f"未設定「{action}」工作流程。", parent=self.root)
            return
        self.running = True
        self.status_var.set("執行中…")
        for button in self.run_buttons:
            button.configure(state=tk.DISABLED)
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
        return HistoryPanel(content=content, tables={})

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
        return history

    def _finish(self, status: str) -> None:
        self.running = False
        self.status_var.set(status)
        for button in self.run_buttons:
            button.configure(state=tk.NORMAL)
        self.export_history_button.configure(
            state=(
                tk.NORMAL
                if self.history_signals is not None
                else tk.DISABLED
            )
        )

    def _close(self) -> None:
        if self.running:
            messagebox.showwarning(
                "工作流程執行中",
                "請等待目前的工作流程完成後再關閉視窗。",
                parent=self.root,
            )
            return
        logging.getLogger().removeHandler(self.log_handler)
        self.root.destroy()


def launch_gui(
    handlers: dict[str, Callable[..., object]],
    app_version: str,
) -> None:
    StockAnalyzerGUI(handlers, app_version).run()
