"""Prepared-input contract shared by preprocessing and the forecasting network."""

SCHEMA_VERSION = "alpha-gru-v2-nine-features"
FEATURES = (
    "buy_direction",
    "swap_usd",
    "price_change",
    "elapsed_seconds",
    "quote_reserve_usd",
    "age_seconds",
    "cumulative_usd",
    "return_since_start",
    "drawdown",
)
INPUT_SIZE = len(FEATURES)
