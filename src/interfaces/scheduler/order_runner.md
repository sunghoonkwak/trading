# Scheduled order interface adapter

`order_runner.py` invokes the injected strategy-run use case and formats its
structured results for Telegram notification. Daily RAOEO and value-averaging
runs share the application suite result.

Periodic rebalancing skips weekends and resolves the active US/Eastern window
through the injected `get_rebalancing_window` callback (backed by daily-cached
Toss `GET /api/v1/market-calendar/US`, defaulting to `09:40`–`15:40` ET on
regular days, `09:40`–`12:40` ET on 13:00 early-close days, and skipping
holidays). Its first call for a trading date can notify an already-complete
result; later calls notify new execution, partial, or error results. A disabled
strategy exits quietly.
