# Scheduled portfolio report interface adapter

`portfolio_runner.py` creates the daily portfolio history and Telegram-facing
report from an injected `PortfolioReader`. Tuesday through Saturday collect
and report fresh data; Monday reuses Friday's saved report data; Sunday skips
the job.

History stays under the composition-provided
`SchedulerReportDependencies.history_dir` (`portfolio_history`); the module
retains `REPORTS_DIR` only as a default path constant and uses no runtime
module-global collaborator. Comparison output covers one day, week, and month,
with KRW and USD totals and the largest movers. Data timeouts remain visible
through the configured notification path.
