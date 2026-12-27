# Portfolio Scope (`src/domain/portfolio/scope.py`)

Centralizes portfolio query scope strings, canonical broker account-name
constants, and empty-source constructors shared across layers.

## Responsibilities

- Defines `PORTFOLIO_SCOPE_ALL` (`"all"`), `PORTFOLIO_SCOPE_KIS` (`"kis"`),
  and `PORTFOLIO_SCOPE_TOSS` (`"toss"`), plus `PORTFOLIO_SCOPES`.
- Defines canonical broker account names `KIS_ACCOUNT_NAME` (`"한국투자증권"`),
  `TOSS_ACCOUNT_NAME` (`"토스"`), and `BROKER_ACCOUNT_NAMES`.
- Provides `empty_portfolio_source()` for creating a fresh empty source payload.
- Validates and normalizes scope strings via `normalize_portfolio_scope()`.

## Scope Semantics

- `all`: full-portfolio view combining KIS, Google Sheets, and Toss; retains
  Google Sheets `"토스"` rows as a fallback when Toss API retrieval fails.
- `kis`: KIS-only view used for KIS strategy execution or scoped inspection.
- `toss`: Toss-only view using Toss API holdings and Toss FX rate without
  Google Sheets fallback.

## Boundary

This module owns constants, empty-source shapes, and scope validation only.
Fetching, fallback execution, and persistence belong to application and
infrastructure adapters.
