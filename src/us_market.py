"""Previous-session moves of major US indices, which Taiwan stocks often follow.

Daily closes come from Yahoo Finance's public chart endpoint (no API key).
For a Taiwan trading date ``T`` the relevant US session is the last one whose
New York date is before ``T`` and that has already closed: the US close
(04:00/05:00 Taiwan time) happens before the Taiwan open on ``T``.
"""

from __future__ import annotations

import datetime
import logging
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

logger = logging.getLogger(__name__)

YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
# Yahoo rejects requests without a browser-like user agent.
_REQUEST_HEADERS = {"User-Agent": "Mozilla/5.0"}
# Enough calendar days to cover long US holiday weekends.
_LOOKBACK_DAYS = 20

US_INDICES: tuple[tuple[str, str], ...] = (
    ("^GSPC", "S&P 500"),
    ("^IXIC", "那斯達克"),
    ("^DJI", "道瓊工業"),
    ("^SOX", "費城半導體"),
    ("TSM", "台積電 ADR"),
)
# Compact labels for per-signal summaries.
SHORT_NAMES = {
    "^GSPC": "S&P",
    "^IXIC": "那指",
    "^DJI": "道瓊",
    "^SOX": "費半",
    "TSM": "TSM",
}
# The broad-market index used for the one-line headline.
HEADLINE_SYMBOL = "^GSPC"

# Replaced in tests so no test touches the network.
_http_get: Callable[..., Any] = requests.get


@dataclass(frozen=True)
class UsMarketMove:
    """One index's close in a US session versus the session before it."""

    symbol: str
    name: str
    session_date: datetime.date
    close: float
    previous_close: float

    @property
    def change(self) -> float:
        return self.close - self.previous_close

    @property
    def change_percent(self) -> float:
        return self.change / self.previous_close * 100

    @property
    def direction(self) -> str:
        """上漲, 下跌 or 平盤."""
        return "上漲" if self.change > 0 else "下跌" if self.change < 0 else "平盤"


def parse_daily_closes(
    payload: Mapping[str, Any],
    now: datetime.datetime,
) -> list[tuple[datetime.date, float]]:
    """Return ``(New York session date, close)`` for completed sessions.

    A session still trading at ``now`` (per the payload's current regular
    trading period) is dropped because its close is not final. Missing closes
    are skipped.

    Raises:
        ValueError: If the payload reports an error or has no result.
    """
    chart = payload.get("chart") or {}
    if chart.get("error") or not chart.get("result"):
        raise ValueError(f"Yahoo chart error: {chart.get('error')}")
    result = chart["result"][0]
    meta = result["meta"]
    zone = ZoneInfo(meta["exchangeTimezoneName"])

    in_progress: datetime.date | None = None
    regular = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    if regular and now.timestamp() < regular["end"]:
        in_progress = datetime.datetime.fromtimestamp(regular["start"], zone).date()

    closes = result["indicators"]["quote"][0]["close"]
    sessions: dict[datetime.date, float] = {}
    for timestamp, close in zip(result.get("timestamp") or [], closes):
        if close is None or not math.isfinite(close):
            continue
        session = datetime.datetime.fromtimestamp(timestamp, zone).date()
        if session != in_progress:
            sessions[session] = float(close)
    return sorted(sessions.items())


def previous_session_move(
    symbol: str,
    name: str,
    closes: list[tuple[datetime.date, float]],
    taiwan_date: datetime.date,
) -> UsMarketMove | None:
    """Return the move of the last completed session before ``taiwan_date``.

    ``closes`` must be completed sessions sorted by date. Returns ``None``
    when fewer than two sessions precede ``taiwan_date``.
    """
    before = [(session, close) for session, close in closes if session < taiwan_date]
    if len(before) < 2:
        return None
    (_, previous_close), (session, close) = before[-2], before[-1]
    if previous_close <= 0:
        return None
    return UsMarketMove(symbol, name, session, close, previous_close)


