"""One-step setup of Vox in Claude Code / Codex (vox.agent_setup), against a fake home and CLI."""

import json
import os
import stat

from vox import agent_setup as s


def _fake_home(tmp_path, monkeypatch, settings=None):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    if settings is not None:
        (home / ".claude" / "settings.json").write_text(json.dumps(settings))
    log = tmp_path / "calls.log"
    cli = tmp_path / "bin" / "claude"
    cli.parent.mkdir()
    # A fake `claude` that records its args and registers servers in ~/.claude.json like the real one.
    cli.write_text(f"""#!/usr/bin/env python3
import json, sys, pathlib
open({str(log)!r}, "a").write(" ".join(sys.argv[1:]) + "\\n")
p = pathlib.Path({str(home / '.claude.json')!r})
d = json.loads(p.read_text()) if p.exists() else {{}}
a = sys.argv[1:]
if a[:2] == ["mcp", "add"]:
    d.setdefault("mcpServers", {{}})[a[4]] = {{"command": a[6], "args": a[7:]}}
p.write_text(json.dumps(d))
""")
    cli.chmod(cli.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(s, "HOME", home)
    monkeypatch.setattr(s, "CLAUDE_JSON", home / ".claude.json")
    monkeypatch.setattr(s, "CLAUDE_SETTINGS", home / ".claude" / "settings.json")
    monkeypatch.setattr(s, "CODEX_CONFIG", home / ".codex" / "config.toml")
    monkeypatch.setattr(s, "NOTE_FILES", {"claude": home / ".claude/CLAUDE.md", "codex": home / ".codex/AGENTS.md"})
    monkeypatch.setattr(s, "SKILL_DIRS", {"claude": home / ".claude/skills/vox", "codex": home / ".codex/skills/vox"})
    monkeypatch.setattr(s, "_cli", lambda c: str(cli) if c == "claude" else None)
    return home, log


def test_install_claude_sets_up_everything_and_keeps_existing_settings(tmp_path, monkeypatch):
    home, log = _fake_home(tmp_path, monkeypatch, settings={"theme": "auto", "hooks": {"Stop": []}})
    res = s.install("claude")
    assert res["ok"], res
    st = s.status()["claude"]
    assert st["ready"] and st["servers"] == {"vox-speak": True, "vox-control": False}
    data = json.loads((home / ".claude/settings.json").read_text())
    assert data["theme"] == "auto"
    assert all(data["hooks"][ev][0]["hooks"][0]["url"].endswith("/api/agents/event") for ev in ("Notification", "Stop"))
    assert list((home / ".claude").glob("settings.json.vox-backup-*"))
    assert "--scope user vox-speak" in log.read_text()
    # Running it again doesn't duplicate the hooks.
    s.install("claude")
    data = json.loads((home / ".claude/settings.json").read_text())
    assert len(data["hooks"]["Notification"]) == 1


def test_control_is_opt_in(tmp_path, monkeypatch):
    _fake_home(tmp_path, monkeypatch)
    s.install("claude", control=True)
    assert s.status()["claude"]["servers"]["vox-control"]


def test_missing_client_is_reported(tmp_path, monkeypatch):
    _fake_home(tmp_path, monkeypatch)
    res = s.install("codex")
    assert not res["ok"] and "isn't installed" in res["message"]


def test_bad_settings_json_is_left_alone(tmp_path, monkeypatch):
    home, _ = _fake_home(tmp_path, monkeypatch)
    (home / ".claude/settings.json").write_text("{not json")
    res = s.install("claude")
    assert not res["ok"] and "alert hooks" in " ".join(res["failed"])
    assert (home / ".claude/settings.json").read_text() == "{not json"


def test_voice_request(tmp_path, monkeypatch):
    _fake_home(tmp_path, monkeypatch)
    assert s.install_from_voice("claude").startswith("Vox is set up in Claude Code")
    assert "control" in s.install_from_voice("claude | control")


def test_global_note_is_added_once_and_removable(tmp_path, monkeypatch):
    home, _ = _fake_home(tmp_path, monkeypatch)
    md = home / ".claude/CLAUDE.md"
    md.write_text("# My rules\n\nUse tabs.\n")
    s.install("claude")
    s.install("claude")
    text = md.read_text()
    assert text.startswith("# My rules\n\nUse tabs.\n") and text.count(s.NOTE_START) == 1
    assert s.status()["claude"]["note"]
    s.install("claude", note=False)
    assert md.read_text() == "# My rules\n\nUse tabs.\n"
