# Repository Guidelines

## Project Layout

This is a Python 3.11+ KIS/Toss real-time trading system. Composition root:
`src/main.py` (with wiring helpers in `src/runtime_wiring.py`).

- `src/interfaces/`: web, Telegram, and scheduler transport adapters
- `src/application/`: portfolio, strategy, order, and runtime use cases, plus
  ports under `src/application/ports/`
- `src/domain/`: strategy rules, portfolio transformations, order formatting,
  and value types
- `src/infrastructure/`: KIS, Toss, portfolio, config, state, logging, and
  external-service adapters
- `templates/`: sample configuration only
- `scripts/backtest/raoeo/`: backtest tooling

Private runtime configuration belongs in `KIS_config/` or an external mount.

## Runtime And Commands

The trading runtime is Docker-only. Do not run `python src/main.py` on the
host; it is guarded to prevent conflicts with the managed container.

- `docker compose up -d --build`: build and start the bot on port `8080`.
- `docker compose restart trading-bot`: restart after source changes.
- `docker logs -f my-trading-bot`: follow startup and live logs.
- `docker compose run --rm --build test`: build and run tests in Docker.
- `venv/bin/ruff check src tests`: run lint checks (required by CI).
- `venv/bin/mypy`: run static type checks on `src/` (required by CI).
- `venv/bin/pytest tests`: run safe host-side tests first when appropriate.
- `venv/bin/python scripts/validate_config.py`: validate configuration.
- `venv/bin/python scripts/backtest/raoeo/backtest_raoeo.py`: run backtests.

For host-side development use `venv/bin/python` and `venv/bin/pytest`; do not
probe system Python first unless the virtualenv is missing or explicitly
requested.

## Live KIS Diagnostics

For live KIS REST diagnosis, prefer a read-only one-off query in the running
container over temporary runtime logging or a service restart.

- Use KIS Coding Assistant MCP first to identify the intended API and response
  field.
- Run application imports from the package root:
  `docker compose exec -T -w /app/src trading-bot python ...`.
  `/app` is the mounted repository root; `/app/src` is the Python import root.
- A one-off `docker compose exec` Python process does not share in-memory
  authentication with the running daemon. In that process call `ka.auth()`
  before `ka.getTREnv()` or account REST calls.
- For overseas buying power, use `inquire_psamount` field
  `ovrs_ord_psbl_amt`; do not infer orderable USD from portfolio cash or
  withdrawal-available balance fields.
- Keep diagnostics read-only and never print or persist credentials, account
  numbers, tokens, or unmasked sensitive payloads.

## Toss API Reference

For Toss Invest Open API work, consult the checked-in OpenAPI reference first:
`docs/reference/toss-openapi.json`. It is a public-style API schema with
dummy examples only; runtime credentials and account data still belong only in
`KIS_config/` or external mounts.

- Implement Toss helpers under `src/infrastructure/toss/` and keep orchestration in
  app-owned `src/application/` modules.
- Use the schema to confirm paths, methods, request body `Content-Type`,
  required headers such as `X-Tossinvest-Account`, and response field names
  before changing Toss API calls.
- Keep live Toss diagnostics read-only unless the user explicitly asks for an
  order-changing action such as create, modify, or cancel.

## Coding And Documentation

Use standard Python style: 4-space indentation, `snake_case` functions and
variables, and `PascalCase` classes. Keep services focused and prefer existing
helpers in `src/domain/` and `src/infrastructure/` (such as
`infrastructure.config`, `infrastructure.runtime_settings`,
`infrastructure.system_state`, `infrastructure.text_format`,
`domain.order_formatting`, and `domain.portfolio.symbols`).

Keep changes surgical and goal-driven. Every changed line should trace directly
to the requested trading-system behavior, its tests, or matching operational
documentation. Prefer the simplest working change over speculative flexibility
or one-off abstractions.

Many modules have matching `.md` notes beside `.py` files. Update them when
behavior or operational expectations change. Do not hand-edit generated or
vendor-like KIS endpoint wrappers unless intentionally scoped.

Treat `src/infrastructure/kis/kis_api/**` as the official Korea Investment
Securities API distribution boundary. Keep application policy, orchestration,
and testing seams outside the vendor tree, preferably in `src/application/`,
`src/domain/`, or other app-owned modules. Changes inside the
official KIS tree should be limited to deliberate compatibility/security
patches that are worth reapplying during upstream updates.

## Testing

Keep durable regression tests aligned with production ownership:
`tests/application/`, `tests/domain/`, `tests/infrastructure/`,
`tests/interfaces/`, and `tests/architecture/`. Keep KIS, Toss, portfolio,
Telegram, and scheduler tests below their owning layer directory. Use
descriptive `test_*.py` filenames and avoid splitting one behavior area into
many tiny files.

When creating temporary tests only to guide an implementation or debug a
one-off issue, put them under `tests/tmp/`. Treat that directory as scratch
space: run the temporary tests while working, then either promote useful
regression coverage into the relevant module directory or delete the temporary
files before shipping. Do not rely on `tests/tmp/` for permanent coverage.

Strategy, formatter, and state tests should avoid live KIS, Telegram, or market
calls. Before every commit touching Python files or `pyproject.toml`, run the
same quality gates as CI: `venv/bin/ruff check src tests`, `venv/bin/mypy`, and
`venv/bin/pytest tests`. For strategy changes, also run the backtest scripts;
before shipping, run `docker compose run --rm --build test`.

## Commits And Pull Requests

Use Conventional Commits with scopes, such as `feat(raoeo): ...` or
`fix(telegram): ...`. The subject line MUST be 50 characters or less and body
lines MUST wrap at 72 characters or less. Confirm the subject length before
suggesting or creating a commit.

For non-trivial commits, use focused bullets explaining behavior and impact:

```text
type(scope): concise subject

- Explain the behavior change and why it matters.
- Mention verification, configuration, or operational impact.
```

Pull requests should describe behavior changes and verification, link related
issues, and include screenshots or logs for dashboard, Telegram, or
scheduler-visible changes. Local hook enforcement:
`git config commit.template .gitmessage` and
`git config core.hooksPath .githooks` (enforces `ruff` + `mypy` in
`pre-commit` and commit message formatting in `commit-msg`).

## Security

Never commit API keys, account numbers, Telegram tokens, generated
credentials, logs, `.env` files, or private `KIS_config/` contents. Use
`templates/` for examples and mounts for private configuration. Test changes
with mock or paper-trading accounts before enabling live automation.
