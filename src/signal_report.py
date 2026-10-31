"""Signal summaries and HTML charts built from analysis results."""

import bisect
import datetime
import html
import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

import pandas as pd

from src.constants import (
    FILL_NEXT_OPEN,
    FILL_PRICE_MODES,
    FILL_SIGNAL_CLOSE,
    SHEET_ANALYZE_RESULT,
    SHEET_BACKTEST_SETTINGS,
    SHEET_SIGNAL_DETAILS,
)
from src.data_processor import DateCalculator, normalize_stock_code
from src.models import LEGACY_BACKTEST, BacktestConfig, TradeSignal, TradeSummary
from src.us_market import (
    SHORT_NAMES,
    UsMarketHistory,
    UsMarketMove,
    compact_summary,
    headline,
)

logger = logging.getLogger(__name__)

# Analysis-result rows that are not a strategy's votes.
TARGET_PRICE_DESCRIPTION = "Target Price"
_NON_STRATEGY_ROWS = ("Evaluation", "Close", "Open", TARGET_PRICE_DESCRIPTION)


def target_price_value(row: pd.Series | None, column: str) -> float | None:
    """``row``'s finite, positive target price on ``column``, if any."""
    if row is None or column not in row.index:
        return None
    value = pd.to_numeric(row[column], errors="coerce")
    if pd.isna(value) or not math.isfinite(float(value)) or float(value) <= 0:
        return None
    return float(value)


def _target_price_row(stock_rows: pd.DataFrame) -> pd.Series | None:
    rows = stock_rows.loc[stock_rows["Description"].eq(TARGET_PRICE_DESCRIPTION)]
    return None if rows.empty else rows.iloc[0]


