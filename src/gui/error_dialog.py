"""Errors in plain words: what probably went wrong and what to try, with the
original message and a button that opens the log."""

from __future__ import annotations

import os
import re
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk

from src.gui.theme import FONT, MONO, palette

LOG_FILENAME = "main.log"
UNKNOWN = "發生未預期的錯誤。完整的錯誤經過已寫入執行紀錄（main.log），可以開啟查看或提供給開發者。"

# (pattern in the message, case-insensitive) -> what to tell the user; the
# first match wins.
_HINTS: tuple[tuple[str, str], ...] = (
    (
        r"permission denied|winerror 32|being used by another process|PermissionError|拒絕存取",
        "檔案正在被其他程式使用或沒有寫入權限：如果用 Excel 開著這個檔案，請先關閉再試；"
        "也請確認工作資料夾可以寫入。",
    ),
    (
        r"api_key|secret|token|login|sign ?in|憑證|登入|unauthori[sz]ed|401",
        "Shioaji 登入失敗：請確認 API 憑證 YAML 的位置與區段名稱正確，金鑰沒有過期；"
        "正式下單另需 CA 憑證與密碼。",
    ),
    (
        r"timed? ?out|connection|max retries|name resolution|network|連線|網路",
        "網路連線失敗：請確認電腦有連上網路，稍後再試。",
    ),
    (
        r"no such file|not found|找不到|不存在|FileNotFoundError",
        "找不到需要的檔案：請確認檔案位置，或先執行前一個步驟（例如計算前要先下載）。",
    ),
    (
        r"worksheet|sheet|工作表|欄位|column|KeyError",
        "檔案的內容和預期不同：請確認選的是本程式產生的檔案，必要時重新執行產生它的步驟。",
    ),
    (r"MemoryError|out of memory|記憶體", "記憶體不足：請關閉其他程式，或減少股票數量後再試。"),
)


def explain_error(message: str) -> str:
    """A plain-language explanation of an error message."""
    for pattern, hint in _HINTS:
        if re.search(pattern, message, re.IGNORECASE):
            return hint
    return UNKNOWN


def log_path() -> Path:
    """The log file the application writes in the working folder."""
    return Path(LOG_FILENAME).resolve()


def open_log() -> bool:
    """Open the log with its default program; ``False`` when it is missing."""
    path = log_path()
    if not path.is_file():
        return False
    os.startfile(path)  # Windows only
    return True


def center_on(window: tk.Toplevel, parent: tk.Misc) -> None:
    """Put ``window`` in the middle of ``parent``'s window."""
    window.update_idletasks()
    top = parent.winfo_toplevel()
    x = top.winfo_rootx() + (top.winfo_width() - window.winfo_reqwidth()) // 2
    y = top.winfo_rooty() + (top.winfo_height() - window.winfo_reqheight()) // 3
    window.geometry(f"+{max(x, 0)}+{max(y, 0)}")


class ErrorDialog:
    """A modal window: the explanation, the original message and buttons
    to open the log, copy the message or close."""

    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        message: str,
        show_log: Callable[[], None] | None = None,
    ) -> None:
        self.message = message
        self.show_log = show_log
        colors = palette()
        window = tk.Toplevel(parent)
        window.title(title)
        window.configure(background=colors.window)
        window.transient(parent.winfo_toplevel())
        window.resizable(False, False)
        self.window = window
        body = ttk.Frame(window, padding=(20, 16))
        body.pack(fill=tk.BOTH, expand=True)
        ttk.Label(body, text=title, font=(FONT, 14, "bold")).pack(anchor=tk.W)
        ttk.Label(
            body, text=explain_error(message), wraplength=520, justify=tk.LEFT
        ).pack(anchor=tk.W, pady=(8, 10))
        ttk.Label(body, text="錯誤訊息：", style="Muted.TLabel").pack(anchor=tk.W)
        detail = tk.Text(
            body, height=min(8, max(2, message.count("\n") + 2)), width=70, wrap=tk.WORD,
            font=(MONO, 10), relief=tk.FLAT, background=colors.log[0], foreground=colors.log[1],
        )
        detail.insert("1.0", message)
        detail.configure(state=tk.DISABLED)
        detail.pack(fill=tk.X, pady=(2, 12))
        buttons = ttk.Frame(body)
        buttons.pack(fill=tk.X)
        ttk.Button(buttons, text="關閉", command=self.close, style="Primary.TButton").pack(
            side=tk.RIGHT
        )
        ttk.Button(buttons, text="複製錯誤訊息", command=self.copy).pack(side=tk.RIGHT, padx=8)
        ttk.Button(buttons, text="開啟執行紀錄", command=self.open_log).pack(side=tk.RIGHT)
        center_on(window, parent)
        window.bind("<Escape>", lambda _event: self.close())
        window.protocol("WM_DELETE_WINDOW", self.close)
        try:
            window.grab_set()
        except tk.TclError:  # another window holds the grab
            pass

    def copy(self) -> None:
        self.window.clipboard_clear()
        self.window.clipboard_append(self.message)

    def open_log(self) -> None:
        if not open_log() and self.show_log is not None:
            self.show_log()

    def close(self) -> None:
        self.window.grab_release()
        self.window.destroy()
