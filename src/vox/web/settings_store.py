"""Runtime settings store for the dashboard bridge.

Foundation skeleton (dashboard iteration 1). A small persisted override layer on
top of the frozen ``Config`` dataclass: the dashboard writes user changes to
``data/settings.json`` and reads merge those over the Config defaults, so a
toggle in the UI takes effect on the next call that reads it (no restart for
runtime-read flags; some, noted in the schema's ``help``, need a restart).

``SCHEMA`` describes every exposed setting (CONTRACT §"Settings exposed") as a
``Setting`` = ``{key, label, group, type, value, options?, help}``. The ``value``
field is filled in live by ``all()`` from the effective value (override → Config).

Public API (CONTRACT): ``SCHEMA`` ; ``get(key)`` ; ``set(key, value)`` ;
``all()`` ; persists ``data/settings.json``.
"""

from __future__ import annotations

from vox.paths import DATA_DIR

import json
import threading

from ..config import CONFIG

# Runtime store lives under data/ (gitignored) — see vox/paths.py.
_DATA_DIR = DATA_DIR
_STORE = _DATA_DIR / "settings.json"

_LOCK = threading.RLock()

_PROVIDER_OPTIONS = [
    {"value": "claude_sdk", "label": "Claude (subscription / SDK)"},
    {"value": "anthropic", "label": "Anthropic API"},
    {"value": "openai", "label": "OpenAI-compatible (DeepSeek / Ollama / LM Studio)"},
    {"value": "chatgpt", "label": "ChatGPT (OpenAI API key)"},
    {"value": "local_ai", "label": "Local AI (your own GPU / endpoint)"},
    {"value": "claude_cli", "label": "Claude CLI"},
]

# Common model ids per provider — shared by the small + big brain model dropdowns. Pick the one
# that matches the brain's provider. (For provider "local_ai" the model comes from local_ai_model
# in config; the Gemma entry here is just so the value displays.) Set an exotic model in config.py.
_MODEL_OPTIONS = [
    {"value": "claude-haiku-4-5-20251001", "label": "Claude Haiku 4.5 — fast (Claude / Anthropic)"},
    {"value": "claude-haiku-5-5", "label": "Claude Haiku 5.5 — fast, follows the rules best; ~1 s slower than 4.5 (Claude / Anthropic)"},
    {"value": "claude-sonnet-4-6", "label": "Claude Sonnet 4.6 (Claude / Anthropic)"},
    {"value": "claude-opus-4-8", "label": "Claude Opus 4.8 — deep (Claude / Anthropic)"},
    {"value": "deepseek-v4-flash", "label": "DeepSeek V4 Flash — fast (OpenAI-compatible API)"},
    {"value": "deepseek-v4-pro", "label": "DeepSeek V4 Pro — capable (OpenAI-compatible API)"},
    {"value": "google/gemma-4-e4b", "label": "Gemma E4B — your local model (Local AI)"},
]

# Kokoro voice choices — shared by the system voice (kokoro_voice) and the MCP voice
# (mcp_kokoro_voice). 54 voices exist; this is the common English subset.
_KOKORO_VOICE_OPTIONS = [
    {"value": "af_heart", "label": "af_heart — US ♀ (warm, default)"},
    {"value": "af_bella", "label": "af_bella — US ♀"},
    {"value": "af_nicole", "label": "af_nicole — US ♀ (soft)"},
    {"value": "af_sarah", "label": "af_sarah — US ♀"},
    {"value": "af_sky", "label": "af_sky — US ♀"},
    {"value": "af_kore", "label": "af_kore — US ♀"},
    {"value": "am_michael", "label": "am_michael — US ♂"},
    {"value": "am_adam", "label": "am_adam — US ♂"},
    {"value": "am_onyx", "label": "am_onyx — US ♂ (deep)"},
    {"value": "am_puck", "label": "am_puck — US ♂"},
    {"value": "am_fenrir", "label": "am_fenrir — US ♂"},
    {"value": "bf_emma", "label": "bf_emma — UK ♀"},
    {"value": "bf_isabella", "label": "bf_isabella — UK ♀"},
    {"value": "bm_george", "label": "bm_george — UK ♂"},
    {"value": "bm_daniel", "label": "bm_daniel — UK ♂"},
    {"value": "bm_fable", "label": "bm_fable — UK ♂"},
]

