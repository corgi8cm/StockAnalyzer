"""Backtested long trades: filling signals (with slippage), pairing them into
trades, trading costs and returns, and the fill settings saved with the
analysis results."""

from __future__ import annotations

import bisect
import datetime
import logging
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, NamedTuple

import pandas as pd

from src.constants import (
    FILL_NEXT_OPEN,
    FILL_PRICE_MODES,
    FILL_SIGNAL_CLOSE,
    SHEET_BACKTEST_SETTINGS,
)
from src.models import LEGACY_BACKTEST, BacktestConfig, TradeSummary

logger = logging.getLogger(__name__)


@contextmanager
def quiet_unmatched_sells() -> Iterator[None]:
    """Do not log each SELL without a position: a rule trial's random swaps
    and a whole workbook's replay produce many of them."""
    level = logger.level
    logger.setLevel(logging.ERROR)
    try:
        yield
    finally:
        logger.setLevel(level)


def _closed_trade_stats(trades: list[TradeSummary]) -> tuple[int, int]:
    """Return ``(closed trades, winning closed trades)`` by net return."""
    closed = [trade for trade in trades if trade.status == "已平倉"]
    return len(closed), sum(1 for trade in closed if net_return_percent(trade) > 0)


class Fill(NamedTuple):
    """A BUY or SELL signal executed at ``price`` on ``date``.

    ``signal_date`` is the date of the signal behind the fill; ``None``
    means the fill happened on the signal date itself.
    """

    date: datetime.date
    price: float
    signal: str
    signal_date: datetime.date | None = None


def read_backtest_config(analyze_data_file: str | Path) -> BacktestConfig:
    """The backtest settings saved in an analysis workbook.

    Workbooks saved before the settings sheet existed were filled at the
    signal close without slippage, so they yield :data:`LEGACY_BACKTEST`.

    Raises:
        ValueError: If the saved settings are invalid.
    """
    try:
        sheet = pd.read_excel(analyze_data_file, sheet_name=SHEET_BACKTEST_SETTINGS)
    except ValueError:
        return LEGACY_BACKTEST
    if not {"key", "value"}.issubset(sheet.columns):
        raise ValueError(f"{SHEET_BACKTEST_SETTINGS} 工作表缺少 key 或 value 欄位。")
    values = dict(zip(sheet["key"].astype(str), sheet["value"]))
    try:
        slippage = float(values.get("slippage_percent", 0.0))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{SHEET_BACKTEST_SETTINGS} 的滑價不是數值。") from exc
    exit_rule = values.get("exit_rule", "")
    return BacktestConfig(
        str(values.get("fill", FILL_SIGNAL_CLOSE)),
        slippage,
        "" if pd.isna(exit_rule) else str(exit_rule).strip(),
    )


def backtest_settings_sheet(backtest: BacktestConfig) -> pd.DataFrame:
    """The worksheet :func:`read_backtest_config` reads ``backtest`` from."""
    return pd.DataFrame(
        [
            {"項目": "成交價", "key": "fill", "value": backtest.fill,
             "說明": FILL_PRICE_MODES[backtest.fill]},
            {"項目": "滑價（每邊 %）", "key": "slippage_percent",
             "value": backtest.slippage_percent,
             "說明": "買進價加價、賣出價減價"},
            {"項目": "出場條件", "key": "exit_rule", "value": backtest.exit_rule,
             "說明": "rules.yaml 的 exit；空白表示每個賣出訊號都賣出"},
        ],
        columns=["項目", "key", "value", "說明"],
    )


def effective_backtest(
    backtest: BacktestConfig | None, has_open_prices: bool
) -> BacktestConfig:
    """``backtest`` (default :data:`LEGACY_BACKTEST`), falling back to
    signal-close fills when next-open fills have no open prices."""
    backtest = backtest or LEGACY_BACKTEST
    if backtest.fill == FILL_NEXT_OPEN and not has_open_prices:
        logger.warning(
            "分析結果沒有開盤價，無法以隔日開盤價成交；改以訊號當日收盤價計算績效。"
        )
        return BacktestConfig(FILL_SIGNAL_CLOSE, backtest.slippage_percent, backtest.exit_rule)
    return backtest


def _slipped(price: float, signal: str, slippage_percent: float) -> float:
    """``price`` worsened by slippage: buys pay more, sells receive less."""
    rate = slippage_percent / 100
    return price * (1 + rate) if signal == "BUY" else price * (1 - rate)


