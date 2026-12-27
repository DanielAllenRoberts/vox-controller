"""Leaving dictation: "stop typing" goes back to where you were, "go to sleep" goes idle.

"Go to sleep" used to return to control mode, which kept listening and sent the next thing said in
the room to the brain. The mic, the recognisers and the sounds are faked.
"""

import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vox.config import CONFIG  # noqa: E402
from vox.core import loop  # noqa: E402


@pytest.fixture
def leave(monkeypatch):
    typed = []
    monkeypatch.setattr(loop.sounds, "play", lambda *a, **k: None)
    monkeypatch.setattr(loop, "_flush", lambda *a, **k: None)
    monkeypatch.setattr(loop, "capture_utterance", lambda *a, **k: b"audio")
    monkeypatch.setattr(loop.actions, "dictate", typed.append)

    def run(*heard, fast=None):
        words = iter(heard)
        monkeypatch.setattr(loop, "_dictation_control", lambda *a: fast)
        monkeypatch.setattr(loop, "_transcribe", lambda *a: next(words))
        end = loop._dictation_mode(None, CONFIG, None, NS(emit=lambda *a: None), return_to="control")
        return end, typed
    return run


def test_go_to_sleep_goes_idle(leave):
    assert leave("see you at one", "Go to sleep") == (None, ["see you at one"])


def test_stop_typing_goes_back_to_control(leave):
    assert leave("Stop typing.") == ("control", [])
    assert leave(fast="stop typing") == ("control", [])


def test_sleep_words_inside_a_sentence_are_typed(leave):
    said = "Thanks, I'll see you later on Friday"
    assert leave(said, "Go to sleep") == (None, [said])


def test_every_stop_phrase_works_in_both_lanes(leave):
    for phrase in CONFIG.dictate_stop_phrases:
        assert leave(phrase) == ("control", []), phrase
        assert leave(fast=phrase) == ("control", []), phrase


def test_going_back_to_control_after_dictation_adds_no_second_sound(monkeypatch):
    played, modes = [], iter(["dictation", None])
    monkeypatch.setattr(loop.sounds, "play", played.append)
    monkeypatch.setattr("vox.runtime.set_mode", lambda *a: None)
    monkeypatch.setattr(loop, "_control_mode", lambda *a: next(modes))
    monkeypatch.setattr(loop, "_dictation_mode", lambda *a, return_to=None: return_to)
    loop._run_modes("control", None, CONFIG, None, None, None)
    assert played == [CONFIG.sound_control]  # on the way in only, not again after dictation
    assert next(modes, "both used") == "both used"


def test_a_spare_stop_typing_is_spotted_but_a_request_is_not():
    assert loop._is_spent_dictation_control("Stop typing.")
    assert not loop._is_spent_dictation_control("stop typing and open Safari")
