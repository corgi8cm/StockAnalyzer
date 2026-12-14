import datetime
from pathlib import Path

import pandas as pd
import pytest

from src import suggestions
from src.trade_report import StockAnalysis, stock_analyses_from_report

D = datetime.date


def _analysis(signals: list[str], closes: list[float], code: str = "2330",
              strategies: list[str] | None = None) -> StockAnalysis:
    """Build one stock from daily Evaluation values starting 2026-09-01."""
    dates = [(D(2026, 9, 1) + datetime.timedelta(days=offset)) for offset in range(len(signals))]
    columns = [day.strftime("%Y%m%d") for day in dates]
    rows = [
        [code, f"Stock{code}", "Evaluation", *signals],
        [None, None, "Close", *closes],
    ]
    if strategies is not None:
        rows.append([None, None, "MACD Short Swing", *strategies])
    report = pd.DataFrame(rows, columns=["Code", "Name", "Description", *columns])
    (analysis,) = stock_analyses_from_report(report, "測試", strict=False)
    return analysis


def _wins_then_buy(wins: int, losses: int) -> StockAnalysis:
    """Closed trades (BUY 100 -> SELL 110 win / SELL 90 loss), then a BUY run."""
    signals: list[str] = []
    closes: list[float] = []
    for result in ["win"] * wins + ["loss"] * losses:
        signals += ["buy", "sell"]
        closes += [100, 110 if result == "win" else 90]
    signals += ["buy", "--", "buy"]
    closes += [100, 101, 102]
    return _analysis(_weekdays(signals), _weekdays(closes))


def _weekdays(values: list) -> list:
    """Spread ``values`` over weekdays, filling weekends with HOLD/NaN."""
    spread: list = []
    day = D(2026, 9, 1)
    remaining = list(values)
    while remaining:
        if day.weekday() < 5:
            spread.append(remaining.pop(0))
        else:
            spread.append("--" if isinstance(values[0], str) else None)
        day += datetime.timedelta(days=1)
    return spread


# --- Buy suggestions ------------------------------------------------------------

def test_buy_suggestion_for_latest_buy_run_with_high_win_rate() -> None:
    suggestion = suggestions.buy_suggestion(_wins_then_buy(wins=2, losses=1), min_closed_trades=1)

    assert suggestion is not None
    assert (suggestion.wins, suggestion.closed_trades) == (2, 3)
    assert suggestion.win_rate == pytest.approx(200 / 3)
    assert suggestion.buy_count == 2
    assert suggestion.close_price == 102
    assert suggestion.signal_date.weekday() < 5


@pytest.mark.parametrize(
    ("wins", "losses", "expected"),
    [(3, 2, False), (2, 1, True), (1, 0, True), (0, 1, False), (0, 0, False)],
    ids=["exactly-60-excluded", "66.7", "100", "0", "no-closed-trades"],
)
def test_buy_suggestion_requires_win_rate_above_60(wins: int, losses: int, expected: bool) -> None:
    suggestion = suggestions.buy_suggestion(_wins_then_buy(wins, losses), min_closed_trades=1)

    assert (suggestion is not None) is expected


@pytest.mark.parametrize(
    ("wins", "expected"),
    [(7, False), (8, True)],
    ids=["7-of-7-too-few", "8-of-8"],
)
def test_buy_suggestion_requires_minimum_closed_trades(wins: int, expected: bool) -> None:
    assert suggestions.BUY_MIN_CLOSED_TRADES == 8
    suggestion = suggestions.buy_suggestion(_wins_then_buy(wins, losses=0))

    assert (suggestion is not None) is expected


def test_buy_win_rate_is_judged_by_net_return() -> None:
    # BUY 100 -> SELL 100.3 is +0.3% gross but a loss after ~0.585% costs.
    analysis = _analysis(_weekdays(["buy", "sell", "buy"]), _weekdays([100, 100.3, 100]))

    assert suggestions.buy_suggestion(analysis) is None