def generate_signal_html_report(
    analyze_results: pd.DataFrame,
    output_file: str | Path,
    us_market_moves: list[UsMarketMove] | None = None,
    us_market_history: UsMarketHistory | None = None,
    target_price_method: str | None = None,
    backtest: BacktestConfig | None = None,
) -> Path:
    """Write a dependency-free HTML report with close-price signal markers.

    Every signal shows its date's target price when the results have Target
    Price rows; ``target_price_method`` describes how they were calculated.

    ``us_market_moves`` adds a previous-US-session section at the top; an
    empty list notes that the data could not be loaded, ``None`` omits it.
    ``us_market_history`` adds, to every signal's tooltip and table row, the
    US session before that signal's date. Trades are filled per ``backtest``
    (default :data:`LEGACY_BACKTEST`); next-open fills need Open rows and
    fall back to the signal close without them.
    """
    required_index_names = {"Code", "Name", "Description"}
    if not required_index_names.issubset(analyze_results.index.names):
        raise ValueError("分析結果索引必須包含 Code、Name 與 Description。")

    date_columns: list[tuple[datetime.date, str]] = []
    for column in analyze_results.columns:
        parsed_date = DateCalculator.parse_date(str(column))
        if parsed_date is not None:
            date_columns.append((parsed_date, column))
    date_columns.sort(key=lambda item: item[0])
    if not date_columns:
        raise ValueError("分析結果中找不到有效的日期欄位。")

    report = analyze_results.reset_index()
    has_target_prices = bool(report["Description"].eq(TARGET_PRICE_DESCRIPTION).any())
    backtest = effective_backtest(
        backtest, bool(report["Description"].eq("Open").any())
    )
    pages: list[str] = []
    all_trades: list[TradeSummary] = []
    stock_groups = report.groupby(["Code", "Name"], sort=False, dropna=True)
    for (code, name), stock_rows in stock_groups:
        evaluations = stock_rows.loc[
            stock_rows["Description"].eq("Evaluation")
        ]
        closes = stock_rows.loc[stock_rows["Description"].eq("Close")]
        if evaluations.empty or closes.empty:
            raise ValueError(f"股票 {code} 缺少 Evaluation 或 Close 資料列。")
        evaluation = evaluations.iloc[0]
        close = closes.iloc[0]
        target_row = _target_price_row(stock_rows)
        opens = stock_rows.loc[stock_rows["Description"].eq("Open")]
        open_prices = (
            None
            if opens.empty
            else {
                event_date: price
                for event_date, column in date_columns
                if (price := _positive_price(opens.iloc[0][column])) is not None
            }
        )
        strategy_rows = stock_rows.loc[~stock_rows["Description"].isin(_NON_STRATEGY_ROWS)]
        prices: list[tuple[datetime.date, float]] = []
        markers: list[tuple[datetime.date, float, str, list[str], float | None]] = []
        for event_date, column in date_columns:
            price = pd.to_numeric(close[column], errors="coerce")
            if pd.notna(price) and math.isfinite(float(price)):
                prices.append((event_date, float(price)))
                signal = str(evaluation[column]).strip().lower()
                if signal in {"buy", "sell"}:
                    markers.append(
                        (
                            event_date,
                            float(price),
                            signal,
                            _strategies_voting(strategy_rows, column, signal),
                            target_price_value(target_row, column),
                        )
                    )
        if not markers:
            continue
        if not prices:
            raise ValueError(f"股票 {code} 有買賣訊號，但沒有可繪製的收盤價。")

        code_text = normalize_stock_code(code) or str(code)
        trades = simulate_long_trades(
            code_text,
            name,
            [
                (event_date, price, signal.upper())
                for event_date, price, signal, _, _ in markers
                if price > 0
            ],
            [(event_date, price) for event_date, price in prices if price > 0],
            open_prices,
            backtest,
        )
        all_trades.extend(trades)
        exit_returns = exit_returns_by_signal_date(trades)

        left, right, top, bottom = 92, 736, 24, 260
        price_values = [price for _, price in prices]
        low, high = min(price_values), max(price_values)
        span = high - low or max(abs(high) * 0.05, 1)
        low -= span * 0.08
        high += span * 0.08
        last_index = max(len(date_columns) - 1, 1)
        y_axis_ticks = [
            low + (high - low) * index / 4
            for index in range(5)
        ]

        def format_price(value: float) -> str:
            return f"{value:,.2f}".rstrip("0").rstrip(".")

        y_axis = []
        for tick in y_axis_ticks:
            y = bottom - (bottom - top) * (tick - low) / (high - low)
            y_axis.append(
                f'<line x1="{left}" y1="{y:.1f}" x2="{right}" '
                f'y2="{y:.1f}" stroke="#e3e7ed"/>'
                f'<text class="y-axis-label" x="{left - 8}" y="{y + 4:.1f}" '
                f'text-anchor="end" fill="#586174" font-size="11">'
                f"{format_price(tick)}</text>"
            )

        def point(index: int, price: float) -> tuple[float, float]:
            x = left + (right - left) * index / last_index
            y = bottom - (bottom - top) * (price - low) / (high - low)
            return x, y

        date_positions = {
            event_date: index
            for index, (event_date, _) in enumerate(date_columns)
        }
        polyline = " ".join(
            f"{point(date_positions[event_date], price)[0]:.1f},"
            f"{point(date_positions[event_date], price)[1]:.1f}"
            for event_date, price in prices
        )
        signal_markers = []
        signal_rows = []
        for event_date, price, signal, strategies, target_price in markers:
            x, y = point(date_positions[event_date], price)
            color = "#16803c" if signal == "buy" else "#c0392b"
            label = "BUY" if signal == "buy" else "SELL"
            strategy_text = html.escape("、".join(strategies) or "—")
            exit_return = (
                exit_returns.get(event_date.isoformat()) if signal == "sell" else None
            )
            return_text = (
                "" if exit_return is None else f"｜淨報酬 {exit_return:+.2f}%"
            )
            if exit_return is not None:
                label = f"SELL {exit_return:+.1f}%"
            target_text = (
                ""
                if target_price is None
                else f"｜目標價 {format_price(target_price)}"
                f"（{(target_price / price - 1) * 100:+.1f}%）"
            )
            us_moves = (
                None
                if us_market_history is None
                else us_market_history.moves_before(event_date)
            )
            us_tooltip = (
                "" if us_moves is None else "\n" + html.escape(compact_summary(us_moves))
            )
            # <title> gives each marker a native hover tooltip.
            signal_markers.append(
                f'<g class="signal-marker"><title>{event_date.isoformat()} '
                f"{'BUY' if signal == 'buy' else 'SELL'}｜收盤 {format_price(price)}"
                f"{return_text}{target_text}｜策略：{strategy_text}{us_tooltip}"
                "</title>"
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6" '
                f'fill="{color}" stroke="white" stroke-width="2"/>'
                f'<text x="{x:.1f}" y="{y - 12:.1f}" text-anchor="middle" '
                f'fill="{color}" font-size="11" font-weight="bold">{label}</text>'
                "</g>"
            )
            signal_rows.append(
                f'<tr><td>{event_date.isoformat()}</td>'
                f'<td class="{signal}">{signal.upper()}</td>'
                f'<td class="num">{format_price(price)}</td>'
                f"{_target_price_cell(target_price, price) if has_target_prices else ''}"
                f"<td>{strategy_text}</td>"
                f"{'' if us_moves is None else _us_market_cell(us_moves)}</tr>"
            )
        us_header = "" if us_market_history is None else "<th>前一交易日美股</th>"
        target_header = '<th class="num">目標價</th>' if has_target_prices else ""
        title = html.escape(f"{code_text} | {name}", quote=True)
        first_label = date_columns[0][0].isoformat()
        last_label = date_columns[-1][0].isoformat()
        pages.append(
            f"<section><h2>{title}</h2>"
            f'<svg viewBox="0 0 800 300" role="img" '
            f'aria-label="{title} 收盤價及買賣訊號">'
            f'{"".join(y_axis)}'
            f'<line x1="{left}" y1="{top}" x2="{left}" y2="{bottom}" '
            'stroke="#ccd2da"/>'
            f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" '
            'stroke="#ccd2da"/>'
            f'<polyline points="{polyline}" fill="none" stroke="#496a9c" '
            'stroke-width="2.5" stroke-linejoin="round"/>'
            f'{"".join(signal_markers)}'
            f'<text x="64" y="286" fill="#586174" font-size="11">'
            f"{first_label}</text>"
            f'<text x="736" y="286" text-anchor="end" fill="#586174" '
            f'font-size="11">{last_label}</text></svg>'
            '<table class="signals"><thead><tr><th>日期</th><th>訊號</th>'
            f'<th class="num">收盤價</th>{target_header}<th>判斷策略</th>'
            f"{us_header}</tr></thead>"
            f'<tbody>{"".join(signal_rows)}</tbody></table>'
            f"{_stock_performance_html(trades)}</section>"
        )

    content = _us_market_html(us_market_moves) + (
        _overall_performance_html(all_trades, backtest) + "".join(pages)
        if pages
        else "<p>此分析結果沒有買入或賣出訊號。</p>"
    )
    document = (
        "<!doctype html><html lang=\"zh-Hant\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<title>買賣訊號圖表</title><style>"
        "body{font:15px system-ui,sans-serif;color:#202733;max-width:1000px;"
        "margin:24px auto;padding:0 16px;background:#f5f7fa}"
        "section{background:#fff;border:1px solid #dce1e8;border-radius:8px;"
        "margin:16px 0;padding:12px 18px}h1{font-size:24px}h2{font-size:18px}"
        "svg{display:block;width:100%;height:auto}"
        ".signal-marker{cursor:help}"
        "table.signals{width:100%;border-collapse:collapse;margin-top:8px;"
        "font-size:14px}"
        "table.signals th,table.signals td{padding:4px 8px;text-align:left;"
        "border-top:1px solid #e3e7ed}"
        "table.signals th{color:#586174;font-weight:600}"
        "table.signals .num{text-align:right;font-variant-numeric:tabular-nums}"
        "table.signals .buy{color:#16803c;font-weight:bold}"
        "table.signals .sell{color:#c0392b;font-weight:bold}"
        "table.signals .us-market{font-size:13px}"
        "h3{font-size:15px;margin:16px 0 4px}"
        ".gain{color:#c0392b}.loss{color:#16803c}"
        ".summary{margin:4px 0;color:#202733}"
        ".method{font-size:13px;color:#586174;padding-left:20px}"
        "</style></head><body><h1>買賣訊號圖表</h1>"
        "<p>綠色 BUY 與紅色 SELL 標記代表訊號發生日收盤價；"
        "將滑鼠移到標記上，或查看圖表下方明細，可看到判斷出該訊號的策略"
        "及訊號日前一交易日的美股漲跌。</p>"
        f"{_target_price_note(target_price_method) if has_target_prices else ''}"
        f"{content}</body></html>"
    )
    path = Path(output_file)
    path.write_text(document, encoding="utf-8")
    return path


