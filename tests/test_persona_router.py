"""The active persona (J.A.R.V.I.S. etc.) colours the router's own replies too, not just chat mode:
most of what Vox says comes from the router's CHAT:/CANT: lines, which used to be persona-less."""

from vox import assistant, executor
from vox.web import personalities


def test_router_gets_the_persona(monkeypatch):
    monkeypatch.setattr(assistant, "_active_persona", lambda: "You are J.A.R.V.I.S.")
    assert "J.A.R.V.I.S." in executor._router_system()


def test_no_persona_leaves_the_router_prompt_alone(monkeypatch):
    monkeypatch.setattr(assistant, "_active_persona", lambda: "")
    assert "YOUR PERSONALITY" not in executor._router_system()


def test_jarvis_preset_is_the_rewritten_one():
    jarvis = next(p for p in personalities.PRESETS if p["id"] == "jarvis")
    assert "sir" in jarvis["persona"] and jarvis["kokoroVoice"] == "bm_george"