def fill_signals(
    signals: list[tuple[datetime.date, float, str]],
    open_prices: Mapping[datetime.date, float] | None,
    backtest: BacktestConfig,
) -> list[Fill]:
    """Execute date-ordered ``(signal date, close, BUY/SELL)`` signals.

    With next-open fills each signal fills at the first open price after its
    date; a signal with no later open (the latest session) is not filled
    yet. With signal-close fills it fills at its own close. Slippage then
    worsens every fill price.
    """
    open_dates = sorted(open_prices or {})
    fills: list[Fill] = []
    for signal_date, close, signal in signals:
        if backtest.fill == FILL_SIGNAL_CLOSE:
            fill_date, price = signal_date, close
        else:
            position = bisect.bisect_right(open_dates, signal_date)
            if position == len(open_dates):
                logger.debug("%s signal on %s is not filled yet", signal, signal_date)
                continue
            fill_date = open_dates[position]
            price = (open_prices or {})[fill_date]
        fills.append(
            Fill(
                fill_date,
                _slipped(price, signal, backtest.slippage_percent),
                signal,
                signal_date,
            )
        )
    return fills


def simulate_long_trades(
    code: str,
    name: object,
    signals: list[tuple[datetime.date, float, str]],
    closes: list[tuple[datetime.date, float]],
    open_prices: Mapping[datetime.date, float] | None,
    backtest: BacktestConfig,
) -> list[TradeSummary]:
    """Long trades from date-ordered ``signals`` filled per ``backtest``.

    ``closes`` are the stock's date-ordered valid closes: they give the
    trading dates for holding sessions and the latest close, which marks an
    open position as if sold (so sell slippage applies). ``backtest`` must
    already be effective (see :func:`effective_backtest`).

    With an exit rule the position is sold on the sessions the rule picks
    (see :func:`_exit_rule_trades`) instead of on every SELL signal.

    Raises:
        ValueError: When the exit rule cannot be used.
    """
    if not closes:
        return []
    latest_date, latest_close = closes[-1]
    if backtest.exit_rule:
        return _exit_rule_trades(code, name, signals, closes, open_prices, backtest)
    return _pair_long_trades(
        code,
        name,
        fill_signals(signals, open_prices, backtest),
        [event_date for event_date, _ in closes],
        (latest_date, _slipped(latest_close, "SELL", backtest.slippage_percent)),
    )


def _exit_rule_trades(
    code: str,
    name: object,
    signals: list[tuple[datetime.date, float, str]],
    closes: list[tuple[datetime.date, float]],
    open_prices: Mapping[datetime.date, float] | None,
    backtest: BacktestConfig,
) -> list[TradeSummary]:
    """Long trades where every BUY fills as usual and ``backtest.exit_rule``
    decides, at each session's close while holding, whether to sell the whole
    position; that sell fills like a SELL signal on the session. The rule is
    not checked on BUY-signal sessions, so ``sell_signal`` alone gives the
    same trades as without a rule.
    """
    from src.rules import ExitRule, RuleError, compile_exit_rule

    try:
        formula = compile_exit_rule(backtest.exit_rule)
    except RuleError as exc:
        raise ValueError(str(exc)) from exc
    trading_dates = [event_date for event_date, _ in closes]
    buy_dates = {event_date for event_date, _, signal in signals if signal == "BUY"}
    sell_dates = {event_date for event_date, _, signal in signals if signal == "SELL"}
    should_exit = ExitRule(
        formula, [price for _, price in closes], [d in sell_dates for d in trading_dates]
    )
    pending = fill_signals(
        [signal for signal in signals if signal[2] == "BUY"], open_prices, backtest
    )
    trades: list[TradeSummary] = []
    buys: list[tuple[datetime.date, float]] = []
    for session, (event_date, close) in enumerate(closes):
        while pending and pending[0].date <= event_date:
            buys.append((pending[0].date, pending[0].price))
            pending.pop(0)
        if not buys or event_date in buy_dates:
            continue
        # The values of the position marked at this close, like an open
        # trade in the report (without building one each session).
        entry_price = sum(price for _, price in buys) / len(buys)
        position = {
            "profit": _net_return(
                code, entry_price, _slipped(close, "SELL", backtest.slippage_percent)
            ),
            "held_days": float(session + 1 - bisect.bisect_left(trading_dates, buys[0][0])),
            "buy_count": float(len(buys)),
            "entry_price": entry_price,
        }
        if not should_exit(session, position):
            continue
        sell = fill_signals([(event_date, close, "SELL")], open_prices, backtest)
        if not sell:  # the latest session's sell fills at the next open
            break
        trades.append(
            _trade_summary(
                code, name, trading_dates, buys, (sell[0].date, sell[0].price),
                "已平倉", event_date.isoformat(),
            )
        )
        buys = []
    buys += [(fill.date, fill.price) for fill in pending]
    if buys:
        latest_date, latest_close = closes[-1]
        trades.append(
            _trade_summary(
                code, name, trading_dates, buys,
                (latest_date, _slipped(latest_close, "SELL", backtest.slippage_percent)),
                "持倉中",
            )
        )
    return trades


