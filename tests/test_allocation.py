import datetime
import math
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest

from src import allocation, daily_report, signal_report, suggestions
from src.allocation import AllocationPlan, plan_allocation, recent_volatility
from src.backtest import BROKER_FEE_RATE
from src.models import AllocationConfig, AnalysisConfig
from src.rules import NUM, BuyRuleResults, BuySuggestionRules, buy_rule_sheets, compile_formula
from src.suggestions import BuySuggestion, TradeSuggestions

D = datetime.date
TODAY = D(2026, 11, 6)


def _buy(code: str, close: float, volatility: float | None, day: datetime.date = TODAY) -> BuySuggestion:
    return BuySuggestion(
        code, f"Stock{code}", day, close, 1, 90.0, 10, 9, 50.0, "Drawdown Refill",
        volatility=volatility,
    )


# --- Volatility ---------------------------------------------------------------------


def test_recent_volatility_is_the_sample_deviation_of_20_log_returns() -> None:
    closes = [90.0, *(100.0 * (1.02 if day % 2 else 1.0) for day in range(21))]
    returns = [math.log(b / a) for a, b in zip(closes[-21:], closes[-20:])]
    mean = sum(returns) / 20
    expected = math.sqrt(sum((r - mean) ** 2 for r in returns) / 19) * 100

    assert recent_volatility(closes) == pytest.approx(expected)
    assert recent_volatility([100.0] * 21) == 0


@pytest.mark.parametrize("closes", [[100.0] * 20, [100.0] * 20 + [math.nan], [100.0] * 20 + [0.0]])
def test_recent_volatility_needs_21_valid_closes(closes: list[float]) -> None:
    assert recent_volatility(closes) is None


# --- Settings -----------------------------------------------------------------------


def test_allocation_config_defaults_and_slots() -> None:
    config = AnalysisConfig().allocation

    assert config == AllocationConfig(100_000.0, 10_000.0)
    assert config.buy_slots == 10
    assert AllocationConfig(100_000, 30_000).buy_slots == 3


