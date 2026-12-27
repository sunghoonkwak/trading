# Toss Market Indicators (`src/infrastructure/toss/get_market_indicators.py`)

The helpers read the supported Korean index and government-bond indicator
prices, candles, and KRX investor-trading records. They validate the documented
symbol catalog and endpoint-specific interval and page-size constraints.
Indicator candles are returned newest-first (`timestamp` descending).
