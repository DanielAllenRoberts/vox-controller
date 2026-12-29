"""Shared pytest setup.

Tests mustn't depend on, or reach, a real Vox the developer has open:
* vox-speak stays quiet when Vox isn't running (vox.running), so every test sees Vox as running,
  except the tests of that check itself.
* vox-speak hands its lines to the running Vox (vox.speak_client), so every test sees Vox as not
  answering, except the tests of that client itself.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


@pytest.fixture(autouse=True)
def _vox_is_running(request, monkeypatch):
    if request.module.__name__.endswith("test_quiet_when_vox_quit"):
        return
    from vox import running
    monkeypatch.setattr(running, "vox_running", lambda *a, **kw: True)


@pytest.fixture(autouse=True)
def _no_real_vox(request, monkeypatch):
    if request.module.__name__.endswith("test_speak_via_vox"):
        return
    from vox import speak_client
    monkeypatch.setattr(speak_client, "speak_via_vox", lambda *a, **kw: None)


@pytest.fixture(autouse=True)
def _no_command_history(monkeypatch):
    """Router tests run executor.execute with a stubbed brain; without this, every run wrote the
    test phrase into the real command history (data/commands.db), which Vox shows the brain as
    "what you just did" and learns new commands from."""
    from vox import executor
    monkeypatch.setattr(executor, "_observe", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def _no_real_missed_alerts(monkeypatch, tmp_path):
    """Alerts sent in tests aren't noted in the real data folder, for Vox to tell the user later."""
    from vox import missed
    monkeypatch.setattr(missed, "_STORE", tmp_path / "missed.json")


@pytest.fixture(autouse=True)
def _no_pointer_on_screen(monkeypatch):
    """Clicks in tests don't draw Vox's pointer, or wait for it."""
    from vox import overlay
    monkeypatch.setattr(overlay, "_cursor_send", lambda msg: False)
