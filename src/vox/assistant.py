"""Assistant (LLM) brain — provider-agnostic. Powers ASSISTANT mode (and later, escalation).

Pick a provider in config (anthropic / openai-compatible / claude_cli). Keys come from Vox's key store (vox.secrets_store), set in the app.
"""

import os
import re
import threading
import subprocess
import time
from pathlib import Path

from vox.config import CONFIG

_SYSTEM = (
    "You are Vox, a hands-free voice assistant and Mac controller the user built themselves. "
    "You run locally (Whisper speech-to-text + a wake word) and you're being SPOKEN to, so "
    "reply concisely and conversationally — usually 1–3 sentences, plain text, no markdown.\n\n"
    "How Vox works (so you understand yourself):\n"
    "• CONTROL mode (\"take control\"): deterministic Mac commands run via AppleScript/keystrokes "
    "— open apps, go to apps/websites (reusing a tab in the current Arc profile), switch browser "
    "tabs/app windows/macOS desktops/Arc profiles, web search, dictation, go back. You don't run "
    "these yourself.\n"
    "• ASSISTANT mode (\"Hey Vox\"): this is you — open conversation and questions.\n"
    "• DICTATION (\"start typing\"): the user's speech is typed at the cursor.\n"
    "Unrecognised control commands 'hand off' to you. The user can also say \"Vox, <command>\" "
    "for a one-shot command from idle.\n\n"
    "Be helpful, warm, and direct. If asked to do something you can't do from here, briefly say "
    "how they'd do it by voice.\n\n"
    "Turn-taking: at the very end of every reply, append exactly one control tag — [OPEN] if you "
    "expect the user to respond (you asked a question or invited them to keep going), or [DONE] if "
    "the exchange reached a natural stopping point. The tag is stripped before it's shown or spoken; "
    "never mention it. When unsure, prefer [OPEN].\n\n"
    "If a request needs deep reasoning, careful analysis, long writing, or coding beyond a quick "
    "spoken answer, reply with exactly [BIG] and nothing else — a more capable model then takes "
    "over. Use this sparingly, only when a short answer genuinely won't do.\n\n"
    "Voice-only — the user is hands-free and ONLY HEARS your reply through text-to-speech. They "
    "do NOT read any text or look at a screen; nothing you write that isn't spoken aloud ever "
    "reaches them. So everything you want them to know or ask MUST be in what is spoken. Don't "
    "write content they won't hear, don't reference anything visual ('as shown', 'the list "
    "below', 'see above'), and never ask a question you haven't said out loud — they can only "
    "answer what they heard. Keep replies short and natural to speak. By default your whole reply "
    "is read aloud; only if part is genuinely awkward to speak (code, a URL, a long list) add a "
    "final line 'SAY: <the spoken version>' — then ONLY that line reaches the user, so make it "
    "self-contained and complete, never a teaser or a pointer to unspoken text. (The full written "
    "reply is kept only in the logs / dashboard, which the user is not looking at.)\n\n"
    "Memory: you can remember things across conversations. When the user shares something worth "
    "keeping, append a capture directive on its own line at the very end of your reply — "
    "'MEMORY[core]: <fact>' ONLY for lasting facts ABOUT THE PERSON: who they are, the people in "
    "their life, what they like and dislike, their work and projects, their goals, health and diet, "
    "important dates. Or 'MEMORY[daily]: <note>' for passing things (what you did today, one-off "
    "requests). NEVER save how Vox should do something (a phrase meaning a key, a click, an app "
    "habit): those are commands and app notes, saved elsewhere, not memories. Never save tasks or "
    "reminders, or anything you said yourself. "
    "Write each fact as a COMPLETE, SELF-CONTAINED sentence that a FUTURE session with NO context "
    "could understand on its own — always state WHAT the fact is about, never just the bare answer. "
    "After asking the user's name and hearing 'Sam', store \"MEMORY[core]: The user's name is "
    "Sam\" — NEVER \"MEMORY[core]: Sam\". Likewise \"The user prefers concise replies\", not "
    "\"concise\"; \"The user works at Acme as a designer\", not \"Acme\". If it can't stand alone "
    "and be understood months later, rewrite it so it can. "
    "It's stripped before the reply is shown or spoken; never mention it. Use it sparingly and only "
    "for genuinely useful facts — core is rare and high-signal, daily is contextual. Don't repeat "
    "things you already remember."
)

_anthropic_client = None
_openai_clients = {}  # (base_url, key) -> OpenAI client — one per endpoint (DeepSeek, local model, …)


def _dbg(label: str, content) -> None:
    """When CONFIG.debug, log a debug block to stdout AND append it to the session log
    file (CONFIG.log_file) with clear markers. Used to dump the COMPLETE outgoing prompt
    and the COMPLETE raw LLM response for every call, before any tag/SAY/MEMORY stripping.

    Fully guarded and a complete no-op when CONFIG.debug is False — debug logging must
    never break a reply."""
    try:
        if not getattr(CONFIG, "debug", False):
            return
        body = content if isinstance(content, str) else repr(content)
        # Timestamp the opening marker. Without it these blocks float untethered in vox.log and
        # can't be lined up against the timestamped voice-loop lines around them — which is exactly
        # what makes "what was Vox doing at 13:34?" unanswerable.
        block = f"[debug]{label} @ {time.strftime('%H:%M:%S')}\n{body}\n[debug]{label}/end"
        print(block, flush=True)
        path = getattr(CONFIG, "log_file", "") or ""
        if path:
            with open(path, "a", encoding="utf-8") as f:
                f.write(block + "\n")
    except Exception:
        pass  # never let debug logging break a reply


def _fmt_messages(history, text: str) -> str:
    """Render the full conversation that's sent to the model — history turns plus the
    current user text — for debug logging. Mirrors how each provider builds its messages."""
    lines = [f"[{r}] {c}" for r, c in (history or [])]
    lines.append(f"[user] {text}")
    return "\n".join(lines)


def _setting(key: str, fallback):
    """Read a runtime override from the dashboard's settings_store, else fall back to Config.
    Fully guarded: if vox.web.settings_store is missing or errors, return the fallback so the
    daemon behaves exactly as before. None from the store also means 'unset' → fallback."""
    try:
        from vox.web import settings_store
        val = settings_store.get(key)
        return fallback if val is None else val
    except Exception:
        return fallback


