# Toss WebSocket Client (`src/infrastructure/toss/ws/client.py`)

Manages a persistent TLS WebSocket connection to
`wss://openapi-ws.tossinvest.com/ws/v1` following Toss AsyncAPI 1.2.3.

## Responsibilities

- Authenticate the handshake with `Authorization: Bearer {access_token}` using
  the same OAuth2 token cache as Toss REST requests.
- Send declarative full-replace subscription arrays (`personal:order` by
  default) and enforce the 100-topic-per-connection limit.
- Remove rejected subscription targets reported in `subscriptions.rejected[]`
  so invalid targets are not re-declared in a loop.
- Send plain-text `PING` frames every 60 seconds and reconnect if `pong` times
  out or if the access token approaches expiry.
- Handle `auth-revoked` (refresh token + reconnect), `server-shutdown`
  (clean reconnect), and `rate-limit-exceeded` (delayed re-declaration).
- Always close the prior connection before reconnecting with exponential
  backoff + jitter, and invoke `on_reconnected` after reconnect subscription
  acknowledgment so open orders are resynchronized via REST.
- Redact tokens and `accountSeq` values in logs.
