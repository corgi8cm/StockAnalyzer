"""Taiwan time, whatever the machine's time zone.

Trading days, session closes and report dates follow the Taiwan market, but
the daily report runs on GitHub runners set to UTC, so nothing should read
the local clock directly.
"""

from __future__ import annotations

import datetime
from zoneinfo import ZoneInfo

TAIPEI = ZoneInfo("Asia/Taipei")


def taipei_now(now: datetime.datetime | None = None) -> datetime.datetime:
    """The current Taiwan wall-clock time, naive like the market's timestamps."""
    return (now or datetime.datetime.now(datetime.timezone.utc)).astimezone(TAIPEI).replace(
        tzinfo=None
    )


def taipei_today(now: datetime.datetime | None = None) -> datetime.date:
    """Today's date in Taiwan."""
    return taipei_now(now).date()
