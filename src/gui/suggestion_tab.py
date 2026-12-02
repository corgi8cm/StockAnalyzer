"""Suggestion tab: buy and sell suggestions from an analysis result."""

from __future__ import annotations

import tkinter as tk
from functools import partial
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from src.gui.base import GuiBase
from src.paths import OUTPUT_DIRNAME
from src.suggestions import (
    BUY_MIN_CLOSED_TRADES,
    BUY_WIN_RATE_THRESHOLD,
    SELL_GROSS_RETURN_THRESHOLD,
    TradeSuggestions,
)


class SuggestionTab(GuiBase):
    """Load an analysis result and list the filtered suggestions."""

    suggestion_file_var: tk.StringVar
    suggestion_button: ttk.Button
    buy_suggestion_table: ttk.Treeview
    sell_suggestion_table: ttk.Treeview

    def _add_suggestion_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=(26, 24))
        self.notebook.add(tab, text="買賣建議")
        ttk.Label(
            tab,
            text=(
                f"買入建議：最近一段連續訊號為買入，已平倉交易至少 {BUY_MIN_CLOSED_TRADES} 筆，"
                f"且已平倉勝率超過 {BUY_WIN_RATE_THRESHOLD:.1f}%（以扣除成本後的淨報酬判斷）；"
                "同一天依近 20 日波動度（或 rules.yaml 自訂的排序）由高到低排序，"
                "即建議的買進順序；rules.yaml 的篩選條件不符合的股票不列入。"
                "「今日配置」是依分析時設定的可用資金與每筆金額，今天要買的股數。\n"
                f"賣出建議：最近一段連續訊號為賣出，且以前一段連續買入訊號收盤價的平均"
                f"對比最新一次賣出訊號收盤價計算的毛報酬大於 "
                f"{SELL_GROSS_RETURN_THRESHOLD:.0f}%。\n"
                "目標價：買入建議為最近一次買入訊號當日的目標價，賣出建議為前一段"
                "最後一次買入訊號當日的目標價（依計算步驟選擇的目標價策略）。"
            ),
            wraplength=900,
            foreground="#334155",
        ).pack(anchor=tk.W, pady=(0, 14))

        file_row = ttk.Frame(tab)
        file_row.pack(fill=tk.X, pady=(0, 12))
        ttk.Label(file_row, text="分析結果檔案").pack(side=tk.LEFT, padx=(0, 14))
        ttk.Entry(file_row, textvariable=self.suggestion_file_var).pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )
        ttk.Button(
            file_row,
            text="瀏覽…",
            command=self._browse_suggestion_file,
        ).pack(side=tk.LEFT, padx=(8, 0))
        self.suggestion_button = ttk.Button(
            file_row,
            text="載入建議",
            command=self._load_suggestions,
            style="Primary.TButton",
        )
        self.suggestion_button.pack(side=tk.LEFT, padx=(8, 0))
        self.run_buttons.append(self.suggestion_button)

        self.buy_suggestion_table = self._create_suggestion_table(
            tab,
            "買入建議",
            (
                ("code", "股票代號", 90),
                ("name", "股票名稱", 120),
                ("date", "最近買入日", 110),
                ("count", "連續買入次數", 110),
                ("price", "買入收盤價", 100),
                ("target", "目標價（漲幅）", 140),
                ("win_rate", "已平倉勝率", 130),
                ("return", "累計淨報酬", 110),
                ("volatility", "波動度", 80),
                ("allocation", "今日配置", 130),
                ("strategies", "判斷策略", 220),
            ),
        )
        self.sell_suggestion_table = self._create_suggestion_table(
            tab,
            "賣出建議",
            (
                ("code", "股票代號", 90),
                ("name", "股票名稱", 120),
                ("date", "最新賣出日", 110),
                ("price", "賣出收盤價", 100),
                ("buys", "連續買入（次數／期間）", 230),
                ("average", "平均買入價", 110),
                ("target", "買入目標價", 110),
                ("return", "毛報酬", 100),
                ("strategies", "判斷策略", 220),
            ),
        )

    @staticmethod
    def _create_suggestion_table(
        parent: ttk.Frame,
        title: str,
        columns: tuple[tuple[str, str, int], ...],
    ) -> ttk.Treeview:
        frame = ttk.LabelFrame(
            parent, text=title, padding=(6, 5), style="History.TLabelframe"
        )
        frame.pack(fill=tk.BOTH, expand=True, pady=(0, 10))
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        table = ttk.Treeview(
            frame,
            columns=tuple(column[0] for column in columns),
            show="headings",
            style="History.Treeview",
            height=6,
        )
        table.tag_configure("positive", foreground="#c62828")
        table.tag_configure("negative", foreground="#2e7d32")
        for column_name, heading, width in columns:
            table.heading(column_name, text=heading)
            table.column(column_name, width=width, minwidth=70, anchor=tk.CENTER, stretch=True)
        scrollbar = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=table.yview)
        table.configure(yscrollcommand=scrollbar.set)
        table.grid(row=0, column=0, sticky=tk.NSEW)
        scrollbar.grid(row=0, column=1, sticky=tk.NS)
        return table

    def _browse_suggestion_file(self) -> None:
        path = filedialog.askopenfilename(
            title="選擇分析結果檔案",
            filetypes=(("Excel 活頁簿", "*.xlsx *.xls"),),
            # Where the analysis results are written.
            initialdir=Path(OUTPUT_DIRNAME).resolve(),
        )
        if path:
            self.suggestion_file_var.set(path)

    def _load_suggestions(self) -> None:
        if self.running:
            return
        path = self.suggestion_file_var.get().strip()
        if not path:
            messagebox.showerror("資料不完整", "請選擇分析結果檔案。", parent=self.root)
            return
        if not Path(path).is_file():
            messagebox.showerror(
                "找不到檔案", f"分析結果檔案不存在：\n{path}", parent=self.root
            )
            return
        handler = self.handlers.get("trade_suggestions")
        if handler is None:
            messagebox.showerror("設定錯誤", "未設定買賣建議功能。", parent=self.root)
            return
        self._set_running("產生買賣建議…")
        self.messages.put(("log", f"產生買賣建議：{path}"))
        self._run_in_background(
            partial(handler, path),
            "suggestions_success",
            f"Failed to build trade suggestions: {path}",
        )

    def _on_suggestions_success(self, message: object) -> None:
        if not isinstance(message, TradeSuggestions):
            self._fail("買賣建議回傳格式不正確。")
            return
        self._show_suggestions(message)

    def _show_suggestions(self, suggestions: TradeSuggestions) -> None:
        for table in (self.buy_suggestion_table, self.sell_suggestion_table):
            table.delete(*table.get_children())
        plan = suggestions.allocation
        allocated = {} if plan is None else {
            item.suggestion.code: (rank, item) for rank, item in enumerate(plan.buys, start=1)
        }
        waiting = set() if plan is None else {s.code for s in plan.waiting}
        rank_display = suggestions.rank
        self.buy_suggestion_table.heading("volatility", text=rank_display.column)
        for buy in suggestions.buys:
            if buy.code in allocated:
                rank, item = allocated[buy.code]
                allocation = f"第 {rank} 筆：{item.shares:,} 股"
            else:
                allocation = "候補" if buy.code in waiting else "—"
            self.buy_suggestion_table.insert(
                "",
                tk.END,
                values=(
                    buy.code,
                    buy.name,
                    buy.signal_date.isoformat(),
                    buy.buy_count,
                    format(buy.close_price, ",.10g"),
                    "—"
                    if buy.target_price is None or buy.target_upside_percent is None
                    else f"{buy.target_price:,.2f}（{buy.target_upside_percent:+.2f}%）",
                    f"{buy.win_rate:.1f}%（{buy.wins}/{buy.closed_trades}）",
                    f"{buy.cumulative_net_return:+.2f}%",
                    rank_display.value(buy),
                    allocation,
                    buy.strategies or "—",
                ),
                tags=("positive" if buy.cumulative_net_return > 0
                      else "negative" if buy.cumulative_net_return < 0 else "",),
            )
        for sell in suggestions.sells:
            self.sell_suggestion_table.insert(
                "",
                tk.END,
                values=(
                    sell.code,
                    sell.name,
                    sell.sell_date.isoformat(),
                    format(sell.sell_price, ",.10g"),
                    f"{sell.buy_count} 次（{sell.buy_start_date.isoformat()}～"
                    f"{sell.buy_end_date.isoformat()}）",
                    f"{sell.average_buy_price:,.2f}",
                    "—" if sell.target_price is None else f"{sell.target_price:,.2f}",
                    f"{sell.gross_return_percent:+.2f}%",
                    sell.strategies or "—",
                ),
                tags=("positive",),
            )
        status = f"買入建議 {len(suggestions.buys)} 檔、賣出建議 {len(suggestions.sells)} 檔"
        if plan is not None and plan.buys:
            status += f"；今日配置 {len(plan.buys)} 筆，約 {plan.total_cost:,.0f} 元"
        self._finish(status)
        self._append_log(status)
