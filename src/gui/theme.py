"""Light and dark appearance: the Sun Valley ttk theme, the app's own
styles and one palette of colors for the widgets ttk does not style.

Widgets colored by hand register a hook with :func:`on_theme_change`; the
hook runs at once and again whenever the theme changes.
"""

from __future__ import annotations

import logging
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import font as tkfont
from tkinter import ttk
from typing import Any

import sv_ttk

logger = logging.getLogger(__name__)

FONT = "Microsoft JhengHei UI"
MONO = "Consolas"
SYSTEM, LIGHT_THEME, DARK_THEME = "system", "light", "dark"
THEME_LABELS = {SYSTEM: "跟隨系統", LIGHT_THEME: "淺色", DARK_THEME: "深色"}


@dataclass(frozen=True)
class Palette:
    name: str
    window: str  # window background
    text: str
    body: str  # explanations
    muted: str  # notes and hints
    accent: str  # links
    rise: str  # Taiwan convention: rises in red
    fall: str  # and falls in green
    error: str
    surface: str  # cards
    surface_alt: str  # metric boxes
    border: str
    shaded: str  # alternate table rows
    done: tuple[str, str, str]  # card background, border, text
    stale: tuple[str, str, str]
    tooltip: tuple[str, str, str]  # background, text, border
    log: tuple[str, str]  # background, text


LIGHT = Palette(
    name=LIGHT_THEME,
    window="#fafafa",
    text="#172033",
    body="#334155",
    muted="#64748b",
    accent="#0057b8",
    rise="#c62828",
    fall="#2e7d32",
    error="#b91c1c",
    surface="#ffffff",
    surface_alt="#f1f5f9",
    border="#cbd5e1",
    shaded="#eef2f7",
    done=("#eaf3de", "#97c459", "#3b6d11"),
    stale=("#faeeda", "#ef9f27", "#854f0b"),
    tooltip=("#fffbe6", "#1f2937", "#d6c98a"),
    log=("#ffffff", "#1f2937"),
)
DARK = Palette(
    name=DARK_THEME,
    window="#1c1c1c",
    text="#f1f5f9",
    body="#cbd5e1",
    muted="#94a3b8",
    accent="#57c8ff",
    rise="#ff6b6b",
    fall="#4ade80",
    error="#f87171",
    surface="#2b2b2b",
    surface_alt="#262a30",
    border="#45474d",
    shaded="#24282e",
    done=("#1f2d1a", "#4d7c2a", "#a3d977"),
    stale=("#33270f", "#b7791f", "#f6c56b"),
    tooltip=("#2d2d30", "#f1f5f9", "#5a5a5f"),
    log=("#141414", "#e5e7eb"),
)
PALETTES = {LIGHT_THEME: LIGHT, DARK_THEME: DARK}

_palette = LIGHT
_hooks: list[Callable[[Palette], None]] = []


def palette() -> Palette:
    """The colors in use."""
    return _palette


def on_theme_change(hook: Callable[[Palette], None]) -> None:
    """Run ``hook`` with the palette now and after every theme change; a hook
    whose widget is gone is dropped."""
    _hooks.append(hook)
    hook(_palette)


def _run_hooks() -> None:
    for hook in list(_hooks):
        try:
            hook(_palette)
        except tk.TclError:  # its widget was destroyed
            _hooks.remove(hook)


def windows_prefers_dark() -> bool:
    """Whether Windows apps are set to the dark mode."""
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
    except (ImportError, OSError):
        return False
    return value == 0


def resolve(choice: str) -> str:
    """LIGHT_THEME or DARK_THEME for a saved choice (SYSTEM follows Windows)."""
    if choice in PALETTES:
        return choice
    return DARK_THEME if windows_prefers_dark() else LIGHT_THEME


def _use_font(size_by_name: dict[str, int]) -> None:
    for name, size in size_by_name.items():
        try:
            tkfont.nametofont(name).configure(family=FONT, size=size)
        except tk.TclError:
            continue


