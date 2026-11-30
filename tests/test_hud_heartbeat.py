"""The indicator feed re-sends who's speaking even when it hasn't changed, as a heartbeat.

Without it, a socket that wedged without closing left the corner pill saying "Clive is speaking…"
long after Clive had finished: the feed only spoke up on a change, so silence looked normal.
"""


def test_hud_stream_repeats_speech_state_as_a_heartbeat(monkeypatch):
    from fastapi.testclient import TestClient
    from vox import runtime
    from vox.web import server

    monkeypatch.setattr(server, "HUD_HEARTBEAT", 0.1)
    monkeypatch.setattr(runtime, "speech_state", lambda: {"who": "", "paused": False})

    with TestClient(server.create_app()).websocket_connect("/api/hud/stream") as ws:
        assert ws.receive_json() == {"type": "state"}
        # Nothing changes, yet the state keeps coming.
        for _ in range(3):
            assert ws.receive_json() == {"type": "speech", "who": "", "paused": False}
