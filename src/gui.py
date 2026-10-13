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
        title="下載股票資料",
        action="get_data",
        description="透過 Shioaji 更新指定股票清單的 K 線資料；需先設定 API 憑證。",
        button="登入並下載",
        fields=(
            Field(
                "from_list",
                "股票清單",
                filetypes=(("Excel 活頁簿", "*.xlsx *.xls"),),
            ),
            Field("date", "資料日期 (YYYY-MM-DD)", "date", default=date.today().isoformat()),
            Field("duration", "回溯天數", "number", default="60"),
            Field(
                "api_key",
                "API 憑證 YAML",
                filetypes=(("YAML 檔案", "*.yaml *.yml"),),
                default=str(Path(__file__).resolve().parent.parent / "api_key.yaml"),
            ),
            Field("api_key_name", "憑證區段名稱", "text", default="SecondKey"),
        ),
    ),
    Form(
        title="計算技術指標",
        action="calculate",
        description="讀取股票資料活頁簿，計算 RSI、乖離率與漲幅並輸出報表。",
        button="開始計算",
        fields=(
            Field(
                "stock_data",
                "股票資料",
                filetypes=(("Excel 活頁簿", "*.xlsx *.xls"),),
            ),
            Field("duration", "指標回溯天數", "number", default="30"),
        ),
    ),
    Form(
        title="分析買賣訊號",
        action="analyze",
        description="使用計算報表與股票資料產生最終分析；VIP 清單為選填。",
        button="開始分析",
        fields=(
            Field(
                "calculate_report",
                "技術計算報表",
                filetypes=(("Excel 活頁簿", "*.xlsx *.xls"),),
            ),
            Field(
                "stock_data",
                "股票資料",
                filetypes=(("Excel 活頁簿", "*.xlsx *.xls"),),
            ),
            Field(
                "vip",
                "VIP 股票清單 (選填)",
                required=False,
                filetypes=(("Excel 活頁簿", "*.xlsx *.xls"),),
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

    def __init__(self, handlers: dict[str, Callable[..., None]]) -> None:
        self.handlers = handlers
        self.root = tk.Tk()
        self.root.title("Stock Analyzer｜台股分析工具")
        self.root.geometry("1020x760")
        self.root.minsize(860, 640)
        self.root.protocol("WM_DELETE_WINDOW", self._close)

        self.messages: queue.Queue[tuple[str, str]] = queue.Queue()
        self.fields: dict[str, dict[str, tuple[Field, tk.StringVar]]] = {}
        self.run_buttons: list[ttk.Button] = []
        self.running = False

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

        container = ttk.Frame(self.root, padding=(20, 16))
        container.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            container,
            text="Stock Analyzer",
            font=("Segoe UI", 22, "bold"),
        ).pack(anchor=tk.W)
        ttk.Label(
            container,
            text="選擇工作流程、指定檔案後執行。處理期間仍可查看即時紀錄。",
            foreground="#586174",
        ).pack(anchor=tk.W, pady=(2, 14))

        self.notebook = ttk.Notebook(container)
        self.notebook.pack(fill=tk.BOTH, expand=True)
        for form in FORMS:
            self._add_form(form)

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
                self._append_log(message)
            elif kind == "error":
                self._append_log(f"錯誤：{message}")
                self._finish("執行失敗")
                messagebox.showerror("執行失敗", message, parent=self.root)
            elif kind == "success":
                self._append_log(message)
                self._finish("完成")
                messagebox.showinfo("完成", message, parent=self.root)
        self.root.after(100, self._drain_messages)

    def _append_log(self, message: str) -> None:
        self.log_widget.configure(state=tk.NORMAL)
        self.log_widget.insert(tk.END, f"{message}\n")
        self.log_widget.see(tk.END)
        self.log_widget.configure(state=tk.DISABLED)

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


def launch_gui(handlers: dict[str, Callable[..., None]]) -> None:
    StockAnalyzerGUI(handlers).run()
