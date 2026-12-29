"""Working alongside a screen-agent run, the way Skydive does it (docs/plan/skydive).

One run at a time (``agent._running``), so this is module state, reset by ``start()``:

  • **Esc twice** stops the run. One Esc only pauses it: it's also how you close a popup, and the
    agent sends Escape itself.
  • **You come first.** Moving the mouse, clicking or typing pauses the run; it carries on once
    you've been still for ``RESUME_AFTER`` seconds, with a fresh look at the screen.
  • **Steering.** Anything you say while it works reaches its next step as a note.
  • **Review.** Before a send, delete, pay, quit… the agent asks out loud and waits for a yes.
  • **Captions.** What it's doing right now goes to the on-screen pill.

The input watcher polls Quartz (no event tap, so no extra permission and nothing swallowed). The
agent's own clicks and keys are told apart by time: it marks itself busy around every action
(``acting()``), and input seen in that window is its own.
"""

from __future__ import annotations

import math
import queue
import re
import threading
import time
from contextlib import contextmanager

ESC_WINDOW = 1.0     # seconds between the two Esc presses
MOUSE_SLACK = 40.0   # points the cursor may drift before it counts as the user's
RESUME_AFTER = 1.5   # seconds of quiet before the agent carries on
AFTER_ACTION = 0.5   # input this soon after the agent acted is still the agent's own

_lock = threading.Lock()
_notes: "queue.Queue[str]" = queue.Queue()
_hold_until = 0.0
_last_user = 0.0      # when the user last touched the mouse or keyboard during this run
_acting = 0           # >0 while the agent is posting input
_busy_until = 0.0
_review: dict | None = None
_on_stop = None       # set by start(): what a double Esc calls


def start(on_stop) -> None:
    """A run is starting: forget the last one."""
    global _hold_until, _last_user, _acting, _busy_until, _review, _on_stop
    with _lock:
        _hold_until = _last_user = _busy_until = 0.0
        _acting, _review, _on_stop = 0, None, on_stop
    while not _notes.empty():
        _notes.get_nowait()


# --- whose input is it? -------------------------------------------------------------------------

@contextmanager
def acting():
    """Wrap every action the agent takes, so its own clicks and keys aren't read as the user's."""
    global _acting, _busy_until
    with _lock:
        _acting += 1
    try:
        yield
    finally:
        with _lock:
            _acting -= 1
            _busy_until = time.monotonic() + AFTER_ACTION


def agent_busy(now: float | None = None) -> bool:
    return _acting > 0 or (now if now is not None else time.monotonic()) < _busy_until


def hold(seconds: float = RESUME_AFTER, now: float | None = None) -> None:
    """The user is using the computer: act no more until they've been quiet for ``seconds``."""
    global _hold_until, _last_user
    now = now if now is not None else time.monotonic()
    with _lock:
        _hold_until = max(_hold_until, now + seconds)
        _last_user = now


def held(now: float | None = None) -> bool:
    return (now if now is not None else time.monotonic()) < _hold_until


def last_user_input() -> float:
    return _last_user


class Watch:
    """Turns raw input readings into hold / stop. Pure, so it's tested without a screen."""

    def __init__(self):
        self.last_esc = -1e9
        self.esc_was_down = False
        self.base = None

    def tick(self, now: float, esc_down: bool, pos, button_down: bool, key_age: float) -> None:
        busy = agent_busy(now)
        if esc_down and not self.esc_was_down and not busy:
            if now - self.last_esc < ESC_WINDOW:
                self.last_esc = -1e9
                if _on_stop:
                    _on_stop()
            else:
                self.last_esc = now
                hold(now=now)
        self.esc_was_down = esc_down
        if pos is not None:
            if busy or self.base is None:
                self.base = pos  # where the agent left the cursor
            elif math.dist(self.base, pos) > MOUSE_SLACK:
                self.base = pos
                hold(now=now)
        if not busy and (button_down or key_age < 0.15):
            hold(now=now)


def watch(stop: threading.Event) -> None:
    """Thread body for the length of a run: read the mouse and keyboard every 50 ms."""
    try:
        import Quartz
    except Exception:
        return
    hid = Quartz.kCGEventSourceStateHIDSystemState
    w = Watch()
    while not stop.wait(0.05):
        try:
            loc = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
            w.tick(time.monotonic(),
                   bool(Quartz.CGEventSourceKeyState(hid, 53)),  # kVK_Escape
                   (loc.x, loc.y),
                   bool(Quartz.CGEventSourceButtonState(hid, 0) or Quartz.CGEventSourceButtonState(hid, 1)),
                   float(Quartz.CGEventSourceSecondsSinceLastEventType(hid, Quartz.kCGEventKeyDown)))
        except Exception:
            return


def wait_out_hold(stopped) -> bool:
    """Block while the user has the controls. True if there was a pause (the screen may have
    changed); returns early when ``stopped()`` turns true."""
    if not held():
        return False
    caption("Paused while you work")
    while held() and not stopped():
        time.sleep(0.1)
    caption("Carrying on")
    return True


# --- steering -----------------------------------------------------------------------------------

def steer(text: str) -> None:
    if (text or "").strip():
        _notes.put(text.strip())


def take_notes() -> list[str]:
    out = []
    while not _notes.empty():
        out.append(_notes.get_nowait())
    return out


def hear(text: str) -> str:
    """Something the user said while a run is in flight (not a stop). A yes/no answers a pending
    review; anything else steers the run. Returns a line for the log."""
    from vox.executor import _AFFIRMATIVE, _NEGATIVE_REPLY
    if _review is not None:
        if _AFFIRMATIVE.match(text or ""):
            answer(True)
            return "✅ Go ahead (review)."
        if _NEGATIVE_REPLY.match(text or ""):
            answer(False)
            return "✋ Don't (review)."
    steer(text)
    return f"→ to the screen agent: {text!r}"


