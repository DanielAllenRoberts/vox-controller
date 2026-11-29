"""Vox knows its own app: the settings map matches the Swift catalog, OPEN VOX opens the right
vox:// link, and the screen agent says up front what it's missing (2026-11-29: "On it", then a
silent stop for want of an API key, and directions to a setting that didn't exist)."""

import re
from pathlib import Path

from vox import agent, app_map, assistant, executor

SWIFT = Path(__file__).resolve().parents[1] / "app/Sources/Vox/Views/Settings/SettingsCatalog.swift"


def _swift_catalog():
    body = SWIFT.read_text()
    body = body[body.index("static let tabs"):body.index("static let knownKeys")]
    out, tab, section = [], None, None
    for line in body.splitlines():
        if m := re.match(r"\s*\.(\w+): \[$", line):
            tab = m.group(1)
        elif m := re.search(r'\.init\(title: "([^"]+)"', line):
            section = m.group(1)
        elif m := re.search(r's\("(\w+)", "([^"]+)"', line):
            out.append((tab, section, m.group(1), m.group(2)))
    return out


def test_map_matches_the_app():
    ours = [(t, s, k, label) for t, secs in app_map.TABS for s, items in secs for k, label in items]
    assert ours == _swift_catalog()


def test_where_names_the_real_place():
    assert app_map.where("agent_enabled") == "Settings → Brains → Screen agent → “Allow multi-step tasks”"


def test_block_carries_live_values_and_key_status(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    b = app_map.block()
    assert "[agent_enabled=" in b and "ANTHROPIC_API_KEY NOT set" in b and "Agents" in b


def _capture(monkeypatch):
    opened = []
    monkeypatch.setattr(app_map, "_open", lambda url: opened.append(url) or True)
    return opened


def test_open_vox_directive_opens_the_setting(monkeypatch):
    opened = _capture(monkeypatch)
    monkeypatch.setattr(assistant, "complete", lambda *a, **k: "OPEN VOX: Brains | agent_enabled")
    acted, msg = executor.execute("where do I turn on the screen agent")
    assert opened == ["vox://settings/brains?key=agent_enabled"]
    assert acted and "Allow multi-step tasks" in msg


def test_open_vox_page_and_tab(monkeypatch):
    opened = _capture(monkeypatch)
    assert app_map.open_target("Board").startswith("Opened")
    assert app_map.open_target("settings → listening").startswith("Opened")
    assert opened == ["vox://page/board", "vox://settings/listening"]


def test_agent_without_key_says_so_before_starting(monkeypatch):
    opened = _capture(monkeypatch)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(executor, "_setting", lambda k, d=None: True if k == "agent_enabled" else d)
    started = []
    monkeypatch.setattr(agent, "run_async", lambda *a, **k: started.append(a))
    acted, msg = executor._start_agent("send the message")
    assert not acted and not started
    assert "API key" in msg and opened == ["vox://settings/brains"]


def test_agent_switched_off_opens_its_setting(monkeypatch):
    opened = _capture(monkeypatch)
    monkeypatch.setattr(executor, "_setting", lambda k, d=None: False if k == "agent_enabled" else d)
    acted, msg = executor._start_agent("do a thing")
    assert not acted and "Allow multi-step tasks" in msg
    assert opened == ["vox://settings/brains?key=agent_enabled"]


def test_sentence_before_a_bare_command_is_dropped(monkeypatch):
    from vox import actions
    ran = []
    monkeypatch.setattr(actions, "handle", lambda c: ran.append(c) or "Pressed return.")
    monkeypatch.setattr(assistant, "complete",
                        lambda *a, **k: "The message is already typed in Slack, so this is just a send.\n\npress return")
    acted, _ = executor.execute("send the message we typed to daniel")
    assert acted and ran == ["press return"]
