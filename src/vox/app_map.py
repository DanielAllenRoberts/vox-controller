"""Vox's map of its own app: the settings window and the main window's pages.

Vox used to describe its settings from guesswork ("look for the screen agent option") and could
not show them. This module gives the brain an exact, live picture of where every setting lives and
what it's set to (``block()``), and lets Vox open the app at that spot (``open_settings`` /
``open_page``) through the app's ``vox://`` links, with the setting highlighted.

``TABS`` mirrors ``app/Sources/Vox/Views/Settings/SettingsCatalog.swift``; ``tests/test_app_map.py``
fails if the two drift apart. Fully guarded: nothing here can break a command.
"""

from __future__ import annotations

import os
import subprocess
from urllib.parse import quote

# (tab id, [(section title, [(setting key, label shown in the app)])]), in the app's order.
TABS: list[tuple[str, list[tuple[str, list[tuple[str, str]]]]]] = [
    ("general", [
        ("Replies", [
            ("tts_enabled", "Speak replies"),
        ]),
        ("Notification card", [
            ("bubble_corner", "Position"),
            ("bubble_duration", "Stays on screen (seconds)"),
            ("bubble_max_width", "Width (points)"),
        ]),
        ("Coding agents", [
            ("agent_alerts", "When an agent is waiting for you"),
            ("agent_done_alerts", "Also tell me when an agent finishes"),
            ("team_projects_root", "Projects folder"),
            ("team_speak_updates", "Agents speak their updates"),
            ("team_auto_mode", "Agents run on auto"),
        ]),
        ("Reminders", [
            ("missed_recap", "Tell me what I missed"),
            ("reminders_wait_for_you", "Routines wait until I'm back"),
            ("reminder_away_minutes", "Away after (minutes)"),
        ]),
        ("You", [
            ("home_location", "Home location"),
        ]),
        ("Spending", [
            ("monthly_budget_usd", "Monthly budget (USD)"),
        ]),
    ]),
    ("listening", [
        ("Microphone", [
            ("input_device", "Input"),
            ("audio_aec", "Echo cancellation"),
        ]),
        ("Knowing when you've finished", [
            ("turn_detection", "End of sentence"),
            ("dictation_exit_on_silence", "Stop dictating after a long silence"),
            ("dictation_idle_exit_seconds", "Silence before dictation stops (seconds)"),
        ]),
        ("Interrupting Vox", [
            ("barge_in_enabled", "Interrupt by speaking"),
            ("tts_interruptible", "Stop speaking when interrupted"),
            ("interrupt_slow_calls_only", "Only while it's thinking for a while"),
            ("interrupt_min_words", "Words needed to interrupt"),
            ("interrupt_min_seconds", "Speech needed to interrupt (seconds)"),
        ]),
        ("Recognition", [
            ("vosk_commands_enabled", "Instant commands"),
            ("idle_speech_gate", "Ignore non-speech sounds while idle"),
            ("idle_speech_gate_ms", "Speech needed to listen (ms)"),
            ("fast_wake", "Fast wake"),
            ("idle_wake_precheck", "Quick wake-word check while idle"),
        ]),
    ]),
    ("voice", [
        ("Vox's voice", [
            ("tts_engine", "Voice engine"),
            ("kokoro_voice", "Voice"),
        ]),
        ("Your agents' voice", [
            ("mcp_tts_engine", "Voice engine"),
            ("mcp_kokoro_voice", "Natural voice"),
            ("mcp_tts_voice", "System voice name"),
            ("mcp_speak_cue", "Sound before speaking"),
        ]),
        ("Taking turns", [
            ("speech_queue_enabled", "One voice at a time"),
            ("speech_queue_timeout", "Longest wait for a turn (seconds)"),
            ("speech_queue_max_hold", "Longest anyone can hold the floor (seconds)"),
        ]),
    ]),
    ("brains", [
        ("Quick replies", [
            ("small_brain_provider", "Provider"),
            ("small_brain_model", "Model"),
            ("small_brain_thinking", "Think before answering"),
        ]),
        ("Hard questions", [
            ("big_brain_provider", "Provider"),
            ("big_brain_model", "Model"),
            ("escalate_to_big_brain", "Hand hard questions to this brain"),
            ("escalation_mode", "When to hand over"),
        ]),
        ("Screen agent", [
            ("agent_enabled", "Allow multi-step tasks"),
            ("agent_model", "Model"),
            ("agent_effort", "Effort"),
            ("agent_max_steps", "Most steps per task"),
            ("agent_review", "Ask before sending or deleting"),
            ("agent_cursor_speed", "Cursor speed"),
        ]),
    ]),
    ("control", [
        ("Acting for you", [
            ("llm_executor_enabled", "Work out unfamiliar commands"),
            ("click_vision_fallback", "Find buttons by looking"),
            ("screen_vision_enabled", "Answer questions about the screen"),
            ("screen_vision_mode", "How Vox reads the screen"),
        ]),
        ("Typing", [
            ("auto_dictation", "Type automatically in text fields"),
        ]),
        ("Commands", [
            ("command_db_enabled", "Per-app commands"),
            ("learning_mode", "Learn new commands"),
            ("learning_confirm", "Ask before saving a new command"),
        ]),
        ("Learning", [
            ("learning_min_hits", "Times seen before learning"),
            ("learning_window_days", "Within this many days"),
            ("learning_probation_days", "Trial period (days)"),
            ("learning_probation_uses", "Uses to pass the trial"),
        ]),
        ("Memory", [
            ("memory_autocapture", "Remember things on its own"),
            ("memory_dream", "Tidy memory overnight"),
        ]),
    ]),
    ("advanced", [
        ("Diagnostics", [
            ("debug", "Detailed log"),
            ("command_db_log", "Log command lookups"),
        ]),
    ]),
]

