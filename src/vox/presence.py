"""Is the user at the Mac? (ideas #60; ``vox.missed`` says what went off while they weren't.)

A busy Mac isn't a person: the idle clock here is the hardware one, which running programs don't
touch, nor do clicks that Vox or another agent makes (measured 2026-12-28).

Away = the screen is locked, or there's been no keyboard/mouse input AND nothing said or typed to
Vox for ``reminder_away_minutes``. Talking to Vox counts as being here: someone using it by voice
alone never touches the keyboard. Guarded: if it can't tell, it says "here", so nothing is held.
"""

from __future__ import annotations

import time


def _setting(key: str, fallback):
    try:
        from vox.web import settings_store
        val = settings_store.get(key)
        return fallback if val is None else val
    except Exception:
        return fallback


def idle_seconds() -> float:
    """Seconds since the last keyboard/mouse/trackpad input (0 if unknown)."""
    try:
        import Quartz
        return float(Quartz.CGEventSourceSecondsSinceLastEventType(
            Quartz.kCGEventSourceStateHIDSystemState, Quartz.kCGAnyInputEventType))
    except Exception:
        return 0.0


def screen_locked() -> bool:
    try:
        import Quartz
        d = Quartz.CGSessionCopyCurrentDictionary()
        return bool(d and d.get("CGSSessionScreenIsLocked"))
    except Exception:
        return False


def spoke_at() -> float:
    """When the user last said or typed something to Vox (0 if not lately)."""
    try:
        from vox import working_memory
        said = [e for e in working_memory.recent(minutes=120, limit=400) if e.get("who") == "user"]
        return said[-1]["ts"] if said else 0.0
    except Exception:
        return 0.0


def answered(now: float) -> bool:
    """Vox has dealt with what the user last said (or has had long enough to)."""
    try:
        from vox import runtime, working_memory
        if runtime.mode()[0] == "dictation":   # they're mid-sentence
            return False
        last = working_memory.recent(minutes=120, limit=400)[-1]
        return now - last["ts"] > (30 if last.get("who") == "user" else 3)
    except Exception:
        return True


def watching() -> bool:
    """A video or call is on: apps showing one ask macOS to keep the display lit. Keeping only the
    Mac awake, as a long terminal job does, isn't that."""
    try:
        import subprocess
        out = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True, timeout=5).stdout
        return any(" PreventUserIdleDisplaySleep " in line or " NoDisplaySleepAssertion " in line
                   for line in out.splitlines() if line.strip().startswith("pid "))
    except Exception:
        return False


def away() -> bool:
    if screen_locked():
        return True
    limit = float(_setting("reminder_away_minutes", 5) or 5) * 60
    return idle_seconds() > limit and time.time() - spoke_at() > limit
