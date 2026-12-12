"""Shared defaults and names used across the stock analysis application."""

DEFAULT_API_KEY_NAME = "SecondKey"
API_KEY_FILENAME = "api_key.yaml"

STOCK_DATA_FILENAME_SUFFIX = "_stock_data.xlsx"
CALCULATION_REPORT_FILENAME_SUFFIX = "_calculate_report.xlsx"
ANALYZE_RESULT_FILENAME_SUFFIX = "_analyze_result.xlsx"
ANALYSIS_REPORT_FILENAME_SUFFIX = "_analysis_report.html"

SHEET_FUNDAMENTALS = "Fundamentals"
SHEET_CLOSE_PRICES = "Close Prices"
SHEET_OPEN_PRICES = "Open Prices"
SHEET_HIGH_PRICES = "High Prices"
SHEET_LOW_PRICES = "Low Prices"
SHEET_VOLUME = "Volume"
SHEET_PRICE_ADJUSTMENTS = "價格還原"
SHEET_VOLUME_MOVING_AVERAGE = "Volume Moving Average"
SHEET_ANALYZE_RESULT = "Analyze Result"
SHEET_SHORT_TERM_RSI = "Short Term RSI"
SHEET_LONG_TERM_RSI = "Long Term RSI"
SHEET_SHORT_BIAS_RATIOS = "Short Bias Ratios"
SHEET_INCREASE_RATE = "Increase Rate"
SHEET_MACD_DIF = "MACD DIF"
SHEET_MACD_SIGNAL = "MACD Signal"
SHEET_MACD_HISTOGRAM = "MACD Histogram"
SHEET_BUY_SIGNALS = "買入訊號"
SHEET_SELL_SIGNALS = "賣出訊號"
SHEET_SIGNAL_DETAILS = "訊號明細"
SHEET_TRADE_PERFORMANCE = "交易績效"
SHEET_STOCK_PERFORMANCE = "個股績效"
SHEET_US_MARKET = "前一交易日美股"
SHEET_TARGET_PRICES = "Target Prices"
SHEET_TARGET_PRICE_STRATEGY = "Target Price Strategy"

# Target-price strategies (config value -> label) computed with the indicators.
TARGET_PRICE_STRATEGIES = {
    "atr": "ATR 倍數",
    "recent_high": "近期高點",
    "bollinger": "布林通道上緣",
}
SHEET_BACKTEST_SETTINGS = "回測設定"
SHEET_ALLOCATION_SETTINGS = "資金配置設定"
SHEET_SECTOR_FLOW = "產業資金流向"

# How backtested trades are filled: ``value -> label``.
FILL_NEXT_OPEN = "next_open"
FILL_SIGNAL_CLOSE = "signal_close"
FILL_PRICE_MODES = {
    FILL_NEXT_OPEN: "隔日開盤價",
    FILL_SIGNAL_CLOSE: "訊號當日收盤價",
}
MAX_SLIPPAGE_PERCENT = 10.0
