"""In case you missed it: alerts that went off while nobody was at the Mac.

Reminders, alarms, timers and agent alerts still go off on time. Each is also noted here, and what
settles whether it was heard is what happened AROUND it, not a long idle limit: walking off a minute
before a reminder is still missing it. Real input or a word to Vox near the moment means heard;
otherwise it's kept, on disk, and said once when the user is back.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime

from vox import presence
from vox.paths import DATA_DIR

_STORE = DATA_DIR / "missed.json"
_LOCK = threading.Lock()
_BEFORE = 30.0            # seconds: signs of the user this long before an alert…
_AFTER = 45.0             # …or this long after it mean it was heard
_KEEP = 24 * 3600.0
_SPOKEN = 3               # more than this is a speech: the rest are on the Conversation page
_moved_at: float | None = None   # first input since the miss; a second, later one is a person


def _load() -> list[dict]:
    try:
        return [a for a in json.loads(_STORE.read_text()) if isinstance(a, dict) and a.get("what")]
    except Exception:
        return []


def _save(alerts: list[dict]) -> None:
    try:
        tmp = _STORE.with_suffix(".tmp")
        tmp.write_text(json.dumps(alerts))
        tmp.replace(_STORE)
    except Exception:
        pass


def sent(what: str) -> None:
    """An alert is going off now. ``what`` reads naturally before a time: "your timer went off"."""
    if presence._setting("missed_recap", True) is False:
        return
    what = " ".join(what.split()).rstrip(".")
    if len(what) > 140:
        what = what[:140].rsplit(" ", 1)[0] + "…"
    with _LOCK:   # a repeating reminder is one thing to catch up on, not ten
        _save([a for a in _load() if a["what"] != what] + [{"what": what, "ts": time.time()}])


def clock(ts: float) -> str:
    at = datetime.fromtimestamp(ts)
    said = f"{at.hour % 12 or 12}:{at:%M %p}"
    return said if at.date() == datetime.now().date() else f"{said} on {at:%A}"


def _recap(alerts: list[dict]) -> tuple[str, str]:
    """(in full, as spoken)"""
    lines = [f"{a['what']} at {clock(a['ts'])}" for a in alerts]
    full = "In case you missed it: " + "; ".join(lines) + "."
    if len(lines) <= _SPOKEN:
        return full, full
    return full, ("In case you missed it: " + "; ".join(lines[-_SPOKEN:])
                  + f"; and {len(lines) - _SPOKEN} more, on the Conversation page.")


def _is_back(since: float, now: float) -> bool:
    """The user has shown up after ``since``, and this is a moment to speak."""
    global _moved_at
    if presence.screen_locked():
        _moved_at = None
        return False
    spoke = presence.spoke_at()
    if spoke > since:
        return presence.answered(now)      # what they asked for comes first
    moved = now - presence.idle_seconds()
    if moved <= since:
        _moved_at = None
        return False
    if _moved_at is None:                  # one nudge could be a bumped desk
        _moved_at = moved
    return moved > _moved_at + 1


def check() -> None:
    """Every scheduler tick: drop what was heard, and once the user is back, say what wasn't."""
    global _moved_at
    now = time.time()
    with _LOCK:
        before = _load()
        alerts = [a for a in before if now - a["ts"] < _KEEP]
        if not alerts:
            if before:
                _save([])
            return
        latest = max(now - presence.idle_seconds(), presence.spoke_at())
        here = not presence.screen_locked()
        keep = []
        for a in alerts:
            if not a.get("missed"):
                if now - a["ts"] <= _AFTER:
                    if here and latest >= a["ts"] - _BEFORE:
                        continue           # heard
                else:
                    a["missed"] = True
                    a["watching"] = here and presence.watching()
            keep.append(a)
        missed = [a for a in keep if a.get("missed")]
        back = bool(missed) and _is_back(max(a["ts"] for a in missed) + _AFTER, now)
        if back:
            keep = [a for a in keep if not a.get("missed")]
            _moved_at = None
        if keep != before or back:
            _save(keep)
    if back:
        _tell(missed)


def _tell(alerts: list[dict]) -> None:
    full, spoken = _recap(alerts)
    from vox import bubble, speech_lock, tts, working_memory
    from vox.web import conversation
    working_memory.note_did(f"told the user: {full}")   # so "remind me of that again at 5" works
    conversation.record_turn("assistant", full, kind="reply")
    # With a video or call on they probably heard it the first time, and talking over it is worse.
    quiet = presence.watching() or all(a.get("watching") for a in alerts)
    if quiet or speech_lock.paused() or not presence._setting("tts_enabled", True):
        bubble.show(full, source="Vox")
    else:
        tts.speak(spoken)
