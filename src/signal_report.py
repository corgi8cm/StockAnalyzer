"""Signal summaries and the HTML analysis report built from analysis results."""

import datetime
import html
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

import pandas as pd

from src.analyze_result import (
    _NON_STRATEGY_ROWS,
    TARGET_PRICE_DESCRIPTION,
    _has_signals,
    _positive_price,
    _read_analyze_report,
    _require_signal_price,
    _signal_label,
    _strategies_voting,
    _target_price_row,
    _weekday_prices,
    target_price_value,
    weekday_open_prices,
)
from src.backtest import (
    BROKER_FEE_RATE,
    ETF_TRANSACTION_TAX_RATE,
    STOCK_TRANSACTION_TAX_RATE,
    _closed_trade_stats,
    compounded_return_percent,
    effective_backtest,
    exit_returns_by_signal_date,
    net_return_percent,
    read_backtest_config,
    simulate_long_trades,
)
from src.constants import (
    FILL_NEXT_OPEN,
    SHEET_SIGNAL_DETAILS,
)
from src.data_processor import DateCalculator, normalize_stock_code
from src.models import LEGACY_BACKTEST, BacktestConfig, TradeSignal, TradeSummary
from src.sector_flow import SectorFlowReport
from src.sector_flow_html import SECTOR_FLOW_CSS, sector_flow_html
from src.us_market import (
    SHORT_NAMES,
    UsMarketHistory,
    UsMarketMove,
    compact_summary,
    headline,
)

if TYPE_CHECKING:
    # src.suggestions imports this module through src.trade_report.
    from src.suggestion_history import SuggestionTracking
    from src.suggestions import BuySuggestion, RankDisplay, SellSuggestion, TradeSuggestions

logger = logging.getLogger(__name__)

REPORT_TITLE = "台股分析報告"


# Chart area inside the 800×300 SVG.
_CHART_LEFT, _CHART_RIGHT, _CHART_TOP, _CHART_BOTTOM = 92, 736, 24, 260

REPORT_CSS = (
    "body{font:15px system-ui,sans-serif;color:#202733;max-width:1000px;"
    "margin:24px auto;padding:0 16px;background:#f5f7fa}"
    "section{background:#fff;border:1px solid #dce1e8;border-radius:8px;"
    "margin:16px 0;padding:12px 18px}h1{font-size:24px}h2{font-size:18px}"
    "svg{display:block;width:100%;height:auto}"
    ".signal-marker{cursor:help}"
    # Each stock's tables start collapsed; the summary shows the row count.
    "details{margin-top:8px}"
    "details>summary{cursor:pointer;color:#496a9c;font-size:14px;font-weight:600}"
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
    "details.group{margin-top:16px}"
    "details.group>summary{color:#202733;font-size:15px;font-weight:bold}"
    ".gain{color:#c0392b}.loss{color:#16803c}"
    ".summary{margin:4px 0;color:#202733}"
    ".method{font-size:13px;color:#586174;padding-left:20px}"
    f"{SECTOR_FLOW_CSS}"
    # Wide tables scroll sideways instead of widening the page on phones.
    ".scroll{overflow-x:auto}.scroll table.signals{white-space:nowrap}"
    "table.signals a{color:#496a9c}"
)
_REPORT_INTRO = (
    "<p>綠色 BUY 與紅色 SELL 標記代表訊號發生日收盤價；"
    "將滑鼠移到標記上，或展開圖表下方的「訊號明細」，可看到判斷出該訊號的策略"
    "及訊號日前一交易日的美股漲跌。各股的訊號明細與交易明細預設收合，"
    "點選標題即可展開；在 Chrome 或 Edge 用尋找功能（Ctrl+F）搜尋時，符合的明細會自動展開。</p>"
)


class _Marker(NamedTuple):
    """A BUY or SELL on one session, at that session's close."""

    event_date: datetime.date
    price: float
    signal: str  # "buy" or "sell"
    strategies: list[str]
    target_price: float | None


@dataclass(frozen=True)
class _StockSignals:
    code: str
    name: object
    prices: list[tuple[datetime.date, float]]
    markers: list[_Marker]
    open_prices: dict[datetime.date, float] | None


