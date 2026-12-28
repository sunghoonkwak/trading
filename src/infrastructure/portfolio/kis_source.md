# KIS Portfolio Source Adapter

`kis_source.py` is the infrastructure-owned KIS portfolio source adapter. It
reads KIS REST balances, normalizes holdings and orderable cash, and preserves
the existing fail-safe empty-source result when KIS reports an error.

`KisPortfolioSourceAdapter` accepts its feature flags (`rest_api_enabled`,
`domestic_enabled`), `alert_publisher`, and `serialized_operations` explicitly
at construction time from `src/runtime_wiring.py`, with no module-global state.

## Worker boundary

Every enabled portfolio read is submitted through the injected
`application.ports.SerializedKisOperations` collaborator with an isolated
response queue, request ID, and correlation ID. A timeout cancels waiting and
safely discards a late read response; a currently executing vendor call cannot
be interrupted, so no partial response is returned. The adapter turns any
failed operation into the established empty source plus error metadata.
