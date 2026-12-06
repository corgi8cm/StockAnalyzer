r"""Where Stock Analyzer keeps its own files and the user's working files.

* :func:`app_dir` - the program folder and the default API key file. For a
  frozen executable this is the executable's folder.
* :func:`settings_dir` - ``%APPDATA%\StockAnalyzer``, where ``settings.json``
  lives, so reinstalling the program keeps it. Settings an older version kept
  in the program folder are copied there the first time.
* :func:`resource_path` - read-only files shipped with the program, such as
  ``logging_config.json``.
* :func:`data_dir` - the working folder for logs, the close-price cache and
  the order audit log. ``STOCK_ANALYZER_DATA_DIR`` wins over the folder
  saved in ``settings.json``; the default is the program folder.
* :func:`dated_output` - each day's downloads and reports, in the working
  folder's ``output`` folder.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from pathlib import Path

from src.constants import API_KEY_FILENAME

logger = logging.getLogger(__name__)

DATA_DIR_ENV = "STOCK_ANALYZER_DATA_DIR"
SETTINGS_DIRNAME = "StockAnalyzer"
API_KEY_SETTING, API_KEY_NAME_SETTING = "api_key", "api_key_name"
SETUP_DONE_SETTING = "setup_done"
SETTINGS_FILENAME = "settings.json"
OUTPUT_DIRNAME = "output"
# Dated files that versions before the output folder wrote next to the cache.
_DATED_OUTPUT = re.compile(
    r"\d{4}-\d{2}-\d{2}_(stock_data\.xlsx|calculate_report\.xlsx|analyze_result\.xlsx"
    r"|analysis_report\.html|daily_report\.eml)"
)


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


def settings_dir() -> Path:
    """The per-user folder for settings (see the module docstring)."""
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    return base / SETTINGS_DIRNAME


def settings_path() -> Path:
    return settings_dir() / SETTINGS_FILENAME


def legacy_settings_path() -> Path:
    """Where versions before 4.23 kept the settings."""
    return app_dir() / SETTINGS_FILENAME


def settings_exist() -> bool:
    """Whether settings were ever saved (here or by an older version)."""
    return settings_path().is_file() or legacy_settings_path().is_file()


def _migrate_legacy_settings(path: Path) -> None:
    legacy = legacy_settings_path()
    if path.exists() or not legacy.is_file():
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(legacy.read_bytes())
    except OSError as exc:
        logger.warning("無法搬移舊設定檔 %s：%s", legacy, exc)
        return
    logger.info("已將設定檔從 %s 搬到 %s", legacy, path)


def load_settings() -> dict[str, object]:
    """The saved settings; empty when the file is missing or unreadable."""
    path = settings_path()
    _migrate_legacy_settings(path)
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        logger.warning("無法讀取設定檔 %s，改用預設值：%s", path, exc)
        return {}
    return settings if isinstance(settings, dict) else {}


def save_settings(settings: dict[str, object]) -> None:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def update_settings(**values: object) -> None:
    """Save ``values`` over the saved settings; a read-only folder is logged."""
    settings = load_settings()
    if all(settings.get(key) == value for key, value in values.items()):
        return
    settings.update(values)
    try:
        save_settings(settings)
    except OSError as exc:
        logger.warning("無法儲存設定：%s", exc)


def default_api_key_path() -> Path:
    """The API key file chosen in the setup, or ``api_key.yaml`` in the
    program folder."""
    saved = load_settings().get(API_KEY_SETTING)
    if isinstance(saved, str) and saved:
        return Path(saved)
    return app_dir() / API_KEY_FILENAME


def default_api_key_name() -> str | None:
    saved = load_settings().get(API_KEY_NAME_SETTING)
    return saved if isinstance(saved, str) and saved else None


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
    under which the workflows read and write their dated files."""
    path = data_dir()
    path.mkdir(parents=True, exist_ok=True)
    os.chdir(path)
    move_dated_files_to_output(path)
    return path


def dated_output(date: object, suffix: str) -> Path:
    """``{date}{suffix}`` in the ``output`` folder of the current directory
    (the working folder), which is created if needed."""
    folder = Path(OUTPUT_DIRNAME)
    folder.mkdir(exist_ok=True)
    return folder / f"{date}{suffix}"


def move_dated_files_to_output(folder: Path) -> int:
    """Move dated downloads and reports from ``folder`` into its ``output``
    folder, leaving any whose name is already taken there; returns how many
    moved."""
    output = folder / OUTPUT_DIRNAME
    moved = 0
    for path in sorted(folder.iterdir()):
        if not (path.is_file() and _DATED_OUTPUT.fullmatch(path.name)):
            continue
        target = output / path.name
        if target.exists():
            continue
        output.mkdir(exist_ok=True)
        path.replace(target)
        moved += 1
    if moved:
        logger.info("已將 %d 個日期檔案移到 %s", moved, output)
    return moved