# --- review before risky actions ----------------------------------------------------------------

# A control with one of these words in its name sends, pays, deletes or is otherwise hard to undo.
_RISKY_LABEL = re.compile(
    r"\b(?:send|delete|remove|erase|discard|pay|buy|purchase|order|checkout|check out|submit|post|"
    r"publish|transfer|uninstall|reset|sign out|log out|empty trash|move to trash|unsubscribe)\b", re.I)
_RISKY_KEYS = [{"cmd", "q"}, {"cmd", "delete"}, {"cmd", "shift", "delete"}, {"cmd", "option", "delete"}]
_SEND_KEYS = [{"return"}, {"cmd", "return"}, {"ctrl", "return"}, {"shift", "cmd", "return"}]
# Where Return sends what you've typed.
_SEND_APPS = {"slack", "messages", "whatsapp", "mail", "microsoft teams", "teams", "discord", "telegram",
              "signal", "outlook", "microsoft outlook", "spark", "superhuman", "messenger"}
_RISKY_TYPED = ("rm -rf", "sudo rm", "drop table", "mkfs", "git push --force", "git push -f", "shutdown")
_KEY_ALIASES = {"command": "cmd", "super": "cmd", "meta": "cmd", "control": "ctrl", "alt": "option",
                "opt": "option", "enter": "return", "kp_enter": "return", "backspace": "delete"}


def _keys(combo: str) -> set[str]:
    parts = re.split(r"[+\-\s]+", (combo or "").strip().lower())
    return {_KEY_ALIASES.get(p, p) for p in parts if p}


def needs_review(name: str, inp: dict, app: str = "", label: str = "") -> str | None:
    """What a tool call is about to do, in words, when it needs the user's OK first; else None.
    ``label`` names what a coordinate click lands on (from the accessibility tree), when known."""
    inp = inp or {}
    if inp.get("sensitive"):
        return str(inp.get("reason") or "").strip() or _say_action(name, inp, label) or "do that"
    in_send_app = (app or "").strip().lower() in _SEND_APPS
    action = inp.get("action", "") if name == "computer" else name
    if name == "click_element" or action in ("left_click", "double_click", "triple_click"):
        target = inp.get("label", "") if name == "click_element" else label
        if target and _RISKY_LABEL.search(target):
            return f'click "{target}"'
    if action == "left_click_drag" and "trash" in label.lower():
        return f'drop that on "{label}"'
    if action == "key":
        keys = _keys(inp.get("text", ""))
        if any(c == keys for c in _RISKY_KEYS):
            return f"press {inp.get('text')}"
        if in_send_app and any(c == keys for c in _SEND_KEYS):
            return f"press {inp.get('text')} in {app}, which sends it"
    if action in ("type", "type_text"):
        typed = str(inp.get("text", ""))
        if in_send_app and typed.endswith("\n"):
            return f"send that in {app}"
        if any(w in typed.lower() for w in _RISKY_TYPED):
            return f"type {typed.strip()[:60]!r}"
    if name == "run_command" and re.match(r"\s*quit\b", str(inp.get("command", "")), re.I):
        return str(inp.get("command")).strip()
    return None


def ask(what: str, timeout: float, stopped) -> bool | None:
    """Ask the user before doing ``what``: out loud, and in the pill. True = go ahead, False = no,
    None = no answer in time (or the run was stopped)."""
    global _review
    ev = threading.Event()
    with _lock:
        _review = {"what": what, "event": ev, "allow": None}
    try:
        caption(f"OK to {what}? Say yes or no")
        try:
            from vox import tts
            tts.speak(f"Should I {what}?")
        except Exception:
            pass
        deadline = time.monotonic() + timeout
        while not ev.wait(0.1):
            if stopped() or time.monotonic() > deadline:
                return None
        return _review["allow"]
    finally:
        with _lock:
            _review = None


def review_pending() -> str | None:
    r = _review
    return r["what"] if r else None


def answer(allow: bool) -> bool:
    r = _review
    if r is None:
        return False
    r["allow"] = bool(allow)
    r["event"].set()
    return True


# --- captions -----------------------------------------------------------------------------------

def caption(text: str | None) -> None:
    """The agent's current step, for the on-screen pill. None clears it (the run is over)."""
    try:
        from vox import runtime
        runtime.hud("agent", text=text or "", on=text is not None)
    except Exception:
        pass


def _say_action(name: str, inp: dict, label: str = "") -> str:
    """A tool call in a few plain words, for the caption and the review question."""
    inp = inp or {}
    if name == "click_element":
        return f'click "{inp.get("label", "")}"'
    if name == "run_command":
        return str(inp.get("command", ""))
    if name == "type_text":
        return f"type {str(inp.get('text', ''))[:40]!r}"
    if name == "point":
        return f'show you {inp.get("label") or "where"}'
    if name == "wait_for_user":
        return "wait for you"
    action = inp.get("action", "")
    if action in ("left_click", "double_click", "triple_click", "right_click", "middle_click"):
        return f'click "{label}"' if label else "click"
    if action == "type":
        return f"type {str(inp.get('text', ''))[:40]!r}"
    if action == "key":
        return f"press {inp.get('text', '')}"
    if action == "left_click_drag":
        return "drag that across"
    if action == "scroll":
        return f"scroll {inp.get('scroll_direction', 'down')}"
    if action in ("screenshot", "zoom"):
        return "look at the screen"
    return action.replace("_", " ")


def step_caption(name: str, inp: dict, label: str = "") -> str:
    s = _say_action(name, inp, label)
    return (s[:1].upper() + s[1:]) if s else "Working…"
