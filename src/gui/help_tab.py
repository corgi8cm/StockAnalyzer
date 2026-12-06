"""The 說明 tab: how to use the program and how to read its numbers."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from src.gui.base import GuiBase
from src.gui.help_texts import GUIDE
from src.gui.theme import FONT, Palette, on_theme_change

HELP_TAB = "說明"


def guide_text() -> list[tuple[str, str]]:
    """The guide as ``(text, tag)`` pieces: tag ``title`` or ``body``."""
    pieces: list[tuple[str, str]] = []
    for title, paragraphs in GUIDE:
        pieces.append((f"{title}\n", "title"))
        pieces.extend((f"{paragraph}\n", "body") for paragraph in paragraphs)
        pieces.append(("\n", "body"))
    return pieces


class HelpTab(GuiBase):
    help_text: tk.Text

    def _add_help_tab(self) -> None:
        tab = ttk.Frame(self.notebook, padding=(24, 16))
        self.notebook.add(tab, text=HELP_TAB)
        text = tk.Text(
            tab, wrap=tk.WORD, relief=tk.FLAT, borderwidth=0, padx=12, pady=8,
            font=(FONT, 12), spacing1=3, spacing3=3, cursor="arrow",
        )
        scrollbar = ttk.Scrollbar(tab, orient=tk.VERTICAL, command=text.yview)
        text.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        text.pack(fill=tk.BOTH, expand=True)
        text.tag_configure("title", font=(FONT, 15, "bold"), spacing1=12, spacing3=6)
        text.tag_configure("body", lmargin1=8, lmargin2=8)
        for piece, tag in guide_text():
            text.insert(tk.END, piece, tag)
        text.configure(state=tk.DISABLED)
        self.help_text = text

        def recolor(colors: Palette) -> None:
            text.configure(background=colors.window, foreground=colors.text)
            text.tag_configure("title", foreground=colors.accent)

        on_theme_change(recolor)
