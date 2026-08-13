# KIS Network Diagnostics

`network_diagnostics.py` records DNS-resolution evidence when the KIS
WebSocket has repeatedly failed to reconnect. It checks both the KIS WebSocket
host and Telegram's API host so operators can distinguish a KIS-only endpoint
problem from a broader DNS or network outage.

The checks run in the trading runtime's network namespace. They do not inspect
the Ubuntu host's Wi-Fi or NetworkManager state.
