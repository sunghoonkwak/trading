"""KIS WebSocket reconnection notification policy."""

from application.ports.contracts import OperatorNotification

RECONNECTION_ALERT_THRESHOLD = 3


def should_notify_reconnection_failure(attempt_number: int) -> bool:
    """Return True once repeated reconnect failures need operator attention."""
    return attempt_number >= RECONNECTION_ALERT_THRESHOLD


def should_notify_reconnection_success(failed_attempts: int) -> bool:
    """Return True only after a reconnect outage was already reported."""
    return failed_attempts >= RECONNECTION_ALERT_THRESHOLD


def build_reconnection_failure_message(
    attempt_number: int, error: object
) -> OperatorNotification:
    return OperatorNotification(
        emoji="❌",
        title="WebSocket Reconnection Failed",
        body_lines=(
            f"Attempt {attempt_number} failed.",
            f"Error: {error}",
        ),
    )


def build_reconnection_success_message(failed_attempts: int) -> OperatorNotification:
    return OperatorNotification(
        emoji="✅",
        title="WebSocket Reconnected",
        body_lines=(
            f"Successfully reconnected after {failed_attempts} failed attempt(s).",
        ),
    )