TAB_TITLES = {
    "general": "General", "listening": "Listening", "voice": "Voice", "brains": "Brains",
    "connections": "Connections", "control": "Control", "permissions": "Permissions",
    "advanced": "Advanced",
}

# Parts of a tab the app draws itself, rather than from the catalog above.
TAB_EXTRAS = {
    "general": "also, in a \"Vox app\" section: Open Vox at login, Stop listening when Vox quits",
    "listening": "also: Hold to talk (Hold Right Option to talk), On-screen indicator (Show what Vox hears)",
    "brains": "also, at the top: API keys — paste a key and Save (Anthropic, DeepSeek, OpenAI…)",
    "connections": "connected apps: Connect Your Apps with Composio… (Gmail, Calendar, Slack, Notion…), Add Another Server…",
    "permissions": "macOS permissions: Microphone, Accessibility, Screen Recording, Automation, "
                   "with buttons that open System Settings",
    "advanced": "also: Engine (status, Restart / Stop Engine), Files (Show Data Folder, Open Log, Open Console Output)",
}

# The main window's sidebar pages: (id, title, what's there). Mirrors ``Page`` in AppModel.swift.
PAGES: list[tuple[str, str, str]] = [
    ("home", "Home", "status, the current brain, start/stop"),
    ("conversation", "Conversation", "the chat history; type to Vox"),
    ("guide", "Guide", "everything Vox can do, with phrases to try"),
    ("personality", "Personality", "pick or make a persona (J.A.R.V.I.S., Butler…)"),
    ("commands", "Commands", "saved and learned commands, per app; switch them on/off"),
    ("vocabulary", "Vocabulary", "words Vox should recognise"),
    ("rules", "Rules", "standing preferences / notes"),
    ("prompts", "Prompts", "view and edit Vox's prompts"),
    ("agents", "Agents", "the user's coding agents; at the top, \"Connect your coding agents\" sets "
               "Vox up in Claude Code and Codex (MCP servers, skill, alert hooks)"),
    ("board", "Board", "the task board"),
    ("reminders", "Reminders", "timers, alarms, reminders, routines"),
    ("memory", "Memory", "facts Vox remembers about the user"),
    ("activity", "Activity", "usage and spending"),
    ("testing", "Testing", "test phrases"),
    ("voiceLab", "Voice Lab", "try voices"),
]

_KEY_HOME = {key: (tab, section, label)
             for tab, sections in TABS for section, items in sections for key, label in items}
_PAGE_IDS = {p[0].lower(): p[0] for p in PAGES} | {p[1].lower(): p[0] for p in PAGES}


def locate(key: str) -> tuple[str, str, str] | None:
    """(tab id, section, label) for a setting key, or None."""
    return _KEY_HOME.get((key or "").strip())


