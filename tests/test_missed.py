"""In case you missed it: what went off while nobody was at the Mac is said when they're back."""

import datetime as dt

import pytest

from vox import missed, presence, scheduler


class Mac:
    """A pretend Mac: a clock, and when the user last touched it or spoke."""

    def __init__(self):
        self.now = dt.datetime(2026, 1, 5, 14, 15).timestamp()
        self.moved = self.spoke = 0.0
        self.locked = self.video = False
        self.answered = True
        self.said, self.shown = [], []

    def wait(self, seconds):
        for _ in range(int(seconds / 5)):
            self.now += 5
            missed.check()

    def use(self):
        """Sit down and keep using it for a bit."""
        for _ in range(3):
            self.now += 5
            self.moved = self.now
            missed.check()


@pytest.fixture
def mac(monkeypatch):
    from vox import bubble, speech_lock, tts, working_memory
    from vox.web import conversation
    m = Mac()

    class Day(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(m.now)
    monkeypatch.setattr(missed.time, "time", lambda: m.now)
    monkeypatch.setattr(missed, "datetime", Day)
    monkeypatch.setattr(missed, "_moved_at", None)
    monkeypatch.setattr(presence, "idle_seconds", lambda: m.now - m.moved)
    monkeypatch.setattr(presence, "spoke_at", lambda: m.spoke)
    monkeypatch.setattr(presence, "screen_locked", lambda: m.locked)
    monkeypatch.setattr(presence, "watching", lambda: m.video)
    monkeypatch.setattr(presence, "answered", lambda now: m.answered)
    monkeypatch.setattr(presence, "_setting", lambda k, d: d)
    monkeypatch.setattr(speech_lock, "paused", lambda: False)
    monkeypatch.setattr(tts, "speak", m.said.append)
    monkeypatch.setattr(bubble, "show", lambda text, **k: m.shown.append(text))
    monkeypatch.setattr(working_memory, "note_did", lambda t: None)
    monkeypatch.setattr(conversation, "record_turn", lambda *a, **k: None)
    return m


STRETCH = "your reminder to stretch went off"
RECAP = "In case you missed it: your reminder to stretch went off at 2:15 PM."


def test_heard_when_someone_is_there(mac):
    mac.moved = mac.now - 10
    missed.sent(STRETCH)
    mac.wait(300)
    mac.use()
    assert mac.said == []


def test_leaving_a_minute_before_still_counts_as_missing_it(mac):
    mac.moved = mac.now - 60
    missed.sent(STRETCH)
    mac.wait(600)
    assert mac.said == []        # nobody there: nothing is repeated to an empty room
    mac.use()
    assert mac.said == [RECAP]
    mac.use()
    assert mac.said == [RECAP]   # once


def test_one_nudge_is_not_a_person(mac):
    missed.sent(STRETCH)
    mac.wait(600)
    mac.moved = mac.now
    mac.wait(60)
    assert mac.said == []


def test_nothing_is_said_to_a_locked_screen(mac):
    mac.locked = True
    missed.sent(STRETCH)
    mac.wait(600)
    mac.use()
    assert mac.said == []
    mac.locked = False
    mac.use()
    assert mac.said == [RECAP]


def test_a_request_is_answered_before_the_recap(mac):
    missed.sent(STRETCH)
    mac.wait(600)
    mac.spoke, mac.answered = mac.now, False
    mac.wait(20)
    assert mac.said == []
    mac.answered = True
    mac.wait(5)
    assert mac.said == [RECAP]


def test_a_video_gets_a_card_not_a_voice(mac):
    mac.video = True
    missed.sent(STRETCH)
    mac.wait(600)
    mac.use()
    assert mac.said == [] and mac.shown == [RECAP]


def test_repeats_collapse_and_long_lists_are_cut_short(mac):
    for i in range(3):
        missed.sent(STRETCH)
        mac.wait(600)
    for i in range(4):
        missed.sent(f"your timer for thing {i} went off")
        mac.wait(60)
    mac.use()
    assert len(mac.said) == 1
    assert "stretch" not in mac.said[0] and mac.said[0].endswith("and 2 more, on the Conversation page.")


def test_yesterday_is_named(mac):
    missed.sent(STRETCH)
    mac.wait(12 * 3600)
    mac.use()
    assert mac.said == ["In case you missed it: your reminder to stretch went off at 2:15 PM on Monday."]


def test_a_reminder_goes_off_on_time_when_away_but_a_routine_waits(monkeypatch):
    monkeypatch.setattr(presence, "away", lambda: True)
    now = dt.datetime(2026, 1, 5, 14, 15)
    due = {"fire_at": now.isoformat()}
    assert not scheduler._should_hold({"kind": "reminder", **due}, now)
    assert scheduler._should_hold({"kind": "routine", **due}, now)


def test_a_busy_terminal_is_not_a_video(monkeypatch):
    import subprocess
    line = "   pid 1(x): [0x1] 00:00:01 {} named: \"y\"\n"
    out = {"text": line.format("PreventUserIdleSystemSleep")}
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, out["text"], ""))
    assert not presence.watching()
    out["text"] += line.format("NoDisplaySleepAssertion")
    assert presence.watching()
