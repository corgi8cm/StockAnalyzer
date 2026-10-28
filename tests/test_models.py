from src.models import (
    AnalysisConfig,
    FilteringConfig,
    RSIResult,
    StockAnalysisResult,
    StockCode,
)


def test_stock_code_stores_code_and_name() -> None:
    assert StockCode(code="2330", name="TSMC") == StockCode("2330", "TSMC")


def test_analysis_config_defaults_and_maximum() -> None:
    config = AnalysisConfig()

    assert config.rsi_long_term_range == 14
    assert config.volume_chip_low_mild_days == 13
    assert config.volume_chip_surge_ratio == 1.5
    assert config.volume_chip_volume_mild_ratio == 1.3
    assert config.volume_chip_buy_score_threshold == 3.0
    assert config.get_max_value() == 75


def test_filtering_config_defaults() -> None:
    assert FilteringConfig() == FilteringConfig(100_000.0, 0.0, 0.0, 0.0)


def test_rsi_result_keeps_optional_values() -> None:
    result = RSIResult("2330", "TSMC", "2026-10-07", None, 45.5)

    assert result.short_rsi is None
    assert result.long_rsi == 45.5


def test_stock_analysis_result_optional_metrics_default_to_none() -> None:
    result = StockAnalysisResult("2330", "TSMC", 10.0, 12.0, 15.0)

    assert result.short_rsi is None
    assert result.long_rsi is None
    assert result.volume_ratio is None
