"""Vox never says it doesn't understand: it acts on a best guess, or stays quiet.

"I'm not sure what you mean…" / "Good timing for what?" was the reply users complained about most,
and in vox.log it mostly answered talk that was never meant for Vox. A brain reply like that is
dropped; a real question with content is still asked.

Runs under pytest, or standalone:  .venv/bin/python tests/test_no_puzzled_replies.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vox import executor  # noqa: E402

DROPPED = [
    "Good timing for what? I'm here — what can I help you with?",
    'I\'m not sure what you mean by "terminate task". Did you want me to stop listening?',
    "I'm not quite sure what you're asking for. Medium amount of what?",
    "I didn't quite catch that — it sounds like speech-to-text got a bit tangled.",
    "Could you clarify what you'd like me to do?",
    "unclear request",
]
KEPT = [
    "Which Sam do you mean — Sam Lee or Sam Park?",
    "It's 9:12.",
    "Octopuses have three hearts and blue blood.",
    "There's nothing on your board in Doing.",
]


def test_puzzled_replies_are_dropped():
    for reply in DROPPED:
        assert executor._PUZZLED.search(reply), reply


def test_real_answers_and_questions_are_kept():
    for reply in KEPT:
        assert not executor._PUZZLED.search(reply), reply


def test_the_router_is_told_to_ignore_rather_than_ask():
    rules = executor._SYSTEM
    assert "NEVER reply that you're not sure what they mean" in rules
    assert "When unsure, do NOT ignore" not in rules
    assert "never ask which app they're in" in rules


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
