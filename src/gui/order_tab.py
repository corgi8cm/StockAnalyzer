"""Order tab: log in, review the suggested limit orders and submit them."""

from __future__ import annotations

import logging
import tkinter as tk
from dataclasses import dataclass
from functools import partial
from tkinter import filedialog, messagebox, ttk
from typing import Callable

import shioaji as sj

from src.gui.base import GuiBase
from src.gui_forms import Field, _parse_field_value
from src.trading import OrderRecommendation, OrderSession, OrderSetup

logger = logging.getLogger(__name__)


@dataclass
class OrderReviewItem:
    recommendation: OrderRecommendation
    selected_var: tk.BooleanVar
    quantity_var: tk.StringVar
    lot_var: tk.StringVar


@dataclass(frozen=True)
class OrderSubmission:
    recommendation: OrderRecommendation
    quantity: int
    lot: str


@dataclass(frozen=True)
class OrderSubmissionOutcome:
    submission: OrderSubmission
    result: object | None = None
    error: str | None = None


@dataclass
class OrderReview:
    window: tk.Toplevel
    account: sj.Account
    rows: list[OrderReviewItem]
    submit_button: ttk.Button
    controls: list[ttk.Widget]


def submit_orders(
    handler: Callable[..., object],
    session: OrderSession,
    account: sj.Account,
    submissions: list[OrderSubmission],
) -> list[OrderSubmissionOutcome]:
    """Send each submission in turn; a failed order does not stop the rest."""
    outcomes: list[OrderSubmissionOutcome] = []
    for submission in submissions:
        try:
            result = handler(
                session=session,
                account=account,
                recommendation=submission.recommendation,
                quantity=submission.quantity,
                order_lot=submission.lot,
            )
        except Exception as error:
            logger.exception(
                "Brokerage order submission failed for %s.",
                submission.recommendation.code,
            )
            outcomes.append(OrderSubmissionOutcome(submission, error=str(error)))
        else:
            outcomes.append(OrderSubmissionOutcome(submission, result=result))
    return outcomes


