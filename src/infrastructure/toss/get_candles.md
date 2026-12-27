# Toss Candles Query (`src/infrastructure/toss/get_candles.py`)

`get_candles()` reads `GET /api/v1/candles` for a symbol with `1m` or `1d`
intervals. It supports count, an inclusive upper-bound cursor (`before`), and
adjusted-price options, then returns the validated result object. Candles are
ordered newest-first (`timestamp` descending), and `1m` timestamps represent
bar end times (`[timestamp - 1m, timestamp)`).
