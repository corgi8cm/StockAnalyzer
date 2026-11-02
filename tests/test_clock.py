import datetime
import re
from pathlib import Path

import pytest

from src.clock import taipei_now, taipei_today

UTC = datetime.timezone.utc
SRC = Path(__file__).resolve().parents[1] / "src"


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        (datetime.datetime(2026, 10, 30, 9, 0, tzinfo=UTC), datetime.date(2026, 10, 30)),
        (datetime.datetime(2026, 10, 30, 15, 59, tzinfo=UTC), datetime.date(2026, 10, 30)),
        (datetime.datetime(2026, 10, 30, 16, 0, tzinfo=UTC), datetime.date(2026, 10, 31)),
    ],
)
def test_taipei_today(utc: datetime.datetime, expected: datetime.date) -> None:
    assert taipei_today(utc) == expected


def test_taipei_now_is_naive_taiwan_wall_clock() -> None:
    # 09:17 UTC is when the scheduled daily report starts: 17:17 in Taiwan.
    now = taipei_now(datetime.datetime(2026, 11, 2, 9, 17, tzinfo=UTC))

    assert now == datetime.datetime(2026, 11, 2, 17, 17)
    assert now.tzinfo is None


def test_taipei_now_converts_other_zones() -> None:
    new_york = datetime.timezone(datetime.timedelta(hours=-5))

    assert taipei_now(datetime.datetime(2026, 11, 2, 4, 17, tzinfo=new_york)) == (
        datetime.datetime(2026, 11, 2, 17, 17)
    )


def test_taipei_now_defaults_to_the_current_time() -> None:
    before = datetime.datetime.now(UTC).astimezone(datetime.timezone(datetime.timedelta(hours=8)))
    now = taipei_now()
    after = datetime.datetime.now(UTC).astimezone(datetime.timezone(datetime.timedelta(hours=8)))

    assert before.replace(tzinfo=None) <= now <= after.replace(tzinfo=None)


def test_source_never_reads_the_local_clock() -> None:
    # GitHub runners are on UTC, so a stray local-clock read gives the wrong
    # Taiwan date or session state; everything goes through src.clock.
    local_clock = re.compile(r"\b(?:date|datetime)\.today\(\)|\bdatetime\.now\(\)")
    offenders = [
        f"{path.name}:{number}"
        for path in sorted(SRC.rglob("*.py"))
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if local_clock.search(line)
    ]

    assert offenders == []
