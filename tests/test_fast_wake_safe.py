"""Vosk's fast wake may only wake Vox: room talk snapped onto "quit vox" used to turn Vox off."""

from types import SimpleNamespace
from unittest import mock

from vox.wakeword.backends import WhisperWakeBackend


def _backend():
    phrases = [("control", ("take control",)), ("assistant", ("hey vox",)),
               ("quit", ("quit vox",)), ("restart", ("restart vox",)),
               ("dashboard", ("open dashboard",))]
    return WhisperWakeBackend(phrases, None, SimpleNamespace(sample_rate=16000), "")


def _heard(text):
    return mock.patch("vox.stt.vosk_recognizer.recognize", return_value={"text": text, "conf": 0.95})


def test_wake_phrases_still_fire_fast():
    with _heard("hey vox"):
        assert _backend()._fast_wake(b"") == "assistant"
    with _heard("take control"):
        assert _backend()._fast_wake(b"") == "control"


def test_quit_restart_and_dashboard_wait_for_whisper():
    for text in ("quit vox", "restart vox", "open dashboard"):
        with _heard(text):
            assert _backend()._fast_wake(b"") is None, text