@pytest.mark.parametrize(
    ("cash", "amount", "message"),
    [
        (0, 1, "可用資金須為正數"),
        (100, -1, "每筆買進金額須為正數"),
        (math.inf, 1, "可用資金須為正數"),
        (100, 200, "不可超過可用資金"),
    ],
)
def test_allocation_config_rejects_invalid_values(cash: float, amount: float, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        AllocationConfig(cash, amount)


def test_allocation_settings_round_trip_through_the_workbook(tmp_path: Path) -> None:
    workbook = tmp_path / "result.xlsx"
    pd.DataFrame({"a": [1]}).to_excel(workbook, sheet_name="Analyze Result", index=False)
    assert allocation.read_allocation_config(workbook) == AllocationConfig()

    with pd.ExcelWriter(workbook, mode="a") as writer:
        allocation.allocation_settings_sheet(AllocationConfig(300_000, 30_000)).to_excel(
            writer, sheet_name="資金配置設定", index=False
        )

    assert allocation.read_allocation_config(workbook) == AllocationConfig(300_000, 30_000)


# --- Plan ---------------------------------------------------------------------------


def test_plan_allocation_buys_todays_suggestions_in_order_until_the_cash_runs_out() -> None:
    ranked = [
        _buy("1111", 100.0, 4.0),
        _buy("2222", 40_000.0, 3.5),  # one share costs more than a buy
        _buy("3333", 33.3, 3.0, day=D(2026, 11, 5)),  # signalled yesterday
        _buy("4444", 250.0, 2.0),
        _buy("5555", 10.0, 1.0),
    ]

    plan = plan_allocation(ranked, TODAY, AllocationConfig(60_000, 25_000))

    assert [(item.suggestion.code, item.shares) for item in plan.buys] == [
        ("1111", math.floor(25_000 / (100 * (1 + BROKER_FEE_RATE)))),
        ("4444", math.floor(25_000 / (250 * (1 + BROKER_FEE_RATE)))),
    ]
    assert plan.buys[0].estimated_cost == pytest.approx(249 * 100 * (1 + BROKER_FEE_RATE))
    assert plan.total_cost == pytest.approx(sum(item.estimated_cost for item in plan.buys))
    assert [s.code for s in plan.waiting] == ["5555"]
    assert [s.code for s in plan.unaffordable] == ["2222"]


def test_plan_allocation_without_a_report_date_buys_nothing() -> None:
    plan = plan_allocation([_buy("1111", 100.0, 4.0)], None, AllocationConfig())

    assert plan.buys == [] and plan.waiting == []


def test_rank_buys_puts_newest_signals_first_then_the_most_volatile() -> None:
    ranked = suggestions.rank_buys([
        _buy("1111", 10.0, 1.0),
        _buy("2222", 10.0, None),
        _buy("3333", 10.0, 9.0, day=D(2026, 11, 5)),
        _buy("4444", 10.0, 3.0),
    ])

    assert [s.code for s in ranked] == ["4444", "1111", "2222", "3333"]


def test_build_trade_suggestions_ranks_by_volatility_and_allocates_today(tmp_path: Path) -> None:
    dates = [d.strftime("%Y%m%d") for d in pd.bdate_range("2026-10-01", periods=25)]
    calm = [100.0 + (day % 2) * 2 for day in range(25)]
    wild = [100.0 + (day % 2) * 8 for day in range(25)]
    signals = ["buy", "sell"] * 12 + ["buy"]
    rows = []
    for code, closes in (("1101", calm), ("2330", wild)):
        rows.append([code, f"Stock{code}", "Evaluation", *signals])
        rows.append([None, None, "Close", *closes])
    workbook = tmp_path / "analyze_result.xlsx"
    with pd.ExcelWriter(workbook) as writer:
        pd.DataFrame(rows, columns=["Code", "Name", "Description", *dates]).to_excel(
            writer, sheet_name="Analyze Result", index=False
        )
        allocation.allocation_settings_sheet(AllocationConfig(30_000, 25_000)).to_excel(
            writer, sheet_name="資金配置設定", index=False
        )

    result = suggestions.build_trade_suggestions(workbook)

    assert [buy.code for buy in result.buys] == ["2330", "1101"]
    assert result.buys[0].volatility > result.buys[1].volatility
    assert result.allocation is not None
    assert result.allocation.report_date == D(2026, 11, 4)
    assert [item.suggestion.code for item in result.allocation.buys] == ["2330"]
    assert [s.code for s in result.allocation.waiting] == ["1101"]
    override = suggestions.build_trade_suggestions(
        workbook, allocation=AllocationConfig(100_000, 25_000)
    )
    assert override.allocation is not None and len(override.allocation.buys) == 2


# --- Report and email ---------------------------------------------------------------


def _plan() -> AllocationPlan:
    return plan_allocation(
        [_buy("1111", 100.0, 4.25), _buy("4444", 250.0, 2.0), _buy("5555", 50_000.0, 1.0)],
        TODAY,
        AllocationConfig(30_000, 25_000),
    )


def test_todays_buys_list_shares_then_the_leftovers() -> None:
    section = signal_report.today_actions_html(
        TradeSuggestions([_buy("1111", 100.0, 4.25)], [], _plan())
    )

    assert "<h2>今日操作（2026-11-06）</h2>" in section
    assert "今日買進：1 檔，約 24,935 元，另有 1 檔候補" in section
    assert "可用資金 30,000 元，每筆買進 25,000 元（可買 1 筆）" in section
    assert '<td class="num">249</td><td class="num">24,935</td>' in section
    # Those left over keep their details, below the ones to buy.
    for order, code in (("1", "1111"), ("候補", "4444"), ("—", "5555")):
        assert f'<tr><td class="num">{order}</td><td><a href="#stock-{code}">' in section
    assert "一股超過每筆金額" in section
    assert section.index("stock-1111") < section.index(
        "<details><summary>候補與未配置（2 檔）</summary>"
    ) < section.index("stock-4444")
    assert '<td class="num">4.25%</td>' in section
    assert section.index("今日賣出：0 檔") < section.index("今日買進：")


def test_today_without_any_signal() -> None:
    earlier = _buy("1111", 100.0, 4.25, day=D(2026, 11, 5))
    plan = plan_allocation([earlier], TODAY, AllocationConfig())
    result = TradeSuggestions([earlier], [], plan)

    section = signal_report.today_actions_html(result)
    assert "今天沒有新的賣出建議。" in section and "今天沒有新的買入建議。" in section
    assert "1111" not in section
    assert "先前的買入建議（1 檔）" in signal_report.earlier_signals_html(result)


def test_report_email_starts_with_todays_sells_and_buys() -> None:
    lines = daily_report._suggestion_lines(TradeSuggestions([], [], _plan()))

    assert lines == [
        "【今日賣出】0 檔（有持有才需要處理；依毛報酬由高到低）",
        "  （今天沒有新的賣出建議）",
        "",
        "【今日買進】1 檔，約 24,935 元（可用資金 30,000 元、每筆 25,000 元；依波動度由高到低，可買零股）",
        "  1. 1111 Stock1111｜249 股｜約 24,935 元｜收盤 100｜勝率 90.0%（9/10）",
        "  資金不足、依序候補：4444 Stock4444",
        "  一股就超過每筆金額：5555 Stock5555",
        "",
        "先前的訊號：賣出 0 檔、買入 0 檔，完整清單見附件報告的「先前的訊號」。",
    ]


# --- Custom buy-suggestion rules ----------------------------------------------------


def _rules(filter_text: str | None = "close > 1", rank_text: str | None = "ret") -> BuyRuleResults:
    return BuyRuleResults(
        "動能", filter_text, rank_text, {"1111": True, "4444": False}, {"1111": 2.5, "5555": 0.01234}
    )


def test_apply_buy_rules_filters_and_sets_rank_values() -> None:
    buys = [_buy("1111", 10.0, 1.0), _buy("4444", 10.0, 2.0), _buy("5555", 10.0, 3.0)]

    kept, dropped = suggestions.apply_buy_rules(buys, _rules())
    unfiltered, none_dropped = suggestions.apply_buy_rules(buys, _rules(filter_text=None))

    assert [(s.code, s.rank_value) for s in kept] == [("1111", 2.5)]
    assert [s.code for s in dropped] == ["4444", "5555"]  # 5555 has no filter value
    assert [s.rank_value for s in unfiltered] == [2.5, None, 0.01234] and none_dropped == []
    ranked = suggestions.rank_buys(unfiltered, custom_rank=True)
    assert [s.code for s in ranked] == ["1111", "5555", "4444"]


def test_build_trade_suggestions_applies_the_saved_rules(tmp_path: Path) -> None:
    dates = [d.strftime("%Y%m%d") for d in pd.bdate_range("2026-10-01", periods=25)]
    rows = []
    for code, step in (("1101", 2), ("2330", 8), ("2454", 4)):
        rows.append([code, f"Stock{code}", "Evaluation", *(["buy", "sell"] * 12 + ["buy"])])
        rows.append([None, None, "Close", *(100.0 + (day % 2) * step for day in range(25))])
    values = pd.DataFrame(
        {"code": [1101, 2330, 2454], "name": ["a", "b", "c"], "filter": [True, True, False],
         "rank": [9.0, 1.0, 5.0]}
    )
    buy_rules = BuySuggestionRules(
        compile_formula("close > 1", "f"), compile_formula("ret", "r", NUM), "動能"
    )
    workbook = tmp_path / "analyze_result.xlsx"
    with pd.ExcelWriter(workbook) as writer:
        pd.DataFrame(rows, columns=["Code", "Name", "Description", *dates]).to_excel(
            writer, sheet_name="Analyze Result", index=False
        )
        for name, sheet in buy_rule_sheets(buy_rules, values).items():
            sheet.to_excel(writer, sheet_name=name, index=False)

    result = suggestions.build_trade_suggestions(workbook)

    assert [buy.code for buy in result.buys] == ["1101", "2330"]  # by rank, not volatility
    assert [s.code for s in result.filtered_out] == ["2454"]
    assert result.rank.column == "動能" and result.rank.description == "動能（ret）"
    assert result.filter_text == "close > 1"
    assert result.allocation is not None
    assert [item.suggestion.code for item in result.allocation.buys] == ["1101", "2330"]


def test_reports_show_the_custom_rank_and_filter() -> None:
    buy = replace(_buy("1111", 100.0, 4.25), rank_value=2.5)
    plan = plan_allocation([buy], TODAY, AllocationConfig(30_000, 25_000))
    result = TradeSuggestions([buy], [], plan, _rules(), [_buy("4444", 10.0, 1.0)])

    section = signal_report.today_actions_html(result)
    lines = daily_report._suggestion_lines(result)

    assert '<th class="num">動能</th>' in section and '<td class="num">2.50</td>' in section
    assert "依動能（ret）由高到低配置（rules.yaml 自訂）" in section
    assert "篩選條件 <code>close &gt; 1</code>" in section
    assert "不符合篩選條件而排除：4444 Stock4444。" in section
    assert any("依動能（ret）由高到低，可買零股；須符合 close > 1）" in line for line in lines)
    assert "  不符合篩選條件而排除：4444 Stock4444" in lines
    assert result.rank.value(replace(buy, rank_value=0.01234)) == "0.01234"
    assert result.rank.value(replace(buy, rank_value=None)) == "—"
