"""Home tab: today's download, calculation and analysis at a glance, a
button that runs what is left, and the latest analysis in a few numbers."""

from __future__ import annotations

import datetime
import logging
import os
import tkinter as tk
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from tkinter import messagebox, ttk

from src.backtest import quiet_unmatched_sells
from src.constants import (
    ANALYSIS_REPORT_FILENAME_SUFFIX,
    ANALYZE_RESULT_FILENAME_SUFFIX,
    CALCULATION_REPORT_FILENAME_SUFFIX,
    STOCK_DATA_FILENAME_SUFFIX,
)
from src.gui.analysis_picker import AnalysisPicker
from src.gui.stock_list_picker import StockListPicker, list_changed, recording_download
from src.gui.theme import FONT, Palette, on_theme_change, palette
from src.gui.workflow_tab import WorkflowTab
from src.paths import OUTPUT_DIRNAME, load_settings, save_settings
from src.suggestions import TradeSuggestions

logger = logging.getLogger(__name__)

WORKFLOW_TAB = "下載、計算與分析"
SUGGESTION_TAB = "買賣建議"
# Inputs of the workflow tab remembered for the next start (settings key ->
# field key).
REMEMBERED_FIELDS = {"stock_list": "from_list", "vip_list": "vip"}


@dataclass(frozen=True)
class Step:
    action: str
    title: str
    description: str
    suffix: str


STEPS = (
    Step("download_data", "① 下載", "依股票清單下載日 K 線", STOCK_DATA_FILENAME_SUFFIX),
    Step("calculate", "② 計算", "算出 RSI、均線等技術指標", CALCULATION_REPORT_FILENAME_SUFFIX),
    Step("analyze", "③ 分析", "產生買賣訊號、回測與建議", ANALYZE_RESULT_FILENAME_SUFFIX),
)
DONE, STALE, PENDING = "done", "stale", "pending"


@dataclass(frozen=True)
class StepState:
    step: Step
    state: str  # DONE, STALE (redo: the step before is newer) or PENDING
    finished_at: datetime.datetime | None = None
    list_changed: bool = False  # STALE because of another stock list

    @property
    def status(self) -> str:
        if self.state == PENDING:
            return "尚未執行"
        when = self.finished_at.strftime("%m/%d %H:%M") if self.finished_at else ""
        if self.state == STALE and self.list_changed:
            return "需重新執行（股票清單已更換或更新）"
        if self.state == STALE:
            return f"需重新執行（{when} 之後前一步已更新）"
        return f"已完成 {when}"


def step_states(date: str, folder: Path, stock_list: str = "") -> list[StepState]:
    """Which of today's steps have their file for ``date`` in ``folder``;
    all are to be redone when they were made from another stock list."""
    changed = list_changed(stock_list, date, folder / f"{date}{STEPS[0].suffix}")
    states: list[StepState] = []
    previous: float | None = None
    previous_done = not changed
    for step in STEPS:
        path = folder / f"{date}{step.suffix}"
        if not path.is_file():
            states.append(StepState(step, PENDING))
            previous_done = False
            continue
        modified = path.stat().st_mtime
        fresh = previous_done and (previous is None or modified >= previous)
        states.append(
            StepState(
                step,
                DONE if fresh else STALE,
                datetime.datetime.fromtimestamp(modified),
                list_changed=changed,
            )
        )
        previous, previous_done = modified, fresh
    return states


def pending_actions(states: Sequence[StepState]) -> list[str]:
    """The steps to run: from the first one not done to the end."""
    for index, state in enumerate(states):
        if state.state != DONE:
            return [later.step.action for later in states[index:]]
    return []


def run_steps(
    handlers: Mapping[str, Callable[..., object]], steps: Sequence[tuple[str, dict[str, object]]]
) -> list[str]:
    """Run each ``(action, values)`` in order; returns the actions run."""
    titles = {step.action: step.title for step in STEPS}
    for action, values in steps:
        logger.info("一鍵執行：%s", titles.get(action, action))
        handlers[action](**values)
    return [action for action, _ in steps]


