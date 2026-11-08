"""History tab: the latest consecutive signals of each stock."""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Mapping

from src.gui.base import GuiBase
from src.gui_forms import _write_trade_history_report
from src.models import TradeSignal
from src.paths import OUTPUT_DIRNAME
from src.trade_report import StockPerformance, TradeHistory


@dataclass
class HistoryPanel:
    frame: ttk.LabelFrame
    content: ttk.Frame
    tables: dict[tuple[str, str], ttk.Treeview]


def export_trade_history(path: Path, signals: list[TradeSignal]) -> str:
    """Write ``signals`` to ``path`` and return the path for the status line."""
    _write_trade_history_report(path, signals)
    return str(path)


class HistoryTab(GuiBase):
    """Load an analysis result and list each stock's latest signal run."""

    history_file_var: tk.StringVar
    history_signals: list[TradeSignal] | None
    closed_history: HistoryPanel
    open_history: HistoryPanel
    history_button: ttk.Button
    export_history_button: ttk.Button
    history_signal_buttons: dict[str, ttk.Button]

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

    def _browse_history_file(self) -> None:
        path = filedialog.askopenfilename(
            title="選擇分析結果檔案",
            filetypes=(("Excel 活頁簿", "*.xlsx *.xls"),),
            # Where the analysis results are written.
            initialdir=Path(OUTPUT_DIRNAME).resolve(),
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
        self._run_in_background(
            partial(handler, path),
            "history_success",
            f"Failed to summarize analyze report: {path}",
        )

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
        self._run_in_background(
            partial(export_trade_history, Path(path), list(self.history_signals)),
            "history_export_success",
            f"Failed to export trade history report: {path}",
        )

    def _on_history_success(self, message: object) -> None:
        performance: dict[str, StockPerformance] = {}
        if isinstance(message, TradeHistory):
            performance = message.performance
            message = message.signals
        if not isinstance(message, list):
            self._fail("分析結果整理器回傳格式不正確。")
            return
        if not all(isinstance(row, TradeSignal) for row in message):
            self._fail("分析結果整理器回傳的訊號資料格式不正確。")
            return
        try:
            self._populate_trade_history(
                self.closed_history, self.open_history, message, performance
            )
        except ValueError as error:
            self._fail(str(error), "資料格式錯誤")
            return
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

    def _on_history_export_success(self, message: object) -> None:
        self._finish("匯出完成")
        self._append_log(f"買賣紀錄整理結果已輸出：{message}")
        messagebox.showinfo(
            "輸出完成",
            f"買賣紀錄整理結果已輸出：\n{message}",
            parent=self.root,
        )

    @classmethod
    def _populate_trade_history(
        cls,
        closed_history: HistoryPanel,
        open_history: HistoryPanel,
        signals: list[TradeSignal],
        performance: Mapping[str, StockPerformance] | None = None,
    ) -> None:
        performance = performance or {}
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
                history = cls._create_stock_history_table(
                    panel.content, signal, performance.get(signal.code)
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
                    signal.strategies or "—",
                    signal.us_market or "—",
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
        performance: StockPerformance | None = None,
    ) -> ttk.Treeview:
        title = f"{signal.code}｜{signal.name}"
        if performance is not None and performance.trades:
            title += f"｜{performance.describe()}"
        table = ttk.LabelFrame(
            parent,
            text=title,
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
            ("strategies", "判斷策略", 220),
            ("us_market", "前一交易日美股", 420),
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

        def scroll_history(event: tk.Event[tk.Misc]) -> None:
            # parent.master is the scrollable canvas hosting the history panel.
            parent.master.yview_scroll(  # type: ignore[attr-defined]
                int(-event.delta / 120) * 5, "units"
            )

        table.bind("<MouseWheel>", scroll_history)
        history.bind("<MouseWheel>", scroll_history)
        return history

    def _refresh_controls(self) -> None:
        super()._refresh_controls()
        self.export_history_button.configure(
            state=(
                tk.NORMAL
                if self.history_signals is not None
                else tk.DISABLED
            )
        )
