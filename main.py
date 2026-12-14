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

APP_VERSION = "4.23.0"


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


SMOKE_TEST_FLAG = "--smoke-test"


def smoke_test(seconds: float = 2.0) -> int:
    """Build the main window, keep it up for ``seconds`` and close it: the
    build script runs the packed exe this way to catch missing files."""
    from src.gui import StockAnalyzerGUI

    gui = StockAnalyzerGUI(workflow.build_handlers(), APP_VERSION)
    gui.root.after(int(seconds * 1000), gui.root.destroy)
    gui.run()
    return 0


def _ensure_standard_streams() -> None:
    """Give a windowed executable, which has no console and so no stdout or
    stderr, somewhere to write: progress bars and libraries print to them."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    """Open the desktop GUI in the working folder (see ``src.paths``); with
    ``--smoke-test`` open it briefly and exit."""
    args = sys.argv[1:] if argv is None else argv
    _ensure_standard_streams()
    enter_data_dir()
    configure_logging()
    if SMOKE_TEST_FLAG in args:
        return smoke_test()
    _launch_gui()
    return 0


if __name__ == "__main__":
    sys.exit(main())
