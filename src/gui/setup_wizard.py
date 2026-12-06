"""First-run setup: the working folder, where the API key file is and the
appearance. The key file is only remembered by its location, never copied.

The window opens by itself the first time and from 「設定…」 at the top.
"""

from __future__ import annotations

import sys
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from src.gui.base import GuiBase
from src.gui.error_dialog import center_on
from src.gui.theme import FONT, SYSTEM, THEME_LABELS, apply_theme
from src.paths import (
    API_KEY_NAME_SETTING,
    API_KEY_SETTING,
    SETUP_DONE_SETTING,
    app_dir,
    data_dir,
    data_dir_from_environment,
    load_settings,
    update_settings,
)

THEME_SETTING = "theme"


def needs_setup() -> bool:
    """Whether the setup has not been finished or skipped yet."""
    return load_settings().get(SETUP_DONE_SETTING) is not True


def suggested_data_dir() -> Path:
    """The working folder to offer: the current one, except the program
    folder of an installed program, which may be replaced on update."""
    current = data_dir()
    if getattr(sys, "frozen", False) and current.resolve() == app_dir().resolve():
        return Path.home() / "Documents" / "StockAnalyzer"
    return current


@dataclass(frozen=True)
class SetupChoices:
    data_dir: Path | None  # None: chosen by STOCK_ANALYZER_DATA_DIR
    api_key: str
    api_key_name: str
    theme: str


def check_choices(choices: SetupChoices) -> str | None:
    """What is wrong with ``choices``, or ``None``."""
    if choices.data_dir is not None:
        if str(choices.data_dir).strip() in ("", ".") or not choices.data_dir.is_absolute():
            return r"請選擇工作資料夾（完整路徑，例如 D:\Stocks）。"
        if choices.data_dir.exists() and not choices.data_dir.is_dir():
            return f"工作資料夾不是資料夾：\n{choices.data_dir}"
    if choices.api_key and not Path(choices.api_key).is_file():
        return f"找不到 API 憑證檔：\n{choices.api_key}\n（可以先留空，之後再設定）"
    if choices.api_key and not choices.api_key_name.strip():
        return "請填寫憑證區段名稱。"
    return None


