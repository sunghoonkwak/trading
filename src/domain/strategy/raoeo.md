# RAOEO strategy

`raoeo.py` is a pure calculation module. Given configuration, holdings, prices,
and history, it selects the configured phase and returns broker-independent
`StrategyOrder` values plus metadata. It makes no API calls or state changes.

Current prices prefer the supplied market snapshot and fall back to a holding's
recorded price. Buy pricing applies the established safety cap; normal and
average orders preserve budget carryover, while filling orders preserve their
target-quantity rule. `calculate_cash_funding_order()` is used only by the
manual Telegram `/strategy` confirmation path and rejects funding (`None` plus
an error message) whenever the account holds fewer `cash_ticker` shares than
required to cover the buy shortfall (no partial clamping).

Each target can independently stop all phase buy or sell rules with an
`enabled` object containing boolean `buy` and `sell` fields. Both default to
`true`; rule-level `disable` fields remain supported (disabled rules are
skipped during validation and order generation).
