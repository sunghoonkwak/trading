# Redaction Helpers (`src/application/ports/redaction.py`)

Dependency-free sensitive-key classification and recursive payload masking shared
by KIS and Toss infrastructure logging and parser adapters.

## Responsibilities

- Defines `SENSITIVE_KEYS`, `SENSITIVE_KEY_PREFIXES`, and `REDACTION_MASK` (`***`)
  for credentials, account numbers, tokens, and order IDs.
- Exposes `is_sensitive_key()` and `redact_value()` without importing any
  broker, interface, or runtime module.
