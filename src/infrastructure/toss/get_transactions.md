# Toss Transactions Query (`src/infrastructure/toss/get_transactions.py`)

`get_transactions()` reads `GET /api/v1/transactions` with the required
`X-Tossinvest-Account` header and `TRANSACTION` rate-limit group. It validates
documented transaction-type filters, ISO settlement date bounds (`from`/`to`),
and `limit` (1 through 100), returning the paginated result object including
`transactions`, `nextCursor`, and `hasNext`.
