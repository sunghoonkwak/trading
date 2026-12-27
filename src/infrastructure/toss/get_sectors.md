# Toss Sector Queries (`src/infrastructure/toss/get_sectors.py`)

The helpers query the account-independent Toss Invest sector endpoints:
`GET /api/v1/sectors`, `GET /api/v1/sectors/{sectorId}`,
`GET /api/v1/sectors/{sectorId}/stocks`, `GET /api/v1/sectors/{sectorId}/etfs`,
and `GET /api/v1/sectors/rankings`. They validate `sectorId`, `marketCountry`,
ranking type, and duration before sending `SECTOR` or `SECTOR_RANKING` group
requests.