# Schema metadata WITHOUT the live value (value is injected from the effective
# config by ``all()``). Every key maps to a Config attribute of the same name.
_SCHEMA_META: list[dict] = [
    # --- Brains ---
    {
        "key": "small_brain_provider",
        "label": "Small brain provider",
        "group": "Brains",
        "type": "select",
        "options": _PROVIDER_OPTIONS,
        "help": "Fast/cheap brain used for chat and command execution. Restart to apply.",
    },
    {
        "key": "small_brain_model",
        "label": "Small brain model",
        "group": "Brains",
        "type": "select",
        "options": _MODEL_OPTIONS,
        "help": "Model for the small brain — pick one that matches the provider above. Applies on "
                "the next reply. (Need a model not listed? Set small_brain_model in config.py.)",
    },
    {
        "key": "big_brain_provider",
        "label": "Big brain provider",
        "group": "Brains",
        "type": "select",
        "options": _PROVIDER_OPTIONS,
        "help": "Powerful brain the small brain escalates to. Restart to apply.",
    },
    {
        "key": "big_brain_model",
        "label": "Big brain model",
        "group": "Brains",
        "type": "select",
        "options": _MODEL_OPTIONS,
        "help": "Model for the big brain — pick one that matches the provider above. Applies on the "
                "next reply. (Need a model not listed? Set big_brain_model in config.py.)",
    },
    {
        "key": "small_brain_thinking",
        "label": "Small brain thinking",
        "group": "Brains",
        "type": "select",
        "options": [
            {"value": "off", "label": "Off: fastest (about 1s)"},
            {"value": "on", "label": "On: more careful with vague requests (2-5s)"},
        ],
        "help": "DeepSeek and Claude can think silently before answering. Off answers plain commands "
                "just as well in about half the time; on asks more often when it isn't sure. Applies "
                "on the next reply.",
    },
    {
        "key": "escalate_to_big_brain",
        "label": "Escalate to big brain",
        "group": "Brains",
        "type": "toggle",
        "help": "Let the small brain hand complex turns to the big brain.",
    },
    {
        "key": "escalation_mode",
        "label": "Escalation mode",
        "group": "Brains",
        "type": "select",
        "options": [
            {"value": "auto", "label": "Auto (always escalate)"},
            {"value": "keywords", "label": "Keywords only"},
        ],
        "help": "How control mode decides to hand an utterance to the brain.",
    },
    # --- Behavior ---
    {
        "key": "llm_executor_enabled",
        "label": "LLM executor",
        "group": "Behavior",
        "type": "toggle",
        "help": "On uncertain commands, let the brain run actions instead of just explaining.",
    },
    {
        "key": "screen_vision_enabled",
        "label": "Screen vision",
        "group": "Behavior",
        "type": "toggle",
        "help": "Let the brain read the screen on request ('what's on my screen?').",
    },
    {
        "key": "screen_vision_mode",
        "label": "Screen vision source",
        "group": "Behavior",
        "type": "select",
        "options": [
            {"value": "auto", "label": "Auto — AX tree first, screenshot fallback"},
            {"value": "axtree", "label": "AX tree only (no screenshot)"},
            {"value": "screenshot", "label": "Screenshot only"},
        ],
        "help": "How Vox reads the screen. The AX tree is token-light structured text; a screenshot "
                "is a vision-model image. 'AX tree only' tests the tree in isolation. Applies on the "
                "next request.",
    },
    # --- Agent tier (idea #57) ---
    {
        "key": "agent_enabled",
        "label": "Agent tier (multi-step screen control)",
        "group": "Behavior",
        "type": "toggle",
        "help": "Let Vox carry out multi-step tasks by looking at the screen and clicking, using "
                "Anthropic's computer-use tool. This is the only tier that can reach things the "
                "accessibility tree can't see (video, canvas, unlabelled icons). It clicks and types "
                "on your live desktop — press Escape twice or say 'stop' to cancel a run. Needs an "
                "Anthropic API key. Off by default.",
    },
    {
        "key": "agent_model",
        "label": "Agent model",
        "group": "Behavior",
        "type": "select",
        "options": [
            {"value": "claude-sonnet-5", "label": "claude-sonnet-5 — $3/$15 per MTok (default)"},
            {"value": "claude-opus-5", "label": "claude-opus-5 — $5/$25, most capable"},
            {"value": "claude-opus-4-8", "label": "claude-opus-4-8 — $5/$25"},
        ],
        "help": "Model that drives the agent tier. Must support the computer-use tool — Haiku 4.5 "
                "does not, which is why this is separate from the big brain. Always runs on the "
                "Anthropic API (computer use isn't available on the Claude subscription).",
    },
    {
        "key": "agent_max_steps",
        "label": "Agent step limit",
        "group": "Behavior",
        "type": "number",
        "help": "Safety cap on how many actions one agent run may take (default 50). It stops a "
                "runaway, not a long task. Each step costs a screenshot (about 3 US cents); runs "
                "also stop after 10 minutes, and the ⏹ button stops one at any time.",
    },
    {
        "key": "agent_effort",
        "label": "Agent effort",
        "group": "Behavior",
        "type": "select",
        "options": [
            {"value": "low", "label": "low — fastest, cheapest"},
            {"value": "medium", "label": "medium — balanced"},
            {"value": "high", "label": "high — most careful"},
        ],
        "help": "How much the agent thinks per step. Higher is more reliable on fiddly screens and "
                "costs more.",
    },
    {
        "key": "agent_cursor_speed",
        "default": "normal",
        "label": "Agent cursor speed",
        "group": "Behavior",
        "type": "select",
        "options": [
            {"value": "instant", "label": "instant — jumps straight there (fastest)"},
            {"value": "normal", "label": "normal — a quick glide you can follow"},
            {"value": "slow", "label": "slow — easy to watch"},
        ],
        "help": "How Vox's own pointer moves to what it clicks, for you or for the screen agent. Slower is easier to "
                "follow; instant is fastest.",
    },
    {
        "key": "agent_review",
        "default": True,
        "label": "Ask before sending or deleting",
        "group": "Behavior",
        "type": "toggle",
        "help": "Before the screen agent sends a message, deletes, pays, posts or quits an app, it "
                "asks you out loud and waits for a yes. No answer in 20 seconds means it doesn't.",
    },
    {
        "key": "click_vision_fallback",
        "default": True,  # matches the code's _setting() fallback
        "label": "Click by looking (vision fallback)",
        "group": "Behavior",
        "type": "toggle",
        "help": "When 'click X' can't be matched to an element by name, screenshot the screen with a "
                "number on every clickable element and let the big brain point at the right one. "
                "Handles requests a label list can't express — 'the second last message', 'the one "
                "at 7:52pm'. Costs one vision call, only on the give-up path. Applies live.",
    },
    {
        "key": "dictation_exit_on_silence",
        "label": "Dictation auto-exit on silence",
        "group": "Behavior",
        "type": "toggle",
        "help": "A long pause auto-exits dictation so it can't get stuck.",
    },
    {
        "key": "auto_dictation",
        "label": "Type automatically in text fields",
        "group": "Behavior",
        "type": "toggle",
        "help": "In control mode, when you're in a text box, Vox types what you say unless the "
                "whole thing is a command (like \"next tab\"), so you don't need \"start typing\". "
                "Commands that could lose your text (close tab, reload) need \"Vox, …\" first or "
                "a yes. Say \"scratch that\" to remove the last bit typed, or \"that was a "
                "command\" to run it instead. Never types into password fields. Applies live.",
    },
    {
        "key": "missed_recap",
        "label": "Tell me what I missed",
        "group": "Behavior",
        "type": "toggle",
        "default": True,
        "help": "Reminders, alarms, timers and agent alerts always go off on time. If you weren't at "
                "the Mac, Vox also tells you what went off, and when, once you're back.",
    },
    {
        "key": "reminders_wait_for_you",
        "label": "Routines wait until you're back",
        "group": "Behavior",
        "type": "toggle",
        "default": True,
        "help": "If a routine comes due while you're away (screen locked, or no typing, "
                "mouse or talking to Vox for a few minutes), Vox holds it and runs it when you're "
                "back.",
    },
    {
        "key": "reminder_away_minutes",
        "label": "Away after (minutes)",
        "group": "Behavior",
        "type": "number",
        "default": 5,
        "help": "How long without any input before you count as away.",
    },
    {
        "key": "memory_dream",
        "label": "Tidy memory overnight",
        "group": "Behavior",
        "type": "toggle",
        "default": True,
        "help": "Once a day (after 3 a.m., or when the Mac next wakes) Vox reads what you said over "
                "the last day and keeps any lasting facts about you it missed, updating ones that "
                "changed. One quick brain call a day; stays on this Mac.",
    },
    {
        "key": "memory_autocapture",
        "label": "Auto-capture memories",
        "group": "Behavior",
        "type": "toggle",
        "default": True,  # not a Config field — schema is the source of truth (daemon defaults on too)
        "help": "Let Vox save memories on its own — durable facts to core, "
                "session notes to daily — and recall them in later turns. "
                "Off means memories are only what you add by hand.",
    },
    # --- Voice ---
    {
        "key": "tts_enabled",
        "label": "Voice output (TTS)",
        "group": "Voice",
        "type": "toggle",
        "help": "Speak responses aloud via macOS say.",
    },
    {
        "key": "barge_in_enabled",
        "label": "Barge-in",
        "group": "Voice",
        "type": "toggle",
        "help": "Keep listening during a blocking LLM call so you can cancel it.",
    },
    {
        "key": "tts_engine",
        "label": "TTS engine",
        "group": "Voice",
        "type": "select",
        "options": [
            {"value": "say", "label": "macOS say (zero-install)"},
            {"value": "kokoro", "label": "Kokoro (local neural, ~353MB download)"},
        ],
        "help": "Voice synthesis backend. Applies live; Kokoro lazy-downloads on first use and falls back to say on any error.",
    },
    {
        "key": "kokoro_voice",
        "label": "Kokoro voice",
        "group": "Voice",
        "type": "select",
        "default": "af_heart",
        "options": _KOKORO_VOICE_OPTIONS,
        "help": "Kokoro voice (used when TTS engine is Kokoro). Applies live on the next reply. 54 voices exist incl. other languages — set kokoro_voice in config.py for one not listed.",
    },
    {
        "key": "tts_interruptible",
        "label": "Interruptible speaking",
        "group": "Voice",
        "type": "toggle",
        "help": "Talk over Vox to cut it off mid-reply. Kokoro-only, and HEADPHONES-only until AEC lands (else the mic hears itself). Applies live.",
    },
    {
        "key": "turn_detection",
        "label": "Turn detection",
        "group": "Voice",
        "type": "select",
        "options": [
            {"value": "vad", "label": "Fixed silence (VAD)"},
            {"value": "smart_turn", "label": "Smart turn (local ONNX model)"},
        ],
        "help": "How the end of your utterance is decided. smart_turn lazy-downloads an ~8MB model. May need a Vox restart to take effect.",
    },
    {
        "key": "audio_aec",
        "label": "Echo cancellation (AEC)",
        "group": "Voice",
        "type": "toggle",
        "default": False,  # not a Config field yet — schema is the source of truth (daemon defaults off)
        "help": "Acoustic echo cancellation so the mic ignores Vox's own voice on speakers. May need a Vox restart to take effect.",
    },
    {
        "key": "interrupt_slow_calls_only",
        "label": "Barge-in on slow calls only",
        "group": "Voice",
        "type": "toggle",
        "help": "Only arm barge-in for slow (big-brain/vision/compose) calls, avoiding spurious cancels on fast ones. Applies live.",
    },
    {
        "key": "interrupt_min_words",
        "label": "Barge-in min words",
        "group": "Voice",
        "type": "text",
        "help": "Whole number: a barge-in must transcribe at least this many words to count. Applies live.",
    },
    {
        "key": "interrupt_min_seconds",
        "label": "Barge-in min seconds",
        "group": "Voice",
        "type": "text",
        "help": "Decimal seconds: captured audio must be at least this long to count as a barge-in. Applies live.",
    },
    {
        "key": "idle_speech_gate",
        "label": "Idle speech gate",
        "group": "Voice",
        "type": "toggle",
        "help": "While idle, only transcribe a sound if it contains real speech, so a door, a cough or a "
                "lone 'uh' doesn't cost a full Whisper pass. Saves CPU; if Vox starts missing 'Hey Vox', "
                "turn it off or lower the minimum below. Applies live.",
    },
    {
        "key": "idle_speech_gate_ms",
        "label": "Idle speech gate minimum (ms)",
        "group": "Voice",
        "type": "number",
        "help": "How many milliseconds of speech an idle sound needs before Vox transcribes it. Wake "
                "phrases measured 220 ms or more in testing; 150 is the default. Applies live.",
    },
    # --- MCP voice --- the vox-speak MCP heads-up voice, kept separate from the system voice
    # above so the IDE assistant sounds different from Vox. Reload the MCP server in your editor
    # to pick up changes (it reads these at speak-time).
    {
        "key": "mcp_tts_engine",
        "label": "MCP TTS engine",
        "group": "MCP voice",
        "type": "select",
        "options": [
            {"value": "system", "label": "Follow system engine"},
            {"value": "say", "label": "macOS say (zero-install)"},
            {"value": "kokoro", "label": "Kokoro (local neural)"},
        ],
        "help": "Engine for the vox-speak MCP's voice. 'Follow system' matches the TTS engine above; 'Kokoro' lazy-downloads on first use and falls back to say on any error. Reload the MCP server to apply.",
    },
    {
        "key": "mcp_tts_voice",
        "label": "MCP say voice",
        "group": "MCP voice",
        "type": "text",
        "help": "macOS `say` voice for the MCP heads-up (e.g. Samantha, Karen, Daniel, Alex). Kept distinct from the system voice. Reload the MCP server to apply.",
    },
    {
        "key": "mcp_kokoro_voice",
        "label": "MCP Kokoro voice",
        "group": "MCP voice",
        "type": "select",
        "options": _KOKORO_VOICE_OPTIONS,
        "help": "Kokoro voice for the MCP when its engine is Kokoro (or 'Follow system' resolves to Kokoro). Reload the MCP server to apply.",
    },
    {
        "key": "mcp_speak_cue",
        "label": "MCP speak cue sound",
        "group": "MCP voice",
        "type": "text",
        "help": "Path to a short sound played just before the vox-speak MCP speaks, so a spoken heads-up doesn't come out of nowhere. Blank to disable. Reload the MCP server to apply.",
    },
    {
        "key": "dictation_idle_exit_seconds",
        "label": "Dictation silence exit (s)",
        "group": "Voice",
        "type": "number",
        "help": "How long dictation waits through silence before exiting, on the wall clock. Raise it if dictation still drops out while you think mid-sentence; it does not affect 'stop typing'.",
    },
    {
        "key": "input_device",
        "label": "Microphone",
        "group": "Voice",
        "type": "select",
        "options_source": "input_devices",
        "options": [{"value": "", "label": "System default"}],
        "help": "Which microphone Vox listens to. The list is read live from your Mac, so plugging in a new device and reloading this page shows it. Devices are saved by NAME, not index, so it survives unplugging something else. Applies straight away; if the chosen mic won't open, Vox keeps the one it had.",
    },
    # --- Notifications (the silent sibling of the speak MCP) ---
    {
        "key": "bubble_corner",
        "label": "Bubble corner",
        "group": "Notifications",
        "type": "select",
        "options": [
            {"value": "top-right", "label": "Top right"},
            {"value": "top-left", "label": "Top left"},
            {"value": "bottom-right", "label": "Bottom right"},
            {"value": "bottom-left", "label": "Bottom left"},
        ],
        "help": "Where the silent notification bubble appears. It shows on the display holding the active window, inside the menu bar and Dock.",
    },
    {
        "key": "bubble_duration",
        "label": "Bubble duration (s)",
        "group": "Notifications",
        "type": "number",
        "help": "Seconds the notification bubble stays on screen. 0 = stay until you click its ✕ — a notification you missed while looking at another window did nothing.",
    },
    {
        "key": "bubble_max_width",
        "label": "Bubble width (px)",
        "group": "Notifications",
        "type": "number",
        "help": "Width of the notification card. Its height grows to fit the wrapped message.",
    },
    {
        "key": "team_projects_root",
        "label": "Projects folder",
        "group": "Behavior",
        "type": "text",
        "default": "~/Repos",
        "help": "Where your project folders live. 'Start an agent in the storefront folder' looks for it "
                "here (up to three levels down).",
    },
    {
        "key": "team_speak_updates",
        "label": "Agents speak their updates",
        "group": "Behavior",
        "type": "toggle",
        "default": True,
        "help": "Coding agents say when they finish or need you (a notification shows either way). "
                "Vox never reads a command aloud; it says the agent needs your okay.",
    },
    {
        "key": "team_auto_mode",
        "label": "Agents run on auto",
        "group": "Behavior",
        "type": "toggle",
        "default": True,
        "help": "Coding agents work without asking, and only stop for a push, a publish, sudo or an "
                "edit outside their folder. Off: they ask before anything beyond reading, editing "
                "their folder and plain test or build commands.",
    },
    {
        "key": "spotify_client_id",
        "label": "Spotify Client ID",
        "group": "Behavior",
        "type": "text",
        "help": "From your free app at developer.spotify.com (Settings → General → Spotify explains it).",
    },
    {
        "key": "blocked_apps",
        "label": "Apps Vox won't open",
        "group": "Behavior",
        "type": "text",
        "help": "Comma-separated apps or sites Vox won't open or switch to, whoever asks (you, a saved "
                "command or the brain). Managed on the Commands page.",
    },
    {
        "key": "home_location",
        "label": "Home location",
        "group": "Behavior",
        "type": "text",
        "help": "Where you are, for \"what's the weather?\" with no place named. Empty uses the city in "
                "your Mac's time zone.",
    },
    {
        "key": "fast_wake",
        "label": "Fast wake",
        "group": "Voice",
        "type": "toggle",
        "help": "Recognise \"Hey Vox\" and the other wake phrases with a tiny recogniser first, so "
                "Vox wakes about half a second sooner. Anything it isn't sure of still goes through "
                "full transcription. Applies live.",
    },
    {
        "key": "idle_wake_precheck",
        "label": "Quick wake-word check while idle",
        "group": "Voice",
        "type": "toggle",
        "help": "While idle, listen for the wake word with a tiny recogniser before running full "
                "transcription. Saves most idle CPU in a talkative room, but may miss a fast "
                "'Vox, open …'. Applies live.",
    },
    {
        "key": "agent_alerts",
        "label": "Agent alerts",
        "group": "Notifications",
        "type": "select",
        "options": [
            {"value": "bubble", "label": "Show a bubble"},
            {"value": "speak", "label": "Say it out loud"},
            {"value": "off", "label": "Off"},
        ],
        "help": "When a Claude Code agent is waiting for you (a permission prompt, or idle), say which "
                "one. Needs the Vox hook in Claude Code's settings; see mcp/README.md.",
    },
    {
        "key": "agent_done_alerts",
        "label": "Also tell me when an agent finishes",
        "group": "Notifications",
        "type": "toggle",
        "help": "Announce every time an agent finishes a turn. Chatty with several agents running.",
    },
    {
        "key": "speech_queue_enabled",
        "label": "One voice at a time",
        "group": "Notifications",
        "type": "toggle",
        "help": "Vox and each agent's MCP server are separate processes and will otherwise talk over each other. On, they take turns.",
    },
    {
        "key": "speech_queue_timeout",
        "label": "Speech queue wait (s)",
        "group": "Notifications",
        "type": "number",
        "help": "How long to wait in the queue for whoever is speaking before going ahead anyway. A deadlock guard: keep it longer than the max hold below, or a long message gets talked over.",
    },
    {
        "key": "speech_queue_max_hold",
        "label": "Speech queue max hold (s)",
        "group": "Notifications",
        "type": "number",
        "help": "Longest one speaker may hold the queue. A watchdog releases the lock after this even if that speaker has wedged, and anyone waiting on a hold this old goes ahead immediately — so a single stuck process can't slow every other voice down. Keep it comfortably longer than your longest spoken reply.",
    },
    # --- Cost ---
    {
        "key": "monthly_budget_usd",
        "default": "0",  # matches the code's _setting() fallback
        "label": "Monthly budget (USD)",
        "group": "Cost",
        "type": "text",
        "help": "Monthly spend budget in USD; 0 = no budget.",
    },
    # --- Commands (app/site-scoped command DB, idea #36) ---
    {
        "key": "command_db_enabled",
        "label": "App-scoped command DB",
        "group": "Commands",
        "type": "toggle",
        "help": "Resolve voice commands from the per-app command database (in front of the built-in "
                "parser), so the same words can do different things depending on the focused app. "
                "Off = built-in commands only. Applies live — no restart.",
    },
    {
        "key": "mishear_learning",
        "default": True,
        "label": "Learn mis-heard words",
        "group": "Commands",
        "type": "toggle",
        "help": "When two requests fail within a few minutes, Vox looks in the background for a word "
                "it keeps mishearing (a name on screen written as a sound-alike) and adds the fix to "
                "Vocabulary, with a bubble saying what it learned. Never changes ordinary English "
                "words. Applies live.",
    },
    {
        "key": "learning_mode",
        "default": "auto",  # matches the code's _setting() fallback
        "label": "Command learning",
        "group": "Commands",
        "type": "select",
        "options": [
            {"value": "off", "label": "Off — never observe or learn"},
            {"value": "suggest", "label": "Suggest — queue candidates for approval"},
            {"value": "auto", "label": "Auto — save commands on its own (default)"},
        ],
        "help": "When the brain works out a command the parser didn't know, Vox saves the wiring so "
                "it resolves instantly and for free next time (idea #24). Auto keeps it out of your "
                "way; a wrong guess expires on its own (see probation) and one correction retires it. "
                "Promotion is not built yet — today it only observes. Full design: "
                "docs/plan/command-learning/. Applies live — no restart.",
    },
    {
        "key": "learning_confirm",
        "default": False,  # matches the code's _setting() fallback
        "label": "Ask before saving a command",
        "group": "Commands",
        "type": "toggle",
        "help": "Have Vox ask 'want me to remember that?' before saving EVERY learned command. Off by "
                "default — it still asks on its own when a mapping looks like a leap (the words and "
                "the thing it clicked share nothing) and the evidence is thin. Applies live.",
    },
    {
        "key": "learning_min_hits",
        "label": "Hits before learning",
        "group": "Commands",
        "type": "text",
        "help": "How many times the same action must be worked out before it's saved as a command. "
                "Counted inside the rolling window below, so three times in one afternoon counts.",
    },
    {
        "key": "learning_window_days",
        "label": "Learning window (days)",
        "group": "Commands",
        "type": "text",
        "help": "The rolling window those hits must fall inside. 2 = 'three times within two days'. "
                "Corrected (negated) uses never count toward it.",
    },
    {
        "key": "learning_probation_days",
        "label": "Probation (days)",
        "group": "Commands",
        "type": "text",
        "help": "A newly learned command is a guess on trial: if it isn't used at least the number of "
                "times below within this many days, it's deleted again. This is what makes automatic "
                "learning safe — a command you picked up during a one-off task expires by itself.",
    },
    {
        "key": "learning_probation_uses",
        "label": "Uses to graduate probation",
        "group": "Commands",
        "type": "text",
        "help": "How many times a newly learned command must actually be used (resolved from the DB) "
                "within its probation period to be kept for good.",
    },
    {
        "key": "vosk_commands_enabled",
        "label": "Vosk command fast-lane",
        "group": "Commands",
        "type": "toggle",
        "help": "Recognise CONTROL-mode commands with a fast, grammar-constrained Vosk model (built "
                "from your command phrases) BEFORE Whisper — near-instant and mis-hear-proof for known "
                "commands ('necks tab' → 'next tab'); anything else falls through to Whisper. Needs "
                "the Vosk model on disk (~/.cache/vox/vosk). Applies live — watch vox.log for [vosk] "
                "lines.",
    },
    {
        "key": "command_db_log",
        "label": "Log command DB activity",
        "group": "Commands",
        "type": "toggle",
        "help": "Write every command-DB query, per-app load, and resolution to vox.log. Restart to apply.",
    },
    # --- Debug ---
    {
        "key": "debug",
        "label": "Debug logging",
        "group": "Debug",
        "type": "toggle",
        "help": "Log every transcription in every mode. Verbose.",
    },
]

