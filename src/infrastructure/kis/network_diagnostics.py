"""Network diagnostics for repeated KIS WebSocket reconnect failures."""

import logging
import socket

DNS_DIAGNOSTIC_HOSTS = (
    "ops.koreainvestment.com",
    "api.telegram.org",
)


def build_reconnection_network_diagnostic() -> str:
    """Summarize DNS availability for the KIS and Telegram endpoints."""
    results = []
    for host in DNS_DIAGNOSTIC_HOSTS:
        try:
            addresses = sorted(
                {result[4][0] for result in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
            )
            results.append(f"{host}=resolved({','.join(map(str, addresses))})")
        except socket.gaierror as error:
            results.append(f"{host}=dns-error({error})")
    return "; ".join(results)


def log_reconnection_network_diagnostics(attempt_number: int) -> None:
    """Log the network evidence needed to classify a repeated reconnect outage."""
    logging.warning(
        "[Network] Reconnect diagnostics (attempt %s): %s",
        attempt_number,
        build_reconnection_network_diagnostic(),
    )
