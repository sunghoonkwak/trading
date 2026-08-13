import logging
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))


def test_build_reconnection_network_diagnostic_reports_dns_results(monkeypatch):
    from infrastructure.kis import network_diagnostics

    def fake_getaddrinfo(host, _port, **_kwargs):
        if host == "ops.koreainvestment.com":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.10", 0))]
        raise socket.gaierror(-3, "Temporary failure in name resolution")

    monkeypatch.setattr(network_diagnostics.socket, "getaddrinfo", fake_getaddrinfo)

    diagnostic = network_diagnostics.build_reconnection_network_diagnostic()

    assert "ops.koreainvestment.com=resolved(203.0.113.10)" in diagnostic
    assert "api.telegram.org=dns-error([Errno -3] Temporary failure in name resolution)" in diagnostic


def test_log_reconnection_network_diagnostics_includes_attempt_and_dns_results(
    monkeypatch, caplog
):
    from infrastructure.kis import network_diagnostics

    monkeypatch.setattr(
        network_diagnostics,
        "build_reconnection_network_diagnostic",
        lambda: "ops.koreainvestment.com=dns-error(test failure)",
    )

    with caplog.at_level(logging.WARNING):
        network_diagnostics.log_reconnection_network_diagnostics(3)

    assert "[Network] Reconnect diagnostics (attempt 3)" in caplog.text
    assert "ops.koreainvestment.com=dns-error(test failure)" in caplog.text
