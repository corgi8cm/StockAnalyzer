"""Tkinter interface for the stock analysis workflows."""

from __future__ import annotations

import logging
import queue
import threading
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
import tkinter as tk
from typing import Callable


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str = "file"
    required: bool = True
    default: str = ""
    filetypes: tuple[tuple[str, str], ...] = (("所有檔案", "*.*"),)


@dataclass(frozen=True)
class Form:
    title: str
    action: str
    description: str
    button: str
    fields: tuple[Field, ...]


FORMS = (
    Form(
        title="基本面報表",
        action="fundamentals",
        description="選取三份財報 CSV，合併產生基本面 Excel 報表。",
        button="產生基本面報表",
        fields=(
            Field("income", "損益表 CSV"),
            Field("balance", "資產負債表 CSV"),
            Field("cash", "現金流量表 CSV"),
            Field("output", "輸出報表", "save", default="fundamentals_report.xlsx"),
        ),
    ),
    Form(
        title="篩選股票清單",
        action="filter",
        description="依基本面條件篩選並排序，輸出可供後續下載的股票清單。",
        button="篩選並匯出",
        fields=(
            Field(
                "fundamentals_report",
                "基本面報表",
                filetypes=(("Excel 活頁簿", "*.xlsx *.xls"),),
            ),
            Field("num", "最多保留檔數", "number", default="200"),
            Field("output", "輸出清單", "save", default="filtered_fundamentals.xlsx"),
        ),
    ),
    Form(
        title="完整分析流程",
        action="full_analysis",
        description=(
            "依序執行 get_data → calculate → analyze。股票資料、技術計算及分析報表"
            "會以指定日期命名，儲存在程式目前工作資料夾；VIP 清單可選填。"
        ),
        button="下載 → 計算 → 分析",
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
        self.run_buttons: list[ttk.Button] = []
        self.running = False
        self.history_file_var = tk.StringVar()
        self.buy_history: ttk.Frame
        self.sell_history: ttk.Frame
        self.history_button: ttk.Button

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
        ttk.Label(
            tab,
            text=form.description,
            wraplength=850,
            foreground="#586174",
        ).pack(anchor=tk.W, pady=(0, 18))

        fields_frame = ttk.Frame(tab)
        fields_frame.pack(fill=tk.X)
        form_fields: dict[str, tuple[Field, tk.StringVar]] = {}
        for row, field in enumerate(form.fields):
            variable = tk.StringVar(value=field.default)
            form_fields[field.key] = (field, variable)
            ttk.Label(fields_frame, text=field.label).grid(
                row=row, column=0, sticky=tk.W, padx=(0, 14), pady=8
            )
            entry = ttk.Entry(fields_frame, textvariable=variable)
            entry.grid(row=row, column=1, sticky=tk.EW, pady=8)
            if field.kind in {"file", "save"}:
                ttk.Button(
                    fields_frame,
                    text="瀏覽…",
                    command=lambda field=field, variable=variable: self._browse(
                        field, variable
                    ),
                ).grid(row=row, column=2, padx=(8, 0), pady=8)
            fields_frame.columnconfigure(1, weight=1)
        self.fields[action] = form_fields

        button = ttk.Button(
            tab,
            text=form.button,
            command=lambda action=action: self._start(action),
        )
        button.pack(anchor=tk.E, pady=(20, 0))
        self.run_buttons.append(button)

    def _add_history_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=(22, 20))
        self.notebook.add(tab, text="買賣紀錄查詢")
        ttk.Label(
            tab,
            text=(
                "選擇 analyze 產生的分析結果活頁簿，每支股票各自以一個表格顯示"
                "最近一段連續買入或賣出訊號及當日收盤價；無訊號日期不會中斷連續段。"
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

        results_frame = ttk.Frame(tab)
        results_frame.pack(fill=tk.BOTH, expand=True)
        results_frame.rowconfigure(0, weight=1)
        results_frame.columnconfigure(0, weight=1)
        results_frame.columnconfigure(1, weight=1)
        self.buy_history = self._create_history_panel(
            results_frame, "買入紀錄", "buy"
        )
        self.sell_history = self._create_history_panel(
            results_frame, "賣出紀錄", "sell"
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
        self.status_var.set("讀取分析結果…")
        for button in self.run_buttons:
            button.configure(state=tk.DISABLED)
        for history in (self.buy_history, self.sell_history):
            for child in history.winfo_children():
                child.destroy()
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
            value = variable.get().strip()
            if not value and not field.required:
                values[key] = None
                continue
            if not value:
                messagebox.showerror("資料不完整", f"請填寫「{field.label}」。", parent=self.root)
                return
            if field.kind == "file" and not Path(value).is_file():
                messagebox.showerror(
                    "找不到檔案",
                    f"「{field.label}」指定的檔案不存在：\n{value}",
                    parent=self.root,
                )
                return
            if field.kind == "save" and not Path(value).parent.is_dir():
                messagebox.showerror(
                    "輸出位置無效",
                    f"輸出資料夾不存在：\n{Path(value).parent}",
                    parent=self.root,
                )
                return
            if field.kind == "number":
                try:
                    number = int(value)
                except ValueError:
                    messagebox.showerror(
                        "數值無效", f"「{field.label}」必須是正整數。", parent=self.root
                    )
                    return
                if number <= 0:
                    messagebox.showerror(
                        "數值無效", f"「{field.label}」必須大於 0。", parent=self.root
                    )
                    return
                values[key] = number
            elif field.kind == "date":
                try:
                    datetime.strptime(value, "%Y-%m-%d")
                except ValueError:
                    messagebox.showerror(
                        "日期格式無效",
                        "請以 YYYY-MM-DD 格式輸入有效日期。",
                        parent=self.root,
                    )
                    return
                values[key] = value
            else:
                values[key] = value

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
                stock_rows: dict[
                    str, dict[tuple[str, str], list[tuple[str, str, str, str, str]]]
                ] = {"買入": {}, "賣出": {}}
                for row in message:
                    if not isinstance(row, tuple) or len(row) != 5:
                        continue
                    if row[2] not in stock_rows:
                        continue
                    stock_key = (row[0], row[1])
                    stock_rows[row[2]].setdefault(stock_key, []).append(row)
                for action, panel in (
                    ("買入", self.buy_history),
                    ("賣出", self.sell_history),
                ):
                    for (code, name), rows in stock_rows[action].items():
                        self._add_stock_history_table(
                            panel, code, name, action, rows
                        )
                if message:
                    status = f"載入完成，共 {len(message)} 筆訊號"
                    notification = f"已顯示最近連續訊號，共 {len(message)} 筆。"
                else:
                    status = "查無買賣訊號"
                    notification = "此分析結果沒有買入或賣出訊號。"
                self._finish(status)
                self._append_log(notification)
                messagebox.showinfo(
                    "整理完成",
                    notification,
                    parent=self.root,
                )
        self.root.after(100, self._drain_messages)

    def _append_log(self, message: str) -> None:
        self.log_widget.configure(state=tk.NORMAL)
        self.log_widget.insert(tk.END, f"{message}\n")
        self.log_widget.see(tk.END)
        self.log_widget.configure(state=tk.DISABLED)

    def _create_history_panel(
        self,
        parent: ttk.Frame,
        title: str,
        action: str,
    ) -> ttk.Frame:
        table = ttk.LabelFrame(
            parent,
            text=title,
            padding=(10, 8),
            style="History.TLabelframe",
        )
        column = 0 if action == "buy" else 1
        table.grid(row=0, column=column, sticky=tk.NSEW, padx=4, pady=5)
        table.rowconfigure(0, weight=1)
        table.columnconfigure(0, weight=1)
        canvas = tk.Canvas(table, highlightthickness=0, borderwidth=0)
        vertical_scroll = ttk.Scrollbar(
            table, orient=tk.VERTICAL, command=canvas.yview
        )
        canvas.configure(yscrollcommand=vertical_scroll.set)
        content = ttk.Frame(canvas)
        canvas_window = canvas.create_window(
            (0, 0), window=content, anchor=tk.NW
        )
        content.bind(
            "<Configure>",
            lambda event: canvas.configure(
                scrollregion=(0, 0, event.width, event.height)
            ),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(canvas_window, width=event.width),
        )
        canvas.grid(row=0, column=0, sticky=tk.NSEW)
        vertical_scroll.grid(row=0, column=1, sticky=tk.NS)
        return content

    def _add_stock_history_table(
        self,
        parent: ttk.Frame,
        code: str,
        name: str,
        action: str,
        rows: list[tuple[str, str, str, str, str]],
    ) -> None:
        tag = "buy" if action == "買入" else "sell"
        table = ttk.LabelFrame(
            parent,
            text=f"{code}｜{name}（{len(rows)} 筆）",
            padding=(8, 6),
            style="History.TLabelframe",
        )
        table.pack(fill=tk.X, padx=4, pady=5)
        table.columnconfigure(0, weight=1)
        history = ttk.Treeview(
            table,
            columns=("date", "close"),
            show="headings",
            height=min(len(rows), 8),
            style="History.Treeview",
        )
        for column_name, heading, width in (
            ("date", "訊號日期", 120),
            ("close", "當日收盤價", 120),
        ):
            history.heading(column_name, text=heading)
            history.column(
                column_name,
                width=width,
                minwidth=70,
                anchor=tk.CENTER,
                stretch=True,
            )
        history.tag_configure(
            tag, foreground="#b42318" if tag == "buy" else "#137333"
        )
        for row in rows:
            history.insert(
                "",
                tk.END,
                values=(row[3], row[4]),
                tags=(tag,),
            )
        vertical_scroll = ttk.Scrollbar(
            table, orient=tk.VERTICAL, command=history.yview
        )
        history.configure(yscrollcommand=vertical_scroll.set)
        history.grid(row=0, column=0, sticky=tk.NSEW)
        vertical_scroll.grid(row=0, column=1, sticky=tk.NS)

    def _finish(self, status: str) -> None:
        self.running = False
        self.status_var.set(status)
        for button in self.run_buttons:
            button.configure(state=tk.NORMAL)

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
