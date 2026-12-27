# Toss Create-Order Helper (`src/infrastructure/toss/create_order.py`)

`create_order()` sends `POST /api/v1/orders` with the required account header
and JSON body. It supports quantity or order amount, limit/market fields,
`DAY`/`CLS`/`OPG` time-in-force options (`OPG` is KR opening single-price
auction), client order IDs, and explicit high-value-order confirmation. The
CLI previews the request unless `--execute` is supplied.
