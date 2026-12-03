"""Rule trial tab: try a formula on an analysis result before writing it
into ``rules.yaml``."""

from __future__ import annotations

import tkinter as tk
from functools import partial
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from src.constants import ANALYZE_RESULT_FILENAME_SUFFIX
from src.gui.base import GuiBase
from src.paths import OUTPUT_DIRNAME
from src.rule_trial import (
    PeriodStats,
    RandomComparison,
    TrialResult,
    TrialRules,
    compile_trial_rules,
)
from src.rules import EXIT_VARIABLES, FUNCTIONS, VARIABLES, RuleError

_FORMULA_FIELDS = (("buy", "買入條件"), ("sell", "賣出條件"), ("exit", "出場條件"))
# Tk wraps at spaces first, so the Chinese text avoids them.
_INTRO = (
    "寫進rules.yaml之前先用分析結果的期間回測：買入／賣出條件會和現有策略一起投票，也單獨回測；"
    "出場條件決定何時賣出。前後兩半都比較好、也勝過隨機挑選，才比較可信。寫法見README。"
)
_HINT = (
    "例如　買入 rsi(14) < 30 and close > ma(close, 60)　賣出 rsi(14) >= 70　"
    "出場 sell_signal and profit > 0（出場另可用 " + "、".join(EXIT_VARIABLES) + "）\n"
    "數值：" + "、".join(VARIABLES) + "　函式：" + "、".join(FUNCTIONS)
    + "　運算：+ - * /、比較、and／or／not"
)
_COLUMNS = (
    ("version", "版本", 160),
    ("period", "期間", 80),
    ("buys", "買進次數", 90),
    ("closed", "已平倉", 80),
    ("win_rate", "勝率", 80),
    ("average", "平均淨報酬", 105),
    ("per_day", "每持有日", 90),
    ("open", "持倉中（平均）", 150),
    ("all", "全部平均", 95),
    ("random", "隨機挑選", 95),
    ("beaten", "勝過隨機", 90),
)


def latest_analysis_result(folder: Path) -> Path | None:
    """The newest analysis result in ``folder``, if any."""
    results = sorted(folder.glob(f"*{ANALYZE_RESULT_FILENAME_SUFFIX}"))
    return results[-1] if results else None


def _percent(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:+.{digits}f}%"


def trial_row_values(
    version: str, period: str, stats: PeriodStats, random: RandomComparison
) -> tuple[str, ...]:
    """One line of the result table."""
    return (
        version,
        period,
        f"{stats.buys:,}",
        f"{stats.closed:,}",
        "—" if stats.win_rate is None else f"{stats.win_rate:.1f}%",
        _percent(stats.average_net),
        _percent(stats.per_day, 3),
        f"{stats.open_count:,}（{_percent(stats.open_average)}）" if stats.open_count else "0",
        _percent(stats.all_average),
        _percent(random.all_average),
        "—" if random.beaten_share is None else f"{random.beaten_share:.0%}",
    )


def trial_summary(result: TrialResult) -> str:
    """The text under the inputs: periods, settings, versions and notes."""
    spans = "、".join(
        f"{name} {start.isoformat()}～{end.isoformat()}"
        for name, (start, end) in result.periods.items()
    )
    draws = next(iter(result.rows[0].random.values())).draws if result.rows else 0
    return "\n".join([
        f"{result.stocks} 檔股票，{spans}（依進場日）；{result.backtest.describe()}。",
        "淨報酬已扣成本；全部平均含持倉中部位；隨機挑選把訊號套到隨機另一檔股票"
        f"（{draws} 次，時間和次數不變）；勝過隨機：全部平均高於幾成的隨機結果"
        "（紅色九成以上，綠色五成以下）。",
        *result.notes,
    ])


