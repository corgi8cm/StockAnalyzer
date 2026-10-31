"""Where Stock Analyzer keeps its own files and the user's working files.

* :func:`app_dir` - the program folder: ``settings.json`` and the default
  API key file. For a frozen executable this is the executable's folder.
* :func:`resource_path` - read-only files shipped with the program, such as
  ``logging_config.json``.
* :func:`data_dir` - the working folder for downloaded data, reports, logs,
  the close-price cache and the order audit log. ``STOCK_ANALYZER_DATA_DIR``
  wins over the folder saved in ``settings.json``; the default is the
  program folder.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

DATA_DIR_ENV = "STOCK_ANALYZER_DATA_DIR"
SETTINGS_FILENAME = "settings.json"


def app_dir() -> Path:
    """The program folder."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource_path(name: str) -> Path:
    """A read-only file shipped with the program (unpacked next to the code
    of a one-file executable)."""
    bundle = getattr(sys, "_MEIPASS", None)
    return (Path(bundle) if bundle else app_dir()) / name


def settings_path() -> Path:
    return app_dir() / SETTINGS_FILENAME


def load_settings() -> dict[str, object]:
    """The saved settings; empty when the file is missing or unreadable."""
    path = settings_path()
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        logger.warning("無法讀取設定檔 %s，改用預設值：%s", path, exc)
        return {}
    return settings if isinstance(settings, dict) else {}


def save_settings(settings: dict[str, object]) -> None:
    settings_path().write_text(
        json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def data_dir_from_environment() -> bool:
    """Whether ``STOCK_ANALYZER_DATA_DIR`` chooses the working folder."""
    return bool(os.environ.get(DATA_DIR_ENV))


def data_dir() -> Path:
    """The working folder (see the module docstring)."""
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        return Path(override).expanduser()
    saved = load_settings().get("data_dir")
    if isinstance(saved, str) and saved:
        return Path(saved).expanduser()
    return app_dir()


def set_data_dir(path: Path) -> None:
    """Save ``path`` as the working folder for later runs."""
    settings = load_settings()
    settings["data_dir"] = str(path)
    save_settings(settings)


def enter_data_dir() -> Path:
    """Create the working folder if needed and make it the current directory,
    where the workflows read and write their dated files."""
    path = data_dir()
    path.mkdir(parents=True, exist_ok=True)
    os.chdir(path)
    return path
