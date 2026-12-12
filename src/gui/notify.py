"""Let the user know a long run finished while they were in another window:
flash the taskbar button and play the system sound."""

from __future__ import annotations

import ctypes
import logging
import sys
import tkinter as tk

logger = logging.getLogger(__name__)

_FLASHW_ALL, _FLASHW_TIMERNOFG = 0x3, 0xC


class _FlashInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint),
        ("hwnd", ctypes.c_void_p),
        ("dwFlags", ctypes.c_uint),
        ("uCount", ctypes.c_uint),
        ("dwTimeout", ctypes.c_uint),
    ]


def window_is_active(root: tk.Misc) -> bool:
    """Whether the application's window has the keyboard focus."""
    try:
        return root.focus_displayof() is not None
    except (tk.TclError, KeyError):
        return False


def flash_taskbar(root: tk.Misc) -> bool:
    """Flash the window's taskbar button until it is brought to the front;
    ``False`` where Windows is not available."""
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
        info = _FlashInfo(ctypes.sizeof(_FlashInfo), hwnd, _FLASHW_ALL | _FLASHW_TIMERNOFG, 0, 0)
        user32.FlashWindowEx(ctypes.byref(info))
    except (AttributeError, OSError, tk.TclError) as error:
        logger.debug("Taskbar flash failed: %s", error)
        return False
    return True


def notify_finished(root: tk.Misc) -> bool:
    """Flash and chime when the window is in the background; returns whether
    it did."""
    if window_is_active(root):
        return False
    root.bell()
    flash_taskbar(root)
    return True