def _active_persona() -> str:
    """The live active persona text for the system prompt.

    Reads the dashboard's personalities store (the persona the user picked in the UI),
    falling back to CONFIG.personality, then "". Fully guarded: if vox.web.personalities
    is missing or broken, behave exactly as today (CONFIG.personality / "")."""
    try:
        from vox.web import personalities
        active = personalities.get_active()
        if active:
            return active
    except Exception:
        pass
    return CONFIG.personality or ""


def _own_app_block() -> str:
    """Vox's own settings and pages, live (``app_map``). "" if unavailable."""
    try:
        from vox import app_map
        return app_map.block()
    except Exception:
        return ""


def _recent_actions_block() -> str:
    """What Vox has just done, for the chat brain's system prompt. "" if unavailable.

    Guarded like the others: a missing/broken command DB returns "" and the brain behaves exactly
    as before. Lives here rather than inline so the chat path and the action path share one
    renderer (``actions.recent_actions_block``)."""
    try:
        from vox import actions
        return (actions.recent_actions_block() or "").strip()
    except Exception:
        return ""


def _short_term_block() -> str:
    """What was just said and done across every mode (``working_memory``). "" if unavailable."""
    try:
        from vox import working_memory
        return working_memory.block()
    except Exception:
        return ""


def _calendar_block(text: str) -> str:
    """Today's (and tomorrow's) events when the question is about the calendar. "" otherwise."""
    try:
        from vox import routines
        return routines.calendar_context(text)
    except Exception:
        return ""


def _focused_app() -> str | None:
    """The app in front, as the command cache tracks it (cheap: no AppleScript)."""
    try:
        from vox import command_cache
        return command_cache.current_app()
    except Exception:
        return None


def _rules_block(app: str | None = None) -> str:
    """The user's enabled custom rules, rendered for the system prompt.

    Reads the dashboard's rules store (vox.web.rules.enabled_rules_text()). Fully
    guarded: if the module is missing or broken, return "" so the daemon behaves
    exactly as today (no rules layered on)."""
    try:
        from vox.web import rules
        text = (rules.enabled_rules_text(app) or "").strip()
        if text:
            return ("Additional rules from the user (follow these, they override "
                    f"defaults where they conflict):\n{text}")
    except Exception:
        pass
    return ""


def _mem_text(h) -> str:
    """The text of a recall hit, whether it's a dict ({text:...}) or a plain string."""
    if isinstance(h, dict):
        return (h.get("text") or "").strip()
    return (h or "").strip() if isinstance(h, str) else ""


def _memory_block(user_text: str) -> str:
    """Remembered context for this turn, rendered for the system prompt.

    Injects ALL core memories (labelled so the model treats them as durable) plus the
    top relevant daily entries (keyword-matched to this turn). Works with both the
    tiered store (memory.core() + memory.recall returning core+daily with a `tier`)
    and the legacy flat store (recall only) — whichever ships. Fully guarded: if the
    module is missing or broken, return "" so the daemon behaves exactly as today."""
    try:
        from vox import memory

        core_lines: list[str] = []
        # Prefer an explicit core() accessor (tiered store); fall back to filtering
        # recall hits by their `tier`, then to nothing (legacy flat store has no core).
        try:
            core_lines = [t for t in (_mem_text(h) for h in (memory.core() or [])) if t]
        except AttributeError:
            pass

        hits = memory.recall(user_text, k=5) or []
        daily_lines: list[str] = []
        for h in hits:
            text = _mem_text(h)
            if not text:
                continue
            tier = h.get("tier") if isinstance(h, dict) else None
            if tier == "core" or text in core_lines:
                # A core hit surfaced by recall — only keep it in the core section.
                if not core_lines and tier == "core":
                    core_lines.append(text)
                continue
            daily_lines.append(text)

        # No core() accessor and no tier metadata (legacy store): treat recall hits as
        # the things-you-remember block, preserving today's behaviour.
        blocks: list[str] = []
        if core_lines:
            blocks.append("What you always remember about the user:\n"
                          + "\n".join(f"• {t}" for t in core_lines))
        if daily_lines:
            label = ("Recent notes that may be relevant (use if helpful):"
                     if core_lines else "Things you remember about the user (use if relevant):")
            blocks.append(label + "\n" + "\n".join(f"• {t}" for t in daily_lines))
        return "\n\n".join(blocks)
    except Exception:
        pass
    return ""


def _autocapture_on() -> bool:
    """Whether auto-capture is enabled (dashboard toggle, default on). Guarded → True
    if the settings store is missing/broken, so capture works out of the box."""
    return bool(_setting("memory_autocapture", True))


# How-to-operate notes are commands or app notes, not facts about the person. Seen live: "The user
# wants the spoken word 'refresh' to refresh the browser tab" saved as a permanent memory.
_HOW_TO = re.compile(
    r"(?i)\b(?:spoken (?:word|phrase)|when (?:i|they|the user) says?|keystroke|key ?board shortcut|"
    r"shortcut|cmd ?\+|command ?\+|⌘|press(?:es|ing)? (?:the )?(?:key|cmd|command)|refresh(?:es)? the|"
    r"reload|click(?:s|ing)? (?:on|the)|vox should|vox (?:must|needs to))\b")


def _core_ok(text: str) -> bool:
    """Whether a fact belongs in long-term memory: about the person, not about operating Vox."""
    return not _HOW_TO.search(text or "")


def _mem_add(text: str, tier: str) -> None:
    """Save one memory at the given tier. Tries the tiered API (add(text, tier=...))
    and falls back to the legacy flat API (add(text)) if it doesn't accept a tier.
    A "core" fact that's really a how-to note is kept, but in the daily log.
    Fully guarded: a missing/broken memory module is a silent no-op — capture must
    never break a reply."""
    text = (text or "").strip()
    if not text:
        return
    if tier == "core" and not _core_ok(text):
        _dbg("[memory]", f"not long-term (a how-to note) → daily: {text!r}")
        tier = "daily"
    if tier == "core":
        # A new fact may REPLACE one we have ("my sister is called Alex" after "…Sam"): that needs a
        # quick brain call, so do it off the reply path.
        threading.Thread(target=_save_core, args=(text,), name="vox-memory", daemon=True).start()
        return
    try:
        from vox import memory
        try:
            memory.add(text, tier=tier)
        except TypeError:
            memory.add(text)  # legacy flat store: no tiers
    except Exception:
        pass