def generate_signal_html_report(
    analyze_results: pd.DataFrame,
    output_file: str | Path,
    us_market_moves: list[UsMarketMove] | None = None,
    us_market_history: UsMarketHistory | None = None,
    target_price_method: str | None = None,
    backtest: BacktestConfig | None = None,
    sector_flows: Sequence[SectorFlowReport] | None = None,
    suggestions: "TradeSuggestions | None" = None,
    suggestion_tracking: "SuggestionTracking | None" = None,
    price_note: str | None = None,
) -> Path:
    """Write a dependency-free HTML report with close-price signal markers.

    ``sector_flows`` adds the industry fund-flow bubble chart, one tab per
    period, below the US-market section. ``suggestions`` adds what to sell and
    buy today at the top and the earlier suggestions before the charts, linked
    to their stocks' charts, and ``suggestion_tracking`` how earlier days' suggestions turned out.

    ``price_note`` is shown below the introduction.

    Every signal shows its date's target price when the results have Target
    Price rows; ``target_price_method`` describes how they were calculated.

    ``us_market_moves`` adds a previous-US-session section near the top; an
    empty list notes that the data could not be loaded, ``None`` omits it.
    ``us_market_history`` adds, to every signal's tooltip and table row, the
    US session before that signal's date. Trades are filled per ``backtest``
    (default :data:`LEGACY_BACKTEST`); next-open fills need Open rows and
    fall back to the signal close without them.
    """
    required_index_names = {"Code", "Name", "Description"}
    if not required_index_names.issubset(analyze_results.index.names):
        raise ValueError("分析結果索引必須包含 Code、Name 與 Description。")
    date_columns = _date_columns(analyze_results)

    report = analyze_results.reset_index()
    has_target_prices = bool(report["Description"].eq(TARGET_PRICE_DESCRIPTION).any())
    backtest = effective_backtest(
        backtest, bool(report["Description"].eq("Open").any())
    )
    pages: list[str] = []
    all_trades: list[TradeSummary] = []
    stock_groups = report.groupby(["Code", "Name"], sort=False, dropna=True)
    for (code, name), stock_rows in stock_groups:
        stock = _stock_signals(code, name, stock_rows, date_columns)
        if stock is None:
            continue
        trades = simulate_long_trades(
            stock.code,
            stock.name,
            [
                (marker.event_date, marker.price, marker.signal.upper())
                for marker in stock.markers
                if marker.price > 0
            ],
            [(event_date, price) for event_date, price in stock.prices if price > 0],
            stock.open_prices,
            backtest,
        )
        all_trades.extend(trades)
        pages.append(
            _stock_section(stock, trades, date_columns, us_market_history, has_target_prices)
        )

    today = "" if suggestions is None or not pages else today_actions_html(suggestions)
    content = today + _us_market_html(us_market_moves) + sector_flow_html(sector_flows) + (
        _overall_performance_html(all_trades, backtest)
        + ("" if suggestions is None else earlier_signals_html(suggestions))
        + ("" if suggestion_tracking is None else suggestion_tracking_html(suggestion_tracking))
        + "".join(pages)
        if pages
        else "<p>此分析結果沒有買入或賣出訊號。</p>"
    )
    document = (
        "<!doctype html><html lang=\"zh-Hant\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{REPORT_TITLE}</title><style>{REPORT_CSS}</style></head><body>"
        f"<h1>{REPORT_TITLE}（{date_columns[-1][0].isoformat()}）</h1>"
        f"{_REPORT_INTRO}"
        f"{'' if price_note is None else f'<p>{html.escape(price_note)}</p>'}"
        f"{_target_price_note(target_price_method) if has_target_prices else ''}"
        f"{content}</body></html>"
    )
    path = Path(output_file)
    path.write_text(document, encoding="utf-8")
    return path


def _date_columns(analyze_results: pd.DataFrame) -> list[tuple[datetime.date, str]]:
    """The result's date columns with their parsed dates, oldest first."""
    date_columns: list[tuple[datetime.date, str]] = []
    for column in analyze_results.columns:
        parsed_date = DateCalculator.parse_date(str(column))
        if parsed_date is not None:
            date_columns.append((parsed_date, column))
    date_columns.sort(key=lambda item: item[0])
    if not date_columns:
        raise ValueError("分析結果中找不到有效的日期欄位。")
    return date_columns


