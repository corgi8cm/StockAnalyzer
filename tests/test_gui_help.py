"""Tooltips, the 說明 tab and the tab order."""

import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace

import pytest

from src.gui import StockAnalyzerGUI
from src.gui.app import TAB_ORDER
from src.gui.help_tab import HELP_TAB, guide_text
from src.gui.help_texts import COLUMN_HELP, FIELD_HELP, STRATEGY_HELP, help_for
from src.gui.history_tab import HistoryTab
from src.gui.tooltip import Tooltip, _descendants, attach_help, heading_help
from src.gui_forms import FORMS, TRACKER_PARAMETER_FIELDS, TRACKERS


def test_every_form_field_and_strategy_is_explained() -> None:
    fields = [field for form in FORMS for field in form.fields]
    fields += [field for group in TRACKER_PARAMETER_FIELDS.values() for field in group]
    missing = [field.label for field in fields if field.label not in FIELD_HELP]
    assert missing == []
    assert {tracker.NAME for tracker in TRACKERS} == set(STRATEGY_HELP)


def test_help_for() -> None:
    assert help_for(" 股票清單 ") == FIELD_HELP["股票清單"]
    assert help_for("啟用 Top Pullback") == STRATEGY_HELP["Top Pullback"]
    assert help_for("Bottom Rebound") == STRATEGY_HELP["Bottom Rebound"]
    assert help_for("沒有這個欄位") is None


def test_guide_text_has_every_section() -> None:
    pieces = guide_text()
    titles = [text.strip() for text, tag in pieces if tag == "title"]
    assert titles[0] == "每天怎麼用"
    assert "回測與勝率" in titles
    body = "".join(text for text, tag in pieces if tag == "body")
    assert "0.1425%" in body
    assert "Drawdown Refill" in body


def test_real_gui_tabs_follow_the_workflow(real_gui: StockAnalyzerGUI) -> None:
    titles = [real_gui.notebook.tab(tab, "text") for tab in real_gui.notebook.tabs()]
    assert titles == list(TAB_ORDER)
    assert titles[-1] == HELP_TAB
    assert "每天怎麼用" in real_gui.help_text.get("1.0", tk.END)


def test_real_gui_explains_every_table_column(real_gui: StockAnalyzerGUI) -> None:
    trees = [w for w in _descendants(real_gui.root) if isinstance(w, ttk.Treeview)]
    assert len(trees) >= 5
    assert all(getattr(tree, "_help_attached", False) for tree in trees)
    headings = {
        str(tree.heading(column, "text")).strip()
        for tree in trees
        for column in tree["columns"]
    }
    assert headings - set(COLUMN_HELP) == set()


def test_real_gui_attaches_tooltips_to_labels(real_gui: StockAnalyzerGUI) -> None:
    labelled = {
        str(widget.cget("text"))
        for widget in _descendants(real_gui.root)
        if getattr(widget, "_help_attached", False) and not isinstance(widget, ttk.Treeview)
    }
    assert {"股票清單", "K 線回溯天數", "啟用 Top Pullback", "目前分析結果："} <= labelled
    # A second pass does not attach twice.
    assert attach_help(real_gui.root) == []


def test_tooltip_shows_after_motion_and_hides(real_gui: StockAnalyzerGUI) -> None:
    label = ttk.Label(real_gui.root, text="x")
    texts = iter(["first", "first", None])
    tip = Tooltip(label, lambda _event: next(texts))
    event = SimpleNamespace(x_root=10, y_root=10)
    try:
        tip._motion(event)  # type: ignore[arg-type]
        assert tip.text == "first" and tip._after is not None
        tip._motion(event)  # type: ignore[arg-type]  # same text: keeps waiting
        tip.show(10, 10)
        assert tip.window is not None and tip._after is None
        tip._motion(event)  # type: ignore[arg-type]  # nothing to explain here
        assert tip.window is None and tip.text is None
        tip.show(10, 10)  # no text: nothing opens
        assert tip.window is None
    finally:
        tip.hide()
        label.destroy()


@pytest.mark.parametrize(
    ("region", "column", "expected"),
    [("heading", "#1", COLUMN_HELP["勝率"]), ("cell", "#1", None), ("heading", "", None)],
)
def test_heading_help(region: str, column: str, expected: str | None) -> None:
    class Tree:
        def identify_region(self, _x: int, _y: int) -> str:
            return region

        def identify_column(self, _x: int) -> str:
            return column

        def heading(self, _column: str, _option: str) -> str:
            return "勝率"

    event = SimpleNamespace(x=1, y=1)
    assert heading_help(Tree(), event) == expected  # type: ignore[arg-type]


def test_history_tables_explain_their_headings(real_gui: StockAnalyzerGUI) -> None:
    frame = ttk.Frame(real_gui.root)
    panel = SimpleNamespace(content=frame, tables={})
    signal = SimpleNamespace(
        signal="BUY", code="2330", name="台積電", signal_date="2026-11-06",
        close_price=1000.0, change_percent=1.0, strategies="", us_market="",
    )
    try:
        HistoryTab._populate_trade_history(panel, panel, [signal])  # type: ignore[arg-type]
        (tree,) = panel.tables.values()
        assert tree._help_attached
        headings = {str(tree.heading(column, "text")) for column in tree["columns"]}
        assert headings <= set(COLUMN_HELP)
    finally:
        frame.destroy()
