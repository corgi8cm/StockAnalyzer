import datetime
from zoneinfo import ZoneInfo

import pytest
import requests

from src import us_market
from src.us_market import UsMarketMove

NEW_YORK = ZoneInfo("America/New_York")


def _ts(day: datetime.date, hour: int = 9, minute: int = 30) -> int:
    return int(datetime.datetime.combine(day, datetime.time(hour, minute), NEW_YORK).timestamp())


def _payload(
    closes: list[tuple[datetime.date, float | None]],
    regular_session: datetime.date | None = None,
) -> dict[str, object]:
    meta: dict[str, object] = {"exchangeTimezoneName": "America/New_York"}
    if regular_session is not None:
        meta["currentTradingPeriod"] = {
            "regular": {
                "start": _ts(regular_session),
                "end": _ts(regular_session, 16, 0),
            }
        }
    return {
        "chart": {
            "result": [
                {
                    "meta": meta,
                    "timestamp": [_ts(day) for day, _ in closes],
                    "indicators": {"quote": [{"close": [close for _, close in closes]}]},
                }
            ],
            "error": None,
        }
    }


D = datetime.date
WEEK = [
    (D(2026, 10, 22), 100.0),
    (D(2026, 10, 23), 98.0),   # Friday
    (D(2026, 10, 26), 99.0),   # Monday
    (D(2026, 10, 27), 101.0),
    (D(2026, 10, 28), 103.02),
]
AFTER_CLOSE = datetime.datetime(2026, 10, 29, 22, 0, tzinfo=datetime.timezone.utc)


def test_parse_daily_closes_returns_sorted_session_dates_in_new_york_time() -> None:
    closes = us_market.parse_daily_closes(_payload(list(reversed(WEEK))), AFTER_CLOSE)

    assert closes == WEEK


def test_parse_daily_closes_skips_missing_and_non_finite_closes() -> None:
    payload = _payload([(D(2026, 10, 26), None), (D(2026, 10, 27), float("nan")), (D(2026, 10, 28), 5.0)])

    assert us_market.parse_daily_closes(payload, AFTER_CLOSE) == [(D(2026, 10, 28), 5.0)]


def test_parse_daily_closes_drops_session_still_trading() -> None:
    session = D(2026, 10, 29)
    payload = _payload([*WEEK, (session, 104.0)], regular_session=session)
    during = datetime.datetime.combine(session, datetime.time(13, 0), NEW_YORK)
    after = datetime.datetime.combine(session, datetime.time(16, 0), NEW_YORK)

    assert us_market.parse_daily_closes(payload, during)[-1] == WEEK[-1]
    assert us_market.parse_daily_closes(payload, after)[-1] == (session, 104.0)


@pytest.mark.parametrize(
    "payload",
    [
        {"chart": {"result": None, "error": {"code": "Not Found"}}},
        {"chart": {"result": [], "error": None}},
        {},
    ],
)
def test_parse_daily_closes_rejects_error_payloads(payload: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="Yahoo chart error"):
        us_market.parse_daily_closes(payload, AFTER_CLOSE)


@pytest.mark.parametrize(
    ("taiwan_date", "session", "close", "previous"),
    [
        (D(2026, 10, 29), D(2026, 10, 28), 103.02, 101.0),  # Thu TW <- Wed US
        (D(2026, 10, 26), D(2026, 10, 23), 98.0, 100.0),    # Mon TW <- Fri US
        (D(2026, 10, 24), D(2026, 10, 23), 98.0, 100.0),    # Sat TW <- Fri US
        (D(2026, 11, 2), D(2026, 10, 28), 103.02, 101.0),   # latest available
    ],
)
def test_previous_session_move_uses_last_us_session_before_taiwan_date(
    taiwan_date: datetime.date,
    session: datetime.date,
    close: float,
    previous: float,
) -> None:
    move = us_market.previous_session_move("^GSPC", "S&P 500", WEEK, taiwan_date)

    assert move == UsMarketMove("^GSPC", "S&P 500", session, close, previous)


def test_previous_session_move_needs_two_prior_sessions() -> None:
    assert us_market.previous_session_move("^GSPC", "S&P 500", WEEK, D(2026, 10, 23)) is None
    assert us_market.previous_session_move("^GSPC", "S&P 500", [], D(2026, 10, 23)) is None


def test_previous_session_move_rejects_non_positive_previous_close() -> None:
    closes = [(D(2026, 10, 27), 0.0), (D(2026, 10, 28), 5.0)]

    assert us_market.previous_session_move("X", "X", closes, D(2026, 10, 29)) is None


