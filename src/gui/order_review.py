"""Batch order review: the confirmation dialog for the suggested limit
orders and sending the selected ones in the background."""

from __future__ import annotations

import logging
import tkinter as tk
from dataclasses import dataclass
from functools import partial
from tkinter import messagebox, ttk
from typing import Callable

import shioaji as sj

from src.gui.base import GuiBase
from src.gui.theme import FONT, follow_window
from src.trading import OrderRecommendation, OrderSession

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


class OrderReviewTab(GuiBase):
    """Review dialog of the order tab; see :class:`src.gui.order_tab.OrderTab`."""

    order_session: OrderSession | None
    order_recommendations: list[OrderRecommendation]
    order_accounts: dict[str, sj.Account]
    order_review: OrderReview | None
    order_account_var: tk.StringVar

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
            font=(FONT, 12, "bold"),
        ).pack(anchor=tk.W, pady=(0, 4))
        ttk.Label(
            body,
            text="勾選要送出的項目，逐列調整數量與單位；送出前會再次確認完整清單。",
            style="Body.TLabel",
        ).pack(anchor=tk.W, pady=(0, 10))

        table = ttk.Frame(body)
        table.pack(fill=tk.BOTH, expand=True)
        canvas = tk.Canvas(table, highlightthickness=0)
        follow_window(canvas)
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
                rows_frame, text=label, font=(FONT, 11, "bold")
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
            style="Body.TLabel",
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
    def _order_result_description(result: object) -> str:
        status = getattr(result, "status", None)
        order_id = getattr(status, "id", None)
        if order_id is None:
            order_id = getattr(status, "order_id", None)
        if order_id:
            return f"委託編號 {order_id}"
        return f"券商回覆：{result!s}"
