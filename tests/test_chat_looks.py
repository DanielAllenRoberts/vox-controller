"""In conversation, Vox looks at the screen instead of asking what the user is looking at."""

from vox import assistant, executor


def _chat(monkeypatch, reply, vision=True):
    seen = {"system": "", "asked": []}

    def complete(text, history=None, **k):
        seen["system"] = k["system"]
        return reply
    real = assistant._setting
    monkeypatch.setattr(assistant, "_setting", lambda k, d: vision if k == "screen_vision_enabled" else real(k, d))
    monkeypatch.setattr(assistant, "complete", complete)
    monkeypatch.setattr(assistant, "_focused_app", lambda: "SomeApp")
    monkeypatch.setattr(assistant, "_capture_from_user", lambda t: None)
    monkeypatch.setattr(executor, "look_at_screen", lambda q: seen["asked"].append(q) or "About ten minutes.")
    return seen, assistant.respond_turn("how long will this take?")


def test_a_look_is_answered_from_the_screen(monkeypatch):
    seen, reply = _chat(monkeypatch, "LOOK: how long is left? [OPEN]")
    assert seen["asked"] == ["how long is left?"]
    assert reply == ("About ten minutes.", False)
    assert "SomeApp" in seen["system"]


def test_an_ordinary_answer_does_not_look(monkeypatch):
    seen, reply = _chat(monkeypatch, "Hello! [OPEN]")
    assert not seen["asked"] and reply == ("Hello!", True)


def test_looking_is_not_offered_when_screen_vision_is_off(monkeypatch):
    seen, _ = _chat(monkeypatch, "Hello! [OPEN]", vision=False)
    assert "LOOK:" not in seen["system"]


def test_text_that_lacks_the_answer_hands_over_to_a_screenshot(monkeypatch):
    from vox import actions
    from vox.web import axtree
    monkeypatch.setattr(executor, "_setting", lambda k, d=None: "auto" if k == "screen_vision_mode" else True)
    monkeypatch.setattr(axtree, "snapshot_text", lambda: {"app": "SomeApp", "text": "window"})
    monkeypatch.setattr(assistant, "complete", lambda *a, **k: "I can't find that here. [BIG]")
    monkeypatch.setattr(actions, "capture_screen", lambda: "screen.png")
    monkeypatch.setattr(assistant, "look", lambda q, path, brain: "About ten minutes.")
    assert executor.look_at_screen("how long is left?") == "About ten minutes."
