"""Exit rules: selling an open position on the sessions a formula picks."""

import datetime
import random
from pathlib import Path

import pandas as pd
import pytest

from src import backtest as backtest_module
from src.backtest import net_return_percent, simulate_long_trades
from src.models import AnalysisConfig, BacktestConfig
from src.rules import ExitRule, RuleError, compile_exit_rule, compile_formula

D = datetime.date
SESSIONS = [D(2026, 10, 1) + datetime.timedelta(days=day) for day in range(8)]
CLOSES = [100.0, 95.0, 90.0, 96.0, 104.0, 99.0, 108.0, 110.0]
OPENS = [99.0, 96.0, 91.0, 95.0, 103.0, 100.0, 107.0, 111.0]


def _trades(signals: dict[int, str], rule: str, fill: str = "signal_close") -> list[tuple[object, ...]]:
    trades = simulate_long_trades(
        "2330",
        "TSMC",
        [(SESSIONS[i], CLOSES[i], signal) for i, signal in sorted(signals.items())],
        list(zip(SESSIONS, CLOSES)),
        dict(zip(SESSIONS, OPENS)),
        BacktestConfig(fill, 0.1, rule),
    )
    return [
        (t.status, t.entry_date[-2:], t.end_date[-2:], round(t.entry_price, 4), t.buy_count, t.exit_signal_date[-2:])
        for t in trades
    ]


@pytest.mark.parametrize("fill", ["signal_close", "next_open"])
def test_sell_signal_alone_gives_the_same_trades_as_without_a_rule(fill: str) -> None:
    generator = random.Random(7)
    for _ in range(300):
        signals = {
            i: generator.choice(["BUY", "SELL"]) for i in range(8) if generator.random() < 0.6
        }
        assert _trades(signals, "sell_signal", fill) == _trades(signals, "", fill), signals


def test_a_losing_sell_signal_is_held_until_a_profitable_one() -> None:
    signals = {0: "BUY", 2: "SELL", 3: "BUY", 5: "SELL", 7: "SELL"}

    assert _trades(signals, "sell_signal and profit > 0") == [
        ("已平倉", "01", "06", pytest.approx((100 * 1.001 + 96 * 1.001) / 2), 2, "06"),
    ]
    assert _trades(signals, "")[0][2] == "03"  # sold at a loss on the first SELL


def test_time_and_target_exits_without_a_sell_signal() -> None:
    assert _trades({0: "BUY"}, "held_days >= 3", "next_open") == [
        ("已平倉", "02", "05", pytest.approx(96 * 1.001), 1, "04"),
    ]
    # Day 4: entry 100.1, close 104 -> about +3.3% after costs.
    assert _trades({0: "BUY"}, "profit > 3 or close < entry_price * 0.8") == [
        ("已平倉", "01", "05", 100 * 1.001, 1, "05"),
    ]
    assert _trades({0: "BUY", 1: "BUY"}, "buy_count >= 2 and close > ma(close, 3)")[0][2] == "04"  # 96 > 93.67


def test_the_rule_is_not_checked_on_buy_sessions_and_fills_the_next_open() -> None:
    assert _trades({0: "BUY", 1: "BUY"}, "held_days >= 1") == [
        ("已平倉", "01", "03", pytest.approx((100 + 95) * 1.001 / 2), 2, "03"),
    ]
    # Decided on the latest session: not filled yet, so still held.
    (trade,) = _trades({6: "BUY"}, "held_days >= 2", "next_open")
    assert trade[:2] == ("持倉中", "08")


def test_an_open_position_is_marked_like_the_report() -> None:
    (trade,) = simulate_long_trades(
        "2330", "TSMC", [(SESSIONS[0], CLOSES[0], "BUY")], list(zip(SESSIONS, CLOSES)), None,
        BacktestConfig("signal_close", 0.1, "profit > 50"),
    )
    (plain,) = simulate_long_trades(
        "2330", "TSMC", [(SESSIONS[0], CLOSES[0], "BUY")], list(zip(SESSIONS, CLOSES)), None,
        BacktestConfig("signal_close", 0.1),
    )

    assert trade == plain
    assert net_return_percent(trade) == pytest.approx(net_return_percent(plain))