class OrderTab(GuiBase):
    """Brokerage login, order recommendations and batch order review."""

    order_session: OrderSession | None
    order_recommendations: list[OrderRecommendation]
    order_accounts: dict[str, sj.Account]
    order_review: OrderReview | None
    order_api_key_var: tk.StringVar
    order_api_key_name_var: tk.StringVar
    order_report_var: tk.StringVar
    order_simulation_var: tk.BooleanVar
    order_ca_path_var: tk.StringVar
    order_ca_password_var: tk.StringVar
    order_person_id_var: tk.StringVar
    order_account_var: tk.StringVar
    order_mode_label_var: tk.StringVar
    order_buy_table: ttk.Treeview
    order_sell_table: ttk.Treeview
    order_connect_button: ttk.Button
    order_submit_button: ttk.Button
    order_logout_button: ttk.Button
    order_account_combo: ttk.Combobox
    order_simulation_check: ttk.Checkbutton

    def _add_order_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=(26, 24))
        self.notebook.add(tab, text="下單建議")
        ttk.Label(
            tab,
            text=(
                "依分析結果最新一段連續訊號計算建議限價：買入取收盤價最低值，"
                "賣出取最高值。每筆委託均需逐筆確認；預設使用模擬模式。"
            ),
            wraplength=950,
            foreground="#334155",
        ).pack(anchor=tk.W, pady=(0, 12))

        credentials = ttk.LabelFrame(
            tab, text="憑證與分析檔案", padding=(14, 12)
        )
        credentials.pack(fill=tk.X, pady=(4, 0))
        self._add_order_file_row(
            credentials,
            row=0,
            label="API 憑證 YAML",
            variable=self.order_api_key_var,
            browse_command=lambda: self._browse_order_file(
                self.order_api_key_var,
                "選擇 API 憑證 YAML",
                (("YAML 檔案", "*.yaml *.yml"),),
            ),
        )
        ttk.Label(credentials, text="憑證區段名稱").grid(
            row=1, column=0, sticky=tk.W, padx=(0, 10), pady=4
        )
        ttk.Entry(
            credentials, textvariable=self.order_api_key_name_var, width=28
        ).grid(row=1, column=1, sticky=tk.W, pady=4)
        self._add_order_file_row(
            credentials,
            row=2,
            label="分析結果 XLSX",
            variable=self.order_report_var,
            browse_command=lambda: self._browse_order_file(
                self.order_report_var,
                "選擇分析結果活頁簿",
                (("Excel 活頁簿", "*.xlsx"),),
            ),
        )
        self.order_simulation_check = ttk.Checkbutton(
            credentials,
            text="模擬模式（預設開啟；關閉後會連線正式帳戶）",
            variable=self.order_simulation_var,
            command=self._confirm_live_order_mode,
        )
        self.order_simulation_check.grid(
            row=3, column=0, columnspan=3, sticky=tk.W, pady=(6, 4)
        )
        ttk.Label(credentials, text="CA 憑證檔（正式模式）").grid(
            row=4, column=0, sticky=tk.W, padx=(0, 10), pady=4
        )
        ttk.Entry(credentials, textvariable=self.order_ca_path_var).grid(
            row=4, column=1, sticky=tk.EW, pady=4
        )
        ttk.Button(
            credentials,
            text="瀏覽…",
            command=lambda: self._browse_order_file(
                self.order_ca_path_var,
                "選擇 CA 憑證檔",
                (("憑證檔案", "*.pfx *.p12 *.pem"), ("所有檔案", "*.*")),
            ),
        ).grid(row=4, column=2, padx=(6, 0), pady=4)
        ttk.Label(credentials, text="CA 憑證密碼").grid(
            row=5, column=0, sticky=tk.W, padx=(0, 10), pady=4
        )
        ttk.Entry(
            credentials,
            textvariable=self.order_ca_password_var,
            show="*",
            width=28,
        ).grid(row=5, column=1, sticky=tk.W, pady=4)
        ttk.Label(credentials, text="身分證字號").grid(
            row=6, column=0, sticky=tk.W, padx=(0, 10), pady=4
        )
        ttk.Entry(
            credentials, textvariable=self.order_person_id_var, width=28
        ).grid(row=6, column=1, sticky=tk.W, pady=4)
        credentials.columnconfigure(1, weight=1)

        controls = ttk.Frame(tab)
        controls.pack(fill=tk.X, pady=(10, 8))
        self.order_connect_button = ttk.Button(
            controls,
            text="登入並載入建議",
            command=self._load_order_setup,
            style="Primary.TButton",
        )
        self.order_connect_button.pack(side=tk.LEFT)
        ttk.Label(
            controls, textvariable=self.order_mode_label_var
        ).pack(side=tk.LEFT, padx=(12, 0))
        ttk.Label(controls, text="證券帳戶").pack(
            side=tk.LEFT, padx=(20, 8)
        )
        self.order_account_combo = ttk.Combobox(
            controls,
            textvariable=self.order_account_var,
            state="readonly",
            width=42,
        )
        self.order_account_combo.pack(side=tk.LEFT)
        self.order_logout_button = ttk.Button(
            controls,
            text="登出",
            command=self._logout_order_session,
            state=tk.DISABLED,
        )
        self.order_logout_button.pack(side=tk.RIGHT)
        self.order_submit_button = ttk.Button(
            controls,
            text="審核並批次送出",
            command=self._start_order_review,
            state=tk.DISABLED,
            style="Primary.TButton",
        )
        self.order_submit_button.pack(side=tk.RIGHT, padx=(0, 8))

        results = ttk.Frame(tab)
        results.pack(fill=tk.BOTH, expand=True)
        results.columnconfigure(0, weight=1)
        results.columnconfigure(1, weight=1)
        results.rowconfigure(0, weight=1)
        self.order_buy_table = self._create_order_recommendation_table(
            results, "建議買入", 0
        )
        self.order_sell_table = self._create_order_recommendation_table(
            results, "建議賣出", 1
        )
        ttk.Label(
            tab,
            text="委託固定採限價 ROD；整股數量以張輸入，盤中零股以股輸入。"
            "正式模式另需 CA 憑證，密碼只供本次連線使用。",
            foreground="#334155",
        ).pack(anchor=tk.W, pady=(8, 0))

    @staticmethod
    def _add_order_file_row(
        parent: tk.Misc,
        row: int,
        label: str,
        variable: tk.StringVar,
        browse_command: Callable[[], None],
    ) -> None:
        ttk.Label(parent, text=label).grid(
            row=row, column=0, sticky=tk.W, padx=(0, 10), pady=4
        )
        ttk.Entry(parent, textvariable=variable).grid(
            row=row, column=1, sticky=tk.EW, pady=4
        )
        ttk.Button(parent, text="瀏覽…", command=browse_command).grid(
            row=row, column=2, padx=(6, 0), pady=4
        )

    @staticmethod
    def _create_order_recommendation_table(
        parent: ttk.Frame,
        title: str,
        column: int,
    ) -> ttk.Treeview:
        frame = ttk.LabelFrame(parent, text=title, padding=(8, 6))
        frame.grid(row=0, column=column, sticky=tk.NSEW, padx=4, pady=4)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        columns = (
            ("code", "股票代碼", 90),
            ("name", "股票名稱", 130),
            ("price", "建議價格", 110),
            ("count", "連續訊號數", 100),
        )
        table = ttk.Treeview(
            frame,
            columns=tuple(item[0] for item in columns),
            show="headings",
            height=8,
        )
        for column_name, heading, width in columns:
            table.heading(column_name, text=heading)
            table.column(
                column_name,
                width=width,
                minwidth=70,
                anchor=tk.CENTER,
                stretch=True,
            )
        table.grid(row=0, column=0, sticky=tk.NSEW)
        scrollbar = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=table.yview)
        table.configure(yscrollcommand=scrollbar.set)
        scrollbar.grid(row=0, column=1, sticky=tk.NS)
        return table

    def _browse_order_file(
        self,
        variable: tk.StringVar,
        title: str,
        filetypes: tuple[tuple[str, str], ...],
    ) -> None:
        path = filedialog.askopenfilename(title=title, filetypes=filetypes)
        if path:
            variable.set(path)

    def _confirm_live_order_mode(self) -> None:
        if self.order_simulation_var.get():
            return
        confirmed = messagebox.askyesno(
            "正式下單模式",
            "已選擇正式模式。載入帳戶後可送出真實限價委託；"
            "每筆委託仍會在送出前要求確認。要繼續嗎？",
            parent=self.root,
        )
        if not confirmed:
            self.order_simulation_var.set(True)

    def _load_order_setup(self) -> None:
        if self.running:
            return
        if self.order_session is not None:
            messagebox.showerror(
                "帳戶已登入",
                "請先登出目前的下單帳戶，再載入其他檔案或切換模式。",
                parent=self.root,
            )
            return

        try:
            api_key = _parse_field_value(
                Field("api_key", "API 憑證 YAML"),
                self.order_api_key_var.get(),
            )
            key_name = _parse_field_value(
                Field("api_key_name", "憑證區段名稱", "text"),
                self.order_api_key_name_var.get(),
            )
            report_path = _parse_field_value(
                Field(
                    "analyze_report",
                    "分析結果活頁簿",
                    filetypes=(("Excel 活頁簿", "*.xlsx"),),
                ),
                self.order_report_var.get(),
            )
            values: dict[str, object] = {
                "api_key": api_key,
                "api_key_name": key_name,
                "analyze_report": report_path,
                "simulation": self.order_simulation_var.get(),
            }
            if not self.order_simulation_var.get():
                values["ca_path"] = _parse_field_value(
                    Field("ca_path", "CA 憑證檔"),
                    self.order_ca_path_var.get(),
                )
                ca_password = self.order_ca_password_var.get()
                person_id = self.order_person_id_var.get().strip()
                if not ca_password:
                    raise ValueError("請填寫「CA 憑證密碼」。")
                if not person_id:
                    raise ValueError("請填寫「身分證字號」。")
                values["ca_password"] = ca_password
                values["person_id"] = person_id
        except ValueError as error:
            messagebox.showerror("輸入無效", str(error), parent=self.root)
            return

        handler = self.handlers.get("order_setup")
        if handler is None:
            messagebox.showerror(
                "設定錯誤", "未設定下單建議與帳戶連線功能。", parent=self.root
            )
            return
        if not self.order_simulation_var.get() and not messagebox.askyesno(
            "確認正式模式",
            "將使用正式模式連線。仍須逐筆確認委託才會送出；"
            "請確認 API 與 CA 憑證屬於預期帳戶。",
            parent=self.root,
        ):
            return

        self._set_running("登入帳戶並讀取分析結果…")
        self.order_ca_password_var.set("")
        self.messages.put(
            (
                "log",
                "連線下單帳戶並載入分析結果"
                f"（{'模擬' if values['simulation'] else '正式'}模式）",
            )
        )
        self._run_in_background(
            partial(handler, **values),
            "order_setup_success",
            "Failed to prepare brokerage order session.",
        )

    def _populate_order_recommendations(
        self,
        recommendations: list[OrderRecommendation],
    ) -> None:
        for table in (self.order_buy_table, self.order_sell_table):
            for item in table.get_children():
                table.delete(item)
        for recommendation in recommendations:
            table = (
                self.order_buy_table
                if recommendation.action == "BUY"
                else self.order_sell_table
            )
            table.insert(
                "",
                tk.END,
                values=(
                    recommendation.code,
                    recommendation.name,
                    format(recommendation.price, ",.10g"),
                    recommendation.signal_count,
                ),
            )

    def _logout_order_session(self) -> None:
        if self.running or self.order_session is None:
            return
        handler = self.handlers.get("logout_order_session")
        if handler is None:
            messagebox.showerror(
                "設定錯誤", "未設定下單帳戶登出功能。", parent=self.root
            )
            return
        self._set_running("登出下單帳戶…")
        self.messages.put(("log", "登出下單帳戶"))
        self._run_in_background(
            partial(handler, session=self.order_session),
            "order_logout_success",
            "Failed to log out of brokerage order session.",
        )

    def _start_order_review(self) -> None:
        if self.running:
            return
        if self.order_session is None:
            messagebox.showerror(
                "尚未登入", "請先登入並載入分析結果。", parent=self.root
            )
            return
        if not self.order_recommendations:
            messagebox.showinfo(
                "沒有委託建議",
                "分析結果中沒有可供整理的買入或賣出訊號。",
                parent=self.root,
            )
            return
        account = self.order_accounts.get(self.order_account_var.get())
        if account is None:
            messagebox.showerror(
                "未選擇帳戶", "請選擇要使用的證券帳戶。", parent=self.root
            )
            return

        window = tk.Toplevel(self.root)
        window.title("批次審核委託")
        window.transient(self.root)
        window.geometry("980x620")
        window.minsize(800, 420)
        window.grab_set()
        body = ttk.Frame(window, padding=(16, 12))
        body.pack(fill=tk.BOTH, expand=True)
        mode = "模擬" if self.order_session.simulation else "正式"
        ttk.Label(
            body,
            text=f"{mode}模式｜帳戶：{self.order_account_var.get()}",
            font=("Segoe UI", 12, "bold"),
        ).pack(anchor=tk.W, pady=(0, 4))
        ttk.Label(
            body,
            text="勾選要送出的項目，逐列調整數量與單位；送出前會再次確認完整清單。",
            foreground="#334155",
        ).pack(anchor=tk.W, pady=(0, 10))

        table = ttk.Frame(body)
        table.pack(fill=tk.BOTH, expand=True)
        canvas = tk.Canvas(table, highlightthickness=0)
        scrollbar = ttk.Scrollbar(table, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        rows_frame = ttk.Frame(canvas)
        rows_window = canvas.create_window(
            (0, 0), window=rows_frame, anchor=tk.NW
        )
        rows_frame.bind(
            "<Configure>",
            lambda _: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(
                rows_window, width=event.width
            ),
        )
        canvas.bind(
            "<MouseWheel>",
            lambda event: canvas.yview_scroll(
                int(-event.delta / 120), "units"
            ),
        )

        headers = (
            ("", 0),
            ("方向", 1),
            ("股票代碼", 2),
            ("名稱", 3),
            ("建議限價", 4),
            ("訊號數", 5),
            ("數量", 6),
            ("委託單位", 7),
        )
        for label, column in headers:
            ttk.Label(
                rows_frame, text=label, font=("Segoe UI", 11, "bold")
            ).grid(row=0, column=column, sticky=tk.W, padx=4, pady=5)
        rows_frame.columnconfigure(3, weight=1)

        rows: list[OrderReviewItem] = []
        controls: list[ttk.Widget] = []
        for row_index, recommendation in enumerate(
            self.order_recommendations, start=1
        ):
            selected_var = tk.BooleanVar(value=False)
            quantity_var = tk.StringVar(value="1")
            lot_var = tk.StringVar(value="Common")
            rows.append(
                OrderReviewItem(
                    recommendation=recommendation,
                    selected_var=selected_var,
                    quantity_var=quantity_var,
                    lot_var=lot_var,
                )
            )
            checkbox = ttk.Checkbutton(rows_frame, variable=selected_var)
            checkbox.grid(row=row_index, column=0, padx=4, pady=3)
            controls.append(checkbox)
            values = (
                "買入" if recommendation.action == "BUY" else "賣出",
                recommendation.code,
                recommendation.name,
                f"{recommendation.price:,.10g}",
                str(recommendation.signal_count),
            )
            for column, value in enumerate(values, start=1):
                ttk.Label(rows_frame, text=value).grid(
                    row=row_index, column=column, sticky=tk.W, padx=4, pady=3
                )
            quantity_entry = ttk.Entry(
                rows_frame, textvariable=quantity_var, width=8
            )
            quantity_entry.grid(row=row_index, column=6, padx=4, pady=3)
            controls.append(quantity_entry)
            lot_combo = ttk.Combobox(
                rows_frame,
                textvariable=lot_var,
                values=("Common", "IntradayOdd"),
                state="readonly",
                width=14,
            )
            lot_combo.grid(row=row_index, column=7, padx=4, pady=3)
            controls.append(lot_combo)

        selected_count_var = tk.StringVar()

        def update_selection_count(*_: object) -> None:
            selected_count = sum(row.selected_var.get() for row in rows)
            selected_count_var.set(
                f"已選取 {selected_count} / {len(rows)} 筆"
            )

        for row in rows:
            row.selected_var.trace_add("write", update_selection_count)
        update_selection_count()
        selection_controls = ttk.Frame(body)
        selection_controls.pack(fill=tk.X, pady=(8, 0))
        select_all_button = ttk.Button(
            selection_controls,
            text="全選",
            command=lambda: self._set_order_review_selection(rows, True),
        )
        select_all_button.pack(side=tk.LEFT)
        controls.append(select_all_button)
        deselect_all_button = ttk.Button(
            selection_controls,
            text="全不選",
            command=lambda: self._set_order_review_selection(rows, False),
        )
        deselect_all_button.pack(side=tk.LEFT, padx=(6, 12))
        controls.append(deselect_all_button)
        ttk.Label(
            selection_controls,
            textvariable=selected_count_var,
            foreground="#334155",
        ).pack(side=tk.LEFT)

        buttons = ttk.Frame(body)
        buttons.pack(fill=tk.X, pady=(12, 0))
        submit_button = ttk.Button(
            buttons,
            text="送出勾選委託",
            command=self._submit_reviewed_orders,
            style="Primary.TButton",
        )
        submit_button.pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(
            buttons, text="取消", command=self._cancel_order_review
        ).pack(side=tk.RIGHT)
        self.order_review = OrderReview(
            window=window,
            account=account,
            rows=rows,
            submit_button=submit_button,
            controls=controls,
        )
        window.protocol("WM_DELETE_WINDOW", self._cancel_order_review)

    @staticmethod
    def _set_order_review_selection(
        rows: list[OrderReviewItem],
        selected: bool,
    ) -> None:
        for row in rows:
            row.selected_var.set(selected)

    @staticmethod
    def _get_selected_order_submissions(
        review: OrderReview,
    ) -> list[OrderSubmission]:
        submissions: list[OrderSubmission] = []
        for row in review.rows:
            if not row.selected_var.get():
                continue
            recommendation = row.recommendation
            try:
                quantity = int(row.quantity_var.get().strip())
            except ValueError as exc:
                raise ValueError(
                    f"股票 {recommendation.code} 的委託數量必須是正整數。"
                ) from exc
            if quantity <= 0:
                raise ValueError(
                    f"股票 {recommendation.code} 的委託數量必須大於 0。"
                )
            lot = row.lot_var.get()
            if lot not in {"Common", "IntradayOdd"}:
                raise ValueError(
                    f"股票 {recommendation.code} 的委託單位無效。"
                )
            submissions.append(
                OrderSubmission(recommendation, quantity, lot)
            )
        if not submissions:
            raise ValueError("請至少勾選一筆委託。")
        return submissions

    def _submit_reviewed_orders(self) -> None:
        review = self.order_review
        session = self.order_session
        if self.running or review is None or session is None:
            return
        try:
            submissions = self._get_selected_order_submissions(review)
        except ValueError as error:
            messagebox.showerror(
                "委託資料無效", str(error), parent=review.window
            )
            return

        mode = "模擬" if session.simulation else "正式"
        order_lines = [
            f"{'買入' if item.recommendation.action == 'BUY' else '賣出'} "
            f"{item.recommendation.code}｜{item.recommendation.name}，"
            f"{item.quantity}{'張' if item.lot == 'Common' else '股'}，"
            f"限價 {item.recommendation.price:,.10g}"
            for item in submissions
        ]
        if not messagebox.askyesno(
            f"確認{mode}批次委託",
            f"即將送出 {len(submissions)} 筆{mode}限價 ROD 委託：\n\n"
            + "\n".join(order_lines)
            + "\n\n送出後每筆委託將分別回報結果。確認送出？",
            parent=review.window,
        ):
            return

        handler = self.handlers.get("place_order")
        if handler is None:
            messagebox.showerror(
                "設定錯誤", "未設定下單功能。", parent=review.window
            )
            return

        self._set_running(f"送出批次委託（{len(submissions)} 筆）…")
        review.submit_button.configure(state=tk.DISABLED)
        for control in review.controls:
            control.configure(state=tk.DISABLED)  # type: ignore[call-arg]
        self.messages.put(("log", f"送出批次委託：{len(submissions)} 筆"))
        self._run_in_background(
            partial(submit_orders, handler, session, review.account, submissions),
            "order_batch_submit_complete",
            "Brokerage batch submission failed.",
        )

    def _cancel_order_review(self) -> None:
        if self.order_review is None or self.running:
            return
        self.order_review.window.destroy()
        self.order_review = None

    def _on_order_setup_success(self, message: object) -> None:
        if not isinstance(message, OrderSetup):
            self._fail("下單連線回傳格式不正確。", "資料格式錯誤")
            return
        if not all(
            isinstance(item, OrderRecommendation)
            for item in message.recommendations
        ):
            message.session.logout()
            self._fail(
                "下單建議資料格式不正確。",
                "資料格式錯誤",
                "下單建議資料格式不正確，已登出帳戶。",
            )
            return
        if not message.session.accounts:
            message.session.logout()
            self._fail(
                "登入結果沒有證券帳戶。",
                "帳戶錯誤",
                "登入結果沒有證券帳戶，已登出帳戶。",
            )
            return
        self.order_session = message.session
        self.order_recommendations = list(message.recommendations)
        self.order_accounts.clear()
        account_labels = []
        for account in message.session.accounts:
            label = self._order_account_label(account)
            while label in self.order_accounts:
                label += " "
            self.order_accounts[label] = account
            account_labels.append(label)
        self.order_account_combo.configure(values=account_labels)
        self.order_account_var.set(account_labels[0])
        self._populate_order_recommendations(
            self.order_recommendations
        )
        mode = "模擬" if message.session.simulation else "正式"
        buy_count = sum(
            item.action == "BUY"
            for item in self.order_recommendations
        )
        sell_count = len(self.order_recommendations) - buy_count
        self._finish(
            f"{mode}帳戶已連線；買入建議 {buy_count} 檔、"
            f"賣出建議 {sell_count} 檔"
        )
        self.order_mode_label_var.set(f"{mode}帳戶已登入")
        self._append_log(
            f"{mode}帳戶登入完成；載入 {len(self.order_recommendations)} "
            "筆股票建議。"
        )
        messagebox.showinfo(
            "下單建議已載入",
            f"{mode}模式已登入，買入建議 {buy_count} 檔、"
            f"賣出建議 {sell_count} 檔。",
            parent=self.root,
        )

    def _on_order_logout_success(self, message: object) -> None:
        self.order_session = None
        self.order_recommendations.clear()
        self.order_accounts.clear()
        self.order_account_combo.configure(values=())
        self.order_account_var.set("")
        self._populate_order_recommendations([])
        self.order_mode_label_var.set("尚未登入")
        self.order_simulation_check.state(["!disabled"])
        self._finish("已登出下單帳戶")
        self._append_log("已登出下單帳戶。")
        messagebox.showinfo(
            "登出完成", "下單帳戶已登出。", parent=self.root
        )

    def _on_order_batch_submit_complete(self, message: object) -> None:
        if not isinstance(message, list) or not all(
            isinstance(item, OrderSubmissionOutcome)
            for item in message
        ):
            self._finish("委託結果格式錯誤")
            messagebox.showerror(
                "委託錯誤",
                "批次委託結果格式不正確，請檢查券商委託狀態。",
                parent=self.root,
            )
            return
        succeeded = 0
        failed = 0
        for outcome in message:
            submission = outcome.submission
            recommendation = submission.recommendation
            action = "買入" if recommendation.action == "BUY" else "賣出"
            unit = "張" if submission.lot == "Common" else "股"
            if outcome.error is not None:
                failed += 1
                self._append_log(
                    f"{action}委託失敗：{recommendation.code} "
                    f"{submission.quantity}{unit}；{outcome.error}"
                )
            else:
                succeeded += 1
                result_text = self._order_result_description(
                    outcome.result
                )
                self._append_log(
                    f"{action}委託已送出：{recommendation.code} "
                    f"{submission.quantity}{unit} "
                    f"@ {recommendation.price:,.10g}；{result_text}"
                )
        if self.order_review is not None:
            self.order_review.window.destroy()
            self.order_review = None
        status = (
            f"批次委託完成：成功 {succeeded} 筆、失敗 {failed} 筆"
        )
        self._finish(status)
        details = "\n".join(
            f"{outcome.submission.recommendation.code}："
            f"{'失敗 - ' + outcome.error if outcome.error else '已送出'}"
            for outcome in message
        )
        if failed:
            messagebox.showwarning(
                "批次委託結果",
                f"已送出 {succeeded} 筆，失敗 {failed} 筆。\n\n"
                f"{details}",
                parent=self.root,
            )
        else:
            messagebox.showinfo(
                "批次委託完成",
                f"全部 {succeeded} 筆委託均已送出。\n\n{details}",
                parent=self.root,
            )

    @staticmethod
    def _order_account_label(account: sj.Account) -> str:
        values = [
            str(getattr(account, "username", "")).strip(),
            str(getattr(account, "broker_id", "")).strip(),
            str(getattr(account, "account_id", "")).strip(),
        ]
        return " | ".join(value for value in values if value) or "證券帳戶"

    @staticmethod
    def _order_result_description(result: object) -> str:
        status = getattr(result, "status", None)
        order_id = getattr(status, "id", None)
        if order_id is None:
            order_id = getattr(status, "order_id", None)
        if order_id:
            return f"委託編號 {order_id}"
        return f"券商回覆：{result!s}"

    def _refresh_controls(self) -> None:
        super()._refresh_controls()
        if hasattr(self, "order_session"):
            self._update_order_controls()

    def _update_order_controls(self) -> None:
        connected = self.order_session is not None
        self.order_connect_button.configure(
            state=tk.DISABLED if connected else tk.NORMAL
        )
        self.order_account_combo.configure(
            state="readonly" if connected else tk.DISABLED
        )
        self.order_logout_button.configure(
            state=tk.NORMAL if connected else tk.DISABLED
        )
        self.order_submit_button.configure(
            state=(
                tk.NORMAL
                if connected and self.order_recommendations
                else tk.DISABLED
            )
        )
        self.order_simulation_check.state(
            ["disabled"] if connected else ["!disabled"]
        )
