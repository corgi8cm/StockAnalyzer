"""Light and dark appearance, the icon and the remembered window."""

from collections.abc import Iterator
from tkinter import ttk
from unittest.mock import Mock

import pytest

from src.gui import StockAnalyzerGUI
from src.gui import appearance as appearance_module
from src.gui import theme as theme_module
from src.gui.appearance import visible_geometry
from src.gui.theme import (
    DARK,
    DARK_THEME,
    LIGHT,
    LIGHT_THEME,
    SYSTEM,
    THEME_LABELS,
    apply_theme,
    palette,
    resolve,
)


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    saved: dict[str, object] = {}
    monkeypatch.setattr(appearance_module, "load_settings", lambda: dict(saved))
    monkeypatch.setattr(
        appearance_module, "save_settings", lambda values: saved.update(values)
    )
    return saved


@pytest.fixture
def themed(real_gui: StockAnalyzerGUI) -> Iterator[StockAnalyzerGUI]:
    yield real_gui
    apply_theme(real_gui.root, LIGHT_THEME)


def test_resolve(monkeypatch: pytest.MonkeyPatch) -> None:
    assert resolve(DARK_THEME) == DARK_THEME
    assert resolve(LIGHT_THEME) == LIGHT_THEME
    monkeypatch.setattr(theme_module, "windows_prefers_dark", lambda: True)
    assert resolve(SYSTEM) == DARK_THEME
    monkeypatch.setattr(theme_module, "windows_prefers_dark", lambda: False)
    assert resolve("anything") == LIGHT_THEME


def test_windows_prefers_dark_reads_the_registry() -> None:
    assert isinstance(theme_module.windows_prefers_dark(), bool)


def test_palettes_differ() -> None:
    assert LIGHT.rise != LIGHT.fall and DARK.rise != DARK.fall
    assert LIGHT.window != DARK.window


@pytest.mark.parametrize(
    ("geometry", "expected"),
    [
        ("1280x900+10+20", "1280x900+10+20"),
        (" 1280x900+10+20 ", "1280x900+10+20"),
        ("1280x900+5000+20", None),  # on a screen that is gone
        ("1280x900+10+-200", None),
        ("200x100+10+20", None),
        ("zoomed", None),
        (None, None),
    ],
)
def test_visible_geometry(geometry: object, expected: str | None) -> None:
    assert visible_geometry(geometry, 2560, 1440) == expected


def test_switching_theme_recolors_everything(
    themed: StockAnalyzerGUI, settings: dict[str, object]
) -> None:
    gui = themed
    hint = next(
        widget
        for widget in theme_module._descendants(gui.root)
        if isinstance(widget, ttk.Label) and str(widget.cget("style")) == "Muted.TLabel"
    )
    gui.theme_var.set(THEME_LABELS[DARK_THEME])
    gui._choose_theme()
    assert palette() is DARK
    assert settings["theme"] == DARK_THEME
    assert str(hint.cget("foreground")) == DARK.muted
    assert str(gui.log_widget.cget("background")) == DARK.log[0]
    assert str(gui.help_text.cget("background")) == DARK.window
    card = gui.home_cards["download_data"]
    assert str(card.labels[3].cget("fg")) == DARK.accent

    gui.theme_var.set(THEME_LABELS[LIGHT_THEME])
    gui._choose_theme()
    assert palette() is LIGHT
    assert str(hint.cget("foreground")) == LIGHT.muted


def test_color_tags_follow_the_theme(themed: StockAnalyzerGUI) -> None:
    tree = ttk.Treeview(themed.root)
    try:
        theme_module.color_tags(tree, up="rise", row="background:shaded")
        assert str(tree.tag_configure("up", "foreground")) == LIGHT.rise
        apply_theme(themed.root, DARK_THEME)
        assert str(tree.tag_configure("up", "foreground")) == DARK.rise
        assert str(tree.tag_configure("row", "background")) == DARK.shaded
    finally:
        tree.destroy()
    # The hook of the destroyed table is dropped on the next change.
    apply_theme(themed.root, LIGHT_THEME)


def test_window_is_remembered(themed: StockAnalyzerGUI, settings: dict[str, object]) -> None:
    gui = themed
    gui.root.geometry("1200x800+30+40")
    gui.root.update_idletasks()
    gui._select_tab("買賣建議")
    gui._save_window()
    saved = settings["window"]
    assert isinstance(saved, dict)
    assert saved["tab"] == "買賣建議" and saved["zoomed"] is False
    assert saved["geometry"] == gui.root.geometry()

    gui._select_tab("首頁")
    settings["window"] = {"geometry": "1100x780+50+60", "zoomed": False, "tab": "說明"}
    gui._restore_window()
    gui.root.update_idletasks()
    assert gui.notebook.tab(gui.notebook.select(), "text") == "說明"
    gui._select_tab("首頁")


def test_restore_window_ignores_missing_settings(
    themed: StockAnalyzerGUI, settings: dict[str, object]
) -> None:
    themed._restore_window()  # nothing saved
    settings["window"] = "broken"
    themed._restore_window()


def test_saved_theme_is_applied(themed: StockAnalyzerGUI, settings: dict[str, object]) -> None:
    settings["theme"] = DARK_THEME
    themed._apply_saved_theme()
    assert palette() is DARK
    assert themed.theme_var.get() == THEME_LABELS[DARK_THEME]
    settings["theme"] = "purple"
    themed._apply_saved_theme()
    assert themed.theme_var.get() == THEME_LABELS[SYSTEM]


def test_save_failure_is_logged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(appearance_module, "load_settings", dict)

    def fail(_values: object) -> None:
        raise OSError("read-only")

    monkeypatch.setattr(appearance_module, "save_settings", fail)
    appearance_module._save("theme", DARK_THEME)  # does not raise


def _fake_window(state: str = "normal") -> StockAnalyzerGUI:
    app = StockAnalyzerGUI.__new__(StockAnalyzerGUI)
    app.root = Mock()
    app.root.winfo_screenwidth.return_value = 2560
    app.root.winfo_screenheight.return_value = 1440
    app.root.state.return_value = state
    app.root.geometry.return_value = "1280x900+10+20"
    app.notebook = Mock()
    app.notebook.tabs.return_value = ["a", "b"]
    app.notebook.tab.side_effect = lambda tab, _option: {"a": "首頁", "b": "說明"}.get(tab, "首頁")
    app.notebook.select.return_value = "a"
    return app


def test_restore_a_maximized_window(settings: dict[str, object]) -> None:
    app = _fake_window()
    settings["window"] = {"geometry": "1280x900+10+20", "zoomed": True, "tab": "說明"}
    app._restore_window()
    app.root.geometry.assert_called_with("1280x900+10+20")
    app.root.state.assert_called_with("zoomed")
    app.notebook.select.assert_called_with("b")


def test_save_a_maximized_window_keeps_its_normal_size(settings: dict[str, object]) -> None:
    app = _fake_window("zoomed")
    app._save_window()
    app.root.state.assert_called_with("normal")
    assert settings["window"] == {"geometry": "1280x900+10+20", "zoomed": True, "tab": "首頁"}


def test_icon_errors_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    import tkinter as tk

    app = _fake_window()
    app.root.iconbitmap.side_effect = tk.TclError("no icon")
    app._set_icon()  # does not raise
