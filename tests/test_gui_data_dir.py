"""The working-folder row of the main window."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src import paths
from src.gui import StockAnalyzerGUI
from src.gui import app as app_module

CACHE = ".stock_close_cache.sqlite3"


class Var:
    def __init__(self, value: str) -> None:
        self.value = value

    def get(self) -> str:
        return self.value

    def set(self, value: str) -> None:
        self.value = value


@pytest.fixture
def folders(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Path, Path]:
    monkeypatch.delenv(paths.DATA_DIR_ENV, raising=False)
    # _change_data_dir changes the current directory; monkeypatch restores it.
    monkeypatch.chdir(tmp_path)
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    return old, new


def _app(old: Path) -> StockAnalyzerGUI:
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.running = False
    app.root = Mock()
    app.data_dir_var = Var(str(old))  # type: ignore[assignment]
    app._append_log = Mock()  # type: ignore[method-assign]
    return app


def _dialogs(
    monkeypatch: pytest.MonkeyPatch, chosen: str, copy_cache: bool = True
) -> SimpleNamespace:
    dialogs = SimpleNamespace(
        askdirectory=Mock(return_value=chosen),
        askyesno=Mock(return_value=copy_cache),
        showinfo=Mock(),
    )
    monkeypatch.setattr(app_module.filedialog, "askdirectory", dialogs.askdirectory)
    monkeypatch.setattr(app_module.messagebox, "askyesno", dialogs.askyesno)
    monkeypatch.setattr(app_module.messagebox, "showinfo", dialogs.showinfo)
    return dialogs


def test_changing_the_folder_copies_the_cache_and_saves_it(
    monkeypatch: pytest.MonkeyPatch, folders: tuple[Path, Path]
) -> None:
    old, new = folders
    (old / CACHE).write_bytes(b"cache")
    dialogs = _dialogs(monkeypatch, str(new))
    app = _app(old)

    app._change_data_dir()

    assert (new / CACHE).read_bytes() == b"cache"
    assert (old / CACHE).exists()
    assert paths.data_dir() == new
    assert Path.cwd() == new.resolve()
    assert app.data_dir_var.get() == str(new)
    dialogs.askyesno.assert_called_once()
    assert "工作資料夾已變更為" in app._append_log.call_args.args[0]


def test_declining_the_copy_still_changes_the_folder(
    monkeypatch: pytest.MonkeyPatch, folders: tuple[Path, Path]
) -> None:
    old, new = folders
    (old / CACHE).write_bytes(b"cache")
    _dialogs(monkeypatch, str(new), copy_cache=False)

    _app(old)._change_data_dir()

    assert not (new / CACHE).exists()
    assert paths.data_dir() == new


def test_existing_cache_in_the_new_folder_is_kept_without_asking(
    monkeypatch: pytest.MonkeyPatch, folders: tuple[Path, Path]
) -> None:
    old, new = folders
    (old / CACHE).write_bytes(b"old")
    (new / CACHE).write_bytes(b"new")
    dialogs = _dialogs(monkeypatch, str(new))

    _app(old)._change_data_dir()

    dialogs.askyesno.assert_not_called()
    assert (new / CACHE).read_bytes() == b"new"


@pytest.mark.parametrize("chosen", ["", "same"])
def test_cancelling_or_choosing_the_same_folder_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, folders: tuple[Path, Path], chosen: str
) -> None:
    old, _ = folders
    _dialogs(monkeypatch, str(old) if chosen == "same" else "")
    app = _app(old)

    app._change_data_dir()

    assert app.data_dir_var.get() == str(old)
    assert not paths.settings_path().exists()
    app._append_log.assert_not_called()


def test_environment_folder_cannot_be_changed_in_the_gui(
    monkeypatch: pytest.MonkeyPatch, folders: tuple[Path, Path]
) -> None:
    old, new = folders
    dialogs = _dialogs(monkeypatch, str(new))
    monkeypatch.setenv(paths.DATA_DIR_ENV, str(old))

    _app(old)._change_data_dir()

    dialogs.showinfo.assert_called_once()
    dialogs.askdirectory.assert_not_called()


def test_no_change_while_a_workflow_runs(
    monkeypatch: pytest.MonkeyPatch, folders: tuple[Path, Path]
) -> None:
    old, new = folders
    dialogs = _dialogs(monkeypatch, str(new))
    app = _app(old)
    app.running = True

    app._change_data_dir()

    dialogs.askdirectory.assert_not_called()


def test_real_window_shows_the_working_folder(real_gui: StockAnalyzerGUI) -> None:
    import tkinter as tk
    from tkinter import ttk

    def widgets(widget: tk.Misc) -> list[tk.Misc]:
        return [widget, *(w for child in widget.winfo_children() for w in widgets(child))]

    all_widgets = widgets(real_gui.root)
    assert any(
        isinstance(widget, ttk.Label)
        and str(widget.cget("textvariable")) == str(real_gui.data_dir_var)
        for widget in all_widgets
    )
    (button,) = (
        widget for widget in all_widgets
        if isinstance(widget, ttk.Button) and widget.cget("text") == "變更…"
    )
    assert button in real_gui.run_buttons
