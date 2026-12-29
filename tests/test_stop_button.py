"""The ■ button drops Vox to idle without saying anything to anyone.

It used to queue the phrase "terminate task" as if you had typed it. If the mode had already ended,
or you clicked while a long utterance was still recording, the phrase reached idle as a one-shot
and went to the brain ("'Terminate task' isn't a Vox command…"), once for every click (seen live
2026-12-15). Now it sets a flag that only the running mode acts on, and that a mode change clears.

Runs under pytest, or standalone without it:  .venv/bin/python tests/test_stop_button.py
"""

import sys
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np  # noqa: E402

from vox import audio, runtime  # noqa: E402
from vox.config import CONFIG  # noqa: E402


def _reset(mode: str) -> None:
    runtime.set_mode("starting")
    runtime.set_mode(mode)
    while runtime.take() is not None:
        pass


def test_stop_in_a_mode_queues_no_text():
    _reset("assistant")
    stopped = runtime.request_stop(sleep=True)
    assert "assistant mode" in stopped
    assert runtime.take() is None  # nothing for a mode, idle or the brain to read as speech
    assert runtime.leave_pending()


def test_many_clicks_are_one_stop():
    _reset("control")
    for _ in range(7):
        runtime.request_stop(sleep=True)
    assert runtime.take_leave() is True
    assert runtime.take_leave() is False


def test_never_leaks_into_idle_or_the_next_mode():
    _reset("assistant")
    runtime.request_stop(sleep=True)
    runtime.set_mode("idle")  # the mode ended on its own before taking it
    assert not runtime.leave_pending()
    runtime.request_stop(sleep=True)  # clicked in idle: just stops speech, nothing to leave
    assert not runtime.leave_pending()
    runtime.set_mode("control")
    assert not runtime.leave_pending()


def test_click_mid_utterance_ends_the_capture_at_once():
    _reset("assistant")
    loud = np.full(CONFIG.frame_samples, 8000, dtype=np.int16)
    fed = {"n": 0}

    def frames():
        while True:
            fed["n"] += 1
            if fed["n"] == 20:  # well into the recording: speech started on frame 1
                runtime.request_stop(sleep=True)
            if fed["n"] > 5000:
                raise AssertionError("capture kept recording after ■")
            yield loud

    with mock.patch.object(audio, "_talking", return_value=True):   # these frames stand in for speech
        assert audio.capture_utterance(frames(), CONFIG) is None
    assert fed["n"] <= 21
    assert runtime.take_leave()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
