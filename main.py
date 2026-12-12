"""Stock Analyzer entry point: configure logging and open the desktop GUI.

The workflows live in ``src.workflow`` (download, calculate, analyze, orders),
``src.analysis`` (strategy evaluation) and ``src.signal_report`` (signal
summaries and HTML charts).
"""

import json
import logging
import logging.config
import os
import sys
from pathlib import Path

from src import workflow
from src.paths import enter_data_dir, resource_path

APP_VERSION = "4.19.1"


def configure_logging(config_path: Path | None = None) -> None:
    """Configure application logging from the JSON settings file."""
    path = config_path or resource_path("logging_config.json")
    with path.open("r", encoding="utf-8") as file:
        logging_config = json.load(file)
    logging.config.dictConfig(logging_config)


def _launch_gui() -> None:
    """Launch the desktop interface with handlers for each workflow."""
    from src.gui import launch_gui

    launch_gui(workflow.build_handlers(), APP_VERSION)


def _ensure_standard_streams() -> None:
    """Give a windowed executable, which has no console and so no stdout or
    stderr, somewhere to write: progress bars and libraries print to them."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


def main() -> None:
    """Open the desktop GUI in the working folder (see ``src.paths``)."""
    _ensure_standard_streams()
    enter_data_dir()
    configure_logging()
    _launch_gui()


if __name__ == "__main__":
    main()
