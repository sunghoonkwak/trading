# Toss Rate Limiting (`src/infrastructure/toss/rate_limit.py`)

`TossRateLimitManager` coordinates per-group token buckets, records
rate-limit response headers (`X-RateLimit-Limit`, `X-RateLimit-Remaining`,
`X-RateLimit-Reset`), and calculates retry delays.

- By default `min_request_interval` is `0.0` so each group runs at its
  configured TPS instead of serializing behind a global 1-second sleep.
- During the Korean market open peak (`09:00`–`09:10` KST), `ORDER_INFO`
  is capped at `3` TPS unless the server advertises an even tighter limit.
- The shared `DEFAULT_RATE_LIMIT_MANAGER` is used by the Toss HTTP client so
  safe HTTP 429 retries respect the API's advertised limit.