# Public schema (without live values). Use ``all()`` for values-filled Settings.
SCHEMA: list[dict] = _SCHEMA_META

# Key → schema-meta lookup for validation in set().
_BY_KEY = {m["key"]: m for m in _SCHEMA_META}
# Set of valid keys for guarding set().
_KEYS = set(_BY_KEY)


class SettingError(ValueError):
    """Raised by ``set`` on an unknown key or a value that fails schema validation.

    A ``ValueError`` subclass so callers that only catch ``ValueError`` still work; the
    server maps it to a 4xx with the message.
    """


def _options_for(meta: dict) -> list[dict]:
    """The option list for a select — static from the schema, or built live for entries that carry
    an ``options_source``. The mic list can't be static: it changes when you plug in headphones.

    A stored value that isn't currently present (the device is unplugged) is appended rather than
    dropped, so the dashboard shows what you actually chose instead of silently snapping back to
    the default, and ``set()`` keeps accepting it.
    """
    src = meta.get("options_source")
    if not src:
        return meta.get("options", [])
    opts = list(meta.get("options", []))          # leading fixed entries, e.g. "System default"
    try:
        if src == "input_devices":
            from ..audio import input_devices
            opts += input_devices()
    except Exception:
        pass  # no audio backend → just the fixed entries; never break the settings page
    try:
        with _LOCK:
            current = _load_overrides().get(meta["key"])
        if current and not any(o["value"] == current for o in opts):
            opts.append({"value": current, "label": f"{current} (not connected)"})
    except Exception:
        pass
    return opts


