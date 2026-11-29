"""Connect the user's coding agents (Claude Code, Codex) to Vox in one step.

The MCP servers, the alert hooks and the skill used to be wired in by hand from mcp/README.md,
and nothing in the app said so (user feedback 2026-11-29). ``status()`` reports what's set up for
each client, and ``install(client)`` does the rest. Both back the Agents page (``/api/agent-setup``)
and the voice command ("set up Vox in Claude Code"). What gets installed:

* **vox-speak** MCP server: a voice and a notification card. Always installed.
* **vox-control** MCP server: hands on the Mac. Only when ``control=True``: it clicks and types.
* **vox skill**: teaches the agent when and how to use the above.
* **Claude Code hooks** (Notification, Stop): "David needs your OK". Codex has no equivalent.
* **A note in the global instructions** (``~/.claude/CLAUDE.md`` / ``~/.codex/AGENTS.md``), when
  ``note=True``: the skill only loads when the agent thinks it's relevant, so without this a session
  can go its whole run without saying a word. Kept between markers, so it's updated or removed in
  place and nothing else in the file is touched.

Servers are registered at user scope with this engine's own Python and absolute script paths, so
they work from any project folder, from a checkout or the app's bundled engine alike.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from vox.config import CONFIG

MCP_DIR = Path(__file__).resolve().parents[2] / "mcp"
SKILL_SRC = MCP_DIR / "skill" / "vox" / "SKILL.md"
HOME = Path.home()
CLAUDE_JSON = HOME / ".claude.json"
CLAUDE_SETTINGS = HOME / ".claude" / "settings.json"
CODEX_CONFIG = HOME / ".codex" / "config.toml"
SKILL_DIRS = {"claude": HOME / ".claude" / "skills" / "vox", "codex": HOME / ".codex" / "skills" / "vox"}
NOTE_FILES = {"claude": HOME / ".claude" / "CLAUDE.md", "codex": HOME / ".codex" / "AGENTS.md"}
NOTE_START, NOTE_END = "<!-- vox:start -->", "<!-- vox:end -->"
NOTE = f"""{NOTE_START}
## Vox (voice assistant on this Mac)

