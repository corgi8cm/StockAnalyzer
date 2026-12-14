"""The stock list drop-down of the home tab. It sets the same value as the
workflow tab's 股票清單 field and remembers the lists used recently."""

from __future__ import annotations

import functools
import tkinter as tk
from collections.abc import Callable, Iterable
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from src.gui.base import GuiBase
from src.gui.theme import FONT
from src.gui_forms import Field
from src.paths import load_settings, update_settings

NO_LIST = "（尚未選擇，請按「瀏覽…」）"
MAX_RECENT_LISTS = 8
LAST_LIST_SETTING = "stock_list"
RECENT_LISTS_SETTING = "recent_stock_lists"
# The list and date of the last finished download, to notice that another
# list was chosen since.
DOWNLOADED_SETTING = "downloaded_list"


def _same_file(first: str, second: str) -> bool:
    return Path(first).resolve() == Path(second).resolve()


def recent_stock_lists() -> list[str]:
    saved = load_settings().get(RECENT_LISTS_SETTING)
    return [path for path in saved if isinstance(path, str)] if isinstance(saved, list) else []


def remember_stock_list(path: str) -> None:
    """Make ``path`` the list of the next start and the most recent one."""
    others = [other for other in recent_stock_lists() if not _same_file(other, path)]
    update_settings(**{
        LAST_LIST_SETTING: path,
        RECENT_LISTS_SETTING: [path, *others][:MAX_RECENT_LISTS],
    })


def list_choices(paths: Iterable[str]) -> dict[str, str]:
    """Drop-down text -> path for the existing files in ``paths``: the file
    name, with its folder when two lists share a name."""
    unique: list[str] = []
    for path in paths:
        if path and Path(path).is_file() and not any(_same_file(path, p) for p in unique):
            unique.append(path)
    names = [Path(path).name for path in unique]
    return {
        name if names.count(name) == 1 else f"{name}（{Path(path).resolve().parent}）": path
        for name, path in zip(names, unique)
    }


def recording_download(handler: Callable[..., object]) -> Callable[..., object]:
    """``handler`` that notes the list it downloaded once it succeeds."""

    @functools.wraps(handler)
    def download(**values: object) -> object:
        result = handler(**values)
        path = values.get("from_list")
        if path:
            remember_stock_list(str(path))
            update_settings(
                **{DOWNLOADED_SETTING: {"date": str(values.get("date")), "path": str(path)}}
            )
        return result

    return download


def list_changed(path: str, date: str, stock_data: Path) -> bool:
    """Whether ``stock_data`` (``date``'s download) is not from the list at
    ``path`` as it is now: another list was used, or the file is newer."""
    if not path or not stock_data.is_file() or not Path(path).is_file():
        return False
    if Path(path).stat().st_mtime > stock_data.stat().st_mtime:
        return True
    used = load_settings().get(DOWNLOADED_SETTING)
    if not isinstance(used, dict) or used.get("date") != date:
        return False
    return not _same_file(str(used.get("path")), path)


class StockListPicker(GuiBase):
    fields: dict[str, dict[str, tuple[Field, tk.StringVar]]]
    stock_list_choice_var: tk.StringVar
    stock_list_combo: ttk.Combobox
    _stock_list_choices: dict[str, str]

    def _workflow_variable(self, key: str) -> tk.StringVar | None:
        for action_fields in self.fields.values():
            if key in action_fields:
                variable: tk.StringVar = action_fields[key][1]
                return variable
        return None

    def _stock_list_path(self) -> str:
        variable = self._workflow_variable("from_list")
        return variable.get().strip() if variable is not None else ""

    def _add_stock_list_picker(self, parent: ttk.Frame) -> None:
        ttk.Label(parent, text="股票清單", style="Muted.TLabel").pack(side=tk.LEFT)
        self.stock_list_choice_var = tk.StringVar()
        self.stock_list_combo = ttk.Combobox(
            parent, textvariable=self.stock_list_choice_var, state="readonly", width=44,
            font=(FONT, 11),
        )
        self.stock_list_combo.pack(side=tk.LEFT, padx=(6, 0))
        self.stock_list_combo.bind("<<ComboboxSelected>>", lambda _event: self._choose_stock_list())
        ttk.Button(parent, text="瀏覽…", command=self._browse_stock_list).pack(
            side=tk.LEFT, padx=(6, 0)
        )
        variable = self._workflow_variable("from_list")
        if variable is not None:
            variable.trace_add("write", lambda *_: self._refresh_stock_lists())
        self._refresh_stock_lists()

    def _refresh_stock_lists(self) -> None:
        """Offer the current list, the recent ones and the one the
        fundamentals tab writes."""
        if not hasattr(self, "stock_list_choice_var"):
            return
        current = self._stock_list_path()
        screened = self._workflow_variable("stock_list_output")
        choices = list_choices(
            [current, *recent_stock_lists(), screened.get().strip() if screened else ""]
        )
        self._stock_list_choices = choices
        self.stock_list_combo.configure(values=list(choices))
        self.stock_list_choice_var.set(
            next((text for text, path in choices.items() if path == current), NO_LIST)
        )

    def _set_stock_list(self, path: str) -> None:
        variable = self._workflow_variable("from_list")
        if variable is None:
            return
        previous = variable.get().strip()
        if previous and Path(previous).is_file():
            remember_stock_list(previous)  # stays in the drop-down
        path = str(Path(path).resolve())
        remember_stock_list(path)
        variable.set(path)

    def _choose_stock_list(self) -> None:
        path = self._stock_list_choices.get(self.stock_list_choice_var.get())
        if path:
            self._set_stock_list(path)

    def _browse_stock_list(self) -> bool:
        """Ask for a list; ``False`` when cancelled."""
        current = self._stock_list_path()
        folder = Path(current).parent if current else Path()
        path = filedialog.askopenfilename(
            title="選擇股票清單",
            filetypes=(("Excel 活頁簿", "*.xlsx *.xls"),),
            initialdir=(folder if folder.is_dir() else Path()).resolve(),
            parent=self.root,
        )
        if path:
            self._set_stock_list(path)
        return bool(path)

    def _ensure_stock_list(self) -> bool:
        """Ask for the list right here when none is chosen or it is gone."""
        current = self._stock_list_path()
        if current and Path(current).is_file():
            return True
        if current:
            messagebox.showwarning(
                "找不到股票清單", f"檔案已不存在，請重新選擇：\n{current}", parent=self.root
            )
        return self._browse_stock_list()
