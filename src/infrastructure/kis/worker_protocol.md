# KIS Worker Protocol (`src/infrastructure/kis/worker_protocol.py`)

Defines the request/response dataclasses (`RequestType`, `ThreadRequest`,
`ThreadResponse`) and dedicated request/response queues shared by the KIS
worker and its callers for auth correlation and serialized queue dispatch.
