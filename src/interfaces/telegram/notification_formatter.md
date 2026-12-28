# Telegram Notification Formatter (`src/interfaces/telegram/notification_formatter.py`)

Renders channel-neutral `application.ports.OperatorNotification` values into
HTML-escaped Telegram messages so infrastructure adapters never embed Telegram
markup directly.
