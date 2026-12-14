"""Per-stock signals, trades and performance derived from analysis results,
and the extra worksheets saved next to the Analyze Result sheet.

These use the same pairing and cost rules as the HTML signal charts (see
``src.signal_report``), so the workbook, the charts and the GUI agree.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from src.allocation import recent_volatility
from src.analyze_result import (
    _report_to_stock_rows,
    _signal_label,
    _StockRows,
    _strategies_voting,
    _weekday_prices,
    target_price_value,
    weekday_open_prices,
)
from src.backtest import (
    _closed_trade_stats,
    compounded_return_percent,
    effective_backtest,
    exit_returns_by_signal_date,
    net_return_percent,
    read_backtest_config,
    simulate_long_trades,
)
from src.constants import (
    SHEET_ANALYZE_RESULT,
    SHEET_SIGNAL_DETAILS,
    SHEET_STOCK_PERFORMANCE,
    SHEET_TRADE_PERFORMANCE,
    SHEET_US_MARKET,
)
from src.data_processor import normalize_stock_code
from src.models import BacktestConfig, TradeSignal, TradeSummary
from src.signal_report import (
    summarize_analyze_signals,
)
from src.us_market import (
    US_INDICES,
    UsMarketHistory,
    UsMarketMove,
    compact_summary,
)


@dataclass(frozen=True)
class StockSignal:
    """A BUY or SELL signal with a valid close, the strategies behind it and
    its date's target price (``None`` when the report has none)."""

    signal_date: datetime.date
    signal: str
    close_price: float
    strategies: tuple[str, ...]
    target_price: float | None = None


@dataclass(frozen=True)
class StockPerformance:
    """Trade statistics of one stock; wins are judged by net return."""

    trades: int
    closed: int
    wins: int
    cumulative_net_return: float

    @classmethod
    def from_trades(cls, trades: list[TradeSummary]) -> StockPerformance:
        closed, wins = _closed_trade_stats(trades)
        return cls(
            trades=len(trades),
            closed=closed,
            wins=wins,
            cumulative_net_return=compounded_return_percent(
                [net_return_percent(trade) for trade in trades]
            ),
        )

    @property
    def win_rate(self) -> float | None:
        """Closed-trade win rate in percent, or ``None`` without closed trades."""
        return self.wins / self.closed * 100 if self.closed else None

    def describe(self) -> str:
        """e.g. ``已平倉勝率 66.7%（2/3）｜累計淨報酬 +4.21%``."""
        win_rate = (
            "—" if self.win_rate is None
            else f"{self.win_rate:.1f}%（{self.wins}/{self.closed}）"
        )
        return f"已平倉勝率 {win_rate}｜累計淨報酬 {self.cumulative_net_return:+.2f}%"


@dataclass(frozen=True)
class StockAnalysis:
    """One stock's date-ordered signals and the long trades paired from them.

    ``as_of`` is the date of the latest valid close and ``volatility`` the
    recent volatility (see :func:`src.allocation.recent_volatility`) up to it.
    ``closes`` are the dated valid closes, oldest first.
    """

    code: str
    name: str
    signals: tuple[StockSignal, ...]
    trades: tuple[TradeSummary, ...]
    as_of: datetime.date | None = None
    volatility: float | None = None
    closes: tuple[tuple[datetime.date, float], ...] = ()

    @property
    def performance(self) -> StockPerformance:
        return StockPerformance.from_trades(list(self.trades))

    def runs(self) -> list[tuple[StockSignal, ...]]:
        """Signals grouped into consecutive same-direction runs (HOLD days
        between signals do not break a run)."""
        runs: list[list[StockSignal]] = []
        for signal in self.signals:
            if runs and runs[-1][-1].signal == signal.signal:
                runs[-1].append(signal)
            else:
                runs.append([signal])
        return [tuple(run) for run in runs]


@dataclass(frozen=True)
class TradeHistory:
    """Latest signal runs plus each stock's performance, for the GUI."""

    signals: list[TradeSignal]
    performance: dict[str, StockPerformance]


