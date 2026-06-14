"""Data models for stock analysis."""

from dataclasses import asdict, dataclass
from typing import List, Dict, Optional
from datetime import date


@dataclass
class StockCode:
    """Represents a stock code with name."""
    code: str
    name: str


@dataclass
class RetrieveOrder:
    """Configuration for data retrieval."""
    max_update_range: int
    long_term_range: int
    short_term_range: int
    duration: int


@dataclass
class AnalysisConfig:
    """Configuration for technical analysis."""
    volume_ratio_threshold: float = 1.3
    short_rsi_min: float = 55.0
    short_rsi_max: float = 75.0
    rsi_long_term_range: int = 14
    rsi_short_term_range: int = 6
    ma_long_term_range: int = 30
    ma_short_term_range: int = 5
    volume_long_term_range: int = 5
    volume_short_term_range: int = 1

    def get_max_value(self) -> float:
        """Get the maximum value among all numeric configuration parameters."""
        config_dict = asdict(self)
        return max(
            v for v in config_dict.values() if isinstance(v, (int, float))
        )


@dataclass
class FilteringConfig:
    """Configuration for stock filtering."""
    min_operating_income: float = 100000.0
    min_eps: float = 0.0
    min_roe: float = 0.0
    min_roic: float = 0.0


@dataclass
class RSIResult:
    """Result of RSI analysis."""
    code: str
    name: str
    date: str
    short_rsi: Optional[float]
    long_rsi: Optional[float]


@dataclass
class StockAnalysisResult:
    """Complete analysis result for a stock."""
    code: str
    name: str
    eps: float
    roe: float
    roic: float
    short_rsi: Optional[float] = None
    long_rsi: Optional[float] = None
    volume_ratio: Optional[float] = None
