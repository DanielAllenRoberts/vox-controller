"""Wait for the screen to react to an action and stop moving, instead of sleeping a fixed time.

Most clicks redraw within 100 ms, so a fixed 0.4 s wastes time on them, and is still too short for a
sheet sliding in. Looking costs ~10 ms (a small in-memory grab; nothing is saved).

  • Nothing visibly changed: wait the full ``react`` time, exactly as the fixed sleep did.
  • Something changed: go on once it has been still for ``QUIET`` seconds.
  • Still moving (a video, a spinner): go on after ``react + EXTRA``.
"""

from __future__ import annotations

import time

QUIET = 0.12     # still for this long = done moving
EXTRA = 0.4      # the most a moving screen can add to the old fixed wait
POLL = 0.03
_W, _H = 160, 100
_CELL_DIFF = 6   # gray levels (of 255) a cell must move to count
_MIN_CELLS = 4   # fewer changed cells than this is a blinking text cursor


def look():
    """A small gray picture of the screen without Vox's own overlays, or None if it can't be taken."""
    try:
        import numpy as np
        import Quartz
        shown = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0) or []
        ids = [w["kCGWindowNumber"] for w in shown if w.get("kCGWindowOwnerName") != "Vox"]
        img = Quartz.CGWindowListCreateImageFromArray(
            Quartz.CGDisplayBounds(Quartz.CGMainDisplayID()), ids, Quartz.kCGWindowImageNominalResolution)
        if img is None:
            return None
        buf = bytearray(_W * _H)
        ctx = Quartz.CGBitmapContextCreate(buf, _W, _H, 8, _W, Quartz.CGColorSpaceCreateDeviceGray(), 0)
        Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, _W, _H), img)
        return np.frombuffer(bytes(buf), np.uint8).astype(np.int16)
    except Exception:
        return None


def differs(a, b) -> bool:
    return int((abs(a - b) > _CELL_DIFF).sum()) >= _MIN_CELLS


def wait(before, react: float, look=look, clock=time.monotonic, sleep=time.sleep) -> None:
    """Return once the screen has changed from ``before`` and gone still (see the module docstring)."""
    start = clock()
    last, changed_at = before, None
    while True:
        now = clock()
        if changed_at is None and now - start >= react:
            return
        if changed_at is not None and (now - changed_at >= QUIET or now - start >= react + EXTRA):
            return
        sleep(POLL)
        cur = look() if last is not None else None
        if cur is None:   # can't see the screen: the old fixed wait
            sleep(max(0.0, start + react - clock()))
            return
        if differs(last, cur):
            changed_at = clock()
        last = cur
