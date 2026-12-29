"""Working alongside the screen agent, Skydive-style (docs/plan/skydive).

Esc twice stops a run (one Esc only pauses it); using the mouse or keyboard pauses it until you're
still again; what you say mid-run reaches its next step; it asks before a send / delete / quit.

Runs under pytest, or standalone:  .venv/bin/python tests/test_agent_skydive.py
No screen, mic, network or API key: the model, the screen and the actions are faked.
"""

import json
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vox import agent, agent_live, overlay  # noqa: E402

# --- input: Esc twice, taking over --------------------------------------------------------------


def _watch():
    stops = []
    agent_live.start(on_stop=lambda: stops.append(1))
    return agent_live.Watch(), stops


def test_one_esc_pauses_two_stop():
    w, stops = _watch()
    w.tick(10.0, True, (0, 0), False, 99)
    w.tick(10.1, False, (0, 0), False, 99)
    assert stops == [] and agent_live.held(now=10.2)
    w.tick(10.5, True, (0, 0), False, 99)
    assert stops == [1]


def test_esc_presses_far_apart_do_not_stop():
    w, stops = _watch()
    w.tick(10.0, True, (0, 0), False, 99)
    w.tick(10.1, False, (0, 0), False, 99)
    w.tick(12.0, True, (0, 0), False, 99)
    assert stops == []


def test_the_agents_own_esc_is_not_the_user():
    w, stops = _watch()
    with agent_live.acting():
        w.tick(time.monotonic(), True, (0, 0), False, 99)
        w.tick(time.monotonic(), False, (0, 0), False, 99)
        w.tick(time.monotonic(), True, (0, 0), False, 99)
    assert stops == [] and not agent_live.held()


def test_moving_the_mouse_pauses_but_a_nudge_does_not():
    w, _ = _watch()
    w.tick(10.0, False, (100, 100), False, 99)
    w.tick(10.1, False, (120, 110), False, 99)  # 22 pt: a nudge
    assert not agent_live.held(now=10.2)
    w.tick(10.2, False, (300, 100), False, 99)
    assert agent_live.held(now=10.3) and not agent_live.held(now=10.2 + agent_live.RESUME_AFTER + 0.1)


def test_the_agent_moving_the_cursor_is_not_a_takeover():
    w, _ = _watch()
    w.tick(time.monotonic(), False, (100, 100), False, 99)
    with agent_live.acting():
        w.tick(time.monotonic(), False, (900, 700), False, 99)
    w.tick(time.monotonic(), False, (905, 700), False, 99)
    assert not agent_live.held()


def test_clicking_or_typing_pauses():
    w, _ = _watch()
    w.tick(10.0, False, None, True, 99)
    assert agent_live.held(now=10.1)
    w2, _ = _watch()
    w2.tick(20.0, False, None, False, 0.05)
    assert agent_live.held(now=20.1)


# --- review -------------------------------------------------------------------------------------


def test_review_rules():
    nr = agent_live.needs_review
    assert nr("click_element", {"label": "Send"})
    assert nr("click_element", {"label": "Move to Trash"})
    assert nr("click_element", {"label": "Settings"}) is None
    assert nr("computer", {"action": "left_click"}, label="Delete") == 'click "Delete"'
    assert nr("computer", {"action": "left_click"}, label="Inbox") is None
    assert nr("computer", {"action": "key", "text": "Return"}, app="Slack")
    assert nr("computer", {"action": "key", "text": "Return"}, app="Safari") is None
    assert nr("computer", {"action": "key", "text": "cmd+q"})
    assert nr("computer", {"action": "key", "text": "cmd+c"}) is None
    assert nr("type_text", {"text": "see you then\n"}, app="Messages")
    assert nr("type_text", {"text": "see you then"}, app="Messages") is None
    assert nr("run_command", {"command": "quit Spotify"})
    assert nr("type_text", {"text": "hi", "sensitive": True, "reason": "send it to Sam"}) == "send it to Sam"


def test_yes_answers_a_pending_review_and_anything_else_steers():
    agent_live.start(on_stop=lambda: None)
    got = {}
    t = threading.Thread(target=lambda: got.setdefault("ok", agent_live.ask("send it", 5, lambda: False)))
    import vox.tts
    real, vox.tts.speak = vox.tts.speak, lambda *a, **k: None
    try:
        t.start()
        for _ in range(50):
            if agent_live.review_pending():
                break
            time.sleep(0.02)
        assert agent_live.review_pending() == "send it"
        agent_live.hear("actually use the work account")  # not an answer: a note
        assert agent_live.review_pending() == "send it"
        agent_live.hear("yes")
        t.join(2)
    finally:
        vox.tts.speak = real
    assert got["ok"] is True
    assert agent_live.take_notes() == ["actually use the work account"]


