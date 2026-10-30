"""State and helpers shared by every tab of the desktop GUI."""

from __future__ import annotations

import logging
import queue
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk
from typing import Callable

from src.gui.background import Messages, run_in_background

logger = logging.getLogger(__name__)


class GuiBase:
    """Running state, the log and the message queue that background work
    reports to.

    Each tab is a mixin on top of this class. A message ``(kind, payload)``
    put on :attr:`messages` is handled on the Tk thread by the method
    ``_on_<kind>(payload)``; unknown kinds are ignored.
    """

    root: tk.Tk
    notebook: ttk.Notebook
    handlers: dict[str, Callable[..., object]]
    messages: Messages
    running: bool
    run_buttons: list[ttk.Button]
    status_var: tk.StringVar
    progress_bar: ttk.Progressbar
    log_widget: scrolledtext.ScrolledText

    def _run_in_background(
        self,
        work: Callable[[], object],
        success_kind: str,
        failure: str,
        error_kind: str = "error",
    ) -> None:
        """Run ``work`` on a worker thread; its result arrives as
        ``success_kind`` and a raised error as ``error_kind`` (logged as
        ``failure``)."""
        run_in_background(self.messages, work, success_kind, failure, error_kind)

    def _drain_messages(self) -> None:
        while True:
            try:
                kind, message = self.messages.get_nowait()
            except queue.Empty:
                break
            handler = getattr(self, f"_on_{kind}", None)
            if handler is not None:
                handler(message)
        self.root.after(100, self._drain_messages)

    def _on_log(self, message: object) -> None:
        self._append_log(str(message))

    def _on_error(self, message: object) -> None:
        self._append_log(f"錯誤：{message}")
        self._finish("執行失敗")
        messagebox.showerror("執行失敗", str(message), parent=self.root)

    def _fail(self, log: str, title: str | None = None, dialog: str | None = None) -> None:
        """Log ``log`` as an error, end the run and optionally show ``dialog``."""
        self._append_log(f"錯誤：{log}")
        self._finish("執行失敗")
        if title is not None:
            messagebox.showerror(title, dialog or log, parent=self.root)

    def _append_log(self, message: str) -> None:
        self.log_widget.configure(state=tk.NORMAL)
        self.log_widget.insert(tk.END, f"{message}\n")
        self.log_widget.see(tk.END)
        self.log_widget.configure(state=tk.DISABLED)

    def _set_running(self, status: str) -> None:
        self.running = True
        self.status_var.set(status)
        progress_bar = getattr(self, "progress_bar", None)
        if progress_bar is not None:
            progress_bar.start(10)
        for button in self.run_buttons:
            button.configure(state=tk.DISABLED)

    def _finish(self, status: str) -> None:
        self.running = False
        self.status_var.set(status)
        progress_bar = getattr(self, "progress_bar", None)
        if progress_bar is not None:
            progress_bar.stop()
        for button in self.run_buttons:
            button.configure(state=tk.NORMAL)
        self._refresh_controls()

    def _refresh_controls(self) -> None:
        """Re-enable tab controls after a run; tabs extend this."""
