"""Tkinter interface for the stock analysis workflows.

The window is :class:`StockAnalyzerGUI` in :mod:`src.gui.app`; each tab is a
mixin in its own module and background work goes through
:mod:`src.gui.background`.
"""

from src.gui.app import StockAnalyzerGUI, launch_gui
from src.gui.background import report_result, run_in_background
from src.gui.history_tab import HistoryPanel, export_trade_history
from src.gui.order_review import (
    OrderReview,
    OrderReviewItem,
    OrderSubmission,
    OrderSubmissionOutcome,
    submit_orders,
)
from src.gui_forms import (
    BACKTEST_FIELDS,
    FORMS,
    TARGET_PRICE_FIELDS,
    TRACKER_PARAMETER_FIELDS,
    TRACKERS,
    Field,
    Form,
    _field_validation_error,
    _parse_field_value,
    _write_trade_history_report,
)

__all__ = [
    "BACKTEST_FIELDS",
    "FORMS",
    "TRACKERS",
    "TARGET_PRICE_FIELDS",
    "TRACKER_PARAMETER_FIELDS",
    "Field",
    "Form",
    "HistoryPanel",
    "OrderReview",
    "OrderReviewItem",
    "OrderSubmission",
    "OrderSubmissionOutcome",
    "StockAnalyzerGUI",
    "_field_validation_error",
    "_parse_field_value",
    "_write_trade_history_report",
    "export_trade_history",
    "launch_gui",
    "report_result",
    "run_in_background",
    "submit_orders",
]
