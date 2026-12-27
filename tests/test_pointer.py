"""Vox's own on-screen pointer: every click goes through it, and the user's mouse is put back.

Nothing is drawn or clicked: the pointer's helper and Quartz's posting are faked.
"""

import sys
from pathlib import Path

import pytest
import Quartz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vox import ax, overlay, targets, webdom  # noqa: E402
from vox import input as vox_input  # noqa: E402


@pytest.fixture
def seen(monkeypatch):
    """Everything that happened, in order."""
    log = []
    monkeypatch.setattr(overlay, "cursor_travel", lambda x, y: log.append(("pointer", x, y)))
    monkeypatch.setattr(vox_input, "target_pid", lambda: None)
    monkeypatch.setattr(vox_input, "_post", lambda ev, pid=None: log.append("post"))
    monkeypatch.setattr(vox_input, "_put_mouse_back", lambda was: log.append("mouse back"))
    monkeypatch.setattr(vox_input, "_hide_mouse", lambda hide: log.append("hide" if hide else "show"))
    monkeypatch.setattr(ax, "_load", lambda: None)
    monkeypatch.setattr(ax, "_focus_moved", lambda pid=None: None)
    monkeypatch.setattr(ax, "_LAST_TARGETS", [(None, "Export", (100, 200, 80, 20))])
    return log


CLICK = ["post"] * 3   # move, down, up


def test_click_by_number_uses_the_pointer(seen):
    assert ax.click_index(0) == ("clicked", "Export")
    assert seen == [("pointer", 140.0, 210.0), "hide", *CLICK, "mouse back", "show"]


def test_right_click_and_agent_clicks_use_the_pointer(seen):
    vox_input.click_at(5, 6, button="right")
    assert seen == [("pointer", 5, 6), "hide", *CLICK, "mouse back", "show"]


def test_the_mouse_comes_back_even_if_the_click_fails(seen, monkeypatch):
    def broken(ev, pid=None):
        raise OSError
    monkeypatch.setattr(vox_input, "_post", broken)
    with pytest.raises(OSError):
        vox_input.click_at(5, 6)
    assert seen[-2:] == ["mouse back", "show"]


def test_nothing_is_clicked_if_another_app_came_forward_meanwhile(seen, monkeypatch):
    answers = iter([None, "Terminal"])   # fine when it set off, not when it got there
    monkeypatch.setattr(ax, "_focus_moved", lambda pid=None: next(answers))
    assert ax.click_index(0) == ("focus_changed", "Terminal")
    assert "post" not in seen


def test_a_web_page_click_uses_the_pointer(seen, monkeypatch):
    monkeypatch.setattr(targets, "_LAST", [("web", "Safari", 0, (30, 25))])
    monkeypatch.setattr(webdom, "click", lambda app, i: seen.append("page click") or "Submit")
    assert targets.click_index(0) == ("clicked", "Submit")
    assert seen == [("pointer", 30, 25), "page click"]


def test_a_click_still_works_without_a_pointer(monkeypatch):
    def broken(msg):
        raise OSError
    monkeypatch.setattr(overlay, "_cursor_send", broken)
    overlay.cursor_travel(1, 2)


def test_the_tip_lands_on_the_point():
    x, y = overlay.cursor_origin(300, 200, 1000)
    assert (x + overlay._TIP, y + overlay._CURSOR_H - overlay._TIP) == (300, 800)
