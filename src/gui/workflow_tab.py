"""Workflow tabs: the forms that download, calculate and analyze data."""

from __future__ import annotations

import tkinter as tk
from functools import partial
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from src.gui.base import GuiBase
from src.gui.theme import FONT, follow_window
from src.gui_forms import (
    DEFAULT_ENABLED_TRACKERS,
    TARGET_PRICE_FIELDS,
    TARGET_PRICE_STRATEGY_PARAMETERS,
    TRACKER_PARAMETER_FIELDS,
    TRACKERS,
    Field,
    Form,
    _field_validation_error,
    _parse_field_value,
    inactive_target_price_keys,
    target_price_strategy_value,
)
from src.models import AnalysisConfig
from src.tracker import (
    BottomRebound,
    DrawdownRefill,
    TopPullback,
    VolumeChipOscillationTracker,
)

# Steps whose settings stay in view; the others fold into 進階設定.
BASIC_STEPS = ("", "download_data")


class WorkflowTab(GuiBase):
    """One tab per form in ``FORMS``; each action button runs its handler."""

    fields: dict[str, dict[str, tuple[Field, tk.StringVar]]]
    field_error_vars: dict[str, tk.StringVar]
    strategy_vars: dict[str, dict[str, tk.BooleanVar]]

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
                command=partial(self._start, action_name),
                style="Primary.TButton",
            )
            button.pack(side=tk.RIGHT, padx=(10, 0))
            self.run_buttons.append(button)

        content_canvas = tk.Canvas(tab, highlightthickness=0)
        follow_window(content_canvas)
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
            style="Body.TLabel",
        ).pack(anchor=tk.W, pady=(0, 18))

        form_fields: dict[str, tuple[Field, tk.StringVar]] = {}
        advanced = content
        if form.sections:
            fields_by_key = {field.key: field for field in form.fields}
            for section in form.sections:
                if section.step not in BASIC_STEPS and advanced is content:
                    advanced = self._add_advanced_settings(content)
                form_fields.update(
                    self._add_parameter_group(
                        advanced if section.step not in BASIC_STEPS else content,
                        section.title,
                        section.description,
                        tuple(fields_by_key[key] for key in section.keys),
                        columns=2,
                    )
                )
                if section.step == "calculate":
                    form_fields.update(self._add_target_price_controls(advanced))
        else:
            fields_frame = ttk.Frame(content)
            fields_frame.pack(fill=tk.X)
            for index, field in enumerate(form.fields):
                row, column = divmod(index, 2)
                variable = tk.StringVar(value=field.default)
                form_fields[field.key] = (field, variable)
                field_frame = ttk.Frame(fields_frame)
                field_frame.grid(
                    row=row,
                    column=column * 2,
                    sticky=tk.EW,
                    padx=(0, 16),
                    pady=8,
                )
                self._create_inline_field(field_frame, field, variable)
            fields_frame.columnconfigure(0, weight=1)
            fields_frame.columnconfigure(1, weight=1)
        if action == "full_analysis":
            form_fields.update(self._add_strategy_controls(advanced, "analyze"))

        for action_name, _, field_keys in actions:
            self.fields[action_name] = {
                key: form_fields[key] for key in field_keys
            }

        if action == "full_analysis":
            self._add_analysis_guide(advanced)
        self._bind_mousewheel_to_widget_tree(content, content_canvas)

    @staticmethod
    def _add_advanced_settings(parent: ttk.Frame) -> ttk.Frame:
        """A folded frame for the settings most runs leave at their defaults."""
        toggle_row = ttk.Frame(parent)
        toggle_row.pack(fill=tk.X, pady=(14, 0))
        advanced = ttk.Frame(parent)
        note = ttk.Label(
            toggle_row,
            text="計算與分析的參數、目標價與分析策略，平常用預設值即可。",
            style="Muted.TLabel",
        )

        def toggle() -> None:
            if advanced.winfo_ismapped():
                advanced.pack_forget()
                button.configure(text="顯示進階設定 ▸")
            else:
                advanced.pack(fill=tk.X, after=toggle_row)
                button.configure(text="隱藏進階設定 ▾")

        button = ttk.Button(toggle_row, text="顯示進階設定 ▸", command=toggle)
        button.pack(side=tk.LEFT)
        note.pack(side=tk.LEFT, padx=(10, 0))
        return advanced

    @classmethod
    def _bind_mousewheel_to_widget_tree(
        cls,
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
            cls._bind_mousewheel_to_widget_tree(child, canvas)

    def _add_target_price_controls(
        self, parent: ttk.Frame
    ) -> dict[str, tuple[Field, tk.StringVar]]:
        frame = ttk.LabelFrame(parent, text="目標價策略（計算）", padding=(10, 8))
        frame.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(
            frame,
            text=(
                "計算步驟依所選策略算出每日目標價並寫入計算報表；分析報告的圖表、"
                "訊號明細與買賣建議會顯示訊號當日的目標價。"
                "ATR 倍數＝收盤價＋倍數×ATR；近期高點＝回溯期間最高價；"
                "布林通道上緣＝均價＋倍數×標準差。下方只顯示所選策略的參數。"
            ),
            style="Body.TLabel",
            wraplength=850,
        ).grid(row=0, column=0, columnspan=3, sticky=tk.W)
        fields: dict[str, tuple[Field, tk.StringVar]] = {}
        field_frames: dict[str, ttk.Frame] = {}
        for field in TARGET_PRICE_FIELDS:
            variable = tk.StringVar(value=field.default)
            fields[field.key] = (field, variable)
            field_frame = ttk.Frame(frame)
            field_frames[field.key] = field_frame
            self._create_inline_field(field_frame, field, variable, width=16)
        for column in range(3):
            frame.columnconfigure(column, weight=1)

        strategy_frame = field_frames.pop("target_price_strategy")
        strategy_frame.grid(row=1, column=0, sticky=tk.EW, padx=(0, 12), pady=4)
        self.target_price_parameter_frames = field_frames
        strategy_variable = fields["target_price_strategy"][1]

        def show_selected_parameters(*_: object) -> None:
            strategy = target_price_strategy_value(strategy_variable.get())
            active = TARGET_PRICE_STRATEGY_PARAMETERS.get(strategy or "", ())
            for key, field_frame in field_frames.items():
                if key not in active:
                    field_frame.grid_remove()
            for column, key in enumerate(active, start=1):
                field_frames[key].grid(
                    row=1, column=column, sticky=tk.EW, padx=(0, 12), pady=4
                )

        strategy_variable.trace_add("write", show_selected_parameters)
        show_selected_parameters()
        return fields

    def _add_parameter_group(
        self,
        parent: ttk.Frame,
        title: str,
        description: str,
        group_fields: tuple[Field, ...],
        columns: int = 3,
    ) -> dict[str, tuple[Field, tk.StringVar]]:
        """A titled frame explaining ``group_fields``, ``columns`` per row."""
        frame = ttk.LabelFrame(parent, text=title, padding=(10, 8))
        frame.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(
            frame, text=description, style="Body.TLabel", wraplength=850
        ).grid(row=0, column=0, columnspan=columns, sticky=tk.W)
        fields: dict[str, tuple[Field, tk.StringVar]] = {}
        for index, field in enumerate(group_fields):
            row, column = divmod(index, columns)
            variable = tk.StringVar(value=field.default)
            fields[field.key] = (field, variable)
            field_frame = ttk.Frame(frame)
            field_frame.grid(
                row=row + 1, column=column, sticky=tk.EW, padx=(0, 12), pady=4
            )
            self._create_inline_field(
                field_frame, field, variable, width=16 if columns > 2 else None
            )
        for column in range(columns):
            frame.columnconfigure(column, weight=1)
        return fields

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
            variable = tk.BooleanVar(value=tracker.NAME in DEFAULT_ENABLED_TRACKERS)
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
                parameter_variable = tk.StringVar(value=field.default)
                parameter_fields[field.key] = (field, parameter_variable)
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
                    field_frame, field, parameter_variable, width=16
                )
            if tracker is DrawdownRefill:
                description = (
                    "若未啟用底部反彈，拉回策略會以分析區間第一日收盤價"
                    "作為初始參考價。"
                )
                ttk.Label(
                    strategy_frame,
                    text=description,
                    style="Body.TLabel",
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
                    style="Body.TLabel",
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
        entry = (
            ttk.Combobox(
                input_frame,
                textvariable=variable,
                values=[label for _, label in field.choices],
                state="readonly",
                width=width or 28,
            )
            if field.kind == "choice"
            else ttk.Entry(input_frame, textvariable=variable, width=width or 28)
        )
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
            style="Error.TLabel",
            font=(FONT, 11, "bold"),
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
            "短期 RSI 用於底部反彈的 RSI 變化判斷；漲勢比率僅列入報表，不參與買賣投票。\n\n"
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
            f"且短期 RSI 變化 > {rebound.rsi_diff_restriction:g}。\n"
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
            font=(FONT, 12),
        ).pack(anchor=tk.W, fill=tk.X)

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
        values = self._collect_values(action)
        if values is None:
            return
        if action not in self.handlers:
            messagebox.showerror("設定錯誤", f"未設定「{action}」工作流程。", parent=self.root)
            return
        self._set_running("執行中…")
        self.messages.put(("log", f"開始執行：{action}"))
        self._run_in_background(
            partial(self.handlers[action], **values),
            "workflow_success",
            f"GUI workflow failed: {action}",
        )

    def _collect_values(self, action: str) -> dict[str, object] | None:
        """The checked inputs of ``action``; on a bad one, it is marked, a
        dialog explains it and ``None`` is returned."""
        values: dict[str, object] = {}
        error_vars = getattr(self, "field_error_vars", {})
        fields = self.fields[action]
        strategy = fields.get("target_price_strategy")
        # Hidden parameters of the other target-price strategies are neither
        # validated nor sent, so the calculation keeps their defaults.
        hidden = inactive_target_price_keys(strategy[1].get()) if strategy else set()
        for key, (field, variable) in fields.items():
            if key in hidden:
                continue
            try:
                values[key] = _parse_field_value(field, variable.get())
            except ValueError as error:
                error_var = error_vars.get(key)
                if error_var is not None:
                    error_var.set(str(error))
                messagebox.showerror("輸入無效", str(error), parent=self.root)
                return None
            error_var = error_vars.get(key)
            if error_var is not None:
                error_var.set("")

        if action in self.strategy_vars:
            values["enabled_trackers"] = [
                name
                for name, variable in self.strategy_vars[action].items()
                if variable.get()
            ]
        return values

    def _on_workflow_success(self, _result: object) -> None:
        message = "工作流程已執行完畢。"
        self._append_log(message)
        self._finish("完成")
        self._after_workflow()
        messagebox.showinfo("完成", message, parent=self.root)