def _stock_signals(
    code: object,
    name: object,
    stock_rows: pd.DataFrame,
    date_columns: list[tuple[datetime.date, str]],
) -> _StockSignals | None:
    """One stock's closes and signals; ``None`` when it has no signal."""
    evaluations = stock_rows.loc[stock_rows["Description"].eq("Evaluation")]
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
    markers: list[_Marker] = []
    for event_date, column in date_columns:
        price = pd.to_numeric(close[column], errors="coerce")
        if pd.notna(price) and math.isfinite(float(price)):
            prices.append((event_date, float(price)))
            signal = str(evaluation[column]).strip().lower()
            if signal in {"buy", "sell"}:
                markers.append(
                    _Marker(
                        event_date,
                        float(price),
                        signal,
                        _strategies_voting(strategy_rows, column, signal),
                        target_price_value(target_row, column),
                    )
                )
    if not markers:
        return None
    if not prices:
        raise ValueError(f"股票 {code} 有買賣訊號，但沒有可繪製的收盤價。")
    return _StockSignals(
        normalize_stock_code(code) or str(code), name, prices, markers, open_prices
    )


def _format_price(value: float) -> str:
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _strategy_text(marker: _Marker) -> str:
    return html.escape("、".join(marker.strategies) or "—")


def _stock_section(
    stock: _StockSignals,
    trades: list[TradeSummary],
    date_columns: list[tuple[datetime.date, str]],
    us_market_history: UsMarketHistory | None,
    has_target_prices: bool,
) -> str:
    """One stock's chart, its collapsed signal table and its performance."""
    us_moves_by_date = {
        marker.event_date: (
            None
            if us_market_history is None
            else us_market_history.moves_before(marker.event_date)
        )
        for marker in stock.markers
    }
    title = html.escape(f"{stock.code} | {stock.name}", quote=True)
    chart = _price_chart_svg(
        title, stock, date_columns, exit_returns_by_signal_date(trades), us_moves_by_date
    )
    table = _signal_table_html(
        stock.markers, us_moves_by_date, has_target_prices, us_market_history is not None
    )
    return (
        f'<section id="{_stock_anchor(stock.code)}"><h2>{title}</h2>'
        f"{chart}{table}{_stock_performance_html(trades)}</section>"
    )


def _price_chart_svg(
    title: str,
    stock: _StockSignals,
    date_columns: list[tuple[datetime.date, str]],
    exit_returns: dict[str, float],
    us_moves_by_date: dict[datetime.date, list[UsMarketMove] | None],
) -> str:
    """The close-price line with a hoverable marker per signal."""
    left, right, top, bottom = _CHART_LEFT, _CHART_RIGHT, _CHART_TOP, _CHART_BOTTOM
    price_values = [price for _, price in stock.prices]
    low, high = min(price_values), max(price_values)
    span = high - low or max(abs(high) * 0.05, 1)
    low -= span * 0.08
    high += span * 0.08
    last_index = max(len(date_columns) - 1, 1)

    def point(index: int, price: float) -> tuple[float, float]:
        x = left + (right - left) * index / last_index
        y = bottom - (bottom - top) * (price - low) / (high - low)
        return x, y

    y_axis = []
    for tick in (low + (high - low) * index / 4 for index in range(5)):
        y = bottom - (bottom - top) * (tick - low) / (high - low)
        y_axis.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{right}" '
            f'y2="{y:.1f}" stroke="#e3e7ed"/>'
            f'<text class="y-axis-label" x="{left - 8}" y="{y + 4:.1f}" '
            f'text-anchor="end" fill="#586174" font-size="11">'
            f"{_format_price(tick)}</text>"
        )
    date_positions = {
        event_date: index
        for index, (event_date, _) in enumerate(date_columns)
    }
    polyline = " ".join(
        f"{point(date_positions[event_date], price)[0]:.1f},"
        f"{point(date_positions[event_date], price)[1]:.1f}"
        for event_date, price in stock.prices
    )
    signal_markers = []
    for marker in stock.markers:
        x, y = point(date_positions[marker.event_date], marker.price)
        color = "#16803c" if marker.signal == "buy" else "#c0392b"
        label = "BUY" if marker.signal == "buy" else "SELL"
        exit_return = (
            exit_returns.get(marker.event_date.isoformat())
            if marker.signal == "sell"
            else None
        )
        return_text = "" if exit_return is None else f"｜淨報酬 {exit_return:+.2f}%"
        if exit_return is not None:
            label = f"SELL {exit_return:+.1f}%"
        target_text = (
            ""
            if marker.target_price is None
            else f"｜目標價 {_format_price(marker.target_price)}"
            f"（{(marker.target_price / marker.price - 1) * 100:+.1f}%）"
        )
        us_moves = us_moves_by_date[marker.event_date]
        us_tooltip = (
            "" if us_moves is None else "\n" + html.escape(compact_summary(us_moves))
        )
        # <title> gives each marker a native hover tooltip.
        signal_markers.append(
            f'<g class="signal-marker"><title>{marker.event_date.isoformat()} '
            f"{marker.signal.upper()}｜收盤 {_format_price(marker.price)}"
            f"{return_text}{target_text}｜策略：{_strategy_text(marker)}{us_tooltip}"
            "</title>"
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6" '
            f'fill="{color}" stroke="white" stroke-width="2"/>'
            f'<text x="{x:.1f}" y="{y - 12:.1f}" text-anchor="middle" '
            f'fill="{color}" font-size="11" font-weight="bold">{label}</text>'
            "</g>"
        )
    return (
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
        f"{date_columns[0][0].isoformat()}</text>"
        f'<text x="736" y="286" text-anchor="end" fill="#586174" '
        f'font-size="11">{date_columns[-1][0].isoformat()}</text></svg>'
    )