def apply_theme(root: tk.Tk, choice: str) -> Palette:
    """Switch to ``choice`` (SYSTEM, LIGHT_THEME or DARK_THEME) and restyle."""
    global _palette
    name = resolve(choice)
    sv_ttk.set_theme(name, root)
    _palette = PALETTES[name]
    colors = _palette
    _use_font({
        "SunValleyCaptionFont": 11,
        "SunValleyBodyFont": 11,
        "SunValleyBodyStrongFont": 11,
        "SunValleyBodyLargeFont": 13,
        "SunValleySubtitleFont": 15,
        "TkDefaultFont": 11,
        "TkTextFont": 11,
        "TkHeadingFont": 11,
        "TkMenuFont": 11,
        "TkTooltipFont": 10,
    })
    style = ttk.Style(root)
    # A derived style only takes effect under Sun Valley once it has its own
    # layout in the theme.
    for name in (
        "Body.TLabel", "Muted.TLabel", "Rise.TLabel", "Fall.TLabel", "Error.TLabel",
        "Title.TLabel", "History.Treeview", "History.TLabelframe",
    ):
        style.layout(name, style.layout(name.split(".", 1)[1]))
    style.configure(".", font=(FONT, 11))
    style.configure("TLabel", font=(FONT, 11))
    for name, color in (
        ("TLabel", colors.text),
        ("Body.TLabel", colors.body),
        ("Muted.TLabel", colors.muted),
        ("Rise.TLabel", colors.rise),
        ("Fall.TLabel", colors.fall),
        ("Error.TLabel", colors.error),
    ):
        _text_color(style, name, color)
    style.configure("Title.TLabel", font=(FONT, 15, "bold"))
    style.configure("TButton", font=(FONT, 11), padding=(12, 6))
    style.configure("TCheckbutton", font=(FONT, 11))
    style.configure("TRadiobutton", font=(FONT, 11))
    style.configure("TNotebook.Tab", font=(FONT, 11, "bold"), padding=(16, 8))
    style.configure("TLabelframe.Label", font=(FONT, 11, "bold"), foreground=colors.text)
    style.configure("History.TLabelframe.Label", font=(FONT, 13, "bold"))
    style.configure("Treeview", font=(FONT, 11), rowheight=30)
    style.configure("Treeview.Heading", font=(FONT, 11, "bold"))
    style.configure("History.Treeview", font=(FONT, 12), rowheight=34)
    style.configure("History.Treeview.Heading", font=(FONT, 12, "bold"))
    # Primary buttons look like Sun Valley's accent buttons.
    style.layout("Primary.TButton", style.layout("Accent.TButton"))
    style.configure("Primary.TButton", **(style.configure("Accent.TButton") or {}))
    _copy_map(style, "Accent.TButton", "Primary.TButton")
    style.configure("Primary.TButton", font=(FONT, 12, "bold"), padding=(18, 8))
    # Links: flat buttons in the accent color.
    style.layout("Link.TButton", style.layout("Toolbutton"))
    style.configure("Link.TButton", **(style.configure("Toolbutton") or {}))
    _copy_map(style, "Toolbutton", "Link.TButton")
    style.configure("Link.TButton", font=(FONT, 11), padding=(6, 2))
    _text_color(style, "Link.TButton", colors.accent)
    root.configure(background=colors.window)
    if not getattr(root, "_paint_bound", False):
        root.bind_class("TLabel", "<Map>", lambda event: _paint(event.widget), add="+")
        root._paint_bound = True  # type: ignore[attr-defined]
    for widget in _descendants(root):
        _paint(widget)
    _run_hooks()
    logger.debug("Theme: %s", name)
    return _palette


# Label styles whose text color is set on the widget: Sun Valley ignores
# the foreground of derived label styles.
LABEL_TOKENS = {
    "Body.TLabel": "body",
    "Muted.TLabel": "muted",
    "Rise.TLabel": "rise",
    "Fall.TLabel": "fall",
    "Error.TLabel": "error",
}


def _descendants(widget: tk.Misc) -> list[tk.Misc]:
    found: list[tk.Misc] = []
    for child in widget.winfo_children():
        found.append(child)
        found.extend(_descendants(child))
    return found


def _paint(widget: tk.Misc) -> None:
    if not isinstance(widget, ttk.Label):
        return
    token = LABEL_TOKENS.get(str(widget.cget("style")))
    if token is not None:
        widget.configure(foreground=getattr(_palette, token))


def _text_color(style: ttk.Style, name: str, color: str) -> None:
    style.configure(name, foreground=color)


def _copy_map(style: ttk.Style, source: str, target: str) -> None:
    mapping: dict[str, Any] = style.map(source)
    if mapping:
        style.map(target, **mapping)


def color_tags(tree: ttk.Treeview, **tokens: str) -> None:
    """Color a table's tags by palette field, e.g. ``positive="rise"``; a
    ``background:`` prefix colors the row instead of the text."""

    def apply(colors: Palette) -> None:
        for tag, token in tokens.items():
            option, _, field = token.rpartition(":")
            tree.tag_configure(tag, **{option or "foreground": getattr(colors, field)})

    on_theme_change(apply)


def follow_window(widget: tk.Canvas | tk.Text) -> None:
    """Give a plain Tk widget (a scrolling canvas) the window background."""

    def apply(colors: Palette) -> None:
        widget.configure(background=colors.window)

    on_theme_change(apply)
