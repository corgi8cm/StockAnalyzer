"""Hover explanations: a small window near the pointer after a short wait."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Iterator
from tkinter import ttk

from src.gui.help_texts import COLUMN_HELP, help_for

DELAY_MS = 450
_TIP_COLORS = {"background": "#fffbe6", "foreground": "#1f2937", "border": "#d6c98a"}


def set_tip_colors(background: str, foreground: str, border: str) -> None:
    """Colors of tooltips opened from now on (the theme changes them)."""
    _TIP_COLORS.update(background=background, foreground=foreground, border=border)


class Tooltip:
    """Shows ``lookup(event)`` near the pointer while it rests on ``widget``;
    ``lookup`` returns ``None`` where there is nothing to explain."""

    def __init__(self, widget: tk.Misc, lookup: Callable[[tk.Event], str | None]) -> None:
        self.widget = widget
        self.lookup = lookup
        self.text: str | None = None
        self.window: tk.Toplevel | None = None
        self._after: str | None = None
        widget.bind("<Motion>", self._motion, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")

    def _motion(self, event: tk.Event) -> None:
        text = self.lookup(event)
        if text == self.text:
            return
        self.hide()
        self.text = text
        if text:
            x, y = event.x_root, event.y_root
            self._after = self.widget.after(DELAY_MS, lambda: self.show(x, y))

    def show(self, x: int, y: int) -> None:
        self._after = None
        if not self.text:
            return
        window = tk.Toplevel(self.widget)
        window.wm_overrideredirect(True)
        window.wm_attributes("-topmost", True)
        tk.Label(
            window,
            text=self.text,
            justify=tk.LEFT,
            wraplength=420,
            background=_TIP_COLORS["background"],
            foreground=_TIP_COLORS["foreground"],
            highlightthickness=1,
            highlightbackground=_TIP_COLORS["border"],
            padx=10,
            pady=7,
            font=("Microsoft JhengHei UI", 10),
        ).pack()
        window.update_idletasks()
        # Keep the tip on screen near the right and bottom edges.
        right = window.winfo_screenwidth() - window.winfo_reqwidth() - 8
        bottom = window.winfo_screenheight() - window.winfo_reqheight() - 8
        window.wm_geometry(f"+{min(x + 14, right)}+{min(y + 20, bottom)}")
        self.window = window

    def hide(self, _event: object = None) -> None:
        if self._after is not None:
            self.widget.after_cancel(self._after)
            self._after = None
        if self.window is not None:
            self.window.destroy()
            self.window = None
        self.text = None


def heading_help(tree: ttk.Treeview, event: tk.Event) -> str | None:
    """The explanation of the column heading under the pointer."""
    if tree.identify_region(event.x, event.y) != "heading":
        return None
    column = tree.identify_column(event.x)
    if not column:
        return None
    return COLUMN_HELP.get(str(tree.heading(column, "text")).strip())


def explain_headings(tree: ttk.Treeview) -> Tooltip:
    """Explain a table's column headings on hover."""
    _mark(tree)
    return Tooltip(tree, lambda event: heading_help(tree, event))


def _mark(widget: tk.Misc) -> None:
    setattr(widget, "_help_attached", True)  # noqa: B010


def _fixed(text: str) -> Callable[[tk.Event], str]:
    return lambda _event: text


def _descendants(widget: tk.Misc) -> Iterator[tk.Misc]:
    for child in widget.winfo_children():
        yield child
        yield from _descendants(child)


def _text_of(widget: tk.Misc) -> str:
    try:
        return str(widget.cget("text"))
    except tk.TclError:
        return ""


def attach_help(root: tk.Misc) -> list[Tooltip]:
    """Give every label, check box and strategy box with an explanation, and
    every table, a tooltip."""
    tips: list[Tooltip] = []
    for widget in _descendants(root):
        if getattr(widget, "_help_attached", False):
            continue
        if isinstance(widget, ttk.Treeview):
            tips.append(explain_headings(widget))
            continue
        if not isinstance(widget, (ttk.Label, ttk.Checkbutton, ttk.Labelframe)):
            continue
        text = help_for(_text_of(widget))
        if text is None:
            continue
        tips.append(Tooltip(widget, _fixed(text)))
        if isinstance(widget, ttk.Label):
            widget.configure(cursor="question_arrow")
        _mark(widget)
    return tips
