# Telegram Daily Report Command (`src/interfaces/telegram/daily_report.py`)

Handles the `/daily_report [YYYYMMDD|YYYY-MM-DD]` Telegram command with strict
date validation and path-traversal / symlink containment checks under the
injected `history_dir`.