def _target_price_note(method: str | None) -> str:
    return (
        "<p>目標價為訊號當日依計算步驟的目標價策略算出的價格，括號內為相對收盤價的漲幅"
        f"{'' if method is None else '；' + html.escape(method)}。</p>"
    )


def _target_price_cell(target_price: float | None, close_price: float) -> str:
    """Table cell with the target price and its upside from the close."""
    if target_price is None:
        return '<td class="num">—</td>'
    upside = (target_price / close_price - 1) * 100
    return (
        f'<td class="num">{target_price:,.2f}'
        f"（{_percent_html(upside)}）</td>"
    )


def _percent_html(value: float) -> str:
    """Format a return; gains are red and losses green (Taiwan convention)."""
    css = "gain" if value > 0 else "loss" if value < 0 else ""
    return f'<span class="{css}">{value:+.2f}%</span>'


def _us_market_cell(moves: list[UsMarketMove]) -> str:
    """Table cell: US session date plus each index's colored change."""
    if not moves:
        return '<td class="us-market">—</td>'
    parts = " ".join(
        f"{html.escape(SHORT_NAMES.get(move.symbol, move.name))} "
        f"{_percent_html(move.change_percent)}"
        for move in moves
    )
    session = moves[0].session_date
    return f'<td class="us-market">{session.month}/{session.day}　{parts}</td>'


