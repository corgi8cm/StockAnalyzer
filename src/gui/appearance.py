"""Light or dark appearance, the window icon, and the window's size,
position and tab remembered between runs."""

from __future__ import annotations

import logging
import re
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from src.gui.base import GuiBase
from src.gui.theme import SYSTEM, THEME_LABELS, Palette, apply_theme, on_theme_change
from src.paths import load_settings, save_settings

logger = logging.getLogger(__name__)

ASSETS = Path(__file__).with_name("assets")
ICON_ICO, ICON_PNG = ASSETS / "app.ico", ASSETS / "app.png"
THEME_SETTING, WINDOW_SETTING = "theme", "window"
# Tk writes an offset left of or above the main screen as "+-200".
_GEOMETRY = re.compile(r"(\d+)x(\d+)\+?(-?\d+)\+?(-?\d+)$")


def visible_geometry(geometry: object, screen_width: int, screen_height: int) -> str | None:
    """``geometry`` when it is ``WxH+X+Y`` and mostly on a screen this size."""
    if not isinstance(geometry, str):
        return None
    match = _GEOMETRY.match(geometry.strip())
    if match is None:
        return None
    width, height, x, y = (int(group) for group in match.groups())
    if width < 400 or height < 300 or x + width < 100 or y < -10:
        return None
    if x > screen_width - 100 or y > screen_height - 100:
        return None
    return geometry.strip()


def _save(key: str, value: object) -> None:
    settings = load_settings()
    if settings.get(key) == value:
        return
    settings[key] = value
    try:
        save_settings(settings)
    except OSError as error:
        logger.warning("無法儲存設定：%s", error)


class Appearance(GuiBase):
    theme_var: tk.StringVar

    def _apply_saved_theme(self) -> None:
        saved = load_settings().get(THEME_SETTING)
        choice = saved if isinstance(saved, str) and saved in THEME_LABELS else SYSTEM
        self.theme_var = tk.StringVar(value=THEME_LABELS[choice])
        apply_theme(self.root, choice)
        self._set_icon()

    def _add_theme_picker(self, parent: ttk.Frame) -> None:
        ttk.Label(parent, text="外觀：").pack(side=tk.LEFT, padx=(18, 4))
        combo = ttk.Combobox(
            parent,
            textvariable=self.theme_var,
            values=list(THEME_LABELS.values()),
            state="readonly",
            width=8,
        )
        combo.pack(side=tk.LEFT)
        combo.bind("<<ComboboxSelected>>", lambda _event: self._choose_theme())

    def _choose_theme(self) -> None:
        label = self.theme_var.get()
        choice = next((key for key, text in THEME_LABELS.items() if text == label), SYSTEM)
        apply_theme(self.root, choice)
        _save(THEME_SETTING, choice)

    def _set_icon(self) -> None:
        try:
            if ICON_ICO.is_file():
                self.root.iconbitmap(default=str(ICON_ICO))
            if ICON_PNG.is_file():
                self._icon_image = tk.PhotoImage(file=str(ICON_PNG))
                self.root.iconphoto(True, self._icon_image)
        except tk.TclError as error:
            logger.debug("Icon not set: %s", error)

    def _color_log(self, widget: tk.Text) -> None:
        def apply(colors: Palette) -> None:
            background, foreground = colors.log
            widget.configure(
                background=background,
                foreground=foreground,
                insertbackground=foreground,
                selectbackground=colors.accent,
            )

        on_theme_change(apply)

    # --- window size, position and tab --------------------------------------

    def _restore_window(self) -> None:
        saved = load_settings().get(WINDOW_SETTING)
        if not isinstance(saved, dict):
            return
        geometry = visible_geometry(
            saved.get("geometry"), self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        )
        if geometry is not None:
            self.root.geometry(geometry)
        if saved.get("zoomed") is True:
            self.root.state("zoomed")
        tab = saved.get("tab")
        if isinstance(tab, str):
            for tab_id in self.notebook.tabs():
                if self.notebook.tab(tab_id, "text") == tab:
                    self.notebook.select(tab_id)

    def _save_window(self) -> None:
        try:
            zoomed = self.root.state() == "zoomed"
            if zoomed:
                # The size to come back to when un-maximized.
                self.root.state("normal")
            geometry = self.root.geometry()
            tab = str(self.notebook.tab(self.notebook.select(), "text"))
        except tk.TclError:
            return
        _save(WINDOW_SETTING, {"geometry": geometry, "zoomed": zoomed, "tab": tab})