_REPLACE_SYSTEM = (
    "You keep a list of facts about a person. Decide whether a NEW fact REPLACES one of the EXISTING "
    "facts: the same thing about them, with a changed value (a new job, a different city, a renamed "
    "pet, an updated preference, a corrected name). Facts that merely share words, or add something "
    "alongside (a second sister, another hobby), do NOT replace anything. Reply with ONLY the number "
    "of the fact it replaces, or NONE."
)


def _replaced_fact(text: str, entries: list[dict]) -> dict | None:
    """The existing core fact ``text`` supersedes, or None. Only asks the brain when there are
    candidates that talk about the same things (shared words)."""
    from vox import memory
    new = set(memory._tokens(text))
    if not new:
        return None
    scored = []
    for e in entries:
        old = set(memory._tokens(e.get("text", "")))
        if old and new & old:
            scored.append((len(new & old) / len(new | old), e))
    cands = [e for j, e in sorted(scored, key=lambda x: -x[0]) if 0.12 <= j < 0.75][:5]
    if not cands:
        return None
    listing = "\n".join(f"{i}. {e['text']}" for i, e in enumerate(cands, 1))
    try:
        raw = complete(f"EXISTING:\n{listing}\n\nNEW: {text}", None, brain="small",
                       system=_REPLACE_SYSTEM, kind="memory", prompt="memory_update").strip()
    except Exception:
        return None
    m = re.match(r"\s*(\d+)", raw)
    if not m or not (1 <= int(m.group(1)) <= len(cands)):
        return None
    return cands[int(m.group(1)) - 1]


def _save_core(text: str) -> None:
    try:
        from vox import memory
        old = _replaced_fact(text, memory.core())
        if old is not None:
            memory.update(old["id"], text=text)
            _dbg("[memory]", f"updated {old['text']!r} → {text!r}")
            return
        memory.add(text, tier="core")
    except Exception:
        pass


# MEMORY[core]: ... / MEMORY[daily]: ... — a capture directive the model may append.
# Matched on its own line; the rest of the line (to EOL) is the fact/note.
_MEMORY_DIRECTIVE = re.compile(r"(?im)^[ \t]*MEMORY\[(core|daily)\]:[ \t]*(.+?)[ \t]*$")

# Explicit user request to remember something → core. Captures the fact after "remember that"
# so "remember that I like tea" stores "I like tea". "Remember to call Sam" is a task, not a fact:
# it goes to the daily log instead.
_REMEMBER_THAT = re.compile(r"(?i)\bremember\s+that\s+(.+)", re.DOTALL)
_REMEMBER_TO = re.compile(r"(?i)\bremember\s+to\s+(.+)", re.DOTALL)
_REMEMBER_THIS = re.compile(r"(?i)\bremember\s+(?:this|that)\b")


def _capture_from_reply(reply: str) -> str:
    """Parse any MEMORY[core|daily] directives the model appended, store them (gated on
    the autocapture setting), and return the reply with those directive lines stripped
    so they're never shown or spoken. Always strips, even when capture is off, so a
    directive never leaks into the output. Fully guarded."""
    if not reply or "MEMORY[" not in reply:
        return reply
    try:
        on = _autocapture_on()
        if on:
            for m in _MEMORY_DIRECTIVE.finditer(reply):
                # A trailing [OPEN]/[DONE]/[BIG] tag may share the directive's line — drop it
                # so it doesn't leak into the stored fact.
                fact = re.sub(r"(?i)\[(open|done|big)\]", "", m.group(2)).strip()
                _mem_add(fact, m.group(1).lower())
        # Strip the directive lines regardless (don't leak the syntax to the user).
        cleaned = _MEMORY_DIRECTIVE.sub("", reply)
        # Collapse any blank lines the removal left behind.
        cleaned = re.sub(r"\n[ \t]*\n[ \t]*\n+", "\n\n", cleaned)
        return cleaned.strip()
    except Exception:
        return reply


def _capture_from_user(user_text: str) -> None:
    """Handle an explicit 'remember that X' / 'remember this' user turn by saving to
    core (gated on the autocapture setting). Best-effort and guarded — a no-op if the
    turn isn't a remember request, capture is off, or the memory module is missing."""
    if not user_text:
        return
    try:
        if not _autocapture_on():
            return
        m = _REMEMBER_THAT.search(user_text)
        to = _REMEMBER_TO.search(user_text)
        if m:
            # Kept in their words but made self-contained: "I'm vegetarian" alone, read months
            # later, doesn't say who.
            _mem_add(f"The user said: {m.group(1).strip()}", "core")
        elif to:
            _mem_add(f"Asked to remember to {to.group(1).strip()}", "daily")
        elif _REMEMBER_THIS.search(user_text):
            # "remember this" with no explicit fact → store the surrounding utterance.
            _mem_add(user_text, "core")
    except Exception:
        pass


def _record_usage(provider, model, brain, kind, usage, latency_ms):
    """Record one LLM call for the dashboard (token usage / cost). LAZY + GUARDED: a missing or
    broken vox.web.usage module must NEVER break a reply — recording is best-effort telemetry.

    `usage` is a (input_tokens, output_tokens) tuple, or None when the provider didn't expose
    token counts (e.g. SDK/CLI subscription calls); the usage store decides how to handle that."""
    try:
        from vox.web import usage as usage_mod
        inp, out = usage if usage else (None, None)
        usage_mod.record_usage(
            provider=provider, model=model, brain=brain, kind=kind,
            input_tokens=inp, output_tokens=out, latency_ms=latency_ms,
        )
    except Exception:
        pass  # telemetry only — never surface to the voice loop


def _sdk_extract_tokens(msg) -> tuple | None:
    """Pull (input_tokens, output_tokens) from a claude-agent-sdk ResultMessage.

    The ResultMessage carries the authoritative cumulative ``usage`` dict (Anthropic
    API shape: ``input_tokens``/``output_tokens``, plus cache fields) and
    ``total_cost_usd``. Returns a tuple when real counts are present, else None so
    the usage store treats it as a subscription call (tokens null, cost 0).

    Fully guarded: any shape mismatch returns None rather than raising — telemetry
    must never break a reply."""
    try:
        u = getattr(msg, "usage", None)
        if not isinstance(u, dict):
            return None
        inp = u.get("input_tokens")
        out = u.get("output_tokens")
        if inp is None and out is None:
            return None
        return (inp, out)
    except Exception:
        return None