def _signal_table_html(
    markers: list[_Marker],
    us_moves_by_date: dict[datetime.date, list[UsMarketMove] | None],
    has_target_prices: bool,
    has_us_market: bool,
) -> str:
    """The collapsed table listing every signal of one stock."""
    rows = []
    for marker in markers:
        us_moves = us_moves_by_date[marker.event_date]
        target_cell = (
            _target_price_cell(marker.target_price, marker.price) if has_target_prices else ""
        )
        rows.append(
            f'<tr><td>{marker.event_date.isoformat()}</td>'
            f'<td class="{marker.signal}">{marker.signal.upper()}</td>'
            f'<td class="num">{_format_price(marker.price)}</td>'
            f"{target_cell}<td>{_strategy_text(marker)}</td>"
            f"{'' if us_moves is None else _us_market_cell(us_moves)}</tr>"
        )
    us_header = "<th>前一交易日美股</th>" if has_us_market else ""
    target_header = '<th class="num">目標價</th>' if has_target_prices else ""
    return (
        f"<details><summary>訊號明細（{len(rows)} 筆）</summary>"
        '<table class="signals"><thead><tr><th>日期</th><th>訊號</th>'
        f'<th class="num">收盤價</th>{target_header}<th>判斷策略</th>'
        f"{us_header}</tr></thead>"
        f'<tbody>{"".join(rows)}</tbody></table></details>'
    )


def _stock_anchor(code: str) -> str:
    return f"stock-{html.escape(code, quote=True)}"


def _stock_link(code: str, name: str) -> str:
    return (
        f'<td><a href="#{_stock_anchor(code)}">{html.escape(code)}</a></td>'
        f"<td>{html.escape(name)}</td>"
    )


def _volatility_text(volatility: float | None) -> str:
    return "—" if volatility is None else f"{volatility:.2f}%"


def _target_cell(price: float | None, close: float) -> str:
    if price is None:
        return '<td class="num">—</td>'
    return f'<td class="num">{price:,.2f}（{_percent_html((price / close - 1) * 100)}）</td>'


def _suggestion_table(headings: Sequence[tuple[str, bool]], rows: str) -> str:
    """A table of ``rows``; each heading is ``(text, right-aligned)``."""
    cells = "".join(
        f'<th class="num">{html.escape(text)}</th>' if number else f"<th>{html.escape(text)}</th>"
        for text, number in headings
    )
    return (
        f'<div class="scroll"><table class="signals"><thead><tr>{cells}</tr></thead>'
        f"<tbody>{rows}</tbody></table></div>"
    )


def _buy_cells(buy: "BuySuggestion", rank: "RankDisplay") -> str:
    """The cells both buy tables share, under :func:`_buy_headings`."""
    return (
        f'<td class="num">{buy.buy_count}</td>'
        f'<td class="num">{buy.close_price:,.2f}</td>'
        f"{_target_cell(buy.target_price, buy.close_price)}"
        f'<td class="num">{buy.win_rate:.1f}%（{buy.wins}/{buy.closed_trades}）</td>'
        f'<td class="num">{_percent_html(buy.cumulative_net_return)}</td>'
        f'<td class="num">{rank.value(buy)}</td>'
        f"<td>{html.escape(buy.strategies or '—')}</td>"
    )


