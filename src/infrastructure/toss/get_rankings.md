# Toss Rankings Query (`src/infrastructure/toss/get_rankings.py`)

`get_rankings()` reads `GET /api/v1/rankings` and validates the documented
ranking type, market, duration, and page-size limits before issuing a
`RANKING`-group request. `get_investor_trading_rankings()` reads
`GET /api/v1/rankings/investor-trading` for Korean foreign, institutional, and
individual net buy/sell rankings with validated `count` (1 through 100).