def test_an_unusable_saved_rule_is_a_value_error() -> None:
    with pytest.raises(ValueError, match="出場條件"):
        _trades({0: "BUY"}, "volume > 1")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("volume > 1", "只能用收盤價（close、ret）"),
        ("atr(14) > 1", "只能用收盤價"),
        ("ma(profit, 5) > 1", "不能放進 ma"),
        ("profits > 1", "是不是要寫 profit"),
        ("profit", "必須是條件"),
        ("sell_signal > 1", "比較的兩邊都必須是數值"),
    ],
)
def test_compile_exit_rule_rejects(text: str, message: str) -> None:
    with pytest.raises(RuleError, match=message):
        compile_exit_rule(text)


def test_strategy_formulas_cannot_read_position_values() -> None:
    with pytest.raises(RuleError, match="這裡不能用 profit"):
        compile_formula("profit > 0", "策略")


def test_exit_rule_mixes_history_and_position_values() -> None:
    rule = ExitRule(
        compile_exit_rule("not sell_signal and abs(profit) > max(2, -min(held_days, 1)) and log(entry_price) > 0 and sqrt(buy_count) * 2 - 1 >= 1"),
        [10.0, 11.0, 12.0],
        [False, True, False],
    )
    position = {"profit": -3.0, "held_days": 2.0, "buy_count": 1.0, "entry_price": 10.0}

    assert rule(0, position) is True
    assert rule(1, position) is False  # a SELL signal
    assert rule(2, {**position, "profit": 1.0}) is False


def test_exit_rule_round_trips_through_the_settings_sheet(tmp_path: Path) -> None:
    config = AnalysisConfig(backtest_exit_rule="sell_signal and profit > 0").backtest
    workbook = tmp_path / "result.xlsx"
    backtest_module.backtest_settings_sheet(config).to_excel(
        workbook, sheet_name="回測設定", index=False
    )

    assert backtest_module.read_backtest_config(workbook) == config
    assert config.describe().endswith("、出場條件 sell_signal and profit > 0")
    assert backtest_module.effective_backtest(
        BacktestConfig("next_open", 0.1, "profit > 0"), has_open_prices=False
    ).exit_rule == "profit > 0"
    plain = tmp_path / "plain.xlsx"
    pd.DataFrame(
        {"key": ["fill", "slippage_percent"], "value": ["next_open", 0.1]}
    ).to_excel(plain, sheet_name="回測設定", index=False)
    assert backtest_module.read_backtest_config(plain).exit_rule == ""


def test_load_rules_reads_the_exit_rule(tmp_path: Path) -> None:
    from src.rules import load_rules

    path = tmp_path / "rules.yaml"
    path.write_text("exit: sell_signal and profit > 0\n", encoding="utf-8")
    rule_set = load_rules(path)
    assert rule_set.exit_rule is not None and rule_set.exit_rule.text == "sell_signal and profit > 0"

    path.write_text("exit: volume > 1\n", encoding="utf-8")
    rule_set = load_rules(path)
    assert rule_set.exit_rule is None and "只能用收盤價" in rule_set.errors[0]


def test_workflow_passes_the_exit_rule_to_the_backtest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from src import workflow

    monkeypatch.setattr(workflow, "data_dir", lambda: tmp_path)
    caplog.set_level("INFO")
    (tmp_path / "rules.yaml").write_text("exit: profit > 5\n", encoding="utf-8")

    assert workflow._custom_rules("unused.xlsx", ["20261102"]).exit_rule == "profit > 5"
    assert "回測出場條件：profit > 5" in caplog.text


def test_report_notes_describe_the_exit_rule() -> None:
    from src import signal_report

    notes = signal_report._fill_method_html(BacktestConfig("next_open", 0.1, "profit > 0"))

    assert "出場條件 <code>profit &gt; 0</code>" in notes
    assert "出場條件" not in signal_report._fill_method_html(BacktestConfig("next_open", 0.1))