# --- the loop, with a fake model ----------------------------------------------------------------


def _tool(id_, name, inp):
    return NS(type="tool_use", id=id_, name=name, input=inp)


class FakeStream:
    """One reply, written a block at a time like the SDK's stream. A callable in ``blocks`` runs when
    the stream reaches it; a block with ``written`` had its input cut off there."""

    def __init__(self, blocks):
        self.blocks = blocks

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        for b in self.blocks:
            if callable(b):
                b()
                continue
            yield NS(type="content_block_start")
            if b.type == "tool_use":
                yield NS(type="input_json", partial_json=getattr(b, "written", None) or json.dumps(b.input))
            yield NS(type="content_block_stop", content_block=b)

    def get_final_message(self):
        return NS(content=[b for b in self.blocks if not callable(b)], stop_reason="end_turn", usage=None)


class FakeClient:
    """Plays back scripted replies (a callable makes one on the spot) and keeps every request."""

    def __init__(self, replies, after_first=None):
        self.replies, self.sent, self.after_first = list(replies), [], after_first
        self.beta = NS(messages=NS(stream=self._stream))

    def _stream(self, **kw):
        import copy
        self.sent.append(copy.deepcopy(kw["messages"]))
        if len(self.sent) == 1 and self.after_first:
            self.after_first()  # something the user does while the model is thinking
        return FakeStream(self.replies.pop(0))


def _run(client, ask=None):
    """agent.run against ``client``, with the screen, the actions and the input watcher faked."""
    png = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    png.write(b"\x89PNG fake")
    png.close()
    acted = []
    saved = {k: getattr(agent, k) for k in ("_client", "capture", "_act", "_setting")}
    saved_live = {k: getattr(agent_live, k) for k in ("watch", "ask")}
    agent._client = lambda: client
    agent.capture = lambda: agent.Screen(png.name, 100, 100, 1, 1, 0, 0)
    agent._act = lambda name, inp, screen: (acted.append((name, inp)) or ("ok", True))
    agent._setting = lambda k, fb: {"agent_enabled": True}.get(k, fb)
    agent_live.watch = lambda stop: None
    overlay.cursor_hold, real_hold = lambda on: None, overlay.cursor_hold
    if ask:
        agent_live.ask = ask
    try:
        result = agent.run("send Sam the notes")
    finally:
        overlay.cursor_hold = real_hold
        for k, v in saved.items():
            setattr(agent, k, v)
        for k, v in saved_live.items():
            setattr(agent_live, k, v)
    return result, acted


def test_a_no_at_review_means_it_is_not_done():
    client = FakeClient([[_tool("t1", "click_element", {"label": "Send"})],
                         [NS(type="text", text="I didn't send it.")]])
    result, acted = _run(client, ask=lambda what, timeout, stopped: False)
    assert acted == []
    assert result == (False, "I didn't send it.")
    assert client.sent[-1][-1]["content"][0]["content"] == agent._DECLINED


def test_what_you_say_mid_run_reaches_the_next_step():
    client = FakeClient([[_tool("t1", "click_element", {"label": "Compose"})],
                         [NS(type="text", text="DONE")]],
                        after_first=lambda: agent_live.steer("use the work account"))
    result, acted = _run(client)
    assert acted == [("click_element", {"label": "Compose"})]
    assert "use the work account" in str(client.sent[1][-1]["content"])
    assert result == (True, agent.SILENT_DONE)


def test_a_takeover_skips_the_rest_of_the_batch():
    client = FakeClient([[_tool("t1", "click_element", {"label": "A"}),
                          _tool("t2", "click_element", {"label": "B"})],
                         [NS(type="text", text="DONE")]],
                        after_first=lambda: agent_live.hold(0.2))
    result, acted = _run(client)
    assert acted == []  # both were planned on a screen the user then changed
    second = client.sent[1][-1]["content"]
    assert [b["content"] for b in second[:2]] == [agent._SKIPPED, agent._SKIPPED]
    assert "used the mouse or keyboard" in str(second)


