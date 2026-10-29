"""Signal summaries and HTML charts built from analysis results."""

import datetime
import html
import logging
import math
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from src.constants import SHEET_ANALYZE_RESULT
from src.data_processor import DateCalculator, normalize_stock_code
from src.models import TradeSignal, TradeSummary

logger = logging.getLogger(__name__)


def generate_signal_html_report(
    analyze_results: pd.DataFrame,
    output_file: str | Path,
) -> Path:
    """Write a dependency-free HTML report with close-price signal markers."""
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
    pages: list[str] = []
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
        strategy_rows = stock_rows.loc[
            ~stock_rows["Description"].isin(["Evaluation", "Close"])
        ]
        prices: list[tuple[datetime.date, float]] = []
        markers: list[tuple[datetime.date, float, str, list[str]]] = []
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
                        )
                    )
        if not markers:
            continue
        if not prices:
            raise ValueError(f"股票 {code} 有買賣訊號，但沒有可繪製的收盤價。")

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
        for event_date, price, signal, strategies in markers:
            x, y = point(date_positions[event_date], price)
            color = "#16803c" if signal == "buy" else "#c0392b"
            label = "BUY" if signal == "buy" else "SELL"
            strategy_text = html.escape("、".join(strategies) or "—")
            # <title> gives each marker a native hover tooltip.
            signal_markers.append(
                f'<g class="signal-marker"><title>{event_date.isoformat()} '
                f"{label}｜收盤 {format_price(price)}｜策略：{strategy_text}"
                "</title>"
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6" '
                f'fill="{color}" stroke="white" stroke-width="2"/>'
                f'<text x="{x:.1f}" y="{y - 12:.1f}" text-anchor="middle" '
                f'fill="{color}" font-size="11" font-weight="bold">{label}</text>'
                "</g>"
            )
            signal_rows.append(
                f'<tr><td>{event_date.isoformat()}</td>'
                f'<td class="{signal}">{label}</td>'
                f'<td class="num">{format_price(price)}</td>'
                f"<td>{strategy_text}</td></tr>"
            )
        title = html.escape(
            f"{normalize_stock_code(code) or code} | {name}", quote=True
        )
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
            '<th class="num">收盤價</th><th>判斷策略</th></tr></thead>'
            f'<tbody>{"".join(signal_rows)}</tbody></table></section>'
        )

    content = "".join(pages) or "<p>此分析結果沒有買入或賣出訊號。</p>"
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
        "</style></head><body><h1>買賣訊號圖表</h1>"
        "<p>綠色 BUY 與紅色 SELL 標記代表訊號發生日收盤價；"
        "將滑鼠移到標記上，或查看圖表下方明細，可看到判斷出該訊號的策略。</p>"
        f"{content}</body></html>"
    )
    path = Path(output_file)
    path.write_text(document, encoding="utf-8")
    return path


def _strategies_voting(
    strategy_rows: pd.DataFrame,
    column: str,
    signal: str,
) -> list[str]:
    """Return the strategies whose own vote on ``column`` matches ``signal``."""
    return [
        str(row["Description"])
        for _, row in strategy_rows.iterrows()
        if str(row[column]).strip().lower() == signal
    ]


@dataclass(frozen=True)
class _StockRows:
    """One stock's Evaluation and Close rows from an analysis report."""

    code: object
    name: object
    evaluation: pd.Series
    close: pd.Series


def _signal_label(value: object) -> str:
    """Return ``BUY``/``SELL`` (or another upper-cased label) for a cell."""
    return str(value).strip().upper()


def _read_analyze_report(
    analyze_data_file: str | Path,
    purpose: str,
) -> tuple[list[tuple[datetime.date, str]], list[_StockRows]]:
    """Load sorted date columns and per-stock rows from an analysis workbook."""
    report = pd.read_excel(analyze_data_file, sheet_name=SHEET_ANALYZE_RESULT)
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
        stocks.append(_StockRows(code, name, evaluations.iloc[0], closes.iloc[0]))
    return date_columns, stocks


def _weekday_prices(
    close: pd.Series,
    date_columns: list[tuple[datetime.date, str]],
) -> dict[str, float]:
    """Return each weekday column's finite, positive close price."""
    prices: dict[str, float] = {}
    for event_date, column in date_columns:
        price = pd.to_numeric(close[column], errors="coerce")
        if (
            event_date.weekday() < 5
            and pd.notna(price)
            and math.isfinite(float(price))
            and float(price) > 0
        ):
            prices[column] = float(price)
    return prices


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

    Holding sessions count valid close-price observations inclusively from entry
    through exit or mark date. Returns are gross and exclude fees and taxes.
    """
    date_columns, stocks = _read_analyze_report(analyze_data_file, "配對交易")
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
        latest_date = trading_dates[-1]
        latest_price = next(
            prices[column]
            for event_date, column in date_columns
            if event_date == latest_date
        )

        open_position: tuple[datetime.date, float] | None = None
        for event_date, column in date_columns:
            signal = _signal_label(stock.evaluation[column])
            if signal not in {"BUY", "SELL"}:
                continue
            price = _require_signal_price(
                stock.code, event_date, signal, prices, column
            )
            if signal == "BUY":
                if open_position is None:
                    open_position = (event_date, price)
                continue
            if open_position is None:
                logger.warning(
                    "Ignoring unmatched SELL signal for stock %s on %s",
                    code,
                    event_date,
                )
                continue
            summaries.append(
                _trade_summary(
                    code, stock.name, trading_dates,
                    open_position, (event_date, price), "已平倉",
                )
            )
            open_position = None

        if open_position is not None:
            summaries.append(
                _trade_summary(
                    code, stock.name, trading_dates,
                    open_position, (latest_date, latest_price), "持倉中",
                )
            )

    return summaries


def _trade_summary(
    code: str,
    name: object,
    trading_dates: list[datetime.date],
    entry: tuple[datetime.date, float],
    end: tuple[datetime.date, float],
    status: str,
) -> TradeSummary:
    """Summarize a long trade; sessions count trading dates inclusively."""
    (entry_date, entry_price), (end_date, end_price) = entry, end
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
    )


def summarize_analyze_signals(
    analyze_data_file: str | Path,
) -> list[TradeSignal]:
    """Return each stock's latest consecutive run of BUY or SELL signals.

    ``change_percent`` compares each signal close with the latest valid close,
    relative to that latest close: ``(latest - signal) / latest * 100``.
    """
    date_columns, stocks = _read_analyze_report(analyze_data_file, "整理訊號")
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
            stock_signals.append(
                TradeSignal(
                    code=normalize_stock_code(stock.code) or str(stock.code),
                    name=str(stock.name),
                    signal=signal,
                    signal_date=event_date.isoformat(),
                    close_price=price,
                    change_percent=(latest_close - price) / latest_close * 100,
                )
            )

        if stock_signals:
            latest_signal = stock_signals[-1].signal
            for trade_signal in reversed(stock_signals):
                if trade_signal.signal != latest_signal:
                    break
                signals.append(trade_signal)

    return signals
