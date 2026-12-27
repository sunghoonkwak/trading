# Toss Account, Asset & Transaction REST Helpers (`src/infrastructure/toss/rest/account.py`)

This module wraps Toss Invest account-level read endpoints:

- `get_accounts()` (`GET /api/v1/accounts`, `ACCOUNT` group)
- `get_holdings()` (`GET /api/v1/holdings`, `ASSET` group, account header)
- `get_transactions()` (`GET /api/v1/transactions`, `TRANSACTION` group, account header)

`infrastructure.toss.account_cache` and `infrastructure.toss.portfolio` consume
these helpers while keeping transport, rate limiting, and error sanitization in
`infrastructure.toss.client`.