def _us_market_html(moves: list[UsMarketMove] | None) -> str:
    """Section with each US index's move in the previous US session."""
    if moves is None:
        return ""
    if not moves:
        return (
            "<section><h2>前一交易日美股</h2>"
            f'<p class="summary">{headline(moves)}（請稍後重新分析或檢查網路連線）。</p>'
            "</section>"
        )
    rows = "".join(
        f"<tr><td>{html.escape(move.name)}</td>"
        f"<td>{move.session_date.isoformat()}</td>"
        f'<td class="num">{move.close:,.2f}</td>'
        f'<td class="num">{move.change:+,.2f}</td>'
        f'<td class="num">{_percent_html(move.change_percent)}</td></tr>'
        for move in moves
    )
    return (
        "<section><h2>前一交易日美股</h2>"
        f'<p class="summary">{html.escape(headline(moves))}</p>'
        '<table class="signals"><thead><tr><th>指數</th><th>美股交易日</th>'
        '<th class="num">收盤</th><th class="num">漲跌</th>'
        '<th class="num">漲跌幅</th></tr></thead>'
        f"<tbody>{rows}</tbody></table></section>"
    )


def _closed_trade_stats(trades: list[TradeSummary]) -> tuple[int, int]:
    """Return ``(closed trades, winning closed trades)`` by net return."""
    closed = [trade for trade in trades if trade.status == "已平倉"]
    return len(closed), sum(1 for trade in closed if net_return_percent(trade) > 0)


def _win_rate_text(closed: int, wins: int) -> str:
    return f"{wins / closed * 100:.1f}%（{wins}/{closed}）" if closed else "—"


