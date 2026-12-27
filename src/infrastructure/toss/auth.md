# Toss Authentication Adapter (`src/infrastructure/toss/auth.py`)

Owns Toss OAuth2 Client Credentials token issuance, file caching, expiration
checking, and process-synchronized token refresh (`refresh_access_token()`).

Before Toss startup, `src/main.py` injects the private config root and
credential loader via `configure_auth_configuration()`. Unconfigured calls fail
closed rather than guessing credential paths.

`refresh_access_token()` uses a process-wide lock to prevent concurrent HTTP
401 refresh storms, reusing a freshly persisted token if another thread already
refreshed it.