@pytest.mark.parametrize(
    ("close", "direction", "change", "percent"),
    [(103.02, "上漲", 2.02, 2.0), (98.98, "下跌", -2.02, -2.0), (101.0, "平盤", 0.0, 0.0)],
)
def test_move_change_and_direction(
    close: float, direction: str, change: float, percent: float
) -> None:
    move = UsMarketMove("^GSPC", "S&P 500", D(2026, 10, 28), close, 101.0)

    assert move.change == pytest.approx(change)
    assert move.change_percent == pytest.approx(percent)
    assert move.direction == direction


class _FakeResponse:
    def __init__(self, payload: object, status_error: Exception | None = None) -> None:
        self.payload = payload
        self.status_error = status_error

    def raise_for_status(self) -> None:
        if self.status_error:
            raise self.status_error

    def json(self) -> object:
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


def test_fetch_requests_each_index_for_the_taiwan_date_window() -> None:
    calls: list[tuple[str, dict[str, object]]] = []

    def fake_get(url: str, **kwargs: object) -> _FakeResponse:
        calls.append((url, kwargs))
        return _FakeResponse(_payload(WEEK))

    moves = us_market.fetch_us_market_moves(
        D(2026, 10, 29), now=AFTER_CLOSE, http_get=fake_get
    )

    assert [move.symbol for move in moves] == [symbol for symbol, _ in us_market.US_INDICES]
    assert {move.session_date for move in moves} == {D(2026, 10, 28)}
    assert calls[0][0] == "https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC"
    params = calls[0][1]["params"]
    assert params["interval"] == "1d"
    assert params["period1"] == int(datetime.datetime(2026, 10, 9, tzinfo=datetime.timezone.utc).timestamp())
    assert params["period2"] == int(datetime.datetime(2026, 10, 30, tzinfo=datetime.timezone.utc).timestamp())
    assert calls[0][1]["headers"]["User-Agent"]
    assert calls[0][1]["timeout"] == 10


