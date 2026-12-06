"""The one analysis result every tab works on, chosen at the top of the
window: the newest in the working folder's ``output`` unless the user picks
another."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from src.constants import ANALYZE_RESULT_FILENAME_SUFFIX
from src.gui.base import GuiBase
from src.gui.theme import FONT
from src.paths import OUTPUT_DIRNAME

NO_RESULT = "（尚無分析結果）"


def analysis_results(folder: Path) -> list[Path]:
    """The analysis results in ``folder``, newest first."""
    return sorted(folder.glob(f"*{ANALYZE_RESULT_FILENAME_SUFFIX}"), reverse=True)


def latest_analysis_result(folder: Path) -> Path | None:
    """The newest analysis result in ``folder``, if any."""
    results = analysis_results(folder)
    return results[0] if results else None


def result_label(path: Path, folder: Path) -> str:
    """How the picker names ``path``: its date when it is in ``folder``,
    otherwise its full path."""
    name = path.name
    if path.parent.resolve() == folder.resolve() and name.endswith(ANALYZE_RESULT_FILENAME_SUFFIX):
        return name[: -len(ANALYZE_RESULT_FILENAME_SUFFIX)]
    return str(path)


class AnalysisPicker(GuiBase):
    """The shared ``analysis_file_var`` and the drop-down that sets it."""

    analysis_file_var: tk.StringVar
    analysis_choice_var: tk.StringVar
    analysis_combo: ttk.Combobox
    # The path last filled in automatically, so a file the user chose stays.
    _analysis_auto_file: str | None = None
    _analysis_choices: dict[str, str]

    def _add_analysis_picker(self, parent: ttk.Frame) -> None:
        ttk.Label(parent, text="目前分析結果：").pack(side=tk.LEFT)
        self.analysis_combo = ttk.Combobox(
            parent, textvariable=self.analysis_choice_var, state="readonly", width=14,
            font=(FONT, 11),
        )
        self.analysis_combo.pack(side=tk.LEFT)
        self.analysis_combo.bind("<<ComboboxSelected>>", lambda _event: self._choose_analysis())
        ttk.Button(parent, text="瀏覽…", command=self._browse_analysis_file).pack(
            side=tk.LEFT, padx=(6, 0)
        )
        self._refresh_analysis_results()

    def _add_analysis_note(self, parent: ttk.Frame) -> None:
        """A line telling which analysis result this tab works on."""
        ttk.Label(parent, text="分析結果：").pack(side=tk.LEFT)
        ttk.Label(parent, textvariable=self.analysis_choice_var, font=(FONT, 12, "bold")).pack(
            side=tk.LEFT
        )
        ttk.Label(parent, text="（在視窗上方「目前分析結果」切換）", style="Muted.TLabel").pack(
            side=tk.LEFT, padx=(6, 0)
        )

    def _refresh_analysis_results(self) -> None:
        """List the results in ``output`` and follow the newest, unless the
        user chose another file that still exists."""
        if not hasattr(self, "analysis_choice_var"):
            return
        folder = Path(OUTPUT_DIRNAME)
        results = analysis_results(folder)
        current = self.analysis_file_var.get().strip()
        if not (current and current != self._analysis_auto_file and Path(current).is_file()):
            current = str(results[0].resolve()) if results else ""
            self._analysis_auto_file = current
            self.analysis_file_var.set(current)
        choices = {result_label(path, folder): str(path.resolve()) for path in results}
        if current and current not in choices.values():
            choices[result_label(Path(current), folder)] = current
        self._analysis_choices = choices
        combo = getattr(self, "analysis_combo", None)
        if combo is not None:
            combo.configure(values=list(choices) or [NO_RESULT])
        chosen = next((label for label, path in choices.items() if path == current), NO_RESULT)
        self.analysis_choice_var.set(chosen)

    def _choose_analysis(self) -> None:
        path = self._analysis_choices.get(self.analysis_choice_var.get())
        if path:
            self.analysis_file_var.set(path)

    def _browse_analysis_file(self) -> None:
        path = filedialog.askopenfilename(
            title="選擇分析結果檔案",
            filetypes=(("分析結果", f"*{ANALYZE_RESULT_FILENAME_SUFFIX}"), ("Excel 活頁簿", "*.xlsx")),
            initialdir=Path(OUTPUT_DIRNAME).resolve(),
        )
        if path:
            self.analysis_file_var.set(str(Path(path).resolve()))
            self._refresh_analysis_results()