def test_each_action_runs_as_soon_as_it_is_written():
    seen, real = [], agent._run_tool
    agent._run_tool = lambda tu, *a: (seen.append(tu.input["label"]), real(tu, *a))[1]
    at = []
    try:
        client = FakeClient([[_tool("t1", "click_element", {"label": "A"}),
                              lambda: at.append(list(seen)),  # the model is still writing the second
                              _tool("t2", "click_element", {"label": "B"})],
                             [NS(type="text", text="DONE")]])
        _, acted = _run(client)
    finally:
        agent._run_tool = real
    assert at == [["A"]]
    assert [i["label"] for _, i in acted] == ["A", "B"]
    assert [b["tool_use_id"] for b in client.sent[1][-1]["content"]] == ["t1", "t2"]


def test_a_call_cut_off_half_way_does_not_run():
    cut = _tool("t1", "type_text", {"text": "rm -r"})
    cut.written = '{"text": "rm -r'
    client = FakeClient([[cut], [NS(type="text", text="DONE")]])
    _, acted = _run(client)
    assert acted == []
    assert client.sent[1][-1]["content"][0]["content"] == agent._CUT_SHORT


def test_stop_ends_the_run_while_the_model_is_still_writing():
    client = FakeClient([[_tool("t1", "click_element", {"label": "A"}), agent._abort.set,
                          _tool("t2", "click_element", {"label": "B"})]])
    result, acted = _run(client)
    assert [i["label"] for _, i in acted] == ["A"]
    assert result == (True, "Stopped.") and len(client.sent) == 1


def test_a_follow_up_is_told_what_the_last_task_did():
    agent._session.clear()
    client = FakeClient([[NS(type="text", text="Sent Sam the notes.")]])
    _run(client)
    client2 = FakeClient([[NS(type="text", text="DONE")]])
    _run(client2)
    first = client2.sent[0][0]["content"][0]["text"]
    assert "send Sam the notes → Sent Sam the notes." in first
    agent._session[:] = [(time.monotonic() - 10_000, "old task", "done")]
    assert agent._session_context() == ""  # an old session doesn't leak into a new one


def test_screenshots_go_as_jpeg():
    f = tempfile.NamedTemporaryFile(suffix=".jpg", delete=False)
    f.write(b"\xff\xd8 fake")
    f.close()
    assert agent._image_block(f.name)["source"]["media_type"] == "image/jpeg"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)


def test_a_narrated_done_stays_quiet():
    # Seen live: "E1 through E10 now contain the numbers 1 through 10.\n\nDONE" was read aloud.
    client = FakeClient([[_tool("t1", "click_element", {"label": "E1"})],
                         [NS(type="text", text="E1 through E10 now contain the numbers 1 through 10.\n\nDONE")]])
    result, _ = _run(client)
    assert result == (True, agent.SILENT_DONE)
    assert agent._session[-1][2] == "E1 through E10 now contain the numbers 1 through 10."  # remembered


def test_a_real_answer_is_still_spoken():
    client = FakeClient([[NS(type="text", text="The total in E11 is 55.")]])
    result, _ = _run(client)
    assert result[1] == "The total in E11 is 55."


def test_the_tail_of_vox_own_reply_is_an_echo():
    import time
    from vox import tts
    tts._RECENT_SPEECH.append({"text": "E1 through E10 now contain the numbers 1 through 10. Done.",
                               "end": time.monotonic()})
    try:
        assert tts.is_echo("Done.")
        assert not tts.is_echo("yes")
    finally:
        tts._RECENT_SPEECH.pop()


def test_zoom_crops_the_full_resolution_capture(tmp_path, monkeypatch):
    # Seen live: computer(zoom) → "Error: Vox doesn't support the 'zoom' action."
    import subprocess
    raw = tmp_path / "raw.png"
    subprocess.run(["sips", "-s", "format", "png", "/System/Library/CoreServices/CoreTypes.bundle/"
                    "Contents/Resources/GenericDocumentIcon.icns", "--out", str(raw)], capture_output=True)
    if not raw.exists():
        import pytest
        pytest.skip("no sample image to crop")
    monkeypatch.setattr(agent, "_RAW_SHOT", str(raw))
    monkeypatch.setattr(agent, "_ZOOM_SHOT", str(tmp_path / "zoom.jpg"))
    w, h = agent._png_size(str(raw))
    screen = agent.Screen(str(raw), w // 2, h // 2, 1, 1, 0, 0)     # sent at half size
    assert agent._do_computer({"action": "zoom", "region": [0, 0, w // 4, h // 4]}, screen) == (agent._ZOOMED, False)
    assert agent._png_size(str(tmp_path / "zoom.jpg")) == (w // 2, h // 2)   # in raw pixels
