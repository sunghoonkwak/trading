# Toss HTTP Client (`src/infrastructure/toss/client.py`)

`request_json()` is the common Toss transport boundary. It applies the supplied
timeout, rate-limit group, retry policy for HTTP 429, one-shot token refresh
retry on HTTP 401 (`expired-token` / `token-revoked`), response parsing, and
redacted request/response logging. Timeouts (including `response.read()`
`TimeoutError` and timed-out `URLError`) raise `TossTimeoutError` (a
`RuntimeError` subclass); other HTTP and transport errors raise a sanitized
`RuntimeError` and may invoke the injected best-effort notifier.

`get_result()` and `post_json_result()` are the shared REST envelope helpers
used by `infrastructure.toss.rest.*` modules to build authenticated GET/POST
requests and validate the `result` payload type.

`configure_failure_notifier()` and `configure_token_refresher()` install those
collaborators from the composition root; this client never imports a Telegram
interface.
