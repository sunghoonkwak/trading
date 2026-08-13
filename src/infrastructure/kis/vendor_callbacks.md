# KIS Vendor Callbacks

`vendor_callbacks.py` registers application-owned runtime collaborators with
the isolated KIS vendor API. The composition root supplies credential loading,
local alert publication, and WebSocket-state publication before KIS startup.

Notification, logging, and reconnect message formatting remain infrastructure
responsibilities. Alert and state publication are best-effort, so callback
delivery failures cannot disrupt KIS vendor processing.

For every repeated-reconnect failure event (the vendor emits these from the
third failed attempt), the callbacks also log DNS diagnostics for the KIS and
Telegram endpoints. This gives the runtime log evidence of a KIS-only failure
versus a broader DNS or network outage without inspecting host Wi-Fi state.
