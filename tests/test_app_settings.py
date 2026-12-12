"""Settings in %APPDATA%, the setup wizard, error dialogs and notifications."""

import sys
import tkinter as tk
from pathlib import Path
from unittest.mock import Mock

import pytest

from src import paths
from src.gui import StockAnalyzerGUI
from src.gui import error_dialog as error_module
from src.gui import notify as notify_module
from src.gui import setup_wizard as wizard_module
from src.gui.base import GuiBase
from src.gui.error_dialog import UNKNOWN, ErrorDialog, explain_error
from src.gui.setup_wizard import SetupChoices, check_choices, needs_setup, suggested_data_dir
from src.gui.theme import DARK_THEME, LIGHT_THEME, THEME_LABELS, apply_theme

# --- settings ---------------------------------------------------------------


def test_settings_live_in_appdata(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    assert paths.settings_dir() == tmp_path / "roaming" / "StockAnalyzer"
    monkeypatch.delenv("APPDATA")
    assert paths.settings_dir().parts[-3:] == ("AppData", "Roaming", "StockAnalyzer")


def test_legacy_settings_are_copied_once(tmp_path: Path) -> None:
    legacy = paths.legacy_settings_path()
    legacy.write_text('{"data_dir": "D:/stocks"}', encoding="utf-8")
    assert paths.settings_exist()

    assert paths.load_settings() == {"data_dir": "D:/stocks"}
    assert paths.settings_path().is_file()
    legacy.write_text('{"data_dir": "E:/other"}', encoding="utf-8")
    assert paths.load_settings() == {"data_dir": "D:/stocks"}  # the copy wins


def test_settings_folder_is_created_on_save(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    target = tmp_path / "new" / "settings.json"
    monkeypatch.setattr(paths, "settings_path", lambda: target)
    paths.save_settings({"a": 1})
    assert target.is_file()


def test_update_settings(caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    paths.update_settings(theme="dark", api_key="k.yaml")
    assert paths.load_settings() == {"theme": "dark", "api_key": "k.yaml"}
    assert paths.default_api_key_path() == Path("k.yaml")
    assert paths.default_api_key_name() is None
    paths.update_settings(api_key_name="SecondKey")
    assert paths.default_api_key_name() == "SecondKey"

    def fail(_settings: object) -> None:
        raise OSError("read-only")

    monkeypatch.setattr(paths, "save_settings", fail)
    paths.update_settings(theme="dark")  # unchanged: nothing to save
    paths.update_settings(theme="light")
    assert "無法儲存設定" in caplog.text


def test_default_api_key_is_next_to_the_program() -> None:
    assert paths.default_api_key_path() == paths.app_dir() / "api_key.yaml"


def test_unmovable_legacy_settings_are_logged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    paths.legacy_settings_path().write_text("{}", encoding="utf-8")
    blocker = tmp_path / "blocked"
    blocker.write_text("a file, not a folder", encoding="utf-8")
    monkeypatch.setattr(paths, "settings_path", lambda: blocker / "settings.json")
    assert paths.load_settings() == {}
    assert "無法搬移舊設定檔" in caplog.text


# --- error dialog -------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "words"),
    [
        ("[WinError 32] The process cannot access the file", "Excel"),
        ("[Errno 13] Permission denied: 'x.xlsx'", "Excel"),
        ("Token is expired, please login again", "Shioaji"),
        ("HTTPSConnectionPool: Max retries exceeded", "網路"),
        ("[Errno 2] No such file or directory: '2026-12-05_stock_data.xlsx'", "前一個步驟"),
        ("Worksheet named 'Close Prices' not found", "找不到"),
        ("KeyError: 'Close'", "內容"),
        ("MemoryError", "記憶體"),
        ("something else", "未預期"),
    ],
)
def test_explain_error(message: str, words: str) -> None:
    assert words in explain_error(message)


def test_unknown_error_points_to_the_log() -> None:
    assert explain_error("???") == UNKNOWN


def test_open_log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    opened = Mock()
    monkeypatch.setattr(error_module.os, "startfile", opened, raising=False)
    assert error_module.open_log() is False
    (tmp_path / "main.log").write_text("log", encoding="utf-8")
    assert error_module.open_log() is True
    opened.assert_called_once_with(tmp_path / "main.log")


def test_error_dialog(
    real_gui: StockAnalyzerGUI, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)  # no main.log here
    show_log = Mock()
    dialog = ErrorDialog(real_gui.root, "執行失敗", "Permission denied: x.xlsx", show_log)
    try:
        dialog.copy()
        assert real_gui.root.clipboard_get() == "Permission denied: x.xlsx"
        dialog.open_log()
        show_log.assert_called_once_with()
    finally:
        dialog.close()
    assert not dialog.window.winfo_exists()


def test_main_window_errors_use_the_dialog(
    real_gui: StockAnalyzerGUI, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = Mock()
    monkeypatch.setattr("src.gui.app.ErrorDialog", dialog)
    real_gui._show_error("執行失敗", "boom")
    dialog.assert_called_once_with(real_gui.root, "執行失敗", "boom", real_gui._show_log)


# --- notifications ------------------------------------------------------------


def test_notify_only_in_the_background(monkeypatch: pytest.MonkeyPatch) -> None:
    root = Mock()
    flash = Mock(return_value=True)
    monkeypatch.setattr(notify_module, "flash_taskbar", flash)
    root.focus_displayof.return_value = object()
    assert notify_module.notify_finished(root) is False
    root.focus_displayof.return_value = None
    assert notify_module.notify_finished(root) is True
    root.bell.assert_called_once_with()
    flash.assert_called_once_with(root)
    root.focus_displayof.side_effect = tk.TclError("gone")
    assert notify_module.window_is_active(root) is False


def test_flash_taskbar(real_gui: StockAnalyzerGUI, monkeypatch: pytest.MonkeyPatch) -> None:
    assert notify_module.flash_taskbar(real_gui.root) is (sys.platform == "win32")
    monkeypatch.setattr(notify_module.sys, "platform", "linux")
    assert notify_module.flash_taskbar(real_gui.root) is False


def test_only_long_runs_notify(monkeypatch: pytest.MonkeyPatch) -> None:
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.run_buttons = []
    app.status_var = Mock()
    app._refresh_controls = Mock()  # type: ignore[method-assign]
    app._notify_finished = Mock()  # type: ignore[method-assign]
    clock = iter([100.0, 103.0, 200.0, 215.0])
    monkeypatch.setattr("src.gui.base.time.monotonic", lambda: next(clock))
    GuiBase._set_running(app, "quick")
    GuiBase._finish(app, "done")
    app._notify_finished.assert_not_called()
    GuiBase._set_running(app, "long")
    GuiBase._finish(app, "done")
    app._notify_finished.assert_called_once_with()
    GuiBase._finish(app, "again")  # nothing was running
    app._notify_finished.assert_called_once_with()


# --- setup wizard -------------------------------------------------------------


def test_needs_setup_until_done() -> None:
    assert needs_setup()
    paths.update_settings(setup_done=True)
    assert not needs_setup()


def test_installed_program_suggests_documents(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(paths.DATA_DIR_ENV)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "StockAnalyzer.exe"))
    assert suggested_data_dir() == Path.home() / "Documents" / "StockAnalyzer"
    paths.set_data_dir(tmp_path / "work")
    assert suggested_data_dir() == tmp_path / "work"


def test_check_choices(tmp_path: Path) -> None:
    key = tmp_path / "api_key.yaml"
    key.write_text("x", encoding="utf-8")
    good = SetupChoices(tmp_path / "work", str(key), "SecondKey", LIGHT_THEME)
    assert check_choices(good) is None
    assert check_choices(SetupChoices(None, "", "", LIGHT_THEME)) is None
    assert "請選擇" in (check_choices(SetupChoices(Path(""), "", "", LIGHT_THEME)) or "")
    assert "不是資料夾" in (check_choices(SetupChoices(key, "", "", LIGHT_THEME)) or "")
    assert "找不到" in (check_choices(SetupChoices(None, str(tmp_path / "no.yaml"), "x", "x")) or "")
    assert "區段" in (check_choices(SetupChoices(None, str(key), " ", LIGHT_THEME)) or "")


@pytest.fixture
def wizard(real_gui: StockAnalyzerGUI):  # noqa: ANN201
    real_gui._open_setup()
    yield real_gui
    real_gui._close_setup()
    apply_theme(real_gui.root, LIGHT_THEME)


def test_wizard_saves_key_location_and_theme(wizard: StockAnalyzerGUI, tmp_path: Path) -> None:
    gui = wizard
    assert gui.setup_window is not None
    gui._open_setup()  # a second call only raises the open window
    key = tmp_path / "keys.yaml"
    key.write_text("secret", encoding="utf-8")
    gui.setup_vars["api_key"].set(str(key))
    gui.setup_vars["api_key_name"].set("MyKey")
    gui.setup_vars["theme"].set(THEME_LABELS[DARK_THEME])
    old_key = gui._form_variable("api_key")
    assert old_key is not None
    before = old_key.get()
    try:
        gui._finish_setup()
        settings = paths.load_settings()
        assert settings["setup_done"] is True
        assert settings["api_key"] == str(key) and settings["api_key_name"] == "MyKey"
        assert settings["theme"] == DARK_THEME
        assert old_key.get() == str(key)
        assert gui.order_api_key_name_var.get() == "MyKey"
        assert gui.setup_window is None
        assert not (tmp_path / "keys.yaml").read_text(encoding="utf-8") == ""  # untouched
    finally:
        old_key.set(before)
        gui.order_api_key_name_var.set("SecondKey")


def test_wizard_rejects_a_missing_key(
    wizard: StockAnalyzerGUI, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    error = Mock()
    monkeypatch.setattr(wizard_module.messagebox, "showerror", error)
    wizard.setup_vars["api_key"].set(str(tmp_path / "missing.yaml"))
    wizard._finish_setup()
    error.assert_called_once()
    assert wizard.setup_window is not None


def test_skipping_the_wizard_does_not_ask_again(wizard: StockAnalyzerGUI) -> None:
    wizard._skip_setup()
    assert wizard.setup_window is None
    assert not needs_setup()


def test_wizard_moves_to_the_chosen_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(paths.DATA_DIR_ENV)
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.root = Mock()
    app.fields = {}
    app._append_log = Mock()  # type: ignore[method-assign]
    app._switch_data_dir = Mock()  # type: ignore[method-assign]
    app.setup_window = None
    monkeypatch.setattr(wizard_module, "apply_theme", Mock())
    app.setup_vars = {
        "data_dir": Var(str(tmp_path / "work")),
        "api_key": Var(""),
        "api_key_name": Var(""),
        "theme": Var(THEME_LABELS[LIGHT_THEME]),
    }
    app._finish_setup()
    assert (tmp_path / "work").is_dir()
    app._switch_data_dir.assert_called_once_with(tmp_path / "work")
    assert "api_key" not in paths.load_settings()


class Var:
    def __init__(self, value: str) -> None:
        self.value = value

    def get(self) -> str:
        return self.value

    def set(self, value: str) -> None:
        self.value = value


def test_wizard_browse_buttons(wizard: StockAnalyzerGUI, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wizard_module.filedialog, "askdirectory", Mock(return_value="C:/work"))
    monkeypatch.setattr(wizard_module.filedialog, "askopenfilename", Mock(return_value="C:/k.yaml"))
    wizard._browse_setup_folder()
    wizard._browse_setup_key()
    assert wizard.setup_vars["data_dir"].get() == str(Path("C:/work"))
    assert wizard.setup_vars["api_key"].get() == str(Path("C:/k.yaml"))
    monkeypatch.setattr(wizard_module.filedialog, "askdirectory", Mock(return_value=""))
    wizard._browse_setup_folder()
    assert wizard.setup_vars["data_dir"].get() == str(Path("C:/work"))


def test_launch_opens_the_wizard_the_first_time(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.gui import app as app_module

    gui = Mock()
    monkeypatch.setattr(app_module, "StockAnalyzerGUI", Mock(return_value=gui))
    app_module.launch_gui({}, "x")
    gui.root.after.assert_called_once_with(300, gui._open_setup)
    gui.run.assert_called_once_with()

    paths.update_settings(setup_done=True)
    gui.reset_mock()
    app_module.launch_gui({}, "x")
    gui.root.after.assert_not_called()