@dataclass(frozen=True)
class UsMarketHistory:
    """Completed daily closes per index symbol, oldest first."""

    closes: Mapping[str, list[tuple[datetime.date, float]]]
    # Reports ask for the same signal dates many times; cache per date.
    _cache: dict[datetime.date, list[UsMarketMove]] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )

    def moves_before(self, taiwan_date: datetime.date) -> list[UsMarketMove]:
        """Moves of the loaded indices in the last US session before
        ``taiwan_date``, in ``US_INDICES`` order.

        Indices without enough data are left out, and so is any index whose
        latest session is older than the others' (e.g. a gap in its data), so
        every returned move belongs to the same session.
        """
        if taiwan_date not in self._cache:
            self._cache[taiwan_date] = self._compute_moves_before(taiwan_date)
        return list(self._cache[taiwan_date])

    def _compute_moves_before(self, taiwan_date: datetime.date) -> list[UsMarketMove]:
        moves: list[UsMarketMove] = []
        for symbol, name in US_INDICES:
            if symbol not in self.closes:
                continue
            move = previous_session_move(symbol, name, self.closes[symbol], taiwan_date)
            if move is not None:
                moves.append(move)
        if not moves:
            return moves
        latest = max(move.session_date for move in moves)
        return [move for move in moves if move.session_date == latest]


def fetch_us_market_history(
    first_taiwan_date: datetime.date,
    last_taiwan_date: datetime.date,
    *,
    now: datetime.datetime | None = None,
    http_get: Callable[..., Any] | None = None,
    timeout: float = 10,
) -> UsMarketHistory:
    """Fetch ``US_INDICES`` daily closes once for a range of Taiwan dates.

    The window starts early enough to find the previous US session (and the
    one before it) for ``first_taiwan_date``. Indices that cannot be loaded
    are logged and omitted, so a network problem yields an empty history
    rather than an exception.
    """
    get = http_get or _http_get
    now = now or datetime.datetime.now(datetime.timezone.utc)
    utc = datetime.timezone.utc
    start = datetime.datetime.combine(
        first_taiwan_date - datetime.timedelta(days=_LOOKBACK_DAYS), datetime.time(), utc
    )
    end = datetime.datetime.combine(
        last_taiwan_date + datetime.timedelta(days=1), datetime.time(), utc
    )

    closes: dict[str, list[tuple[datetime.date, float]]] = {}
    for symbol, name in US_INDICES:
        try:
            response = get(
                YAHOO_CHART_URL.format(symbol=quote(symbol, safe="")),
                params={
                    "period1": int(start.timestamp()),
                    "period2": int(end.timestamp()),
                    "interval": "1d",
                },
                headers=_REQUEST_HEADERS,
                timeout=timeout,
            )
            response.raise_for_status()
            closes[symbol] = parse_daily_closes(response.json(), now)
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
            logger.warning("無法取得 %s 美股資料：%s", name, exc)
    return UsMarketHistory(closes)


def fetch_us_market_moves(
    taiwan_date: datetime.date,
    *,
    now: datetime.datetime | None = None,
    http_get: Callable[..., Any] | None = None,
    timeout: float = 10,
) -> list[UsMarketMove]:
    """Fetch each of ``US_INDICES`` for the last US session before ``taiwan_date``.

    Indices that cannot be loaded are logged and omitted.
    """
    history = fetch_us_market_history(
        taiwan_date, taiwan_date, now=now, http_get=http_get, timeout=timeout
    )
    moves = history.moves_before(taiwan_date)
    loaded = {move.symbol for move in moves}
    for symbol, name in US_INDICES:
        if symbol in history.closes and symbol not in loaded:
            logger.warning("%s 在 %s 之前沒有足夠的美股交易日資料", name, taiwan_date)
    return moves


def headline(moves: list[UsMarketMove]) -> str:
    """One-line summary led by the broad-market index, e.g.
    ``美股 2026-10-28：S&P 500 上漲 0.28%``."""
    if not moves:
        return "無法取得前一交易日美股資料"
    lead = next((move for move in moves if move.symbol == HEADLINE_SYMBOL), moves[0])
    return (
        f"美股 {lead.session_date.isoformat()}：{lead.name} "
        f"{lead.direction} {abs(lead.change_percent):.2f}%"
    )


def compact_summary(moves: list[UsMarketMove]) -> str:
    """e.g. ``美股 2026-10-28：S&P +0.28%、費半 -1.75%`` (or a no-data note)."""
    if not moves:
        return "前一交易日美股：無資料"
    parts = "、".join(
        f"{SHORT_NAMES.get(move.symbol, move.name)} {move.change_percent:+.2f}%"
        for move in moves
    )
    return f"美股 {moves[0].session_date.isoformat()}：{parts}"


def format_move(move: UsMarketMove) -> str:
    """e.g. ``S&P 500 7,743.98 ▲ +21.38 (+0.28%)``."""
    arrow = "▲" if move.change > 0 else "▼" if move.change < 0 else "－"
    return (
        f"{move.name} {move.close:,.2f} {arrow} {move.change:+,.2f} "
        f"({move.change_percent:+.2f}%)"
    )