def exit_returns_by_signal_date(trades: list[TradeSummary]) -> dict[str, float]:
    """Closed trades' net returns keyed by their closing SELL's signal date."""
    return {
        trade.exit_signal_date: net_return_percent(trade)
        for trade in trades
        if trade.status == "已平倉"
    }


def _pair_long_trades(
    code: str,
    name: object,
    events: Sequence[tuple[Any, ...]],
    trading_dates: list[datetime.date],
    latest: tuple[datetime.date, float],
) -> list[TradeSummary]:
    """Pair date-ordered BUY/SELL fills into long round trips.

    ``events`` are :class:`Fill` values or plain ``(date, price, signal)``
    tuples, which fill on their signal date.

    Every BUY while flat or holding adds the same number of shares at its
    fill price, so the entry price is the average of those fills. The first
    SELL after them closes the whole position; a SELL while flat is ignored
    (no shorting). A position still open at the end is marked at ``latest``
    with status 持倉中.
    """
    trades: list[TradeSummary] = []
    buys: list[tuple[datetime.date, float]] = []
    for event in events:
        fill = Fill(*event)
        if fill.signal == "BUY":
            buys.append((fill.date, fill.price))
            continue
        if not buys:
            # A strategy often sells while flat, so this is not worth a warning:
            # it used to be nearly every line of main.log.
            logger.debug(
                "Ignoring unmatched SELL signal for stock %s on %s",
                code,
                fill.signal_date or fill.date,
            )
            continue
        trades.append(
            _trade_summary(
                code,
                name,
                trading_dates,
                buys,
                (fill.date, fill.price),
                "已平倉",
                (fill.signal_date or fill.date).isoformat(),
            )
        )
        buys = []

    if buys:
        trades.append(_trade_summary(code, name, trading_dates, buys, latest, "持倉中"))
    return trades


# Taiwan cash-equity trading costs. The broker fee is the statutory maximum
# (no discount) on both sides; the NT$20 minimum fee is ignored because the
# report has no order quantity.
BROKER_FEE_RATE = 0.001425


STOCK_TRANSACTION_TAX_RATE = 0.003


ETF_TRANSACTION_TAX_RATE = 0.001


def transaction_tax_rate(code: str) -> float:
    """Securities transaction tax on a sale: 0.1% for ETFs (codes starting
    with ``00``), 0.3% for other stocks."""
    return ETF_TRANSACTION_TAX_RATE if code.startswith("00") else STOCK_TRANSACTION_TAX_RATE


def net_return_percent(trade: TradeSummary) -> float:
    """Return of ``trade`` after buy/sell broker fees and the sale tax.

    Open positions are valued as if sold at their mark price, so the same
    selling costs apply.
    """
    return _net_return(trade.code, trade.entry_price, trade.end_price)


def _net_return(code: str, entry_price: float, end_price: float) -> float:
    cost = entry_price * (1 + BROKER_FEE_RATE)
    proceeds = end_price * (1 - BROKER_FEE_RATE - transaction_tax_rate(code))
    return (proceeds / cost - 1) * 100


def compounded_return_percent(returns_percent: list[float]) -> float:
    """Chain sequential per-trade returns: ``prod(1 + r) - 1``."""
    growth = 1.0
    for value in returns_percent:
        growth *= 1 + value / 100
    return (growth - 1) * 100


def _trade_summary(
    code: str,
    name: object,
    trading_dates: list[datetime.date],
    buys: list[tuple[datetime.date, float]],
    end: tuple[datetime.date, float],
    status: str,
    exit_signal_date: str = "",
) -> TradeSummary:
    """Summarize a long trade entered by ``buys`` (equal shares each).

    Sessions count trading dates inclusively from the first BUY to the end.
    """
    entry_date = buys[0][0]
    entry_price = sum(price for _, price in buys) / len(buys)
    end_date, end_price = end
    return TradeSummary(
        code=code,
        name=str(name),
        status=status,
        entry_date=entry_date.isoformat(),
        entry_price=entry_price,
        end_date=end_date.isoformat(),
        end_price=end_price,
        return_percent=(end_price / entry_price - 1) * 100,
        holding_sessions=sum(
            1 for session_date in trading_dates if entry_date <= session_date <= end_date
        ),
        buy_count=len(buys),
        exit_signal_date=exit_signal_date,
    )
