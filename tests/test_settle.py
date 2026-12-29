"""vox.settle: go on as soon as the screen has reacted and gone still, never sooner than is safe.

Runs under pytest, or standalone:  .venv/bin/python tests/test_settle.py
The screen and the clock are faked.
"""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vox import settle  # noqa: E402

BLANK = np.zeros(16000, np.int16)


def _screen(value, cells=400):
    s = BLANK.copy()
    s[:cells] = value
    return s


def _waited(screen_at, react=0.4, before=BLANK):
    """Seconds wait() takes when the screen at time t is ``screen_at(t)``."""
    now = [0.0]
    settle.wait(before, react, look=lambda: screen_at(now[0]), clock=lambda: now[0],
                sleep=lambda s: now.__setitem__(0, now[0] + s))
    return now[0]


def test_a_quick_redraw_does_not_wait_the_full_time():
    assert 0.17 < _waited(lambda t: _screen(200 if t > 0.05 else 0)) < 0.25


def test_no_change_waits_as_long_as_before():
    assert 0.4 <= _waited(lambda t: BLANK) < 0.45


def test_a_late_reaction_is_still_waited_for():
    assert _waited(lambda t: _screen(200 if t > 0.3 else 0)) > 0.3 + settle.QUIET


def test_an_animation_is_waited_out():
    assert _waited(lambda t: _screen(int(min(t, 0.5) * 400))) > 0.5


def test_a_video_does_not_hold_it_up():
    assert _waited(lambda t: _screen(int(t * 1000) % 200)) < 0.4 + settle.EXTRA + 0.05


def test_a_blinking_cursor_is_not_a_reaction():
    assert 0.4 <= _waited(lambda t: _screen(200 * (int(t / 0.1) % 2), cells=3)) < 0.45


def test_no_screen_access_falls_back_to_the_fixed_wait():
    assert 0.4 <= _waited(lambda t: None, before=None) < 0.45
    assert 0.4 <= _waited(lambda t: None) < 0.45


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