@pytest.mark.parametrize(
    "response",
    [
        requests.ConnectionError("offline"),
        _FakeResponse({}, status_error=requests.HTTPError("429")),
        _FakeResponse(ValueError("not json")),
        _FakeResponse({"chart": {"result": None, "error": "bad"}}),
        _FakeResponse({"chart": {"result": [{"meta": {}}]}}),
        _FakeResponse(_payload(WEEK[:1])),
    ],
    ids=["connection", "http-error", "bad-json", "api-error", "malformed", "too-short"],
)
def test_fetch_skips_index_that_fails_and_keeps_others(
    response: object,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def fake_get(url: str, **_kwargs: object) -> _FakeResponse:
        if "%5EGSPC" in url:
            if isinstance(response, Exception):
                raise response
            return response  # type: ignore[return-value]
        return _FakeResponse(_payload(WEEK))

    moves = us_market.fetch_us_market_moves(D(2026, 10, 29), now=AFTER_CLOSE, http_get=fake_get)

    assert "^GSPC" not in [move.symbol for move in moves]
    assert len(moves) == len(us_market.US_INDICES) - 1
    assert "S&P 500" in caplog.text


def test_fetch_uses_module_getter_by_default() -> None:
    # conftest replaces the module getter with one that is offline.
    assert us_market.fetch_us_market_moves(D(2026, 10, 29)) == []


@pytest.mark.parametrize(
    ("moves", "expected"),
    [
        ([], "無法取得前一交易日美股資料"),
        (
            [
                UsMarketMove("^SOX", "費城半導體", D(2026, 10, 28), 90.0, 100.0),
                UsMarketMove("^GSPC", "S&P 500", D(2026, 10, 28), 103.0, 100.0),
            ],
            "美股 2026-10-28：S&P 500 上漲 3.00%",
        ),
        (
            [UsMarketMove("^SOX", "費城半導體", D(2026, 10, 28), 90.0, 100.0)],
            "美股 2026-10-28：費城半導體 下跌 10.00%",
        ),
    ],
    ids=["empty", "leads-with-sp500", "falls-back-to-first"],
)
def test_headline(moves: list[UsMarketMove], expected: str) -> None:
    assert us_market.headline(moves) == expected


@pytest.mark.parametrize(
    ("close", "expected"),
    [
        (7743.98, "S&P 500 7,743.98 ▲ +21.38 (+0.28%)"),
        (7700.00, "S&P 500 7,700.00 ▼ -22.60 (-0.29%)"),
        (7722.60, "S&P 500 7,722.60 － +0.00 (+0.00%)"),
    ],
)
def test_format_move(close: float, expected: str) -> None:
    move = UsMarketMove("^GSPC", "S&P 500", D(2026, 10, 28), close, 7722.60)

    assert us_market.format_move(move) == expected


def test_live_like_payload_shape_is_parsed() -> None:
    """Shape captured from the real endpoint (trimmed)."""
    payload = {
        "chart": {
            "result": [
                {
                    "meta": {
                        "symbol": "^GSPC",
                        "exchangeTimezoneName": "America/New_York",
                        "currentTradingPeriod": {
                            "regular": {"start": 1793280600, "end": 1793304000}
                        },
                    },
                    "timestamp": [1793194200, 1793280600],
                    "indicators": {
                        "quote": [{"close": [7743.97998046875, 7719.52001953125]}],
                        "adjclose": [{"adjclose": [7743.97998046875, 7719.52001953125]}],
                    },
                }
            ],
            "error": None,
        }
    }
    during_session = datetime.datetime.fromtimestamp(1793290000, datetime.timezone.utc)

    assert us_market.parse_daily_closes(payload, during_session) == [
        (D(2026, 10, 28), pytest.approx(7743.98))
    ]



# --- History over a date range ------------------------------------------------

def test_history_moves_before_maps_each_taiwan_date_to_its_own_session() -> None:
    history = us_market.UsMarketHistory({"^GSPC": WEEK, "^SOX": WEEK[:3]})

    thursday = history.moves_before(D(2026, 10, 29))
    monday = history.moves_before(D(2026, 10, 26))

    # SOX's data stops at 10-26; reporting that older move next to S&P's
    # 10-28 move would be misleading, so it is left out for Thursday.
    assert [(move.symbol, move.session_date) for move in thursday] == [
        ("^GSPC", D(2026, 10, 28)),
    ]
    assert [(move.symbol, move.session_date) for move in monday] == [
        ("^GSPC", D(2026, 10, 23)),
        ("^SOX", D(2026, 10, 23)),
    ]
    assert monday[0].change_percent == pytest.approx(-2.0)


def test_history_moves_before_follows_index_order_and_skips_missing_data() -> None:
    history = us_market.UsMarketHistory({"TSM": WEEK, "^GSPC": WEEK, "^DJI": WEEK[:1]})

    moves = history.moves_before(D(2026, 10, 29))

    assert [move.symbol for move in moves] == ["^GSPC", "TSM"]
    assert us_market.UsMarketHistory({}).moves_before(D(2026, 10, 29)) == []


def test_fetch_history_requests_each_index_once_for_whole_range() -> None:
    calls: list[tuple[str, dict[str, object]]] = []

    def fake_get(url: str, **kwargs: object) -> _FakeResponse:
        calls.append((url, kwargs))
        if "%5EDJI" in url:
            raise requests.Timeout("slow")
        return _FakeResponse(_payload(WEEK))

    history = us_market.fetch_us_market_history(
        D(2026, 10, 26), D(2026, 10, 29), now=AFTER_CLOSE, http_get=fake_get
    )

    assert len(calls) == len(us_market.US_INDICES)
    params = calls[0][1]["params"]
    utc = datetime.timezone.utc
    assert params["period1"] == int(datetime.datetime(2026, 10, 6, tzinfo=utc).timestamp())
    assert params["period2"] == int(datetime.datetime(2026, 10, 30, tzinfo=utc).timestamp())
    assert "^DJI" not in history.closes
    assert history.closes["^GSPC"] == WEEK


def test_fetch_moves_warns_when_index_lacks_prior_sessions(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def fake_get(url: str, **_kwargs: object) -> _FakeResponse:
        return _FakeResponse(_payload(WEEK[:1] if "%5ESOX" in url else WEEK))

    moves = us_market.fetch_us_market_moves(D(2026, 10, 29), now=AFTER_CLOSE, http_get=fake_get)

    assert "^SOX" not in [move.symbol for move in moves]
    assert "費城半導體 在 2026-10-29 之前沒有足夠的美股交易日資料" in caplog.text


@pytest.mark.parametrize(
    ("moves", "expected"),
    [
        ([], "前一交易日美股：無資料"),
        (
            [
                UsMarketMove("^GSPC", "S&P 500", D(2026, 10, 28), 102.0, 100.0),
                UsMarketMove("^SOX", "費城半導體", D(2026, 10, 28), 98.25, 100.0),
                UsMarketMove("X", "Other", D(2026, 10, 28), 100.0, 100.0),
            ],
            "美股 2026-10-28：S&P +2.00%、費半 -1.75%、Other +0.00%",
        ),
    ],
)
def test_compact_summary(moves: list[UsMarketMove], expected: str) -> None:
    assert us_market.compact_summary(moves) == expected


def test_history_moves_before_caches_per_date_without_sharing_lists() -> None:
    history = us_market.UsMarketHistory({"^GSPC": WEEK})

    first = history.moves_before(D(2026, 10, 29))
    first.clear()
    second = history.moves_before(D(2026, 10, 29))

    assert [move.session_date for move in second] == [D(2026, 10, 28)]
    assert us_market.UsMarketHistory({"^GSPC": WEEK}) == history
