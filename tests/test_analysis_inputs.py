"""Validation of analysis settings and inputs, and run_analyze with every
optional input."""

from pathlib import Path

import pandas as pd
import pytest

from src import analysis
from src.models import AnalysisConfig
from src.tracker import (
    BottomRebound,
    DrawdownRefill,
    MACDTracker,
    TopPullback,
    VolumeChipOscillationTracker,
)

DATES = ["2026-10-05", "2026-10-06", "2026-10-07"]


def _frame(*values: float, codes: tuple[str, ...] = ("2330",)) -> pd.DataFrame:
    return pd.DataFrame(
        [[code, f"name {code}", *values] for code in codes],
        columns=["code", "name", *DATES],
    )


@pytest.mark.parametrize(
    "config",
    [
        AnalysisConfig(macd_fast_period=26, macd_slow_period=12),
        AnalysisConfig(drawdown_refill_trigger_ratio=0),
        AnalysisConfig(drawdown_refill_trigger_ratio=1.5),
        AnalysisConfig(bottom_rebound_rsi_limit=101),
        AnalysisConfig(top_pullback_rsi_limit=-1),
        AnalysisConfig(rsi_long_term_range=0),
    ],
)
def test_validate_analysis_config_rejects_invalid_settings(config: AnalysisConfig) -> None:
    with pytest.raises(ValueError, match="技術指標週期"):
        analysis.validate_analysis_config(config)


@pytest.mark.parametrize(
    ("trackers", "message"),
    [
        (["Bottom Rebound", "No Such Strategy"], "未知的買賣策略：No Such Strategy"),
        (["Bottom Rebound", "Bottom Rebound"], "不可包含重複項目"),
    ],
)
def test_build_stock_analysis_series_rejects_bad_tracker_lists(
    trackers: list[str], message: str
) -> None:
    row = pd.Series({"code": "2330", "name": "TSMC", DATES[0]: 1.0})

    with pytest.raises(ValueError, match=message):
        analysis.build_stock_analysis_series(
            {"long_rsi": row, "bias": row, "close": row}, enabled_trackers=trackers
        )


@pytest.mark.parametrize(
    ("frame", "kwargs", "message"),
    [
        (_frame(1, 2, 3).drop(columns="name"), {}, "缺少必要欄位：name"),
        (_frame(1, 2, 3)[["code", "name"]], {}, "沒有任何日期資料欄位"),
        (_frame(1, 2, 3, codes=("2330", "2330")), {}, "重複股票代號：2330"),
        (
            _frame(1, 2, 3, codes=("2330", "2317")),
            {"expected_codes": {"2330", "2454"}},
            r"股票代號不一致（缺少 2454；多出 2317）",
        ),
        (_frame(1, 2, 3), {"expected_dates": {"2026-10-05"}}, "日期欄位與其他分析資料不一致"),
    ],
)
def test_rows_by_stock_code_rejects_malformed_inputs(
    frame: pd.DataFrame, kwargs: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        analysis._rows_by_stock_code(frame, "收盤價", **kwargs)  # type: ignore[arg-type]


def test_align_market_data_keeps_only_analysis_dates() -> None:
    data = _frame(1, 2, 3).assign(**{"2026-10-08": 4})

    aligned = analysis.align_market_data_to_analysis_dates(data, "成交量", DATES[1:])

    assert aligned.columns.tolist() == ["code", "name", *DATES[1:]]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (_frame(1, 2, 3).drop(columns="code"), "成交量缺少必要欄位：code"),
        (_frame(1, 2, 3).drop(columns=DATES[0]), f"成交量缺少分析期間日期欄位：{DATES[0]}"),
    ],
)
def test_align_market_data_rejects_missing_columns(data: pd.DataFrame, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        analysis.align_market_data_to_analysis_dates(data, "成交量", DATES)


def _all_inputs() -> dict[str, pd.DataFrame]:
    return {
        "macd_dif": _frame(-1, 0, 1),
        "macd_signal": _frame(0, 0, 0),
        "macd_histogram": _frame(-1, 0, 1),
        "open": _frame(99, 100, 101),
        "high": _frame(101, 102, 103),
        "low": _frame(98, 99, 100),
        "volume": _frame(1000, 3000, 1000),
        "volume_ma": _frame(1000, 1000, 1000),
        "short_rsi": _frame(20, 25, 30),
    }


def test_run_analyze_with_every_optional_input_and_strategy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    trackers = [
        tracker.NAME
        for tracker in (
            DrawdownRefill, BottomRebound, TopPullback, MACDTracker,
            VolumeChipOscillationTracker,
        )
    ]

    analysis.run_analyze(
        DATES[-1],
        analysis.AnalysisFrames(
            long_rsi=_frame(25, 26, 27),
            bias=_frame(-1, 0, 1),
            close=_frame(100, 101, 102),
            **_all_inputs(),
        ),
        df_vip=pd.DataFrame({"code": ["2330"]}),
        enabled_trackers=trackers,
    )

    result = pd.read_excel(
        tmp_path / "output" / f"{DATES[-1]}_analyze_result.xlsx", sheet_name="Analyze Result"
    )
    descriptions = result["Description"].tolist()
    assert descriptions[:3] == ["Evaluation", "Close", "Open"]
    assert sorted(descriptions[3:]) == sorted(trackers)


@pytest.mark.parametrize(
    ("trackers", "drop", "message"),
    [
        (["Volume & Chip Oscillation"], ("open", "high", "low",
         "volume", "volume_ma"), "啟用成交量與籌碼震盪策略時必須提供"),
        (["Bottom Rebound"], ("macd_histogram",), "MACD 分析資料必須同時提供"),
        (["MACD Short Swing"], ("macd_dif", "macd_signal", "macd_histogram"),
         "啟用 MACD 策略時必須提供"),
    ],
)
def test_run_analyze_requires_the_inputs_of_enabled_strategies(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    trackers: list[str],
    drop: tuple[str, ...],
    message: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    inputs = {key: value for key, value in _all_inputs().items() if key not in drop}

    with pytest.raises(ValueError, match=message):
        analysis.run_analyze(
            DATES[-1],
            analysis.AnalysisFrames(
                long_rsi=_frame(25, 26, 27),
                bias=_frame(-1, 0, 1),
                close=_frame(100, 101, 102),
                **inputs,
            ),
            enabled_trackers=trackers,
        )


def test_run_analyze_requires_a_code_column_in_the_vip_list(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)

    with pytest.raises(ValueError, match="VIP 股票清單缺少 code 欄位"):
        analysis.run_analyze(
            DATES[-1],
            analysis.AnalysisFrames(
                long_rsi=_frame(25, 26, 27),
                bias=_frame(-1, 0, 1),
                close=_frame(100, 101, 102),
            ),
            df_vip=pd.DataFrame({"stock": ["2330"]}),
            enabled_trackers=["Bottom Rebound"],
        )