def _stock_performance_html(trades: list[TradeSummary]) -> str:
    """Per-stock trade table with compounded net return and win rate."""
    if not trades:
        return "<h3>交易績效</h3><p class=\"summary\">沒有完整的買進交易（僅有空手時的賣出訊號）。</p>"
    net_returns = [net_return_percent(trade) for trade in trades]
    closed, wins = _closed_trade_stats(trades)
    rows = "".join(
        f"<tr><td>{trade.entry_date}</td>"
        f'<td class="num">{trade.buy_count}</td>'
        f'<td class="num">{trade.entry_price:,.2f}</td>'
        f"<td>{trade.end_date}</td>"
        f'<td class="num">{trade.end_price:,.2f}</td>'
        f"<td>{'已平倉' if trade.status == '已平倉' else '持倉中（未實現）'}</td>"
        f'<td class="num">{trade.holding_sessions}</td>'
        f'<td class="num">{_percent_html(trade.return_percent)}</td>'
        f'<td class="num">{_percent_html(net_return)}</td></tr>'
        for trade, net_return in zip(trades, net_returns)
    )
    return (
        "<h3>交易績效</h3>"
        f'<p class="summary">交易 {len(trades)} 筆｜已平倉勝率 '
        f"{_win_rate_text(closed, wins)}｜累計淨報酬（複利）"
        f"{_percent_html(compounded_return_percent(net_returns))}</p>"
        '<table class="signals"><thead><tr><th>首次進場日</th>'
        '<th class="num">BUY 次數</th>'
        '<th class="num">平均進場價</th><th>出場／標記日</th>'
        '<th class="num">出場價</th><th>狀態</th>'
        '<th class="num">持有交易日</th><th class="num">毛報酬</th>'
        '<th class="num">淨報酬</th></tr></thead>'
        f"<tbody>{rows}</tbody></table>"
    )


def _overall_performance_html(
    trades: list[TradeSummary], backtest: BacktestConfig = LEGACY_BACKTEST
) -> str:
    """Report-wide trade statistics and how returns are calculated."""
    closed, wins = _closed_trade_stats(trades)
    net_returns = [net_return_percent(trade) for trade in trades]
    average = (
        _percent_html(sum(net_returns) / len(net_returns)) if net_returns else "—"
    )
    stocks = len({trade.code for trade in trades})
    return (
        "<section><h2>整體績效</h2>"
        f'<p class="summary">{stocks} 檔股票、{len(trades)} 筆交易'
        f"（已平倉 {closed}、持倉中 {len(trades) - closed}）｜"
        f"已平倉勝率 {_win_rate_text(closed, wins)}｜平均每筆淨報酬 {average}</p>"
        '<ul class="method">'
        f"{_fill_method_html(backtest)}"
        f"<li>淨報酬扣除買賣手續費各 {BROKER_FEE_RATE * 100:.4g}%（未計折扣與最低手續費）"
        f"及賣出證交稅（股票 {STOCK_TRANSACTION_TAX_RATE * 100:g}%、"
        f"代號 00 開頭的 ETF {ETF_TRANSACTION_TAX_RATE * 100:g}%）；"
        "毛報酬未扣成本。</li>"
        "<li>個股累計報酬為逐筆淨報酬複利；勝率只計已平倉交易。</li>"
        "</ul></section>"
    )