def _buy_headings(close: str, rank: "RankDisplay") -> list[tuple[str, bool]]:
    return [
        ("連續買入", True), (close, True), ("目標價", True), ("已平倉勝率", True),
        ("累計淨報酬", True), (rank.column, True), ("判斷策略", False),
    ]


def _today_sells_html(sells: Sequence["SellSuggestion"]) -> str:
    rows = "".join(
        f"<tr>{_stock_link(item.code, item.name)}"
        f'<td class="num">{item.sell_price:,.2f}</td>'
        f'<td class="num">{item.average_buy_price:,.2f}</td>'
        f'<td class="num">{_percent_html(item.gross_return_percent)}</td>'
        f'<td class="num">{item.buy_count}</td>'
        f"<td>{html.escape(item.strategies or '—')}</td></tr>"
        for item in sells
    )
    table = (
        _suggestion_table(
            [("代號", False), ("名稱", False), ("賣出價", True), ("平均買入價", True),
             ("毛報酬", True), ("前段買入次數", True), ("判斷策略", False)],
            rows,
        )
        if sells
        else '<p class="summary">今天沒有新的賣出建議。</p>'
    )
    return (
        f'<details class="group" open><summary>今日賣出：{len(sells)} 檔</summary>'
        '<p class="summary">今天出現賣出訊號，且賣出價高於前一段買入訊號的平均價；'
        "依毛報酬由高到低。有持有才需要處理；報告不知道實際持股，所以不列股數。</p>"
        f"{table}</details>"
    )


def _today_buys_html(suggestions: "TradeSuggestions") -> str:
    """Today's buys with shares and amounts, then those left over, folded."""
    plan, rank = suggestions.plan, suggestions.rank
    config = plan.config

    def row(order: str, buy: "BuySuggestion", shares: str, cost: str) -> str:
        return (
            f'<tr><td class="num">{order}</td>{_stock_link(buy.code, buy.name)}'
            f'<td class="num">{shares}</td><td class="num">{cost}</td>'
            f"{_buy_cells(buy, rank)}</tr>"
        )

    rows = [
        row(str(order), item.suggestion, f"{item.shares:,}", f"{item.estimated_cost:,.0f}")
        for order, item in enumerate(plan.buys, start=1)
    ]
    left = [row("候補", buy, "—", "—") for buy in plan.waiting]
    left += [row("—", buy, "一股超過每筆金額", "—") for buy in plan.unaffordable]
    headings = [
        ("順序", True), ("代號", False), ("名稱", False), ("股數", True),
        ("預估金額", True), *_buy_headings("收盤價", rank),
    ]
    if rows:
        table = _suggestion_table(headings, "".join(rows))
    else:
        none = "今天的買入建議都無法配置。" if left else "今天沒有新的買入建議。"
        table = f'<p class="summary">{none}</p>'
    if left:
        table += (
            f"<details><summary>候補與未配置（{len(left)} 檔）</summary>"
            f"{_suggestion_table(headings, ''.join(left))}</details>"
        )
    filter_note = (
        ""
        if suggestions.filter_text is None
        else "買入建議須符合 rules.yaml 的篩選條件 "
        f"<code>{html.escape(suggestions.filter_text)}</code>。"
    )
    excluded = (
        '<p class="summary">不符合篩選條件而排除：'
        + "、".join(f"{html.escape(s.code)} {html.escape(s.name)}" for s in suggestions.filtered_out)
        + "。</p>"
        if suggestions.filtered_out
        else ""
    )
    waiting = f"，另有 {len(plan.waiting)} 檔候補" if plan.waiting else ""
    return (
        f'<details class="group" open><summary>今日買進：{len(plan.buys)} 檔，'
        f"約 {plan.total_cost:,.0f} 元{waiting}</summary>"
        f'<p class="summary">可用資金 {config.cash:,.0f} 元，每筆買進 '
        f"{config.amount_per_buy:,.0f} 元（可買 {config.buy_slots} 筆）。今天出現買入"
        f"訊號的買入建議，依{html.escape(rank.description)}由高到低配置"
        + (
            "（rules.yaml 自訂）；"
            if rank.custom
            else "：回測中波動大的股票較快漲到賣出訊號並獲利，資金能較快回收；"
        )
        + f"資金用完後的列為候補。{filter_note}股數以收盤價加手續費估算，可買零股；"
        "已持有的股票出現買入訊號視為加碼，同樣佔一筆；可用資金不含今天賣出拿回的錢。</p>"
        f"{table}{excluded}</details>"
    )