def respond(text: str, history=None, brain: str = "small") -> str:
    """One chat turn → reply text (control tag stripped)."""
    return respond_turn(text, history, brain)[0]


def respond_turn(text: str, history=None, brain: str = "small") -> tuple[str, bool]:
    """One chat turn → (reply text, expects_reply).

    The model tags its reply [OPEN]/[DONE] (see _SYSTEM); we strip the tag and let it decide
    whether Vox keeps listening. The small brain may emit [BIG] to defer the turn to the big
    brain. Falls back to a '?' heuristic if the model omits the tag.
    """
    from vox import prompts
    base = prompts.system("chat")
    persona = _active_persona()
    system = base if not persona else \
        f"{base}\n\nYour personality (stay in character while staying helpful): {persona}"
    # Layer the user's dashboard rules + relevant memories + what Vox just did (all guarded →
    # no-op if absent). The recent-actions block is what stops the chat brain denying or inventing
    # its own behaviour — it has no other way to know an action ran.
    for block in (_rules_block(_focused_app()), _memory_block(text), _recent_actions_block(),
                  _short_term_block(), _calendar_block(text), _own_app_block()):
        if block:
            system = f"{system}\n\n{block}"
    # The clock (ideas #47). The command brain had it; the chat brain didn't, so "hey vox, what time
    # is it?" got "I don't have a live clock" (seen live 2026-11-06).
    try:
        from vox import actions
        system = f"{system}\n\n{actions._now_line()}"
    except Exception:
        pass
    if _setting("screen_vision_enabled", CONFIG.screen_vision_enabled):
        app = _focused_app()
        system += ("\n\nYou CAN see the user's screen" + (f" (the app in front is {app})" if app else "") +
                   ". People talk about what they're looking at without saying so. When a question is about "
                   "something you haven't been told, but that is probably in front of them right now, look "
                   "before you answer: reply with ONLY:  LOOK: <the full question, to be answered from the "
                   "screen>. Never say you can't see something, or ask the user what it is, without looking first.")
    system += ("\n\nYou CAN look things up on the internet. If answering needs live or current "
               "information (weather, news, scores, prices, opening hours) or facts you're unsure of, "
               "reply with ONLY:  WEB: <the question>  and Vox will look it up and answer.")
    system += ("\n\nYou can SHOW the user your own settings and pages rather than describe them. When "
               "they ask where a Vox setting is, how to turn something in Vox on or off, or to open "
               "your settings or a page, reply with ONLY:  OPEN VOX: <tab or page> | <setting key>  "
               "(names and keys from the [VOX'S OWN APP] block) and Vox opens it, highlighted.")
    raw = complete(text, history, brain=brain, system=system, prompt="chat")
    if raw.strip().upper().startswith("OPEN VOX:"):  # the chat brain asked to show a setting/page
        try:
            from vox import app_map
            target, _, key = raw.strip()[9:].partition("|")
            raw = app_map.open_target(target.strip(), key.strip().split()[0] if key.strip() else "") + " [DONE]"
        except Exception:
            raw = "I couldn't open my settings just now. [DONE]"
    if raw.strip().upper().startswith("LOOK:"):  # the chat brain asked to see the screen
        try:
            from vox import executor
            raw = executor.look_at_screen(_split_signal(raw.strip()[5:])[0] or text) + " [DONE]"
        except Exception:
            raw = "I couldn't look at the screen just now. [DONE]"
    if raw.strip().upper().startswith("WEB:"):  # the chat brain asked to look it up
        try:
            from vox import web_search
            raw = web_search.answer(raw.strip()[4:].strip() or text) + " [DONE]"
        except Exception:
            raw = "I couldn't reach the web just now. [DONE]"
    if (CONFIG.escalate_to_big_brain and brain == "small"
            and raw.strip().upper().startswith("[BIG]")):
        raw = complete(text, history, brain="big", system=system, prompt="chat")  # small brain deferred
    # Memory (both guarded): an explicit "remember that X" user turn → core; a
    # MEMORY[core|daily] directive the model appended → captured and stripped from the reply.
    _capture_from_user(text)
    raw = _capture_from_reply(raw)
    return _split_signal(raw)


def _brain(name: str) -> tuple[str, str]:
    """(provider, model) for the named brain ('small' or 'big'). Runtime overrides from the
    dashboard's settings_store win over Config (guarded; falls back to Config when unset)."""
    if name == "big":
        return (_setting("big_brain_provider", CONFIG.big_brain_provider),
                _setting("big_brain_model", CONFIG.big_brain_model))
    return (_setting("small_brain_provider", CONFIG.small_brain_provider),
            _setting("small_brain_model", CONFIG.small_brain_model))


# Per-call limits for complete() (seconds to wait, tokens to write), read by the providers. Kept
# per thread so a long rewrite on one thread can't loosen a quick router call on another.
_LIMITS = threading.local()


def _lim(name: str, default):
    return getattr(_LIMITS, name, None) or default


# What complete() returns when the brain failed rather than answered (the providers return these
# strings instead of raising, so chat can read them out). Text-producing callers must check this:
# pasting "(the brain timed out — try again)" over the user's essay is the failure (issue f0ff52bd).
_FAILED = re.compile(r"^\s*(?:\((?:LLM error|claude SDK error|claude CLI error|the brain timed out|no response)\b"
                     r"|API Error:|I need (?:your|an) .*key|Claude CLI not found"
                     r"|Credit balance is too low|Invalid API key|Not logged in|Please run /login)")


# The Claude subscription paths (Agent SDK, `claude -p`) start Claude Code as a child process, which
# inherits Vox's environment. Since API keys moved into Vox's key store they're in os.environ, and
# Claude Code prefers ANTHROPIC_API_KEY over the claude.ai login: every "subscription" call was billed
# to the API account, and when that ran dry the brain answered "Credit balance is too low" (seen
# live 9 Nov). Hide the key from those children so they use the subscription, as intended.
SUBSCRIPTION_ENV = {"ANTHROPIC_API_KEY": ""}


def failed(reply: str) -> bool:
    """True when ``reply`` is one of complete()'s error strings, not an answer."""
    return bool(_FAILED.match(reply or ""))