def _fill_method_html(backtest: BacktestConfig) -> str:
    """Method notes describing how ``backtest`` fills trades."""
    if backtest.fill == FILL_NEXT_OPEN:
        fills = (
            "<li>只做多：訊號在收盤後才確定，因此每個 BUY 都在下一個交易日"
            "開盤價買進相同股數，進場價為這些成交價的平均；第一個 SELL "
            "在下一個交易日開盤價全數出場，空手時的 SELL 忽略。</li>"
            "<li>最後一個交易日的訊號還沒有隔日開盤價，視為尚未成交：BUY 不建立"
            "部位，SELL 不出場。</li>"
        )
    else:
        fills = (
            "<li>只做多：SELL 之前的每個 BUY 都以當日收盤價買進相同股數，"
            "進場價為這些 BUY 收盤價的平均；第一個 SELL 以當日收盤價全數出場，"
            "空手時的 SELL 忽略。</li>"
            "<li>以訊號當日收盤價成交為理想情境，實際成交價可能不同。</li>"
        )
    slippage = (
        f"<li>滑價每邊 {backtest.slippage_percent:g}%：買進價加價、賣出價減價"
        "（持倉中部位的標記價也減價），毛報酬與淨報酬都已反映。</li>"
        if backtest.slippage_percent
        else "<li>未計滑價。</li>"
    )
    return f"{fills}<li>持倉中的部位以最新收盤價計算未實現報酬。</li>{slippage}"


def _strategies_voting(
    strategy_rows: pd.DataFrame,
    column: str,
    signal: str,
) -> list[str]:
    """Return the strategies whose own vote on ``column`` matches ``signal``."""
    # Plain lists: there are only a few strategy rows, and per-call pandas
    # overhead dominated report generation for long histories.
    names = strategy_rows["Description"].tolist()
    votes = strategy_rows[column].tolist()
    return [
        str(name)
        for name, vote in zip(names, votes)
        if str(vote).strip().lower() == signal
    ]


@dataclass(frozen=True)
class _StockRows:
    """One stock's Evaluation, Close and (when saved) Open and Target Price
    rows from an analysis report."""

    code: object
    name: object
    evaluation: pd.Series
    close: pd.Series
    strategies: pd.DataFrame
    target: pd.Series | None = None
    open: pd.Series | None = None


def _signal_label(value: object) -> str:
    """Return ``BUY``/``SELL`` (or another upper-cased label) for a cell."""
    return str(value).strip().upper()


def _read_analyze_report(
    analyze_data_file: str | Path,
    purpose: str,
) -> tuple[list[tuple[datetime.date, str]], list[_StockRows]]:
    """Load sorted date columns and per-stock rows from an analysis workbook."""
    report = pd.read_excel(analyze_data_file, sheet_name=SHEET_ANALYZE_RESULT)
    return _report_to_stock_rows(report, purpose)


def _report_to_stock_rows(
    report: pd.DataFrame,
    purpose: str,
) -> tuple[list[tuple[datetime.date, str]], list[_StockRows]]:
    """Split a flat analysis report (Code/Name/Description + date columns, as
    read from Excel or ``reset_index()`` of the results) into stocks."""
    required_columns = {"Code", "Name", "Description"}
    missing_columns = required_columns.difference(report.columns)
    if missing_columns:
        raise ValueError(
            "分析報表缺少必要欄位：" + "、".join(sorted(missing_columns))
        )

    date_columns: list[tuple[datetime.date, str]] = []
    for column in report.columns:
        if column in required_columns:
            continue
        parsed_date = DateCalculator.parse_date(str(column))
        if parsed_date is not None:
            date_columns.append((parsed_date, column))
    if not date_columns:
        raise ValueError("分析報表中找不到有效的日期欄位。")
    date_columns.sort(key=lambda item: item[0])
    if len({event_date for event_date, _ in date_columns}) != len(date_columns):
        raise ValueError(f"分析報表包含重複的日期欄位，無法{purpose}。")

    report = report.copy()
    report[["Code", "Name"]] = report[["Code", "Name"]].ffill()
    report = report.dropna(subset=["Code", "Name", "Description"])
    stocks: list[_StockRows] = []
    for (code, name), stock_rows in report.groupby(
        ["Code", "Name"], sort=False, dropna=True
    ):
        evaluations = stock_rows.loc[stock_rows["Description"].eq("Evaluation")]
        closes = stock_rows.loc[stock_rows["Description"].eq("Close")]
        if evaluations.empty or closes.empty:
            raise ValueError(f"股票 {code} 缺少 Evaluation 或 Close 資料列。")
        opens = stock_rows.loc[stock_rows["Description"].eq("Open")]
        strategies = stock_rows.loc[~stock_rows["Description"].isin(_NON_STRATEGY_ROWS)]
        stocks.append(
            _StockRows(
                code,
                name,
                evaluations.iloc[0],
                closes.iloc[0],
                strategies,
                _target_price_row(stock_rows),
                None if opens.empty else opens.iloc[0],
            )
        )
    return date_columns, stocks


