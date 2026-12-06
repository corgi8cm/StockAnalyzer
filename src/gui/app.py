"""The Stock Analyzer main window, composed of one mixin per tab."""

from __future__ import annotations

import logging
import os
import queue
import shutil
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import Callable

import shioaji as sj

from src.constants import API_KEY_FILENAME, DEFAULT_API_KEY_NAME
from src.gui.help_tab import HELP_TAB, HelpTab
from src.gui.history_tab import HistoryPanel, HistoryTab
from src.gui.home_tab import HomeTab
from src.gui.order_review import OrderReview
from src.gui.order_tab import OrderTab
from src.gui.rule_trial_tab import RuleTrialTab
from src.gui.suggestion_tab import SuggestionTab
from src.gui.tooltip import Tooltip, attach_help
from src.gui.workflow_tab import WorkflowTab
from src.gui_forms import FORMS, Field
from src.models import TradeSignal
from src.paths import (
    app_dir,
    data_dir,
    data_dir_from_environment,
    set_data_dir,
)
from src.retriever import Retriever
from src.trading import OrderRecommendation, OrderSession
from src.us_market import UsMarketMove, format_move, headline

logger = logging.getLogger(__name__)

# Tabs in the order of a day's work; the rarely used ones last.
TAB_ORDER = (
    "首頁",
    "下載、計算與分析",
    "買賣建議",
    "買賣紀錄查詢",
    "下單建議",
    "試算規則",
    "基本面報表與股票清單",
    HELP_TAB,
)


class _QueueLogHandler(logging.Handler):
    def __init__(self, messages: queue.Queue[tuple[str, object]]) -> None:
        super().__init__()
        self.messages = messages

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.put(("log", self.format(record)))