def _analyze_stock(
    stock: _StockRows,
    date_columns: list[tuple[datetime.date, str]],
    strict: bool,
    backtest: BacktestConfig,
) -> StockAnalysis:
    """Collect ``stock``'s signals and the trades filled per ``backtest``.

    With ``strict`` a signal on a date without a valid close raises
    ``ValueError``; otherwise such a signal is skipped.
    """
    code = normalize_stock_code(stock.code) or str(stock.code)
    prices = _weekday_prices(stock.close, date_columns)
    signals: list[StockSignal] = []
    for event_date, column in date_columns:
        signal = _signal_label(stock.evaluation[column])
        if signal not in {"BUY", "SELL"}:
            continue
        price = prices.get(column)
        if price is None:
            if strict:
                raise ValueError(
                    f"股票 {code} 在 {event_date.isoformat()} 有"
                    f"{'買入' if signal == 'BUY' else '賣出'}訊號，但沒有有效收盤價。"
                )
            continue
        signals.append(
            StockSignal(
                event_date,
                signal,
                price,
                tuple(_strategies_voting(stock.strategies, column, signal.lower())),
                target_price_value(stock.target, column),
            )
        )

    closes = [(event_date, prices[column]) for event_date, column in date_columns if column in prices]
    trades = simulate_long_trades(
        code,
        stock.name,
        [(item.signal_date, item.close_price, item.signal) for item in signals],
        closes,
        weekday_open_prices(stock, date_columns),
        backtest,
    )
    return StockAnalysis(
        code,
        str(stock.name),
        tuple(signals),
        tuple(trades),
        as_of=closes[-1][0] if closes else None,
        volatility=recent_volatility([price for _, price in closes]),
        closes=tuple(closes),
    )


def stock_analyses_from_report(
    report: pd.DataFrame,
    purpose: str,
    strict: bool = True,
    backtest: BacktestConfig | None = None,
) -> list[StockAnalysis]:
    """Analyze each stock of a flat report (Code/Name/Description + dates).

    Trades are filled per ``backtest`` (see
    :func:`src.signal_report.effective_backtest`).
    """
    date_columns, stocks = _report_to_stock_rows(report, purpose)
    backtest = effective_backtest(
        backtest, any(stock.open is not None for stock in stocks)
    )
    return [
        _analyze_stock(stock, date_columns, strict, backtest) for stock in stocks
    ]


def load_stock_analyses(analyze_data_file: str | Path) -> list[StockAnalysis]:
    """Analyze each stock of an analysis-result workbook, filling trades
    with the backtest settings saved in it."""
    report = pd.read_excel(analyze_data_file, sheet_name=SHEET_ANALYZE_RESULT)
    return stock_analyses_from_report(
        report, "整理訊號", backtest=read_backtest_config(analyze_data_file)
    )


def load_trade_history(analyze_data_file: str | Path) -> TradeHistory:
    """Latest signal runs (with strategies and US market) and per-stock
    performance of an analysis-result workbook."""
    return TradeHistory(
        signals=summarize_analyze_signals(analyze_data_file),
        performance={
            analysis.code: analysis.performance
            for analysis in load_stock_analyses(analyze_data_file)
        },
    )


SIGNAL_DETAIL_COLUMNS = [
    "股票代號", "股票名稱", "日期", "訊號", "收盤價", "目標價", "判斷策略",
    "平倉淨報酬(%)",
]
US_MARKET_DETAIL_COLUMNS = [
    "前一交易日美股", "美股交易日", *(f"{name}(%)" for _, name in US_INDICES),
]
TRADE_COLUMNS = [
    "股票代號", "股票名稱", "狀態", "首次進場日", "BUY 次數", "平均進場價",
    "出場／標記日", "出場價", "出場訊號日", "持有交易日", "毛報酬(%)", "淨報酬(%)",
]
STOCK_PERFORMANCE_COLUMNS = [
    "股票代號", "股票名稱", "交易筆數", "已平倉筆數", "獲利筆數",
    "已平倉勝率(%)", "累計淨報酬(%)",
]
US_MARKET_COLUMNS = ["指數", "代號", "美股交易日", "收盤", "漲跌", "漲跌幅(%)"]


