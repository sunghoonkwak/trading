import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from infrastructure import system_state


def test_kis_ready_reflects_worker_and_auth_state():
    try:
        system_state.update_kis_state(
            thread_status=system_state.ThreadStatus.NOT_STARTED,
            auth_status=system_state.AuthStatus.NOT_AUTHENTICATED,
        )

        assert system_state.is_kis_ready() is False

        system_state.update_kis_state(
            thread_status=system_state.ThreadStatus.RUNNING,
            auth_status=system_state.AuthStatus.AUTHENTICATED,
        )

        assert system_state.is_kis_ready() is True
    finally:
        system_state.update_kis_state(
            thread_status=system_state.ThreadStatus.NOT_STARTED,
            auth_status=system_state.AuthStatus.NOT_AUTHENTICATED,
        )


def test_toss_state_tracks_websocket_status_and_error():
    try:
        system_state.update_toss_state(
            ws_status=system_state.WebSocketStatus.CONNECTED,
            last_error=None,
        )
        state = system_state._manager.get_toss()
        assert state.ws_status == system_state.WebSocketStatus.CONNECTED
        assert state.last_error is None

        system_state.update_toss_state(
            ws_status=system_state.WebSocketStatus.RECONNECTING,
            last_error="connection lost",
        )
        state = system_state._manager.get_toss()
        assert state.ws_status == system_state.WebSocketStatus.RECONNECTING
        assert state.last_error == "connection lost"
    finally:
        system_state.update_toss_state(
            ws_status=system_state.WebSocketStatus.DISCONNECTED,
            last_error=None,
        )