class SetupWizard(GuiBase):
    setup_window: tk.Toplevel | None = None
    setup_vars: dict[str, tk.StringVar]

    def _switch_data_dir(self, new: Path) -> None:  # the main window does this
        raise NotImplementedError

    def _open_setup(self) -> None:
        if self.setup_window is not None and self.setup_window.winfo_exists():
            self.setup_window.lift()
            return
        settings = load_settings()
        saved_key = settings.get(API_KEY_SETTING)
        workflow_key = self._form_variable("api_key")
        key_name = self._form_variable("api_key_name")
        theme = settings.get(THEME_SETTING)
        self.setup_vars = {
            "data_dir": tk.StringVar(value=str(suggested_data_dir())),
            "api_key": tk.StringVar(
                value=saved_key if isinstance(saved_key, str)
                else workflow_key.get() if workflow_key is not None else ""
            ),
            "api_key_name": tk.StringVar(
                value=key_name.get() if key_name is not None else "SecondKey"
            ),
            "theme": tk.StringVar(
                value=THEME_LABELS.get(theme if isinstance(theme, str) else SYSTEM, THEME_LABELS[SYSTEM])
            ),
        }
        window = tk.Toplevel(self.root)
        window.title("設定 Stock Analyzer")
        window.transient(self.root)
        window.resizable(False, False)
        window.protocol("WM_DELETE_WINDOW", self._skip_setup)
        self.setup_window = window
        body = ttk.Frame(window, padding=(24, 18))
        body.pack(fill=tk.BOTH, expand=True)
        ttk.Label(body, text="歡迎使用 Stock Analyzer", font=(FONT, 16, "bold")).grid(
            row=0, column=0, columnspan=3, sticky=tk.W
        )
        ttk.Label(
            body,
            text="先設定三件事，之後都可以在視窗上方的「設定…」修改。",
            style="Muted.TLabel",
        ).grid(row=1, column=0, columnspan=3, sticky=tk.W, pady=(2, 14))

        row = self._setup_row(
            body, 2, "① 工作資料夾", "data_dir",
            "下載的資料、報告與執行紀錄放在這裡。建議選不在 OneDrive 同步範圍的本機資料夾。",
            self._browse_setup_folder,
        )
        if data_dir_from_environment():
            row.configure(state=tk.DISABLED)
            self.setup_vars["data_dir"].set(f"{data_dir()}（由環境變數指定）")
        self._setup_row(
            body, 4, "② API 憑證 YAML", "api_key",
            "存放 Shioaji API Key 與 Secret 的檔案。程式只記住它的位置，不會複製或上傳；沒有可先留空。",
            self._browse_setup_key,
        )
        ttk.Label(body, text="憑證區段名稱").grid(row=6, column=0, sticky=tk.W, pady=(6, 0))
        ttk.Entry(body, textvariable=self.setup_vars["api_key_name"], width=20).grid(
            row=6, column=1, sticky=tk.W, pady=(6, 0)
        )
        ttk.Label(body, text="③ 外觀").grid(row=7, column=0, sticky=tk.W, pady=(14, 0))
        ttk.Combobox(
            body, textvariable=self.setup_vars["theme"], values=list(THEME_LABELS.values()),
            state="readonly", width=10,
        ).grid(row=7, column=1, sticky=tk.W, pady=(14, 0))

        buttons = ttk.Frame(body)
        buttons.grid(row=8, column=0, columnspan=3, sticky=tk.E, pady=(20, 0))
        ttk.Button(buttons, text="完成", command=self._finish_setup, style="Primary.TButton").pack(
            side=tk.RIGHT
        )
        ttk.Button(buttons, text="稍後再設定", command=self._skip_setup).pack(side=tk.RIGHT, padx=8)
        center_on(window, self.root)

    def _setup_row(
        self, body: ttk.Frame, row: int, title: str, key: str, note: str, browse: object
    ) -> ttk.Entry:
        ttk.Label(body, text=title, font=(FONT, 12, "bold")).grid(row=row, column=0, sticky=tk.W)
        entry = ttk.Entry(body, textvariable=self.setup_vars[key], width=58)
        entry.grid(row=row, column=1, sticky=tk.EW, padx=(10, 6))
        ttk.Button(body, text="瀏覽…", command=browse).grid(row=row, column=2)  # type: ignore[arg-type]
        ttk.Label(body, text=note, style="Muted.TLabel", wraplength=560).grid(
            row=row + 1, column=1, columnspan=2, sticky=tk.W, padx=(10, 0), pady=(2, 8)
        )
        return entry

    def _browse_setup_folder(self) -> None:
        chosen = filedialog.askdirectory(
            title="選擇工作資料夾", parent=self.setup_window or self.root, mustexist=False
        )
        if chosen:
            self.setup_vars["data_dir"].set(str(Path(chosen)))

    def _browse_setup_key(self) -> None:
        chosen = filedialog.askopenfilename(
            title="選擇 API 憑證 YAML",
            filetypes=(("YAML 檔案", "*.yaml *.yml"), ("所有檔案", "*.*")),
            parent=self.setup_window or self.root,
        )
        if chosen:
            self.setup_vars["api_key"].set(str(Path(chosen)))

    def _setup_choices(self) -> SetupChoices:
        values = {key: variable.get().strip() for key, variable in self.setup_vars.items()}
        theme = next((key for key, text in THEME_LABELS.items() if text == values["theme"]), SYSTEM)
        return SetupChoices(
            data_dir=None if data_dir_from_environment() else Path(values["data_dir"]),
            api_key=values["api_key"],
            api_key_name=values["api_key_name"],
            theme=theme,
        )

    def _finish_setup(self) -> None:
        choices = self._setup_choices()
        problem = check_choices(choices)
        if problem is not None:
            messagebox.showerror("設定不完整", problem, parent=self.setup_window or self.root)
            return
        if choices.data_dir is not None:
            choices.data_dir.mkdir(parents=True, exist_ok=True)
            self._switch_data_dir(choices.data_dir)
        if choices.api_key:
            for key, value in (("api_key", choices.api_key), ("api_key_name", choices.api_key_name)):
                variable = self._form_variable(key)
                if variable is not None:
                    variable.set(value)
            for name, value in (
                ("order_api_key_var", choices.api_key),
                ("order_api_key_name_var", choices.api_key_name),
            ):
                variable = getattr(self, name, None)
                if variable is not None:
                    variable.set(value)
        apply_theme(self.root, choices.theme)
        theme_var = getattr(self, "theme_var", None)
        if theme_var is not None:
            theme_var.set(THEME_LABELS[choices.theme])
        values: dict[str, object] = {SETUP_DONE_SETTING: True, THEME_SETTING: choices.theme}
        if choices.api_key:
            values[API_KEY_SETTING] = choices.api_key
            values[API_KEY_NAME_SETTING] = choices.api_key_name
        update_settings(**values)
        self._append_log("設定完成。")
        self._close_setup()

    def _skip_setup(self) -> None:
        update_settings(**{SETUP_DONE_SETTING: True})
        self._close_setup()

    def _close_setup(self) -> None:
        if self.setup_window is not None:
            self.setup_window.destroy()
            self.setup_window = None

    def _form_variable(self, key: str) -> tk.StringVar | None:
        for action_fields in getattr(self, "fields", {}).values():
            if key in action_fields:
                variable: tk.StringVar = action_fields[key][1]
                return variable
        return None