def today_actions_html(suggestions: "TradeSuggestions") -> str:
    """What the report date's signals ask for: sells, then buys."""
    date = suggestions.report_date
    day = "" if date is None else f"（{date.isoformat()}）"
    return (
        f'<section id="today"><h2>今日操作{day}</h2>'
        '<p class="summary">只列這一天出現的訊號，點選代號可跳到該股票的圖表。'
        "這是依規則計算的結果，不是投資建議。</p>"
        f"{_today_sells_html(suggestions.today_sells)}{_today_buys_html(suggestions)}</section>"
    )


def earlier_signals_html(suggestions: "TradeSuggestions") -> str:
    """Suggestions whose latest signal is older than the report date, folded."""
    from src.suggestions import BUY_MIN_CLOSED_TRADES, BUY_WIN_RATE_THRESHOLD

    rank = suggestions.rank
    sells, buys = suggestions.earlier_sells, suggestions.earlier_buys

    def since(item: "SellSuggestion") -> str:
        change = item.change_since_percent
        return (
            f'<td class="num">{"—" if item.sessions_since is None else item.sessions_since}</td>'
            f'<td class="num">{"—" if item.latest_close is None else f"{item.latest_close:,.2f}"}</td>'
            f'<td class="num">{"—" if change is None else _percent_html(change)}</td>'
        )

    sell_rows = "".join(
        f"<tr>{_stock_link(item.code, item.name)}"
        f"<td>{item.sell_date.isoformat()}</td>"
        f'<td class="num">{item.sell_price:,.2f}</td>{since(item)}'
        f'<td class="num">{item.average_buy_price:,.2f}</td>'
        f'<td class="num">{_percent_html(item.gross_return_percent)}</td>'
        f'<td class="num">{item.buy_count}</td>'
        f"<td>{html.escape(item.strategies or '—')}</td></tr>"
        for item in sells
    )
    sell_table = (
        _suggestion_table(
            [("代號", False), ("名稱", False), ("賣出日", False), ("賣出價", True),
             ("幾個交易日前", True), ("最新收盤", True), ("訊號後漲跌", True),
             ("平均買入價", True), ("毛報酬", True), ("前段買入次數", True), ("判斷策略", False)],
            sell_rows,
        )
        if sells
        else '<p class="summary">沒有先前的賣出訊號。</p>'
    )
    buy_rows = "".join(
        f"<tr>{_stock_link(item.code, item.name)}<td>{item.signal_date.isoformat()}</td>"
        f"{_buy_cells(item, rank)}</tr>"
        for item in buys
    )
    buy_table = (
        _suggestion_table(
            [("代號", False), ("名稱", False), ("最近買入日", False),
             *_buy_headings("訊號日收盤價", rank)],
            buy_rows,
        )
        if buys
        else '<p class="summary">沒有先前的買入建議。</p>'
    )
    return (
        '<section id="suggestions"><h2>先前的訊號</h2>'
        '<p class="summary">今天沒有新訊號，但最近一次訊號仍是賣出或買入的股票；點選標題展開。</p>'
        f'<details class="group"><summary>先前的賣出訊號（{len(sells)} 檔）</summary>'
        '<p class="summary">之前出現賣出訊號、之後還沒有新的買入訊號。「訊號後漲跌」是最新收盤價'
        "相對賣出價的變化，毛報酬則以賣出訊號當天的收盤價計算。</p>"
        f"{sell_table}</details>"
        f'<details class="group"><summary>先前的買入建議（{len(buys)} 檔）</summary>'
        f'<p class="summary">最近連續買入、已平倉 ≥ {BUY_MIN_CLOSED_TRADES} 筆且勝率 &gt; '
        f"{BUY_WIN_RATE_THRESHOLD:.1f}%，但最近一次買入訊號不在今天；由近到遠排序。</p>"
        f"{buy_table}</details></section>"
    )