def test_buy_suggestion_ignores_stock_whose_latest_run_is_sell() -> None:
    analysis = _analysis(_weekdays(["buy", "sell"]), _weekdays([100, 110]))

    assert suggestions.buy_suggestion(analysis) is None


def test_buy_suggestion_reports_latest_signal_strategies() -> None:
    signals = _weekdays(["buy", "sell", "buy"])
    analysis = _analysis(
        signals, _weekdays([100, 110, 105]),
        strategies=signals,  # the tracker votes exactly like the evaluation
    )

    suggestion = suggestions.buy_suggestion(analysis, min_closed_trades=1)

    assert suggestion is not None and suggestion.strategies == "MACD Short Swing"


# --- Sell suggestions -----------------------------------------------------------

def test_sell_suggestion_uses_average_of_latest_buy_run_and_latest_sell() -> None:
    analysis = _analysis(
        _weekdays(["buy", "--", "buy", "sell", "sell"]),
        _weekdays([100, 999, 110, 120, 130]),
    )

    suggestion = suggestions.sell_suggestion(analysis)

    assert suggestion is not None
    assert suggestion.average_buy_price == pytest.approx(105)
    assert suggestion.sell_price == 130
    assert suggestion.gross_return_percent == pytest.approx((130 / 105 - 1) * 100)
    assert suggestion.buy_count == 2
    assert (suggestion.buy_start_date, suggestion.buy_end_date) == (D(2026, 9, 1), D(2026, 9, 3))
    assert suggestion.sell_date == D(2026, 9, 7)


def test_sell_suggestion_only_averages_the_most_recent_buy_run() -> None:
    analysis = _analysis(
        _weekdays(["buy", "sell", "buy", "buy", "sell"]),
        _weekdays([50, 60, 100, 110, 120]),
    )

    suggestion = suggestions.sell_suggestion(analysis)

    assert suggestion is not None
    assert suggestion.average_buy_price == pytest.approx(105)


@pytest.mark.parametrize(
    ("sell_price", "expected"),
    [(105.01, True), (105.0, False), (104.0, False)],
    ids=["gain", "break-even-excluded", "loss"],
)
def test_sell_suggestion_requires_positive_gross_return(sell_price: float, expected: bool) -> None:
    analysis = _analysis(_weekdays(["buy", "buy", "sell"]), _weekdays([100, 110, sell_price]))

    assert (suggestions.sell_suggestion(analysis) is not None) is expected


@pytest.mark.parametrize(
    ("signals", "closes"),
    [
        (["sell", "sell"], [100, 110]),          # no BUY run before
        (["buy", "sell", "buy"], [100, 110, 120]),  # latest run is BUY
        (["--", "--"], [100, 110]),              # no signals
    ],
    ids=["sell-without-buy", "latest-buy", "no-signals"],
)
def test_sell_suggestion_excluded_cases(signals: list[str], closes: list[float]) -> None:
    assert suggestions.sell_suggestion(_analysis(_weekdays(signals), _weekdays(closes))) is None


def test_sell_suggestion_tells_how_the_price_moved_since() -> None:
    signals, closes = ["buy", "sell", "--", "--"], [100, 110, 108, 104.5]
    fresh = suggestions.sell_suggestion(_analysis(_weekdays(signals[:2]), _weekdays(closes[:2])))
    old = suggestions.sell_suggestion(_analysis(_weekdays(signals), _weekdays(closes)))

    assert fresh is not None and old is not None
    assert (fresh.sessions_since, fresh.change_since_percent) == (0, None)
    assert (old.sessions_since, old.latest_close) == (2, 104.5)
    assert old.change_since_percent == pytest.approx(-5.0)
    # The return is still the SELL day's.
    assert old.gross_return_percent == pytest.approx(10.0)


# --- Workbook end to end ------------------------------------------------------------

