"""Vox notices you've stopped talking even in a room that is never quiet."""

import numpy as np
import pytest

from vox import audio
from vox.config import CONFIG

HUM = CONFIG.speech_rms * CONFIG.end_rms_ratio * 1.3    # louder than what counts as silence
VOICE = CONFIG.speech_rms * 6


def _frames(seconds_of_voice):
    n, per = CONFIG.frame_samples, CONFIG.sample_rate / CONFIG.frame_samples
    i = 0
    while True:
        level = VOICE if i < seconds_of_voice * per else HUM
        yield np.full(n, int(level), np.int16)
        i += 1


@pytest.fixture(autouse=True)
def _fixed_silence(monkeypatch):
    monkeypatch.setattr(audio, "_setting", lambda key, fallback: fallback)


def _heard(seconds_of_voice):
    return len(audio.capture_utterance(_frames(seconds_of_voice), CONFIG)) / CONFIG.sample_rate


def test_a_humming_room_does_not_hold_the_turn_open(monkeypatch):
    monkeypatch.setattr(audio, "_talking", lambda recent: audio.rms(recent[-1]) > HUM * 2)
    assert _heard(1) < 1 + CONFIG.silence_seconds + 0.2


def test_soft_speech_is_not_cut_off(monkeypatch):
    monkeypatch.setattr(audio, "_talking", lambda recent: True)
    assert _heard(1) > CONFIG.max_utterance_seconds - 0.2


def test_a_steady_hum_is_not_a_voice():
    noise = np.random.default_rng(1).normal(0, HUM, (12, CONFIG.frame_samples)).astype(np.int16)
    assert not audio._talking(list(noise))