def _positive_price(value: Any) -> float | None:
    """``value`` as a finite, positive float, else ``None``."""
    price = pd.to_numeric(value, errors="coerce")
    if pd.isna(price) or not math.isfinite(float(price)) or float(price) <= 0:
        return None
    return float(price)


def _weekday_prices(
    close: pd.Series,
    date_columns: list[tuple[datetime.date, str]],
) -> dict[str, float]:
    """Return each weekday column's finite, positive close price."""
    prices: dict[str, float] = {}
    for event_date, column in date_columns:
        price = _positive_price(close[column])
        if event_date.weekday() < 5 and price is not None:
            prices[column] = price
    return prices


def weekday_open_prices(
    stock: _StockRows,
    date_columns: list[tuple[datetime.date, str]],
) -> dict[datetime.date, float] | None:
    """Each weekday's valid open price, or ``None`` without an Open row."""
    if stock.open is None:
        return None
    prices = _weekday_prices(stock.open, date_columns)
    return {
        event_date: prices[column]
        for event_date, column in date_columns
        if column in prices
    }


def _has_signals(
    stock: _StockRows,
    date_columns: list[tuple[datetime.date, str]],
) -> bool:
    return any(
        _signal_label(stock.evaluation[column]) in {"BUY", "SELL"}
        for _, column in date_columns
    )


def _require_signal_price(
    code: object,
    event_date: datetime.date,
    signal: str,
    prices: dict[str, float],
    column: str,
) -> float:
    price = prices.get(column)
    if price is None:
        raise ValueError(
            f"股票 {code} 在 {event_date.isoformat()} 有"
            f"{'買入' if signal == 'BUY' else '賣出'}訊號，"
            "但沒有有效收盤價。"
        )
    return price


def summarize_analyze_report(
    analyze_data_file: str | Path,
) -> list[TradeSummary]:
    """Pair BUY entries with SELL exits and mark any open long at latest close.

    Fills follow the workbook's backtest settings (see
    :func:`read_backtest_config`). Holding sessions count valid close-price
    observations inclusively from entry through exit or mark date. Returns
    are gross and exclude fees and taxes.
    """
    date_columns, stocks = _read_analyze_report(analyze_data_file, "配對交易")
    backtest = effective_backtest(
        read_backtest_config(analyze_data_file),
        any(stock.open is not None for stock in stocks),
    )
    summaries: list[TradeSummary] = []

    for stock in stocks:
        code = normalize_stock_code(stock.code) or str(stock.code)
        prices = _weekday_prices(stock.close, date_columns)
        trading_dates = [
            event_date for event_date, column in date_columns if column in prices
        ]
        if not trading_dates:
            if _has_signals(stock, date_columns):
                raise ValueError(
                    f"股票 {stock.code} 有買賣訊號，但沒有有效收盤價可計算績效。"
                )
            continue
        events: list[tuple[datetime.date, float, str]] = []
        for event_date, column in date_columns:
            signal = _signal_label(stock.evaluation[column])
            if signal in {"BUY", "SELL"}:
                price = _require_signal_price(
                    stock.code, event_date, signal, prices, column
                )
                events.append((event_date, price, signal))
        summaries.extend(
            simulate_long_trades(
                code,
                stock.name,
                events,
                [
                    (event_date, prices[column])
                    for event_date, column in date_columns
                    if column in prices
                ],
                weekday_open_prices(stock, date_columns),
                backtest,
            )
        )

    return summaries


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
    return BacktestConfig(str(values.get("fill", FILL_SIGNAL_CLOSE)), slippage)