def suggestion_tracking_html(tracking: "SuggestionTracking") -> str:
    """How earlier days' suggestions moved: totals per horizon, then by day."""
    from src.suggestion_history import BUY

    intro = (
        '<section id="suggestion-tracking"><h2>過去建議追蹤</h2>'
        '<p class="summary">以建議當天的收盤價為起點，看之後幾個交易日的漲跌：'
        "買入建議上漲、賣出建議下跌算判斷正確；同一檔股票連續多天被建議會各算一次。</p>"
    )
    if not tracking.recorded_days:
        return (
            f"{intro}<p class=\"summary\">從這次分析開始記錄每天的買賣建議，"
            "累積幾個交易日後會在這裡顯示結果。</p></section>"
        )

    def percent(value: float | None) -> str:
        return '<td class="num">—</td>' if value is None else (
            f'<td class="num">{_percent_html(value)}</td>'
        )

    def share(part: int, whole: int) -> str:
        if not whole:
            return '<td class="num">—</td>'
        return f'<td class="num">{part / whole * 100:.1f}%（{part}/{whole}）</td>'

    totals = "".join(
        f"<tr><td>{'買入' if stats.side == BUY else '賣出'}</td>"
        f'<td class="num">{stats.sessions} 日</td>'
        f'<td class="num">{stats.samples}</td>'
        f"{percent(stats.average_return)}{share(stats.favorable, stats.samples)}"
        # Only buys have target prices.
        + (share(stats.target_hits, stats.target_samples) if stats.side == BUY else percent(None))
        + "</tr>"
        for stats in tracking.horizons
    )
    horizons = sorted({stats.sessions for stats in tracking.horizons})

    def day_heads(side: str) -> str:
        return "".join(f'<th class="num">{side} {h} 日後</th>' for h in horizons)

    day_rows = "".join(
        f"<tr><td>{day.report_date.isoformat()}</td>"
        f'<td class="num">{day.buys}</td>'
        + "".join(percent(day.buy_returns.get(h)) for h in horizons)
        + f'<td class="num">{day.sells}</td>'
        + "".join(percent(day.sell_returns.get(h)) for h in horizons)
        + "</tr>"
        for day in tracking.days
    )
    pending = (
        ""
        if any(stats.samples for stats in tracking.horizons)
        else f'<p class="summary">已記錄 {tracking.recorded_days} 天的建議，'
        "還沒有一天累積到足夠的後續交易日。</p>"
    )
    return (
        f"{intro}{pending}"
        '<div class="scroll"><table class="signals"><thead><tr><th>建議</th>'
        '<th class="num">期間</th><th class="num">樣本數</th><th class="num">平均報酬</th>'
        '<th class="num">判斷正確</th><th class="num">達到目標價</th></tr></thead>'
        f"<tbody>{totals}</tbody></table></div>"
        f"<details><summary>各日建議的平均報酬（最近 {len(tracking.days)} 天，"
        f"共記錄 {tracking.recorded_days} 天）</summary>"
        '<div class="scroll"><table class="signals"><thead><tr><th>建議日</th>'
        f'<th class="num">買入檔數</th>{day_heads("買入")}'
        f'<th class="num">賣出檔數</th>{day_heads("賣出")}'
        f"</tr></thead><tbody>{day_rows}</tbody></table></div></details></section>"
    )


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


def _win_rate_text(closed: int, wins: int) -> str:
    return f"{wins / closed * 100:.1f}%（{wins}/{closed}）" if closed else "—"


def _stock_performance_html(trades: list[TradeSummary]) -> str:
    """Per-stock compounded net return and win rate, with the trades in a
    collapsed table."""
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
        f"<details><summary>交易明細（{len(trades)} 筆）</summary>"
        '<table class="signals"><thead><tr><th>首次進場日</th>'
        '<th class="num">BUY 次數</th>'
        '<th class="num">平均進場價</th><th>出場／標記日</th>'
        '<th class="num">出場價</th><th>狀態</th>'
        '<th class="num">持有交易日</th><th class="num">毛報酬</th>'
        '<th class="num">淨報酬</th></tr></thead>'
        f"<tbody>{rows}</tbody></table></details>"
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
    exit_note = (
        f"<li><strong>出場條件 <code>{html.escape(backtest.exit_rule)}</code></strong>"
        "（rules.yaml 的 exit）：持有部位時，每個交易日收盤（買入訊號當天除外）檢查這個條件，"
        "成立才全數賣出，成交方式與 SELL 相同；不成立時 SELL 訊號也不賣。</li>"
        if backtest.exit_rule
        else ""
    )
    return f"{fills}{exit_note}<li>持倉中的部位以最新收盤價計算未實現報酬。</li>{slippage}"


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