@dataclass(frozen=True)
class HomeSummary:
    report_date: datetime.date | None
    buys: int
    sells: int
    allocated: int
    spent: float
    cash: float | None


def home_summary(suggestions: TradeSuggestions) -> HomeSummary:
    """Today's (the analysis's last session's) suggestions and allocation."""
    plan = suggestions.allocation
    report_date = plan.report_date if plan is not None else None
    return HomeSummary(
        report_date,
        sum(1 for buy in suggestions.buys if buy.signal_date == report_date),
        sum(1 for sell in suggestions.sells if sell.sell_date == report_date),
        len(plan.buys) if plan is not None else 0,
        plan.total_cost if plan is not None else 0.0,
        plan.config.cash if plan is not None else None,
    )


def card_colors(state: str, colors: Palette) -> tuple[str, str, str]:
    """A step card's background, border and title/status text."""
    if state == DONE:
        return colors.done
    if state == STALE:
        return colors.stale
    return colors.surface, colors.border, colors.text


@dataclass
class _Card:
    frame: tk.Frame
    labels: list[tk.Label]
    status: tk.Label


@dataclass
class _Metric:
    value: tk.StringVar
    note: tk.StringVar


class HomeTab(WorkflowTab, AnalysisPicker, StockListPicker):
    """The first tab: today's steps, a one-click run and a summary."""

    home_run_button: ttk.Button
    home_cards: dict[str, _Card]
    home_metrics: dict[str, _Metric]
    home_summary_title_var: tk.StringVar
    home_hint_var: tk.StringVar
    _home_summary_path: str | None = None
    # The file and modification time last summarised, so the same file is
    # not read again while unchanged.
    _home_summary_key: tuple[str, float] | None = None

    # --- building ------------------------------------------------------------

    def _add_home_tab(self) -> None:
        """Built after the workflow tab (it shares that tab's date and
        inputs) and moved to the front."""
        tab = ttk.Frame(self.notebook, padding=(24, 16))
        self.notebook.insert(0, tab, text="首頁")
        self.notebook.select(tab)
        self._restore_inputs()
        download = self.handlers.get("download_data")
        if download is not None:
            self.handlers = {**self.handlers, "download_data": recording_download(download)}

        header = ttk.Frame(tab)
        header.pack(fill=tk.X)
        ttk.Label(header, text="今日流程", font=(FONT, 15, "bold")).pack(side=tk.LEFT)
        ttk.Label(header, text="資料日期", style="Muted.TLabel").pack(side=tk.LEFT, padx=(16, 6))
        date_var = self._home_date_var()
        if date_var is not None:
            ttk.Entry(header, textvariable=date_var, width=12).pack(side=tk.LEFT)
            date_var.trace_add("write", lambda *_: self._refresh_home_steps())
        self.home_run_button = ttk.Button(
            header, text="一鍵執行", command=self._run_today, style="Primary.TButton"
        )
        self.home_run_button.pack(side=tk.RIGHT)
        self.run_buttons.append(self.home_run_button)

        stock_list = ttk.Frame(tab)
        stock_list.pack(fill=tk.X, pady=(10, 0))
        self._add_stock_list_picker(stock_list)
        list_var = self._workflow_variable("from_list")
        if list_var is not None:
            list_var.trace_add("write", lambda *_: self._refresh_home_steps())

        cards = ttk.Frame(tab)
        cards.pack(fill=tk.X, pady=(12, 0))
        self.home_cards = {}
        for column, step in enumerate(STEPS):
            cards.columnconfigure(column, weight=1, uniform="step")
            self.home_cards[step.action] = self._add_step_card(cards, column, step)
        self.home_hint_var = tk.StringVar()
        ttk.Label(tab, textvariable=self.home_hint_var, style="Muted.TLabel").pack(
            anchor=tk.W, pady=(8, 0)
        )

        self.home_summary_title_var = tk.StringVar(value="今日重點")
        ttk.Label(tab, textvariable=self.home_summary_title_var, font=(FONT, 15, "bold")).pack(
            anchor=tk.W, pady=(22, 0)
        )
        metrics = ttk.Frame(tab)
        metrics.pack(fill=tk.X, pady=(10, 0))
        self.home_metrics = {}
        for column, (key, title, color, action) in enumerate((
            ("buys", "買入建議", "rise", "查看清單 →"),
            ("sells", "賣出建議", "fall", "查看清單 →"),
            ("allocation", "今日資金配置", "text", ""),
        )):
            metrics.columnconfigure(column, weight=1, uniform="metric")
            self.home_metrics[key] = self._add_metric(metrics, column, title, color, action)
        links = ttk.Frame(tab)
        links.pack(fill=tk.X, pady=(12, 0))
        ttk.Button(links, text="開啟分析報告", command=self._open_report).pack(side=tk.LEFT)
        ttk.Button(links, text="開啟 output 資料夾", command=self._open_output).pack(
            side=tk.LEFT, padx=(8, 0)
        )

        self.analysis_file_var.trace_add("write", lambda *_: self._load_home_summary())
        self.notebook.bind(
            "<<NotebookTabChanged>>",
            lambda _event: self._refresh_home() if self.notebook.select() == str(tab) else None,
            add="+",
        )
        self._refresh_home()
        on_theme_change(lambda _colors: self._refresh_home_steps())

    def _add_step_card(self, parent: ttk.Frame, column: int, step: Step) -> _Card:
        frame = tk.Frame(parent, highlightthickness=1, padx=14, pady=10)
        frame.grid(row=0, column=column, sticky=tk.NSEW, padx=(0 if column == 0 else 10, 0))
        title = tk.Label(frame, text=step.title, font=(FONT, 13, "bold"), anchor=tk.W)
        title.pack(fill=tk.X)
        status = tk.Label(frame, anchor=tk.W, font=(FONT, 11))
        status.pack(fill=tk.X, pady=(4, 0))
        description = tk.Label(frame, text=step.description, anchor=tk.W, font=(FONT, 10))
        description.pack(fill=tk.X, pady=(2, 6))
        link = _link(frame, "只執行這一步", partial(self._run_step, step.action))
        link.pack(anchor=tk.W)
        return _Card(frame, [title, status, description, link], status)

    def _add_metric(
        self, parent: ttk.Frame, column: int, title: str, color: str, action: str
    ) -> _Metric:
        frame = tk.Frame(parent, padx=14, pady=10)
        frame.grid(row=0, column=column, sticky=tk.NSEW, padx=(0 if column == 0 else 10, 0))
        heading = tk.Label(frame, text=title, anchor=tk.W)
        heading.pack(fill=tk.X)
        value = tk.StringVar(value="—")
        number = tk.Label(frame, textvariable=value, font=(FONT, 22, "bold"), anchor=tk.W)
        number.pack(fill=tk.X)
        note = tk.StringVar()
        if action:
            last = _link(frame, action, self._show_suggestions_tab)
            last.pack(anchor=tk.W)
        else:
            last = tk.Label(frame, textvariable=note, anchor=tk.W)
            last.pack(fill=tk.X)

        def recolor(colors: Palette) -> None:
            for widget in (frame, heading, number, last):
                widget.configure(bg=colors.surface_alt)
            heading.configure(fg=colors.muted)
            number.configure(fg=getattr(colors, color))
            if not action:
                last.configure(fg=colors.muted)

        on_theme_change(recolor)
        return _Metric(value, note)

    # --- today's steps ------------------------------------------------------

    def _home_date_var(self) -> tk.StringVar | None:
        date = self.fields.get("download_data", {}).get("date")
        return None if date is None else date[1]

    def _home_states(self) -> list[StepState] | None:
        date_var = self._home_date_var()
        date = date_var.get().strip() if date_var is not None else ""
        try:
            datetime.date.fromisoformat(date)
        except ValueError:
            return None
        return step_states(date, Path(OUTPUT_DIRNAME), self._stock_list_path())

    def _refresh_home(self) -> None:
        if not hasattr(self, "home_cards"):
            return
        self._refresh_analysis_results()
        self._refresh_stock_lists()
        self._refresh_home_steps()
        self._load_home_summary()

    def _refresh_home_steps(self) -> None:
        if not hasattr(self, "home_cards"):
            return
        states = self._home_states()
        for step in STEPS:
            state = next((s for s in states or () if s.step == step), StepState(step, PENDING))
            colors = palette()
            background, border, text = card_colors(state.state, colors)
            card = self.home_cards[step.action]
            card.frame.configure(bg=background, highlightbackground=border, highlightcolor=border)
            for label in card.labels:
                label.configure(bg=background)
            card.labels[0].configure(fg=text)
            card.labels[2].configure(fg=colors.muted)
            card.labels[3].configure(fg=colors.accent)
            card.status.configure(text=state.status if states is not None else "—", fg=text)
        if states is None:
            self.home_hint_var.set("資料日期格式不正確，請輸入 YYYY-MM-DD，例如 2026-12-05。")
            self.home_run_button.configure(text="一鍵執行")
            return
        left = pending_actions(states)
        self.home_run_button.configure(
            text=f"一鍵執行（剩 {len(left)} 步）" if left else "重新執行全部"
        )
        self.home_hint_var.set(
            "一鍵執行會從第一個未完成的步驟跑到分析；API 憑證與各項參數在"
            f"「{WORKFLOW_TAB}」頁設定。"
            if left
            else "今天的三個步驟都完成了，可以到「買賣建議」查看結果。"
        )

    def _run_step(self, action: str) -> None:
        if self.running:
            return
        if action == "download_data" and not self._ensure_stock_list():
            return
        self._start(action)

    def _run_today(self) -> None:
        if self.running:
            return
        states = self._home_states()
        if states is None:
            messagebox.showerror(
                "資料日期不正確", "請輸入 YYYY-MM-DD 格式的資料日期。", parent=self.root
            )
            return
        actions = pending_actions(states)
        if not actions:
            if not messagebox.askyesno(
                "重新執行",
                "今天的下載、計算與分析都已完成。\n要全部重新執行嗎？（會重新下載資料）",
                parent=self.root,
            ):
                return
            actions = [step.action for step in STEPS]
        missing = [action for action in actions if action not in self.handlers]
        if missing:
            messagebox.showerror("設定錯誤", f"未設定「{missing[0]}」工作流程。", parent=self.root)
            return
        if "download_data" in actions and not self._ensure_stock_list():
            return
        steps: list[tuple[str, dict[str, object]]] = []
        for action in actions:
            values = self._collect_values(action)
            if values is None:
                self._select_tab(WORKFLOW_TAB)
                return
            steps.append((action, values))
        self._set_running("一鍵執行中…")
        self.messages.put(("log", "一鍵執行：" + " → ".join(
            step.title for step in STEPS if step.action in actions
        )))
        self._run_in_background(
            partial(run_steps, self.handlers, steps), "home_run_success", "One-click run failed"
        )

    def _on_home_run_success(self, _result: object) -> None:
        self._append_log("一鍵執行完成。")
        self._finish("完成")
        self._after_workflow()

    def _after_workflow(self) -> None:
        """After a download, calculation or analysis: remember the inputs and
        show the new files."""
        self._remember_inputs()
        self._refresh_home()

    # --- remembered inputs ---------------------------------------------------

    def _restore_inputs(self) -> None:
        settings = load_settings()
        for setting, key in REMEMBERED_FIELDS.items():
            saved, variable = settings.get(setting), self._workflow_variable(key)
            if isinstance(saved, str) and saved and variable is not None and Path(saved).is_file():
                if not variable.get().strip():
                    variable.set(saved)

    def _remember_inputs(self) -> None:
        if not getattr(self, "fields", None):
            return
        settings = load_settings()
        changed = False
        for setting, key in REMEMBERED_FIELDS.items():
            variable = self._workflow_variable(key)
            value = variable.get().strip() if variable is not None else ""
            if value and settings.get(setting) != value:
                settings[setting] = value
                changed = True
        if changed:
            try:
                save_settings(settings)
            except OSError as error:
                logger.warning("無法儲存設定：%s", error)

    # --- summary -------------------------------------------------------------

    def _load_home_summary(self) -> None:
        if not hasattr(self, "home_metrics"):
            return
        path = self.analysis_file_var.get().strip()
        handler = self.handlers.get("trade_suggestions")
        if not path or not Path(path).is_file() or handler is None:
            self._home_summary_path, self._home_summary_key = path, None
            self._show_home_summary(None)
            return
        key = (path, Path(path).stat().st_mtime)
        if key == self._home_summary_key:
            return  # already shown or on its way
        self._home_summary_path, self._home_summary_key = path, key
        self.home_summary_title_var.set("今日重點（讀取中…）")
        self._run_in_background(
            partial(_summary_of, handler, path),
            "home_summary",
            f"Failed to summarise {path}",
            error_kind="home_summary_error",
        )

    def _on_home_summary(self, message: object) -> None:
        if not isinstance(message, tuple) or message[0] != self._home_summary_path:
            return  # an older file's summary arriving late
        self._show_home_summary(message[1])

    def _on_home_summary_error(self, message: object) -> None:
        self._show_home_summary(None)
        self.home_summary_title_var.set("今日重點（無法讀取分析結果）")
        self._append_log(f"首頁摘要讀取失敗：{message}")

    def _show_home_summary(self, summary: HomeSummary | None) -> None:
        metrics = self.home_metrics
        if summary is None:
            self.home_summary_title_var.set("今日重點（還沒有分析結果，先執行今日流程）")
            for metric in metrics.values():
                metric.value.set("—")
                metric.note.set("")
            return
        when = summary.report_date.isoformat() if summary.report_date else "—"
        self.home_summary_title_var.set(f"今日重點（{when} 的分析結果）")
        metrics["buys"].value.set(f"{summary.buys} 檔")
        metrics["sells"].value.set(f"{summary.sells} 檔")
        metrics["allocation"].value.set(f"{summary.allocated} 檔")
        metrics["allocation"].note.set(
            f"用 {summary.spent:,.0f}／{summary.cash:,.0f} 元" if summary.cash else ""
        )

    # --- links -------------------------------------------------------------

    def _select_tab(self, title: str) -> None:
        for tab in self.notebook.tabs():
            if self.notebook.tab(tab, "text") == title:
                self.notebook.select(tab)
                return

    def _show_suggestions_tab(self) -> None:
        self._select_tab(SUGGESTION_TAB)
        load = getattr(self, "_load_suggestions", None)
        if load is not None and self.analysis_file_var.get().strip():
            load()

    def _open_report(self) -> None:
        path = self.analysis_file_var.get().strip()
        report = (
            Path(path[: -len(ANALYZE_RESULT_FILENAME_SUFFIX)] + ANALYSIS_REPORT_FILENAME_SUFFIX)
            if path.endswith(ANALYZE_RESULT_FILENAME_SUFFIX)
            else None
        )
        if report is None or not report.is_file():
            messagebox.showinfo(
                "找不到分析報告", "目前的分析結果旁沒有對應的 HTML 分析報告。", parent=self.root
            )
            return
        _open_path(report)

    def _open_output(self) -> None:
        folder = Path(OUTPUT_DIRNAME).resolve()
        folder.mkdir(exist_ok=True)
        _open_path(folder)


def _link(parent: tk.Misc, text: str, command: Callable[[], object]) -> tk.Label:
    """Accent-colored text that runs ``command`` when clicked; its parent
    sets the background."""
    label = tk.Label(parent, text=text, cursor="hand2", font=(FONT, 11))

    def recolor(colors: Palette) -> None:
        label.configure(fg=colors.accent)

    on_theme_change(recolor)
    label.bind("<Button-1>", lambda _event: command())
    return label


def _summary_of(handler: Callable[..., object], path: str) -> tuple[str, HomeSummary]:
    with quiet_unmatched_sells():
        suggestions = handler(path)
    if not isinstance(suggestions, TradeSuggestions):
        raise TypeError("買賣建議回傳格式不正確")
    return path, home_summary(suggestions)


def _open_path(path: Path) -> None:
    """Open a file or folder with its Windows default program."""
    os.startfile(path)  # Windows only
