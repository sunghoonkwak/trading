# Layered Architecture

The production dependency direction is:

```text
interfaces -> application -> domain / application.ports <- infrastructure
                         ^
              src/main.py + src/runtime_wiring.py
```

`src/main.py` is the production composition root, delegating assembly helpers
to `src/runtime_wiring.py` (which may only be imported by `src/main.py`).
Together they wire configuration, broker, portfolio, notification, event, and
transport collaborators without allowing an interface, application, domain, or
infrastructure module to import `main` or `runtime_wiring` (enforced by
`tests/architecture/test_boundaries.py`).

## Package ownership

| Package / Module | Owns |
| --- | --- |
| `src/main.py`, `src/runtime_wiring.py` | Composition root, runtime lifecycle, and dependency wiring. |
| `interfaces/` | Web, Telegram, and scheduler transport behavior. |
| `application/` | Portfolio, strategy execution, account selection, order reporting, and ports. |
| `domain/` | Strategy rules, portfolio transformations, order formatting, symbols, and value types. |
| `infrastructure/` | KIS, Toss, file, cache, state, logging, and external-service adapters. |
| `infrastructure/kis/kis_api/` | The isolated KIS vendor distribution. |

`infrastructure.event_pipe` owns Unix-socket event delivery and its bounded
writer queue. Dependency-free text formatting belongs to
`infrastructure.text_format`.

## Compatibility register

No compatibility module remains. The removed `broker.market_data`,
`broker.strategy_broker`, `broker.kis_broker`, `broker.toss_broker`,
`broker.toss_portfolio`, `data.data_service`, `strategy.execution_service`,
`core.runtime_control`, `core.web_server`,
`scheduler` forwarding modules, `telegram_bot`, `toss`, and data portfolio
forwarding surfaces (including `data.gsheet` and its legacy integration
sidecar) have zero production, test, script, and documentation consumers. The
retired `strategy.report_formatter` sidecar now documents the Telegram
formatter at its interface destination.

The retired `data.config_manager` and `data.calculate_weights` modules now
live at `infrastructure.config` and `domain.portfolio.weights` respectively.

`interfaces.web.create_web_app()` is a factory: each application owns its
dependencies, connection manager, event-loop callback, and lifespan. The
production composition root passes that exact application instance to
`start_web_server()`; no module-level web application or dependency registry is
used.

Telegram portfolio, memo, rebalancing, and runtime-control handlers are
registered with factory-owned application collaborators. Scheduler production
composition uses `SchedulerRunner`, `SchedulerOrderRunner`, and
`SchedulerPortfolioRunner` with injected dependencies (`portfolio_runner.py`
retains only a `REPORTS_DIR` default path constant and uses injected
`SchedulerReportDependencies.history_dir` at runtime).