class RuleTrialTab(GuiBase):
    """Enter buy, sell and exit formulas and compare their backtest with the
    analysis's own signals, over both halves of the period and against
    random picks."""

    trial_file_var: tk.StringVar
    trial_formula_vars: dict[str, tk.StringVar]
    trial_button: ttk.Button
    trial_table: ttk.Treeview
    trial_summary_var: tk.StringVar

    def _add_rule_trial_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=(26, 18))
        self.notebook.add(tab, text="試算規則")
        intro = ttk.Label(tab, text=_INTRO, wraplength=1150, foreground="#334155")
        intro.pack(anchor=tk.W, pady=(0, 10))

        inputs = ttk.Frame(tab)
        inputs.pack(fill=tk.X)
        inputs.columnconfigure(1, weight=1)
        ttk.Label(inputs, text="分析結果檔案").grid(row=0, column=0, sticky=tk.W, padx=(0, 14))
        ttk.Entry(inputs, textvariable=self.trial_file_var).grid(row=0, column=1, sticky=tk.EW)
        ttk.Button(inputs, text="瀏覽…", command=self._browse_trial_file).grid(
            row=0, column=2, sticky=tk.EW, padx=(8, 0)
        )
        for row, (key, label) in enumerate(_FORMULA_FIELDS, start=1):
            ttk.Label(inputs, text=label).grid(row=row, column=0, sticky=tk.W, padx=(0, 14))
            ttk.Entry(
                inputs, textvariable=self.trial_formula_vars[key], font=("Consolas", 12)
            ).grid(row=row, column=1, sticky=tk.EW, pady=(6, 0))
        self.trial_button = ttk.Button(
            inputs, text="試算", command=self._start_rule_trial, style="Primary.TButton"
        )
        self.trial_button.grid(row=1, column=2, rowspan=3, sticky=tk.NSEW, padx=(8, 0), pady=(6, 0))
        self.run_buttons.append(self.trial_button)
        hint = ttk.Label(
            tab, text=_HINT, foreground="#64748b", font=("Segoe UI", 10), wraplength=1150
        )
        hint.pack(anchor=tk.W, pady=(6, 8))
        summary = ttk.Label(
            tab,
            textvariable=self.trial_summary_var,
            wraplength=1150,
            foreground="#334155",
            font=("Segoe UI", 11),
        )
        summary.pack(anchor=tk.W, pady=(0, 8))
        texts = [intro, hint, summary]
        tab.bind(
            "<Configure>",
            lambda event: [
                label.configure(wraplength=max(400, event.width - 60)) for label in texts
            ],
        )

        frame = ttk.Frame(tab)
        frame.pack(fill=tk.BOTH, expand=True)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        self.trial_table = ttk.Treeview(
            frame,
            columns=tuple(column for column, _, _ in _COLUMNS),
            show="headings",
            style="History.Treeview",
            height=12,
        )
        self.trial_table.tag_configure("shaded", background="#eef2f7")
        self.trial_table.tag_configure("better", foreground="#c62828")
        self.trial_table.tag_configure("worse", foreground="#2e7d32")
        for column, heading, width in _COLUMNS:
            self.trial_table.heading(column, text=heading)
            self.trial_table.column(column, width=width, minwidth=60, anchor=tk.CENTER, stretch=True)
        scrollbar = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=self.trial_table.yview)
        self.trial_table.configure(yscrollcommand=scrollbar.set)
        self.trial_table.grid(row=0, column=0, sticky=tk.NSEW)
        scrollbar.grid(row=0, column=1, sticky=tk.NS)

    def _browse_trial_file(self) -> None:
        path = filedialog.askopenfilename(
            title="選擇分析結果檔案",
            filetypes=(("分析結果", f"*{ANALYZE_RESULT_FILENAME_SUFFIX}"),),
            initialdir=Path(OUTPUT_DIRNAME).resolve(),
        )
        if path:
            self.trial_file_var.set(path)

    def _trial_rules(self) -> TrialRules:
        return TrialRules(**{key: var.get() for key, var in self.trial_formula_vars.items()})

    def _start_rule_trial(self) -> None:
        if self.running:
            return
        path = self.trial_file_var.get().strip()
        if not path or not Path(path).is_file():
            messagebox.showerror(
                "找不到檔案", f"請選擇存在的分析結果檔案：\n{path}", parent=self.root
            )
            return
        rules = self._trial_rules()
        try:
            compile_trial_rules(rules)
        except RuleError as error:
            messagebox.showerror("公式有誤", str(error), parent=self.root)
            return
        handler = self.handlers.get("rule_trial")
        if handler is None:
            messagebox.showerror("設定錯誤", "未設定試算規則功能。", parent=self.root)
            return
        self._set_running("試算規則…")
        self.messages.put(("log", f"試算規則：{path}"))
        self._run_in_background(
            partial(handler, path, rules.buy, rules.sell, rules.exit),
            "rule_trial_success",
            f"Rule trial failed: {path}",
        )

    def _on_rule_trial_success(self, message: object) -> None:
        if not isinstance(message, TrialResult):
            self._fail("試算結果回傳格式不正確。")
            return
        self._show_rule_trial(message)

    def _show_rule_trial(self, result: TrialResult) -> None:
        self.trial_table.delete(*self.trial_table.get_children())
        for number, row in enumerate(result.rows):
            shade = ("shaded",) if number % 2 else ()
            for index, (period, stats) in enumerate(row.periods.items()):
                comparison = row.random[period]
                share = comparison.beaten_share
                color = (
                    () if share is None
                    else ("better",) if share >= 0.9
                    else ("worse",) if share <= 0.5
                    else ()
                )
                self.trial_table.insert(
                    "",
                    tk.END,
                    values=trial_row_values(
                        row.name if index == 0 else "", period, stats, comparison
                    ),
                    tags=shade + color,
                )
        self.trial_summary_var.set(trial_summary(result))
        status = f"試算完成：{len(result.rows)} 個版本"
        self._finish(status)
        self._append_log(status)