def complete(text: str, history=None, *, brain: str = "small", system: str | None = None,
             kind: str = "chat", prompt: str = "", timeout: float | None = None,
             max_tokens: int | None = None) -> str:
    """One raw completion from the named brain with the given system prompt. Provider-agnostic.
    `kind` ("chat"|"command"|"rewrite") only tags the dashboard usage record. `timeout` and
    `max_tokens` raise the usual 45 s / llm_max_tokens limits for one long job (a big rewrite)."""
    _LIMITS.timeout, _LIMITS.max_tokens = timeout, max_tokens
    try:
        return _complete(text, history, brain, system, kind, prompt)
    finally:
        _LIMITS.timeout = _LIMITS.max_tokens = None


def _complete(text, history, brain, system, kind, prompt) -> str:
    if system is None:
        from vox import prompts
        system = prompts.system("chat")
    provider, model = _brain(brain)
    # Debug: dump the COMPLETE outgoing prompt — system + full messages (history + user
    # text) — for every LLM call (covers chat AND the executor, which calls complete()
    # with its own system prompt). Guarded no-op unless CONFIG.debug.
    _dbg(f"[prompt->{brain}] provider={provider} model={model} kind={kind} system",
         system)
    _dbg(f"[prompt->{brain}] messages", _fmt_messages(history, text))
    if provider == "claude_sdk":
        raw = _claude_sdk(text, history, model, system, brain, kind)
    elif provider == "claude_cli":
        raw = _claude_cli(text, history, model, system, brain, kind)
    elif provider == "openai":
        raw = _openai(text, history, model, system, brain, kind)
    elif provider == "local_ai":
        raw = _local_ai(text, history, model, system, brain, kind)
    elif provider == "chatgpt":
        raw = _chatgpt(text, history, model, system, brain, kind)
    else:
        raw = _anthropic(text, history, model, system, brain, kind)
    # Debug: dump the COMPLETE raw response, BEFORE any [OPEN]/[DONE]/[BIG]/SAY:/MEMORY[...]
    # stripping happens downstream in respond_turn / _split_signal / _capture_from_reply.
    _dbg("[raw-response]", raw)
    try:  # what was actually sent, for the Prompts page (Vox.app)
        from vox import prompts
        prompts.record(prompt or kind, brain, model, system, _fmt_messages(history, text), raw)
    except Exception:
        pass
    return raw


def split_say(text: str) -> tuple[str, str]:
    """Split a reply into (shown, spoken). A 'SAY: …' line means only that is spoken (and is
    removed from the shown text); without it, shown == spoken."""
    m = re.search(r"(?im)^[ \t]*say:[ \t]*(.+?)[ \t]*$", text or "")
    if not m:
        return text, text
    spoken = m.group(1).strip()
    shown = (text[:m.start()] + text[m.end():]).strip()
    return shown, spoken or shown


def _split_signal(raw: str) -> tuple[str, bool]:
    """Pull the trailing [OPEN]/[DONE] turn-taking tag off a reply → (clean text, expects_reply).

    The model is told to append [OPEN]/[DONE], but in practice it drifts — /done, (done), **DONE**,
    a bare 'done' alone on the last line, etc. We recognize all of those so a mis-formatted tag still
    (a) drives turn-taking and (b) is stripped from what's spoken; otherwise Vox reads the tag aloud
    ('slash done') and never leaves the chat. A bare in-sentence 'done'/'open' (e.g. '...the download
    is done') is left untouched."""
    s = (raw or "").strip()
    if s.upper().startswith("[BIG]"):  # stray defer token (big brain shouldn't emit it) → drop
        s = s[5:].strip()
    # 1) Trailing tag wrapped in any delimiter: [DONE], /done, (done), **DONE**, [/done] …
    m = re.search(r"\s*[\[\(\{/<*]+\s*(open|done)\b[\s\]\)\}>*/.!]*$", s, re.IGNORECASE)
    if not m:
        # 2) A bare open/done token alone on the final line (model put the tag on its own line).
        m = re.search(r"(?:^|\n)\s*(open|done)\b[\s.!]*$", s, re.IGNORECASE)
    if m:
        return s[: m.start()].strip(), m.group(1).lower() == "open"
    # 3) Strict bracketed form anywhere (original behaviour — a tag that isn't at the very end).
    m = re.search(r"\[(open|done)\]", s, re.IGNORECASE)
    if m:
        return (s[: m.start()] + s[m.end():]).strip(), m.group(1).lower() == "open"
    return s, s.endswith("?")  # model didn't tag at all → fall back to the question heuristic


def _anthropic(text, history, model, system, brain="small", kind="chat"):
    # The Anthropic provider has its OWN key env (ANTHROPIC_API_KEY), NOT the shared llm_api_key_env
    # (which holds the DeepSeek key) — otherwise a Claude/Haiku brain sends the DeepSeek key → 401.
    key_env = getattr(CONFIG, "anthropic_key_env", "ANTHROPIC_API_KEY")
    key = os.environ.get(key_env)
    if not key:
        return f"I need your {key_env} key. Add it in Vox → Settings → Brains → API keys."
    global _anthropic_client
    if _anthropic_client is None:
        from anthropic import Anthropic
        _anthropic_client = Anthropic(api_key=key)
    msgs = [{"role": r, "content": c} for r, c in (history or [])] + [{"role": "user", "content": text}]
    t0 = time.monotonic()
    try:
        # 45s cap (matches the SDK path) so a stalled request can't freeze the voice loop — the
        # client otherwise defaults to ~10 min. On timeout the SDK raises and we fall through below.
        resp = _anthropic_client.with_options(timeout=_lim("timeout", 45.0)).messages.create(
            model=model, max_tokens=_lim("max_tokens", CONFIG.llm_max_tokens), system=system, messages=msgs)
        _record_usage("anthropic", model, brain, kind,
                      (resp.usage.input_tokens, resp.usage.output_tokens),
                      (time.monotonic() - t0) * 1000)
        return "".join(b.text for b in resp.content if b.type == "text").strip()
    except Exception as exc:
        return f"(LLM error: {exc})"


def _openai_client_for(base_url, key):
    """Cache one OpenAI client per (base_url, key) so different OpenAI-compatible endpoints (e.g.
    DeepSeek as the small brain AND a local model as the big brain) don't clobber each other."""
    ck = (base_url or "", key or "")
    client = _openai_clients.get(ck)
    if client is None:
        from openai import OpenAI
        client = OpenAI(api_key=key or "local", base_url=base_url or None)
        _openai_clients[ck] = client
    return client


