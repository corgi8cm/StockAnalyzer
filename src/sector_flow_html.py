"""The industry fund-flow bubble chart of the HTML signal report.

One bubble per industry: across is its price change, up is the share of
market turnover it gained against the baseline (see ``src.sector_flow``) and
the area is its turnover. Each period is a tab; switching uses only CSS, so
the report stays script-free.
"""

from __future__ import annotations

import html
import math
from collections.abc import Sequence

from src.sector_flow import SectorFlow, SectorFlowReport

WIDTH, HEIGHT = 800, 470
LEFT, RIGHT, TOP, BOTTOM = 70, 780, 20, 420
MIN_RADIUS, MAX_RADIUS = 5.0, 42.0
# Only these industries are named on the chart, so labels do not pile up
# where small bubbles cluster; every bubble still has a tooltip.
LABELLED_LARGEST, LABELLED_FLOWS = 8, 3
GAIN, LOSS, FLAT = "#c0392b", "#16803c", "#8a94a6"
# A white outline keeps tick labels readable over bubbles.
TICK_STYLE = 'fill="#586174" stroke="#fff" stroke-width="3" paint-order="stroke" font-size="11"'

SECTOR_FLOW_CSS = (
    ".flow-tabs input{position:absolute;opacity:0}"
    ".flow-tabs label{display:inline-block;padding:4px 14px;margin-right:6px;"
    "border:1px solid #ccd2da;border-radius:14px;cursor:pointer;font-size:14px}"
    ".flow-panel{display:none}"
    ".flow-bubble{cursor:help}"
    ".flow-note{font-size:13px;color:#586174;margin:6px 0}"
)


def _axis_limit(values: Sequence[float], minimum: float) -> float:
    """A symmetric axis bound a little beyond the largest magnitude."""
    largest = max((abs(value) for value in values), default=0.0)
    return max(minimum, largest * 1.15)


def _signed(value: float | None, unit: str, digits: int = 2) -> str:
    return "—" if value is None else f"{value:+.{digits}f}{unit}"


def _color(change: float | None) -> str:
    if change is None or change == 0:
        return FLAT
    return GAIN if change > 0 else LOSS


def _tooltip(flow: SectorFlow) -> str:
    top = "、".join(
        f"{stock.code} {stock.name}（{_signed(stock.change_percent, '%')}）"
        for stock in flow.top_stocks
    )
    return html.escape(
        f"{flow.name}｜{flow.stock_count} 檔｜成交 {flow.amount / 1e8:,.0f} 億"
        f"（比重 {flow.share_percent:.2f}%，前期 {flow.baseline_share_percent:.2f}%）"
        f"｜資金流向 {_signed(flow.flow_points, ' 百分點')}"
        f"｜漲跌 {_signed(flow.change_percent, '%')}"
        f"｜成交金額前三名：{top}"
    )


def labelled_categories(flows: Sequence[SectorFlow]) -> set[str]:
    """The largest industries plus the biggest inflows and outflows."""
    by_amount = sorted(flows, key=lambda flow: flow.amount, reverse=True)
    by_flow = sorted(flows, key=lambda flow: flow.flow_points)
    chosen = [
        *by_amount[:LABELLED_LARGEST],
        *(flow for flow in by_flow[-LABELLED_FLOWS:] if flow.flow_points > 0),
        *(flow for flow in by_flow[:LABELLED_FLOWS] if flow.flow_points < 0),
    ]
    return {flow.category for flow in chosen}


