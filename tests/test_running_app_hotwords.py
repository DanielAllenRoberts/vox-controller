"""Whisper is biased toward the apps actually running, not only a hand-written list.

"open zen" was heard as "opens in" twice: Zen wasn't on the curated hotword list.
"""

from types import SimpleNamespace

from vox import actions
from vox.core import loop


def test_running_apps_join_the_hotwords(monkeypatch):
    monkeypatch.setattr(actions, "running_apps", lambda: ["zen", "Vox", "Google Chrome", "Rex"])
    monkeypatch.setattr(loop, "_RUNNING", (0.0, ""))
    words = loop._hotwords(SimpleNamespace(command_hotwords="switch chrome slack")).split()
    assert "zen" in words and "rex" in words and "google" in words
    assert "vox" not in words                      # never bias toward the wake word
    assert words.count("chrome") == 1 and words[:3] == ["switch", "chrome", "slack"]