def backtest_settings_sheet(backtest: BacktestConfig) -> pd.DataFrame:
    """The worksheet :func:`read_backtest_config` reads ``backtest`` from."""
    return pd.DataFrame(
        [
            {"項目": "成交價", "key": "fill", "value": backtest.fill,
             "說明": FILL_PRICE_MODES[backtest.fill]},
            {"項目": "滑價（每邊 %）", "key": "slippage_percent",
             "value": backtest.slippage_percent,
             "說明": "買進價加價、賣出價減價"},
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
        return BacktestConfig(FILL_SIGNAL_CLOSE, backtest.slippage_percent)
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
    """
    if not closes:
        return []
    latest_date, latest_close = closes[-1]
    return _pair_long_trades(
        code,
        name,
        fill_signals(signals, open_prices, backtest),
        [event_date for event_date, _ in closes],
        (latest_date, _slipped(latest_close, "SELL", backtest.slippage_percent)),
    )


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
            logger.warning(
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
    cost = trade.entry_price * (1 + BROKER_FEE_RATE)
    proceeds = trade.end_price * (
        1 - BROKER_FEE_RATE - transaction_tax_rate(trade.code)
    )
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


def summarize_analyze_signals(
    analyze_data_file: str | Path,
) -> list[TradeSignal]:
    """Return each stock's latest consecutive run of BUY or SELL signals.

    ``change_percent`` compares each signal close with the latest valid close,
    relative to that latest close: ``(latest - signal) / latest * 100``.
    """
    date_columns, stocks = _read_analyze_report(analyze_data_file, "整理訊號")
    us_market_by_signal = _us_market_by_signal(analyze_data_file)
    signals: list[TradeSignal] = []

    for stock in stocks:
        prices = _weekday_prices(stock.close, date_columns)
        latest_close = next(
            (prices[column] for _, column in reversed(date_columns) if column in prices),
            None,
        )
        if latest_close is None:
            if _has_signals(stock, date_columns):
                raise ValueError(
                    f"股票 {stock.code} 有買賣訊號，但沒有有效收盤價可計算漲跌幅。"
                )
            continue

        stock_signals: list[TradeSignal] = []
        for event_date, column in date_columns:
            signal = _signal_label(stock.evaluation[column])
            if signal not in {"BUY", "SELL"}:
                continue
            price = _require_signal_price(
                stock.code, event_date, signal, prices, column
            )
            code = normalize_stock_code(stock.code) or str(stock.code)
            stock_signals.append(
                TradeSignal(
                    code=code,
                    name=str(stock.name),
                    signal=signal,
                    signal_date=event_date.isoformat(),
                    close_price=price,
                    change_percent=(latest_close - price) / latest_close * 100,
                    strategies="、".join(
                        _strategies_voting(stock.strategies, column, signal.lower())
                    ),
                    us_market=us_market_by_signal.get((code, event_date.isoformat()), ""),
                )
            )

        if stock_signals:
            latest_signal = stock_signals[-1].signal
            for trade_signal in reversed(stock_signals):
                if trade_signal.signal != latest_signal:
                    break
                signals.append(trade_signal)

    return signals


def _us_market_by_signal(analyze_data_file: str | Path) -> dict[tuple[str, str], str]:
    """Map ``(stock code, signal date)`` to the stored previous-US-session text.

    Workbooks written before the signal-details sheet existed yield ``{}``.
    """
    try:
        details = pd.read_excel(analyze_data_file, sheet_name=SHEET_SIGNAL_DETAILS)
    except ValueError:
        return {}
    if not {"股票代號", "日期", "前一交易日美股"}.issubset(details.columns):
        return {}
    return {
        (normalize_stock_code(code) or str(code), str(date)[:10]):
            "" if pd.isna(moves) else str(moves)
        for code, date, moves in zip(
            details["股票代號"].tolist(),
            details["日期"].tolist(),
            details["前一交易日美股"].tolist(),
        )
    }