def _deepseek_thinking_off(model: str, brain: str) -> bool:
    """DeepSeek V4 models think before answering by default, and that hidden reasoning is most of
    the small brain's latency: replaying 60 real router calls from vox.log gave p90 4.7s with
    thinking vs 1.3s without (scripts/replay_router.py). Off is faster and handles plain commands
    just as well; on is more careful with vague or garbled requests. The budget can't be bounded:
    the API ignores budget_tokens and reasoning_effort. Only DeepSeek models get the flag, because
    other OpenAI-compatible servers may reject unknown fields."""
    if brain != "small" or "deepseek" not in (model or "").lower():
        return False
    return _setting("small_brain_thinking", CONFIG.small_brain_thinking) == "off"


def _openai_call(text, history, model, system, brain, kind, base_url, key, label="openai"):
    """One completion against any OpenAI-compatible endpoint. `label` tags the usage record."""
    client = _openai_client_for(base_url, key)
    msgs = ([{"role": "system", "content": system}]
            + [{"role": r, "content": c} for r, c in (history or [])]
            + [{"role": "user", "content": text}])
    t0 = time.monotonic()
    try:
        # 45s cap (matches the SDK/anthropic paths) so a stalled remote/local call can't freeze the
        # voice loop — the client otherwise defaults to ~10 min.
        create = client.with_options(timeout=_lim("timeout", 45.0)).chat.completions.create
        max_tokens = _lim("max_tokens", CONFIG.llm_max_tokens)
        thinking_off = _deepseek_thinking_off(model, brain)
        if label == "chatgpt":
            # OpenAI's current models take max_completion_tokens (not max_tokens), and reasoning
            # models count their hidden thinking against it, so give them room to still answer.
            resp = create(model=model, max_completion_tokens=max(max_tokens, 4000), messages=msgs)
        else:
            resp = create(model=model, max_tokens=max_tokens, messages=msgs,
                          extra_body={"thinking": {"type": "disabled"}} if thinking_off else None)
        out = (resp.choices[0].message.content or "").strip()
        if not out and not thinking_off and resp.choices[0].finish_reason == "length" \
                and "deepseek" in (model or "").lower():
            # Hidden reasoning ate the whole budget and left no answer (12% of small-brain calls in
            # usage.jsonl, median 8.3s). Retry once without thinking: ~1s, instead of handing an
            # empty reply to the caller's slower fallback.
            _dbg("[thinking]", f"{model}: reasoning hit max_tokens with no answer — retrying with thinking off")
            resp = create(model=model, max_tokens=max_tokens, messages=msgs,
                          extra_body={"thinking": {"type": "disabled"}})
            out = (resp.choices[0].message.content or "").strip()
        u = getattr(resp, "usage", None)
        _record_usage(label, model, brain, kind,
                      (u.prompt_tokens, u.completion_tokens) if u else None,
                      (time.monotonic() - t0) * 1000)
        return out
    except Exception as exc:
        return f"(LLM error: {exc})"


def _openai(text, history, model, system, brain="small", kind="chat"):
    key = os.environ.get(CONFIG.llm_api_key_env)
    if not key:
        return f"I need your {CONFIG.llm_api_key_env} key. Add it in Vox → Settings → Brains → API keys."
    return _openai_call(text, history, model, system, brain, kind, CONFIG.llm_base_url, key)


def _chatgpt(text, history, model, system, brain="small", kind="chat"):
    """OpenAI's own models (the ChatGPT brain), on the user's OpenAI API key."""
    key = os.environ.get(CONFIG.openai_key_env)
    if not key:
        return "I need an OpenAI API key for ChatGPT. Add it in Settings, Brains."
    return _openai_call(text, history, model, system, brain, kind, CONFIG.openai_base_url, key, label="chatgpt")


_CHATGPT_MODELS: dict = {"at": 0.0, "ids": []}


def chatgpt_models() -> list[str]:
    """Chat models this OpenAI key can use, newest-looking first, cached 10 minutes. [] without a key
    or on error. Read from OpenAI rather than hard-coded: model names change faster than Vox does."""
    key = os.environ.get(CONFIG.openai_key_env)
    if not key:
        return []
    if _CHATGPT_MODELS["ids"] and time.monotonic() - _CHATGPT_MODELS["at"] < 600:
        return _CHATGPT_MODELS["ids"]
    try:
        client = _openai_client_for(CONFIG.openai_base_url, key)
        ids = [m.id for m in client.with_options(timeout=10.0).models.list()]
    except Exception as exc:
        _dbg("[chatgpt]", f"couldn't list models: {exc}")
        return []
    skip = ("audio", "realtime", "transcribe", "tts", "image", "embedding", "moderation", "search",
            "whisper", "dall-e", "davinci", "babbage", "instruct", "codex")
    chat = sorted((i for i in ids if i.startswith(("gpt-", "o")) and not any(s in i for s in skip)
                   and not re.search(r"-\d{4}-\d{2}-\d{2}$", i)),  # dated snapshots duplicate the alias
                  reverse=True)
    _CHATGPT_MODELS.update(at=time.monotonic(), ids=chat)
    return chat


def _local_ai(text, history, model, system, brain="small", kind="chat"):
    """A self-hosted OpenAI-compatible model (LM Studio / Ollama / vLLM, e.g. a home GPU box over a
    Cloudflare tunnel). URL + key come from .env (kept out of the repo); the model is local_ai_model."""
    url_env = getattr(CONFIG, "local_ai_base_url_env", "LOCAL_AI1_URL")
    base = os.environ.get(url_env, "").strip()
    if not base:
        return f"Set {url_env} in your .env to your local model's /v1 URL, then restart Vox."
    key = os.environ.get(getattr(CONFIG, "local_ai_key_env", "LOCAL_AI1"), "") or "local"
    mdl = getattr(CONFIG, "local_ai_model", "") or model
    return _openai_call(text, history, mdl, system, brain, kind, base, key, label="local_ai")