def test_build_trade_suggestions_filters_and_sorts_newest_first(tmp_path: Path) -> None:
    stocks = {
        # code: (signals, closes)
        "1101": (["buy", "sell", "buy", "sell", "buy"], [100, 110, 100, 120, 100]),   # 2/2 buy
        "1102": (["buy", "sell", "buy", "sell", "buy", "sell", "buy"],
                 [100, 110, 100, 110, 100, 90, 100]),                                  # 2/3 buy
        "1103": (["buy", "sell", "buy"], [100, 90, 100]),                              # 0/1 no
        "1104": (["buy", "sell", "buy", "sell", "buy"], [100, 105, 100, 105, 100]),   # 2/2, less return
        "2330": (["buy", "buy", "sell"], [100, 110, 115.5]),                            # +10% sell
        "2317": (["buy", "sell"], [100, 130]),                                          # +30% sell
        "2603": (["buy", "sell"], [100, 120]),                                          # +20% sell
        "2412": (["buy", "sell"], [100, 95]),                                           # loss no
    }
    width = max(len(signals) for signals, _ in stocks.values())
    dates = [(D(2026, 9, 1) + datetime.timedelta(days=d)).strftime("%Y%m%d") for d in range(20)]
    rows = []
    for code, (signals, closes) in stocks.items():
        padded_signals = _weekdays(signals + ["--"] * (width - len(signals)))
        padded_closes = _weekdays(closes + [closes[-1]] * (width - len(closes)))
        rows.append([code, f"Stock{code}", "Evaluation", *padded_signals])
        rows.append([None, None, "Close", *padded_closes])
    columns = dates[: len(rows[0]) - 3]
    workbook = tmp_path / "analyze_result.xlsx"
    pd.DataFrame(rows, columns=["Code", "Name", "Description", *columns]).to_excel(
        workbook, sheet_name="Analyze Result", index=False
    )

    result = suggestions.build_trade_suggestions(workbook, min_closed_trades=1)

    # Newest signal date first; on the same date, buys by volatility (none
    # here, so the order is kept) and sells by gross return.
    assert [buy.code for buy in result.buys] == ["1102", "1101", "1104"]
    assert [buy.signal_date for buy in result.buys] == sorted(
        (buy.signal_date for buy in result.buys), reverse=True
    )
    assert [sell.code for sell in result.sells] == ["2330", "2317", "2603"]
    assert result.sells[0].gross_return_percent == pytest.approx(10.0)
    # With the default minimum, two or three closed trades are too few.
    assert suggestions.build_trade_suggestions(workbook).buys == []


# --- Target prices ----------------------------------------------------------------

def _with_targets(signals: list[str], closes: list[float], targets: list[float | None]) -> StockAnalysis:
    dates = [(D(2026, 9, 1) + datetime.timedelta(days=offset)) for offset in range(len(signals))]
    report = pd.DataFrame(
        [
            ["2330", "TSMC", "Evaluation", *signals],
            [None, None, "Close", *closes],
            [None, None, "Target Price", *targets],
        ],
        columns=["Code", "Name", "Description", *(day.strftime("%Y%m%d") for day in dates)],
    )
    (analysis,) = stock_analyses_from_report(report, "測試", strict=False)
    return analysis


def test_buy_suggestion_has_latest_buy_target_price_and_upside() -> None:
    analysis = _with_targets(
        ["buy", "sell", "buy", "buy"], [100, 110, 100, 100], [105, 0, 108, 110]
    )

    suggestion = suggestions.buy_suggestion(analysis, min_closed_trades=1)

    assert suggestion is not None
    assert suggestion.target_price == 110
    assert suggestion.target_upside_percent == pytest.approx(10.0)


def test_sell_suggestion_has_target_price_of_last_buy_before_the_sell() -> None:
    analysis = _with_targets(["buy", "buy", "sell"], [100, 100, 110], [105, 107, None])

    suggestion = suggestions.sell_suggestion(analysis)

    assert suggestion is not None
    assert suggestion.target_price == 107


def test_suggestions_without_target_prices_have_none() -> None:
    suggestion = suggestions.buy_suggestion(_wins_then_buy(wins=2, losses=1), min_closed_trades=1)

    assert suggestion is not None
    assert suggestion.target_price is None
    assert suggestion.target_upside_percent is None