The user runs Vox and is often away from the terminal. Use the vox-speak tools (see the `vox` skill):
- At the start of a session, call `register_agent` with your name (pick a short first name if you have none).
- When you finish a task, call `announce_done` with one spoken sentence: what changed, whether tests pass.
- When you're blocked or need a decision, call `speak` with a short question they can answer by voice.
- Spoken text is plain English only: no code, paths, commands or URLs.
{NOTE_END}"""
SERVERS = {"vox-speak": "vox_speak_server.py", "vox-control": "vox_control_server.py"}
CLIENTS = {"claude": "Claude Code", "codex": "Codex"}
_HOOK_EVENTS = ("Notification", "Stop")


def _hook_url() -> str:
    return f"http://127.0.0.1:{getattr(CONFIG, 'dashboard_port', 8765)}/api/agents/event"


def _cli(client: str) -> str | None:
    found = shutil.which(client)
    if found:
        return found
    for p in (HOME / ".local/bin" / client, Path("/opt/homebrew/bin") / client, Path("/usr/local/bin") / client):
        if p.exists():
            return str(p)
    return None


def _command(server: str) -> list[str]:
    return [sys.executable, str(MCP_DIR / SERVERS[server])]


# ------------------------------------------------------------------ what's there

def _claude_servers() -> dict:
    try:
        return json.loads(CLAUDE_JSON.read_text()).get("mcpServers") or {}
    except Exception:
        return {}


def _codex_servers() -> set[str]:
    try:
        text = CODEX_CONFIG.read_text()
    except Exception:
        return set()
    found = set()
    for name in SERVERS:
        if f"[mcp_servers.{name}]" in text or f'[mcp_servers."{name}"]' in text:
            found.add(name)
    return found


def _claude_hooks_ok() -> bool:
    try:
        hooks = json.loads(CLAUDE_SETTINGS.read_text()).get("hooks") or {}
    except Exception:
        return False
    url = _hook_url()
    return all(any(h.get("url") == url for m in hooks.get(ev, []) for h in m.get("hooks", []))
               for ev in _HOOK_EVENTS)


def _tilde(path: Path) -> str:
    try:
        return "~/" + str(path.relative_to(HOME))
    except ValueError:
        return str(path)


def _note_ok(client: str) -> bool:
    try:
        return NOTE_START in NOTE_FILES[client].read_text()
    except Exception:
        return False


def _set_note(client: str, on: bool) -> None:
    path = NOTE_FILES[client]
    text = path.read_text() if path.exists() else ""
    if NOTE_START in text and NOTE_END in text:   # take out the old copy, whatever it says
        a, b = text.index(NOTE_START), text.index(NOTE_END) + len(NOTE_END)
        text = (text[:a].rstrip("\n") + "\n\n" + text[b:].lstrip("\n")).strip("\n")
        text = text + "\n" if text else ""
    if on:
        text = (text.rstrip("\n") + "\n\n" if text.strip() else "") + NOTE + "\n"
    if path.exists() or on:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            shutil.copyfile(path, path.with_name(f"{path.name}.vox-backup-{int(time.time())}"))
        path.write_text(text)


def status() -> dict:
    """{client: {name, cli, servers: {name: bool}, skill, hooks (None = n/a), ready}}."""
    out = {}
    for client, name in CLIENTS.items():
        if client == "claude":
            have = set(_claude_servers())
            hooks = _claude_hooks_ok()
        else:
            have = _codex_servers()
            hooks = None
        servers = {s: s in have for s in SERVERS}
        skill = (SKILL_DIRS[client] / "SKILL.md").is_file()
        out[client] = {
            "name": name, "cli": bool(_cli(client)), "servers": servers, "skill": skill,
            "note": _note_ok(client), "noteFile": _tilde(NOTE_FILES[client]),
            "hooks": hooks, "ready": servers["vox-speak"] and skill and hooks is not False,
        }
    return out


# ------------------------------------------------------------------ setting it up

def _run(args: list[str]) -> tuple[bool, str]:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=60)
        return r.returncode == 0, (r.stderr or r.stdout).strip()
    except Exception as exc:
        return False, str(exc)


def _install_skill(client: str) -> None:
    dest = SKILL_DIRS[client]
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SKILL_SRC, dest / "SKILL.md")


def _install_claude_hooks() -> None:
    try:
        data = json.loads(CLAUDE_SETTINGS.read_text()) if CLAUDE_SETTINGS.exists() else {}
    except Exception as exc:
        raise RuntimeError(f"~/.claude/settings.json isn't valid JSON, so I left it alone ({exc})") from exc
    if CLAUDE_SETTINGS.exists():
        shutil.copyfile(CLAUDE_SETTINGS, CLAUDE_SETTINGS.with_name(f"settings.json.vox-backup-{int(time.time())}"))
    hooks = data.setdefault("hooks", {})
    url = _hook_url()
    for ev in _HOOK_EVENTS:
        entries = hooks.setdefault(ev, [])
        if not any(h.get("url") == url for m in entries for h in m.get("hooks", [])):
            entries.append({"matcher": "", "hooks": [{"type": "http", "url": url, "timeout": 5}]})
    CLAUDE_SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    CLAUDE_SETTINGS.write_text(json.dumps(data, indent=2) + "\n")


def install(client: str, control: bool = False, note: bool = True) -> dict:
    """Set Vox up in ``client`` ('claude' | 'codex'). Returns {ok, message, done: [..], failed: [..]}."""
    client = (client or "").strip().lower()
    if client not in CLIENTS:
        return {"ok": False, "message": f"I don't know how to set up {client!r}.", "done": [], "failed": []}
    name = CLIENTS[client]
    cli = _cli(client)
    if not cli:
        return {"ok": False, "done": [], "failed": [f"{name} isn't installed"],
                "message": f"{name} isn't installed on this Mac, so there's nothing to connect yet."}
    done, failed = [], []
    wanted = ["vox-speak"] + (["vox-control"] if control else [])
    for server in wanted:
        cmd = _command(server)
        if client == "claude":
            _run([cli, "mcp", "remove", "--scope", "user", server])  # re-add: the path may have moved
            ok, err = _run([cli, "mcp", "add", "--scope", "user", server, "--", *cmd])
        else:
            _run([cli, "mcp", "remove", server])
            ok, err = _run([cli, "mcp", "add", server, "--", *cmd])
        (done if ok else failed).append(server if ok else f"{server} ({err[:120]})")
    try:
        _install_skill(client)
        done.append("skill")
    except Exception as exc:
        failed.append(f"skill ({exc})")
    try:
        _set_note(client, note)
        if note:
            done.append(f"note in {_tilde(NOTE_FILES[client])}")
    except Exception as exc:
        failed.append(f"global instructions note ({exc})")
    if client == "claude":
        try:
            _install_claude_hooks()
            done.append("alert hooks")
        except Exception as exc:
            failed.append(f"alert hooks ({exc})")
    if failed:
        msg = f"Set up part of Vox in {name}. These didn't work: {', '.join(failed)}."
    else:
        extra = " with control of the Mac" if control else ""
        where = f" I also added a short Vox note to {_tilde(NOTE_FILES[client])}." if note else ""
        msg = (f"Vox is set up in {name}{extra}. Start a new {name} session and it can talk to you"
               f"{' and drive the Mac' if control else ''}.{where}")
    return {"ok": not failed, "message": msg, "done": done, "failed": failed}


def install_from_voice(request: str) -> str:
    """The CONNECT AGENTS directive: '<claude|codex|all> | control'. Returns what to say."""
    target, _, flags = (request or "").partition("|")
    t = target.strip().lower()
    control = "control" in flags.lower() or "control" in t
    note = "no note" not in flags.lower()
    clients = [c for c in CLIENTS if c in t or CLIENTS[c].lower() in t]
    if not clients or "all" in t or "both" in t:
        clients = [c for c in CLIENTS if _cli(c)] or ["claude"]
    return " ".join(install(c, control, note)["message"] for c in clients)