def _chart(report: SectorFlowReport) -> str:
    flows = report.flows
    labelled = labelled_categories(flows)
    x_limit = _axis_limit([flow.change_percent or 0.0 for flow in flows], 1.0)
    y_limit = _axis_limit([flow.flow_points for flow in flows], 0.5)
    largest = max(flow.amount for flow in flows)

    def x_of(change: float) -> float:
        return LEFT + (change + x_limit) / (2 * x_limit) * (RIGHT - LEFT)

    def y_of(points: float) -> float:
        return BOTTOM - (points + y_limit) / (2 * y_limit) * (BOTTOM - TOP)

    x0, y0 = x_of(0), y_of(0)
    parts = [
        f'<rect x="{LEFT}" y="{TOP}" width="{RIGHT - LEFT}" height="{BOTTOM - TOP}" '
        'fill="#fbfcfd" stroke="#dce1e8"/>',
        f'<line x1="{x0:.1f}" y1="{TOP}" x2="{x0:.1f}" y2="{BOTTOM}" stroke="#aab3c0" '
        'stroke-dasharray="4 4"/>',
        f'<line x1="{LEFT}" y1="{y0:.1f}" x2="{RIGHT}" y2="{y0:.1f}" stroke="#aab3c0" '
        'stroke-dasharray="4 4"/>',
    ]
    for text, x, y, anchor in (
        ("資金流入・上漲", RIGHT - 8, TOP + 16, "end"),
        ("資金流入・下跌", LEFT + 8, TOP + 16, "start"),
        ("資金流出・上漲", RIGHT - 8, BOTTOM - 8, "end"),
        ("資金流出・下跌", LEFT + 8, BOTTOM - 8, "start"),
    ):
        parts.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" fill="#9aa3b1" '
            f'font-size="12">{text}</text>'
        )
    # Largest first, so smaller bubbles stay visible on top.
    for flow in sorted(flows, key=lambda flow: flow.amount, reverse=True):
        radius = MIN_RADIUS + (MAX_RADIUS - MIN_RADIUS) * math.sqrt(flow.amount / largest)
        cx = x_of(flow.change_percent or 0.0)
        cy = y_of(flow.flow_points)
        color = _color(flow.change_percent)
        name = html.escape(flow.name)
        if flow.category not in labelled:
            label = ""
        elif radius >= 22:
            label = (
                f'<text x="{cx:.1f}" y="{cy + 4:.1f}" text-anchor="middle" fill="#fff" '
                f'font-size="12" font-weight="bold">{name}</text>'
            )
        else:
            label = (
                f'<text x="{cx:.1f}" y="{cy - radius - 3:.1f}" text-anchor="middle" '
                f'fill="#3b4352" font-size="11">{name}</text>'
            )
        parts.append(
            f'<g class="flow-bubble"><title>{_tooltip(flow)}</title>'
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{radius:.1f}" fill="{color}" '
            f'fill-opacity="0.55" stroke="{color}" stroke-width="1.5"/>{label}</g>'
        )
    # Axis labels go on top of the bubbles, which may reach past the plot.
    for fraction in (-1, -0.5, 0.5, 1):
        change, points = fraction * x_limit, fraction * y_limit
        parts.append(
            f'<text x="{x_of(change):.1f}" y="{BOTTOM + 16}" text-anchor="middle" '
            f"{TICK_STYLE}>{change:+.1f}%</text>"
            f'<text x="{LEFT - 6}" y="{y_of(points) + 4:.1f}" text-anchor="end" '
            f"{TICK_STYLE}>{points:+.1f}</text>"
        )
    parts.append(
        f'<text x="{(LEFT + RIGHT) / 2}" y="{HEIGHT - 12}" text-anchor="middle" '
        'fill="#586174" font-size="12">產業漲跌幅（依成交金額加權）</text>'
        f'<text x="16" y="{(TOP + BOTTOM) / 2}" text-anchor="middle" fill="#586174" '
        f'font-size="12" transform="rotate(-90 16 {(TOP + BOTTOM) / 2})">'
        "資金流向（成交比重變化，百分點）</text>"
    )
    return (
        f'<svg viewBox="0 0 {WIDTH} {HEIGHT}" role="img" '
        f'aria-label="{report.sessions} 日產業資金流向泡泡圖">{"".join(parts)}</svg>'
    )


def _table(report: SectorFlowReport) -> str:
    rows = "".join(
        f"<tr><td>{html.escape(flow.name)}</td>"
        f'<td class="num">{flow.amount / 1e8:,.0f}</td>'
        f'<td class="num">{flow.share_percent:.2f}%</td>'
        f'<td class="num {"gain" if flow.flow_points > 0 else "loss"}">'
        f"{_signed(flow.flow_points, '')}</td>"
        f'<td class="num">{_signed(flow.change_percent, "%")}</td>'
        f"<td>{html.escape('、'.join(stock.name for stock in flow.top_stocks))}</td></tr>"
        for flow in sorted(report.flows, key=lambda flow: flow.flow_points, reverse=True)
    )
    return (
        "<details><summary>各產業明細（依資金流向排序）</summary>"
        '<table class="signals"><thead><tr><th>產業</th><th class="num">成交金額(億)</th>'
        '<th class="num">成交比重</th><th class="num">資金流向(百分點)</th>'
        '<th class="num">漲跌幅</th><th>成交金額前三名</th></tr></thead>'
        f"<tbody>{rows}</tbody></table></details>"
    )


def sector_flow_html(reports: Sequence[SectorFlowReport] | None) -> str:
    """The fund-flow section with one tab per period; empty without reports."""
    reports = [report for report in reports or () if report.flows]
    if not reports:
        return ""
    tab_rules = "".join(
        f"#flow-{report.sessions}:checked~label[for=flow-{report.sessions}]"
        "{background:#202733;color:#fff;border-color:#202733}"
        f"#flow-{report.sessions}:checked~.flow-{report.sessions}{{display:block}}"
        for report in reports
    )
    inputs = "".join(
        f'<input type="radio" name="flow-period" id="flow-{report.sessions}"'
        f'{" checked" if index == 0 else ""}>'
        f'<label for="flow-{report.sessions}">{report.sessions} 日</label>'
        for index, report in enumerate(reports)
    )
    panels = "".join(
        f'<div class="flow-panel flow-{report.sessions}">'
        f'<p class="flow-note">{report.start_date.isoformat()}～{report.end_date.isoformat()}'
        f"（{report.sessions} 個交易日）全市場成交 {report.market_amount / 1e8:,.0f} 億；"
        f"資金流向＝產業成交比重減去前 {report.baseline_sessions} 個交易日的比重。"
        "泡泡大小代表成交金額，滑鼠移到泡泡上可看明細。</p>"
        f"{_chart(report)}{_table(report)}</div>"
        for report in reports
    )
    return (
        f"<style>{tab_rules}</style>"
        "<section><h2>產業資金流向</h2>"
        f'<div class="flow-tabs">{inputs}{panels}</div>'
        '<p class="flow-note">成交金額以收盤價×成交量估算；不含 ETF 與未知產業的股票。'
        "紅色為上漲、綠色為下跌。</p></section>"
    )