def _coerce(meta: dict, value):
    """Validate ``value`` against ``meta`` and return the coerced value.

    - ``toggle`` → bool (accepts real bools and the JSON-ish strings "true"/"false").
    - ``select`` → must be one of the declared option values.
    - ``text``   → coerced to str.

    Raises ``SettingError`` with a human-readable message on bad input.
    """
    typ = meta["type"]
    if typ == "toggle":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.lower() in ("true", "false"):
            return value.lower() == "true"
        raise SettingError(f"{meta['key']} expects a boolean, got {value!r}")
    if typ == "select":
        allowed = [o["value"] for o in _options_for(meta)]
        if value not in allowed:
            raise SettingError(
                f"{meta['key']} must be one of {allowed}, got {value!r}"
            )
        return value
    if typ == "text":
        if value is None:
            raise SettingError(f"{meta['key']} expects text, got null")
        return str(value)
    # Unknown type in schema → accept as-is (shouldn't happen).
    return value


def _load_overrides() -> dict:
    """Load the persisted override dict (empty if missing/corrupt)."""
    if not _STORE.exists():
        return {}
    try:
        with _STORE.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _save_overrides(data: dict) -> None:
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _STORE.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    tmp.replace(_STORE)


def get(key: str):
    """Return the effective value for ``key``: override → Config default.

    Unknown keys fall back to Config's attribute (or None) so callers in
    assistant.py / executor.py can read any flag safely.
    """
    with _LOCK:
        overrides = _load_overrides()
    if key in overrides:
        return overrides[key]
    meta = _BY_KEY.get(key)
    return getattr(CONFIG, key, meta.get("default") if meta else None)


