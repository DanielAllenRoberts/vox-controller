"""Dragging: by name in the app in front, and by the screen agent anywhere it can see. Nothing real moves."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vox import actions, agent, agent_live, settle  # noqa: E402
from vox import input as vox_input  # noqa: E402


def test_a_name_it_cannot_find_goes_to_the_brain(monkeypatch):
    spots = {"notes.txt": ("notes.txt", (10, 10))}
    monkeypatch.setattr(actions, "_resolve_point", spots.get)
    monkeypatch.setattr(vox_input, "drag", lambda *a: None)
    assert actions.failed(actions._drag("that notes thing||notes.txt"))
    assert actions.failed(actions._drag("notes.txt||my drive"))
    assert not actions.failed(actions._drag("notes.txt||notes.txt"))


def test_the_agent_can_drag_between_two_points(monkeypatch):
    done = []
    monkeypatch.setattr(vox_input, "drag", lambda *a: done.append(a))
    monkeypatch.setattr(agent, "_denied_app", lambda: None)
    monkeypatch.setattr(settle, "look", lambda: None)
    monkeypatch.setattr(settle, "wait", lambda *a: None)
    screen = agent.Screen("", 100, 100, 2, 2, 0, 0)
    call = {"action": "left_click_drag", "start_coordinate": [10, 20], "coordinate": [30, 40]}
    assert agent._do_computer(call, screen)[1] is True
    assert done == [(20, 40, 60, 80)]
    monkeypatch.setattr(agent, "_denied_app", lambda: "Terminal")
    assert agent._do_computer(call, screen)[1] is False and len(done) == 1


def test_the_agent_asks_before_dropping_on_the_trash():
    call = {"action": "left_click_drag"}
    assert agent_live.needs_review("computer", call, label="Trash")
    assert agent_live.needs_review("computer", call, label="Documents") is None