def where(key: str) -> str:
    """'Settings → Brains → Screen agent → "Allow multi-step tasks"', or ''."""
    home = locate(key)
    if not home:
        return ""
    tab, section, label = home
    return f"Settings → {TAB_TITLES[tab]} → {section} → “{label}”"


def _value(key: str):
    try:
        from vox.web import settings_store
        return settings_store.get(key)
    except Exception:
        return None


def _show(v) -> str:
    if isinstance(v, bool):
        return "on" if v else "off"
    if v is None or v == "":
        return "–"
    s = str(v)
    return s if len(s) <= 28 else s[:25] + "…"


def _key_status() -> str:
    names = ("ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY")
    return ", ".join(f"{n} {'set' if os.environ.get(n) else 'NOT set'}" for n in names)


def block() -> str:
    """Vox's own app, live, for the brain's prompt. '' on any failure."""
    try:
        lines = [
            "[VOX'S OWN APP — live, exact. Trust THIS over anything in short-term memory about Vox's "
            "settings: they may have changed since. Settings show as label [key=value].]",
            "Settings window (menu bar icon → Settings…, or ⌘, in Vox) has tabs:",
        ]
        for tab, sections in TABS:
            parts = []
            for section, items in sections:
                vals = ", ".join(f"{label} [{k}={_show(_value(k))}]" for k, label in items)
                parts.append(f"{section}: {vals}")
            extra = TAB_EXTRAS.get(tab)
            lines.append(f"• {TAB_TITLES[tab]} — " + " · ".join(parts + ([extra] if extra else [])))
        for tab in ("connections", "permissions"):
            if not any(t == tab for t, _ in TABS):
                lines.append(f"• {TAB_TITLES[tab]} — {TAB_EXTRAS[tab]}")
        lines.append("API keys: " + _key_status() + ". The screen agent needs ANTHROPIC_API_KEY "
                     "(it uses the paid API, not the Claude subscription).")
        try:
            from vox import agent_setup
            st = agent_setup.status()
            lines.append("Coding agents connected to Vox: " + "; ".join(
                f"{c['name']} " + ("not installed" if not c["cli"] else
                                   ("connected" if c["ready"] else "NOT connected")
                                   + (" (with Mac control)" if c["servers"]["vox-control"] else ""))
                for c in st.values()))
        except Exception:
            pass
        lines.append("Main Vox window pages: " + " · ".join(f"{t} ({d})" for _, t, d in PAGES))
        return "\n".join(lines)
    except Exception:
        return ""


def _open(url: str) -> bool:
    try:
        subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def open_settings(key: str = "", tab: str = "") -> bool:
    """Open Vox's Settings at ``tab`` (or the tab ``key`` lives on), highlighting ``key``."""
    home = locate(key)
    tab = (tab or (home[0] if home else "")).strip().lower()
    tab = next((t for t, title in TAB_TITLES.items() if tab in (t, title.lower())), tab)
    url = f"vox://settings/{quote(tab or 'general')}"
    if home:
        url += f"?key={quote(key.strip())}"
    return _open(url)


def open_page(page: str) -> bool:
    pid = _PAGE_IDS.get((page or "").strip().lower())
    return _open(f"vox://page/{pid}") if pid else False


def open_target(target: str, key: str = "") -> str:
    """The OPEN VOX directive: ``target`` is a settings tab, a page, or 'settings'. Returns what to say."""
    t = (target or "").strip().lower().removeprefix("settings").strip(" →>-:/")
    key = (key or "").strip()
    if key and not locate(key):
        key = ""
    if key or not t or t in TAB_TITLES or t in {v.lower() for v in TAB_TITLES.values()}:
        if not open_settings(key, t):
            return "I couldn't open Vox's settings."
        if key:
            return f"Opened it: {where(key)}."
        title = TAB_TITLES.get(t) or next((v for v in TAB_TITLES.values() if v.lower() == t), "")
        return f"Opened Vox's settings, {title} tab." if title else "Opened Vox's settings."
    if t in _PAGE_IDS:
        pid = _PAGE_IDS[t]
        if open_page(pid):
            return f"Opened Vox's {next(p[1] for p in PAGES if p[0] == pid)} page."
        return "I couldn't open Vox."
    return "I couldn't find that in Vox's app."