def _percent(value: float | None) -> float | None:
    return None if value is None else round(value, 2)


def build_report_sheets(
    analyses: list[StockAnalysis],
    us_market_moves: list[UsMarketMove] | None = None,
    us_market_history: UsMarketHistory | None = None,
) -> dict[str, pd.DataFrame]:
    """Worksheets mirroring the HTML signal charts, keyed by sheet name.

    The previous-US-session columns are added only with ``us_market_history``
    and the 前一交易日美股 sheet only with ``us_market_moves``.
    """
    detail_columns = SIGNAL_DETAIL_COLUMNS + (
        US_MARKET_DETAIL_COLUMNS if us_market_history is not None else []
    )
    details: list[dict[str, object]] = []
    trades: list[dict[str, object]] = []
    performance: list[dict[str, object]] = []
    for analysis in analyses:
        exit_returns = exit_returns_by_signal_date(list(analysis.trades))
        for signal in analysis.signals:
            row: dict[str, object] = {
                "股票代號": analysis.code,
                "股票名稱": analysis.name,
                "日期": signal.signal_date.isoformat(),
                "訊號": signal.signal,
                "收盤價": signal.close_price,
                "目標價": signal.target_price,
                "判斷策略": "、".join(signal.strategies),
                "平倉淨報酬(%)": _percent(
                    exit_returns.get(signal.signal_date.isoformat())
                    if signal.signal == "SELL"
                    else None
                ),
            }
            if us_market_history is not None:
                moves = us_market_history.moves_before(signal.signal_date)
                changes = {move.symbol: move.change_percent for move in moves}
                row["前一交易日美股"] = compact_summary(moves)
                row["美股交易日"] = moves[0].session_date.isoformat() if moves else None
                for symbol, name in US_INDICES:
                    row[f"{name}(%)"] = _percent(changes.get(symbol))
            details.append(row)

        for trade in analysis.trades:
            trades.append(
                {
                    "股票代號": trade.code,
                    "股票名稱": trade.name,
                    "狀態": trade.status,
                    "首次進場日": trade.entry_date,
                    "BUY 次數": trade.buy_count,
                    "平均進場價": round(trade.entry_price, 4),
                    "出場／標記日": trade.end_date,
                    "出場價": trade.end_price,
                    "出場訊號日": trade.exit_signal_date or None,
                    "持有交易日": trade.holding_sessions,
                    "毛報酬(%)": _percent(trade.return_percent),
                    "淨報酬(%)": _percent(net_return_percent(trade)),
                }
            )

        if analysis.trades:
            stats = analysis.performance
            performance.append(
                {
                    "股票代號": analysis.code,
                    "股票名稱": analysis.name,
                    "交易筆數": stats.trades,
                    "已平倉筆數": stats.closed,
                    "獲利筆數": stats.wins,
                    "已平倉勝率(%)": _percent(stats.win_rate),
                    "累計淨報酬(%)": _percent(stats.cumulative_net_return),
                }
            )

    sheets = {
        SHEET_SIGNAL_DETAILS: pd.DataFrame(details, columns=detail_columns),
        SHEET_TRADE_PERFORMANCE: pd.DataFrame(trades, columns=TRADE_COLUMNS),
        SHEET_STOCK_PERFORMANCE: pd.DataFrame(performance, columns=STOCK_PERFORMANCE_COLUMNS),
    }
    if us_market_moves is not None:
        sheets[SHEET_US_MARKET] = pd.DataFrame(
            [
                {
                    "指數": move.name,
                    "代號": move.symbol,
                    "美股交易日": move.session_date.isoformat(),
                    "收盤": move.close,
                    "漲跌": round(move.change, 4),
                    "漲跌幅(%)": _percent(move.change_percent),
                }
                for move in us_market_moves
            ],
            columns=US_MARKET_COLUMNS,
        )
    return sheets