def set(key: str, value) -> dict:  # noqa: A001 - matches the contract's API name
    """Validate ``value`` against the schema, persist it as an override, and return
    ``{ok, value}`` (the coerced value).

    Raises ``SettingError`` (a ``ValueError``) for an unknown key or a value that
    fails the schema's type/enum rules — the server maps that to a 4xx with the
    message. Only the validated override is written to ``data/settings.json``.
    """
    meta = _BY_KEY.get(key)
    if meta is None:
        raise SettingError(f"unknown setting key: {key!r}")
    coerced = _coerce(meta, value)
    with _LOCK:
        overrides = _load_overrides()
        overrides[key] = coerced
        _save_overrides(overrides)
    if key == "input_device":   # switch the mic now (menu bar picker), not at the next restart
        try:
            from ..audio import apply_input_device
            apply_input_device(coerced)
        except Exception:
            pass
    return {"ok": True, "value": coerced}


def all() -> list[dict]:  # noqa: A001 - matches the contract's API name
    """Return the full schema as ``Setting[]`` with live effective values."""
    with _LOCK:
        overrides = _load_overrides()
    out: list[dict] = []
    for meta in _SCHEMA_META:
        key = meta["key"]
        value = overrides[key] if key in overrides else getattr(CONFIG, key, meta.get("default"))
        setting = {
            "key": key,
            "label": meta["label"],
            "group": meta["group"],
            "type": meta["type"],
            "value": value,
            "help": meta["help"],
        }
        if "options" in meta or "options_source" in meta:
            setting["options"] = _options_for(meta)
        out.append(setting)
    return out
