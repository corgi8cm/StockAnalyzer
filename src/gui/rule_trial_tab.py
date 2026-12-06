"""Rule trial tab: try a formula on an analysis result before writing it
into ``rules.yaml``."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Protocol

from src.constants import ANALYZE_RESULT_FILENAME_SUFFIX
from src.gui.base import GuiBase
from src.paths import OUTPUT_DIRNAME
from src.rule_conditions import (
    ALL,
    CHOICE,
    COMBINE_LABELS,
    CONDITIONS,
    Condition,
    side_formula,
    text_parts,
)
from src.rule_trial import (
    PeriodStats,
    RandomComparison,
    TrialResult,
    TrialRules,
    compile_trial_rules,
)
from src.rules import RuleError

_SIDES = (("buy", "買入條件"), ("sell", "賣出條件"), ("exit", "出場條件"))
# Tk wraps at spaces first, so the Chinese text avoids them.
_INTRO = (
    "寫進rules.yaml之前先用分析結果的期間回測：勾選的買入／賣出條件會和現有策略一起投票，"
    "也單獨回測；出場條件決定何時賣出。前後兩半都比較好、也勝過隨機挑選，才比較可信。"
)
_NO_RESULT_HINT = (
    "工作資料夾的 output 資料夾還沒有分析結果（{日期}" + ANALYZE_RESULT_FILENAME_SUFFIX
    + "）。請先在「下載、計算與分析」執行分析，或按「瀏覽…」選擇；"
    "工作資料夾不對的話，用視窗上方的「變更…」切換。"
)
_RESULT_HINT = (
    "預設為工作資料夾 output 裡最新的分析結果（{日期}" + ANALYZE_RESULT_FILENAME_SUFFIX
    + "），同一資料夾要有同日期的 stock_data.xlsx。"
)
_INPUT_FONT = ("Segoe UI", 10)
_EXIT_NOTE = "都不勾：每個賣出訊號都賣出"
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


class _Value(Protocol):
    def get(self) -> object: ...


@dataclass(frozen=True)
class ConditionInput:
    """One listed condition: whether it is checked and its parameter inputs."""

    condition: Condition
    checked: _Value
    values: Mapping[str, _Value]


def side_formula_of(inputs: list[ConditionInput], how: str) -> str:
    """The formula of one side from its checked conditions."""
    return side_formula(
        [
            (item.condition, {key: str(var.get()) for key, var in item.values.items()})
            for item in inputs
            if item.checked.get()
        ],
        how,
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
    """Check buy, sell and exit conditions and compare their backtest with the
    analysis's own signals, over both halves of the period and against
    random picks."""

    trial_file_var: tk.StringVar
    trial_file_hint_var: tk.StringVar
    # The path last filled in automatically, so a file the user chose stays.
    _trial_auto_file: str | None = None
    trial_conditions: dict[str, list[ConditionInput]]
    trial_combine_vars: dict[str, _Value]
    trial_formula_texts: dict[str, tk.StringVar]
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
        self.trial_button = ttk.Button(
            inputs, text="試算", command=self._start_rule_trial, style="Primary.TButton"
        )
        self.trial_button.grid(row=0, column=3, sticky=tk.EW, padx=(8, 0))
        self.run_buttons.append(self.trial_button)
        hint = ttk.Label(
            inputs, textvariable=self.trial_file_hint_var, foreground="#64748b",
            font=("Segoe UI", 10),
        )
        hint.grid(row=1, column=1, columnspan=3, sticky=tk.W, pady=(2, 0))
        self._refresh_trial_file()
        self.notebook.bind(
            "<<NotebookTabChanged>>",
            lambda _event: self._refresh_trial_file()
            if self.notebook.select() == str(tab)
            else None,
            add="+",
        )

        sides = ttk.Frame(tab)
        sides.pack(fill=tk.X, pady=(10, 0))
        self.trial_conditions = {}
        self.trial_combine_vars = {}
        self.trial_formula_texts = {}
        formula_labels = []
        for index, (side, title) in enumerate(_SIDES):
            sides.columnconfigure(index, weight=1, uniform="side")
            box = ttk.LabelFrame(sides, text=title, padding=(10, 6))
            box.grid(row=0, column=index, sticky=tk.NSEW, padx=(0 if index == 0 else 8, 0))
            formula_labels.append(self._add_condition_list(box, side))
        summary = ttk.Label(
            tab,
            textvariable=self.trial_summary_var,
            wraplength=1150,
            foreground="#334155",
            font=("Segoe UI", 11),
        )
        summary.pack(anchor=tk.W, pady=(8, 8))
        self._update_trial_formulas()
        texts = [intro, summary, hint]
        tab.bind(
            "<Configure>",
            lambda event: [
                label.configure(wraplength=max(400, event.width - 60)) for label in texts
            ]
            + [
                label.configure(wraplength=max(200, (event.width - 120) // 3))
                for label in formula_labels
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
            height=9,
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

    def _add_condition_list(self, box: ttk.LabelFrame, side: str) -> ttk.Label:
        """The checkboxes and parameter inputs of one side, and the label
        that shows its formula."""
        combine = tk.StringVar(value=ALL)
        self.trial_combine_vars[side] = combine
        header = ttk.Frame(box)
        header.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(header, text="勾選的條件").pack(side=tk.LEFT)
        for value, label in COMBINE_LABELS:
            ttk.Radiobutton(
                header, text=label, value=value, variable=combine,
                command=self._update_trial_formulas,
            ).pack(side=tk.LEFT, padx=(8, 0))
        inputs: list[ConditionInput] = []
        for condition in CONDITIONS[side]:
            row = ttk.Frame(box)
            row.pack(fill=tk.X)
            checked = tk.BooleanVar(value=False)
            ttk.Checkbutton(row, variable=checked, command=self._update_trial_formulas).pack(
                side=tk.LEFT
            )
            values: dict[str, tk.StringVar] = {}
            for text, param in text_parts(condition):
                if param is None:
                    ttk.Label(row, text=text).pack(side=tk.LEFT)
                    continue
                variable = tk.StringVar(value=param.default)
                variable.trace_add("write", lambda *_: self._update_trial_formulas())
                values[param.key] = variable
                if param.kind == CHOICE:
                    labels = [label for label, _ in param.choices]
                    widget: ttk.Widget = ttk.Combobox(
                        row, textvariable=variable, values=labels, state="readonly",
                        width=max(len(label) for label in labels) * 2, font=_INPUT_FONT,
                    )
                else:
                    widget = ttk.Entry(
                        row, textvariable=variable, width=5, justify=tk.CENTER, font=_INPUT_FONT
                    )
                widget.pack(side=tk.LEFT, padx=2)
            inputs.append(ConditionInput(condition, checked, values))
        self.trial_conditions[side] = inputs
        if side == "exit":
            ttk.Label(box, text=_EXIT_NOTE, foreground="#64748b").pack(anchor=tk.W, pady=(4, 0))
        formula = tk.StringVar()
        self.trial_formula_texts[side] = formula
        formula_label = ttk.Label(
            box, textvariable=formula, foreground="#475569", font=("Consolas", 10), wraplength=380
        )
        formula_label.pack(anchor=tk.W, pady=(6, 0))
        return formula_label

    def _side_formula(self, side: str) -> str:
        return side_formula_of(self.trial_conditions[side], str(self.trial_combine_vars[side].get()))

    def _update_trial_formulas(self) -> None:
        """Show each side's formula (what rules.yaml would hold) as it is
        edited."""
        if not hasattr(self, "trial_formula_texts"):
            return
        for side, text in self.trial_formula_texts.items():
            try:
                formula = self._side_formula(side)
            except RuleError as error:
                text.set(f"參數有誤：{error}")
                continue
            text.set(f"公式：{formula}" if formula else "（未勾選）")

    def _refresh_trial_file(self) -> None:
        """Fill in the newest analysis result of the working folder, unless
        the user chose another existing file; explain what to choose."""
        if not hasattr(self, "trial_file_hint_var"):
            return
        current = self.trial_file_var.get().strip()
        if not (current and current != self._trial_auto_file and Path(current).is_file()):
            latest = latest_analysis_result(Path(OUTPUT_DIRNAME))
            current = str(latest.resolve()) if latest else ""
            self.trial_file_var.set(current)
            self._trial_auto_file = current
        self.trial_file_hint_var.set(_RESULT_HINT if current else _NO_RESULT_HINT)

    def _browse_trial_file(self) -> None:
        path = filedialog.askopenfilename(
            title="選擇分析結果檔案",
            filetypes=(("分析結果", f"*{ANALYZE_RESULT_FILENAME_SUFFIX}"),),
            initialdir=Path(OUTPUT_DIRNAME).resolve(),
        )
        if path:
            self.trial_file_var.set(path)

    def _trial_rules(self) -> TrialRules:
        return TrialRules(**{side: self._side_formula(side) for side, _ in _SIDES})

    def _start_rule_trial(self) -> None:
        if self.running:
            return
        path = self.trial_file_var.get().strip()
        if not path or not Path(path).is_file():
            messagebox.showerror(
                "找不到檔案", f"請選擇存在的分析結果檔案：\n{path}", parent=self.root
            )
            return
        try:
            rules = self._trial_rules()
            compile_trial_rules(rules)
        except RuleError as error:
            messagebox.showerror("條件有誤", str(error), parent=self.root)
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