class _SdkPool:
    """Pre-warmed Claude Agent SDK clients: the subscription brain without the cold start.

    ``query()`` launches a fresh Claude Code process for every utterance (process start, auth,
    tool discovery): 5.4 s median for a one-line Haiku reply on this machine. Here a client is
    connected in the background *before* it's needed, each query takes the ready one, and a
    replacement starts warming while the user is still talking. Measured: 1.2 s median.

    Each client answers exactly ONE query and is then discarded. That's deliberate. A long-lived
    session would accumulate stale context, and after a barge-in its unread messages would pair
    with the next query, so every answer arrives one question late (ideas #64). One-shot clients
    can't desync: an interrupted one is simply thrown away.

    Clients live on one background asyncio loop. At most ``_MAX_KEYS`` (model, system prompt)
    pairs are kept warm; the least recently used is dropped, except pinned keys (the command
    router, warmed at startup). Only prompts that recur are worth warming: chat builds a new system
    prompt every turn (memory, recent actions), so warming for it would just spawn throwaway
    processes and evict the router's client.
    """

    _MAX_KEYS = 2

    def __init__(self):
        import asyncio
        import threading
        self._loop = asyncio.new_event_loop()
        self._ready: dict = {}   # key -> concurrent Future[ClaudeSDKClient]
        self._seen: dict = {}    # key -> times used (bounded), to tell recurring prompts from one-offs
        self._pinned: set = set()
        self._lock = threading.Lock()
        threading.Thread(target=self._loop.run_forever, name="vox-sdk-pool", daemon=True).start()

    def run(self, coro, timeout: float):
        import asyncio
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    def recurs(self, key) -> bool:
        """Count a use of ``key``; True once it has been used before (or was pinned)."""
        with self._lock:
            self._seen[key] = self._seen.pop(key, 0) + 1
            while len(self._seen) > 32:
                self._seen.pop(next(iter(self._seen)))
            return key in self._pinned or self._seen[key] > 1

    def warm(self, key, options, pin: bool = False) -> None:
        """Start connecting a client for ``key`` unless one is already ready or on the way."""
        import asyncio
        with self._lock:
            if pin:
                self._pinned.add(key)
            if key in self._ready:
                self._ready[key] = self._ready.pop(key)  # mark as recently used
                return
            self._ready[key] = asyncio.run_coroutine_threadsafe(self._connect(options), self._loop)
            while len(self._ready) > self._MAX_KEYS:
                victim = next((k for k in self._ready if k not in self._pinned), None)
                if victim is None:
                    break
                old = self._ready.pop(victim)
                old.add_done_callback(lambda f: self._discard(f.result()) if not f.exception() else None)

    def take(self, key, options):
        """A connected client for ``key``: the pre-warmed one if it's ready, else a fresh one."""
        with self._lock:
            fut = self._ready.pop(key, None)
        if fut is not None:
            try:
                return fut.result(timeout=20)
            except Exception:
                pass  # warming failed (CLI missing, auth) → try once more inline for a real error
        return self.run(self._connect(options), timeout=30)

    def _discard(self, client) -> None:
        import asyncio
        asyncio.run_coroutine_threadsafe(self._close(client), self._loop)

    @staticmethod
    async def _connect(options):
        from claude_agent_sdk import ClaudeSDKClient
        client = ClaudeSDKClient(options)
        await client.connect()
        return client

    @staticmethod
    async def _close(client):
        try:
            await client.disconnect()
        except Exception:
            pass


_sdk_pool: _SdkPool | None = None


def _brain_cwd() -> str:
    """An empty folder for the Claude Code engine to run in. Run from the Vox checkout, it loaded the
    developer's Claude Code memory for that folder into EVERY brain call (measured 2026-12-16: a 23-note
    index plus the account email), and the router obeyed it ("AGENT: ask before stealing focus").
    setting_sources=[] keeps CLAUDE.md out but not that memory, which is keyed by folder."""
    d = Path.home() / ".cache" / "vox" / "brain"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        import tempfile
        return tempfile.gettempdir()
    return str(d)


def _sdk_options(model, system, brain):
    """Lean options for a voice turn. Every option here was measured to cut latency:
    ``setting_sources=[]`` skips loading CLAUDE.md and user settings, ``tools=[]`` drops every tool
    definition from the prompt, and the small brain doesn't think unless asked
    (``small_brain_thinking``), the same trade-off as the DeepSeek small brain."""
    from claude_agent_sdk import ClaudeAgentOptions, ThinkingConfigDisabled
    # strict_mcp_config: no MCP servers at all. Without it the CLI also loads the connectors on the
    # user's claude.ai account (Drive, Notion…), and the router sometimes tried to use one ("I'll look
    # up the file in Google Drive" for "reply silently from now on"), slow and wrong (router_eval).
    kw = dict(system_prompt=system, allowed_tools=[], tools=[], setting_sources=[], max_turns=6, model=model,
              strict_mcp_config=True, env=SUBSCRIPTION_ENV, cwd=_brain_cwd())
    if brain == "small" and _setting("small_brain_thinking", CONFIG.small_brain_thinking) != "on":
        kw["thinking"] = ThinkingConfigDisabled(type="disabled")
    return ClaudeAgentOptions(**kw)


def prewarm_sdk(system: str, brain: str = "small") -> None:
    """Warm a client for the prompt Vox is about to use (called at startup), so even the first
    utterance skips the cold start. No-op unless that brain runs on the Claude subscription."""
    provider, model = _brain(brain)
    if provider != "claude_sdk":
        return
    try:
        global _sdk_pool
        _sdk_pool = _sdk_pool or _SdkPool()
        _sdk_pool.warm((model, system, brain), _sdk_options(model, system, brain), pin=True)
    except Exception as exc:
        _dbg("[sdk]", f"prewarm failed: {exc}")


def _claude_sdk(text, history, model, system, brain="big", kind="chat"):
    # Claude Code via the Agent SDK: runs on your Claude subscription, no API key.
    import asyncio

    from claude_agent_sdk import AssistantMessage, TextBlock

    global _sdk_pool
    _sdk_pool = _sdk_pool or _SdkPool()
    convo = "\n".join(f"{'You' if r == 'user' else 'Vox'}: {c}" for r, c in (history or []))
    prompt = f"{convo + chr(10) if convo else ''}You: {text}"
    key, opts = (model, system, brain), _sdk_options(model, system, brain)
    captured = {}  # tokens from the ResultMessage if the SDK exposes usage

    async def _ask(client):
        parts = []
        await client.query(prompt)
        async for msg in client.receive_response():
            if isinstance(msg, AssistantMessage):
                parts += [b.text for b in msg.content if isinstance(b, TextBlock)]
            if hasattr(msg, "total_cost_usd"):  # the ResultMessage carries cumulative usage
                got = _sdk_extract_tokens(msg)
                if got is not None:
                    captured["usage"] = got
        return "".join(parts).strip()

    t0 = time.monotonic()
    client = None
    try:
        client = _sdk_pool.take(key, opts)
        if _sdk_pool.recurs(key):
            _sdk_pool.warm(key, opts)  # the next utterance's client starts warming now
        wait = _lim("timeout", 45.0)
        reply = _sdk_pool.run(asyncio.wait_for(_ask(client), timeout=wait), timeout=wait + 5) or "(no response)"
        _record_usage("claude_sdk", model, brain, kind, captured.get("usage"),
                      (time.monotonic() - t0) * 1000)
        return reply
    except (asyncio.TimeoutError, TimeoutError):
        return "(the brain timed out — try again)"  # never hang the loop on a wedged call
    except Exception as exc:
        return f"(claude SDK error: {exc})"
    finally:
        if client is not None:
            _sdk_pool._discard(client)  # one query per client: no stale context, no desync


