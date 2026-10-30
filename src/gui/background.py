"""Run GUI work off the Tk thread and report the outcome on a message queue."""

from __future__ import annotations

import logging
import queue
import threading
from typing import Callable

logger = logging.getLogger(__name__)

Messages = queue.Queue[tuple[str, object]]


def report_result(
    messages: Messages,
    work: Callable[[], object],
    success_kind: str,
    failure: str,
    error_kind: str = "error",
) -> None:
    """Run ``work`` and put ``(success_kind, result)`` on ``messages``.

    When it raises, ``failure`` is logged with the traceback and
    ``(error_kind, str(error))`` is put instead.
    """
    try:
        result = work()
    except Exception as error:
        logger.exception(failure)
        messages.put((error_kind, str(error)))
    else:
        messages.put((success_kind, result))


def run_in_background(
    messages: Messages,
    work: Callable[[], object],
    success_kind: str,
    failure: str,
    error_kind: str = "error",
) -> None:
    """:func:`report_result` on a daemon thread."""
    threading.Thread(
        target=report_result,
        args=(messages, work, success_kind, failure, error_kind),
        daemon=True,
    ).start()