class StockAnalyzerGUI(
    HomeTab, WorkflowTab, HistoryTab, SuggestionTab, RuleTrialTab, OrderTab, HelpTab
):
    """Desktop interface that runs application workflows off the UI thread."""

    us_market_status_var: tk.StringVar
    us_market_refresh_button: ttk.Button
    us_market_values: ttk.Frame

    def __init__(
        self,
        handlers: dict[str, Callable[..., object]],
        app_version: str,
    ) -> None:
        self.handlers = handlers
        self.app_version = app_version
        self.root = tk.Tk()
        self.root.title(f"Stock Analyzer {app_version}｜台股分析工具")
        # Taller when the screen allows, so the tabs keep room above the log.
        height = min(1200, max(900, self.root.winfo_screenheight() - 120))
        self.root.geometry(f"1280x{height}")
        self.root.minsize(1080, 760)
        self.root.protocol("WM_DELETE_WINDOW", self._close)

        self.messages: queue.Queue[tuple[str, object]] = queue.Queue()
        self.fields: dict[str, dict[str, tuple[Field, tk.StringVar]]] = {}
        self.field_error_vars: dict[str, tk.StringVar] = {}
        self.strategy_vars: dict[str, dict[str, tk.BooleanVar]] = {}
        self.run_buttons: list[ttk.Button] = []
        self.running = False
        # Every tab works on the one analysis result chosen at the top.
        self.analysis_file_var = tk.StringVar()
        self.analysis_choice_var = tk.StringVar()
        self.history_file_var = self.analysis_file_var
        self.history_signals: list[TradeSignal] | None = None
        self.suggestion_file_var = self.analysis_file_var
        self.trial_file_var = self.analysis_file_var
        self.last_log_var = tk.StringVar()
        self.log_visible = False
        self.trial_summary_var = tk.StringVar()
        self.closed_history: HistoryPanel
        self.open_history: HistoryPanel
        self.history_button: ttk.Button
        self.export_history_button: ttk.Button
        self.order_session: OrderSession | None = None
        self.order_recommendations: list[OrderRecommendation] = []
        self.order_accounts: dict[str, sj.Account] = {}
        self.order_review: OrderReview | None = None
        self.order_api_key_var = tk.StringVar(value=str(app_dir() / API_KEY_FILENAME))
        self.data_dir_var = tk.StringVar(value=str(data_dir()))
        self.order_api_key_name_var = tk.StringVar(value=DEFAULT_API_KEY_NAME)
        self.order_report_var = self.analysis_file_var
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
        self._load_us_market()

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

        style.configure(
            "Link.TButton",
            font=("Segoe UI", 11),
            foreground="#0057b8",
            background=style.lookup("TFrame", "background"),
            borderwidth=0,
            relief=tk.FLAT,
            padding=(6, 2),
        )
        style.map(
            "Link.TButton",
            foreground=[("disabled", "#94a3b8"), ("active", "#003f87")],
            background=[("active", style.lookup("TFrame", "background"))],
        )
        container = ttk.Frame(self.root, padding=(20, 12, 20, 8))
        container.pack(fill=tk.BOTH, expand=True)
        header = ttk.Frame(container)
        header.pack(fill=tk.X)
        self._add_data_dir_row(header)
        picker = ttk.Frame(header)
        picker.pack(side=tk.RIGHT)
        self._add_analysis_picker(picker)
        self._add_us_market_banner(container)

        # The log sits under a draggable divider while it is shown; the tabs
        # take any height the window gains or loses.
        footer = ttk.Frame(container)
        footer.pack(side=tk.BOTTOM, fill=tk.X, pady=(6, 0))
        self.log_toggle_button = ttk.Button(
            footer, text="展開執行紀錄 ▴", command=self._toggle_log, style="Link.TButton"
        )
        self.log_toggle_button.pack(side=tk.RIGHT)
        self.progress_bar = ttk.Progressbar(footer, mode="indeterminate", length=140)
        self.progress_bar.pack(side=tk.RIGHT, padx=(12, 12))
        ttk.Label(footer, textvariable=self.status_var, font=("Segoe UI", 11, "bold")).pack(
            side=tk.LEFT
        )
        ttk.Label(
            footer, textvariable=self.last_log_var, foreground="#64748b", font=("Segoe UI", 10)
        ).pack(side=tk.LEFT, padx=(12, 0))

        self.panes = ttk.PanedWindow(container, orient=tk.VERTICAL)
        self.panes.pack(fill=tk.BOTH, expand=True)
        self.notebook = ttk.Notebook(self.panes)
        self.panes.add(self.notebook, weight=1)
        for form in FORMS:
            self._add_form(form)
        self._add_history_tab()
        self._add_suggestion_tab()
        self._add_rule_trial_tab()
        self._add_order_tab()
        self._add_help_tab()
        self._add_home_tab()
        self._order_tabs()

        self.log_pane = ttk.Frame(self.panes)
        self.log_widget = scrolledtext.ScrolledText(
            self.log_pane,
            height=12,
            wrap=tk.WORD,
            state=tk.DISABLED,
            font=("Consolas", 10),
        )
        self.log_widget.pack(fill=tk.BOTH, expand=True, pady=(6, 0))
        self.tooltips: list[Tooltip] = attach_help(self.root)

    def _order_tabs(self) -> None:
        """Put the tabs in ``TAB_ORDER``; any other tab stays after them."""
        tabs = {str(self.notebook.tab(tab, "text")): tab for tab in self.notebook.tabs()}
        for index, title in enumerate(title for title in TAB_ORDER if title in tabs):
            self.notebook.insert(index, tabs[title])

    def _toggle_log(self) -> None:
        self._show_log(not self.log_visible)

    def _show_log(self, visible: bool = True) -> None:
        """Show the log under the tabs, or fold it into the status line."""
        if not hasattr(self, "panes") or visible == self.log_visible:
            return
        self.log_visible = visible
        if visible:
            self.panes.add(self.log_pane, weight=0)
        else:
            self.panes.forget(self.log_pane)
        self.log_toggle_button.configure(text="收合執行紀錄 ▾" if visible else "展開執行紀錄 ▴")

    def _add_data_dir_row(self, parent: ttk.Frame) -> None:
        """The working folder for data, reports, logs and caches."""
        row = ttk.Frame(parent)
        row.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(row, text="工作資料夾：").pack(side=tk.LEFT)
        ttk.Label(
            row, textvariable=self.data_dir_var, foreground="#334155"
        ).pack(side=tk.LEFT)
        button = ttk.Button(
            row, text="變更…", command=self._change_data_dir, style="Link.TButton"
        )
        button.pack(side=tk.LEFT, padx=(6, 0))
        self.run_buttons.append(button)

    def _change_data_dir(self) -> None:
        """Switch the working folder now and for later runs, offering to copy
        the close-price cache so a year of quotes is not downloaded again."""
        if self.running:
            return
        if data_dir_from_environment():
            messagebox.showinfo(
                "工作資料夾",
                "工作資料夾已由環境變數 STOCK_ANALYZER_DATA_DIR 指定，請改用該變數變更。",
                parent=self.root,
            )
            return
        chosen = filedialog.askdirectory(
            title="選擇工作資料夾",
            initialdir=self.data_dir_var.get(),
            mustexist=True,
            parent=self.root,
        )
        if not chosen:
            return
        old, new = Path(self.data_dir_var.get()), Path(chosen)
        if old.resolve() == new.resolve():
            return
        old_cache = old / Retriever.CLOSE_CACHE_FILENAME
        new_cache = new / Retriever.CLOSE_CACHE_FILENAME
        if (
            old_cache.is_file()
            and not new_cache.exists()
            and messagebox.askyesno(
                "複製收盤價快取",
                "要把收盤價快取複製到新的工作資料夾嗎？\n"
                "複製後下載步驟不必重新下載約一年的日 K 線。",
                parent=self.root,
            )
        ):
            shutil.copy2(old_cache, new_cache)
        set_data_dir(new)
        os.chdir(new)
        self.data_dir_var.set(str(new))
        self._refresh_analysis_results()
        self._refresh_home()
        self._append_log(
            f"工作資料夾已變更為 {new}；原資料夾的檔案不會移動，"
            "執行紀錄檔 main.log 會在下次啟動時寫到新資料夾。"
        )

    def _add_us_market_banner(self, parent: ttk.Frame) -> None:
        """Row showing how the main US indices moved in the previous session."""
        banner = ttk.Frame(parent)
        banner.pack(fill=tk.X, pady=(4, 8))
        self.us_market_status_var = tk.StringVar(value="載入中…")
        ttk.Label(
            banner, textvariable=self.us_market_status_var, font=("Segoe UI", 11, "bold")
        ).pack(side=tk.LEFT)
        self.us_market_values = ttk.Frame(banner)
        self.us_market_values.pack(side=tk.LEFT, padx=(14, 0))
        self.us_market_refresh_button = ttk.Button(
            banner, text="重新整理", command=self._load_us_market, style="Link.TButton"
        )
        self.us_market_refresh_button.pack(side=tk.RIGHT)

    def _load_us_market(self) -> None:
        handler = self.handlers.get("us_market")
        if handler is None:
            self.us_market_status_var.set("未設定美股資料來源")
            return
        self.us_market_status_var.set("載入中…")
        self.us_market_refresh_button.configure(state=tk.DISABLED)
        self._run_in_background(
            handler, "us_market", "US market load failed", error_kind="us_market_error"
        )

    def _on_us_market(self, message: object) -> None:
        if not isinstance(message, list):
            self._on_us_market_error("回傳格式不正確")
            return
        self._show_us_market(message)

    def _on_us_market_error(self, message: object) -> None:
        self.us_market_status_var.set(f"無法取得美股資料：{message}")
        self.us_market_refresh_button.configure(state=tk.NORMAL)

    def _show_us_market(self, moves: list[UsMarketMove]) -> None:
        for child in self.us_market_values.winfo_children():
            child.destroy()
        self.us_market_status_var.set(headline(moves))
        for move in moves:
            # Taiwan convention: rises in red, falls in green.
            color = "#c0392b" if move.change > 0 else "#16803c" if move.change < 0 else "#334155"
            ttk.Label(
                self.us_market_values,
                text=format_move(move),
                foreground=color,
                font=("Segoe UI", 11),
            ).pack(side=tk.LEFT, padx=(0, 18))
        self.us_market_refresh_button.configure(state=tk.NORMAL)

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
                logger.exception("Failed to log out before closing the application.")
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