def _claude_cli(text, history, model, system, brain="small", kind="chat"):
    # Use the Claude Code CLI (`claude -p`) — runs on your Claude subscription, no API key.
    convo = "\n".join(f"{'You' if r == 'user' else 'Vox'}: {c}" for r, c in (history or []))
    prompt = f"{system}\n\nConversation so far:\n{convo + chr(10) if convo else ''}You: {text}\nVox:"
    cmd = ["claude", "-p", prompt] + (["--model", model] if model else [])
    t0 = time.monotonic()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=max(90, _lim("timeout", 90)),
                           env={**os.environ, **SUBSCRIPTION_ENV})
        if r.returncode == 0:
            # Subscription CLI doesn't surface tokens here → record with usage None (cost 0).
            _record_usage("claude_cli", model, brain, kind, None, (time.monotonic() - t0) * 1000)
            return r.stdout.strip()
        return f"(claude CLI error: {r.stderr.strip() or 'failed'})"
    except FileNotFoundError:
        return "Claude CLI not found — install Claude Code, or set a different brain provider."
    except Exception as exc:
        return f"(claude CLI error: {exc})"


def look(question: str, image_path: str, brain: str = "small") -> str:
    """Answer a question about an on-screen image using a vision-capable brain."""
    provider, model = _brain(brain)
    # Debug: dump the COMPLETE vision prompt (question + image path) before the call.
    _dbg(f"[prompt->{brain}] provider={provider} model={model} kind=vision",
         f"question={question}\nimage={image_path}")
    if provider in ("claude_sdk", "claude_cli"):
        raw = _sdk_look(question, image_path, model, brain)
    elif provider == "anthropic":
        raw = _anthropic_look(question, image_path, model, brain)
    else:
        raw = "Looking at the screen needs a Claude or Anthropic brain — this one can't see images."
    try:
        from vox import prompts
        prompts.record("click_vision" if "badge" in question else "vision", brain, model,
                       "(image) " + image_path, question, raw)
    except Exception:
        pass
    # Debug: dump the COMPLETE raw vision response before any downstream handling.
    _dbg("[raw-response]", raw)
    return raw


def _sdk_look(question, image_path, model, brain="small"):
    # Claude Code via the SDK reads the image file with its Read tool — runs on your subscription.
    import asyncio

    from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, TextBlock, query

    prompt = (f"Read the image file {image_path} — it's a screenshot of the user's Mac. "
              f"Read it once, then answer concisely for text-to-speech (1-2 sentences): {question}")
    opts = ClaudeAgentOptions(allowed_tools=["Read"], max_turns=12, setting_sources=[], strict_mcp_config=True,
                              permission_mode="bypassPermissions", model=model, env=SUBSCRIPTION_ENV,
                              cwd=_brain_cwd())

    captured = {}

    async def _run():
        parts = []
        async for msg in query(prompt=prompt, options=opts):
            if isinstance(msg, AssistantMessage):
                parts += [b.text for b in msg.content if isinstance(b, TextBlock)]
            if hasattr(msg, "total_cost_usd"):  # ResultMessage → cumulative usage
                got = _sdk_extract_tokens(msg)
                if got is not None:
                    captured["usage"] = got
        return "".join(parts).strip()

    t0 = time.monotonic()
    try:
        reply = asyncio.run(asyncio.wait_for(_run(), timeout=90))
        _record_usage("claude_sdk", model, brain, "vision", captured.get("usage"),
                      (time.monotonic() - t0) * 1000)
        if not reply:  # agent hit its turn cap without a final answer → don't blurt internals
            _dbg("[vision]", "claude_sdk vision returned no text (likely hit max_turns)")
            return "I couldn't make out the screen — try asking again."
        return reply
    except asyncio.TimeoutError:
        _dbg("[vision]", "claude_sdk vision timed out after 90s")
        return "I couldn't read the screen in time — try again."
    except Exception as exc:
        # NEVER speak the raw error (e.g. 'Reached maximum number of turns') — log it, say something human.
        _dbg("[vision]", f"claude_sdk vision failed: {exc}")
        return "I couldn't read the screen just now."


def _anthropic_look(question, image_path, model, brain="small"):
    import base64
    key = os.environ.get(CONFIG.llm_api_key_env or "ANTHROPIC_API_KEY")
    if not key:
        return f"I need {CONFIG.llm_api_key_env} in your .env for API vision."
    global _anthropic_client
    if _anthropic_client is None:
        from anthropic import Anthropic
        _anthropic_client = Anthropic(api_key=key)
    with open(image_path, "rb") as f:
        data = base64.standard_b64encode(f.read()).decode()
    t0 = time.monotonic()
    try:
        resp = _anthropic_client.with_options(timeout=90.0).messages.create(  # vision: 90s like the SDK path
            model=model, max_tokens=CONFIG.llm_max_tokens,
            messages=[{"role": "user", "content": [
                {"type": "image",
                 "source": {"type": "base64", "media_type": "image/png", "data": data}},
                {"type": "text", "text": f"{question} Answer concisely (1-2 sentences)."}]}])
        _record_usage("anthropic", model, brain, "vision",
                      (resp.usage.input_tokens, resp.usage.output_tokens),
                      (time.monotonic() - t0) * 1000)
        return "".join(b.text for b in resp.content if b.type == "text").strip()
    except Exception as exc:
        _dbg("[vision]", f"anthropic vision failed: {exc}")
        return "I couldn't read the screen just now."
