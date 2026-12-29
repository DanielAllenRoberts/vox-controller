"""Seen live in Google Sheets:

- "Great, can you change it to ANT as in an ant crawls across the page?" was summarised to the
  rewrite instruction "ANT"; the rewrite brain replied "I appreciate you providing instructions, but
  'ANT' isn't a clear instruction…" and that was pasted into the cell.
- The brain didn't know the screen agent had just edited cell F1, so "it" meant nothing.
"""

import time

import pytest

from vox import actions, agent, assistant, executor

REFUSAL = ("I appreciate you providing instructions, but \"ANT\" isn't a clear instruction for how to "
           "rewrite text. Could you please clarify what you'd like me to do?")


def test_a_confused_rewrite_is_never_pasted(monkeypatch):
    for reply in (REFUSAL, "CANT"):
        monkeypatch.setattr(assistant, "complete", lambda *a, **k: reply)
        with pytest.raises(executor._CantRewrite):
            executor._rewrite("and.", "ANT")


def test_the_rewrite_gets_the_users_own_words(monkeypatch):
    sent = []
    monkeypatch.setattr(assistant, "complete", lambda text, *a, **k: sent.append(text) or "Ant")
    assert executor._rewrite("and.", "ANT", "change it to ANT as in an ant crawls across the page") == "Ant"
    assert "an ant crawls across the page" in sent[0]


def test_when_the_rewrite_is_lost_the_agent_takes_it(monkeypatch):
    started = []
    monkeypatch.setattr(assistant, "complete",
                        lambda *a, **k: REFUSAL if k.get("prompt") == "edit" else "EDIT: ANT")

    def edit_selection(fn):  # copy the selection, rewrite, paste — minus the clipboard
        try:
            fn("and.")
        except Exception:
            return "Couldn't rewrite it. Your text is untouched."
        return "Done — rewrote the selection."
    monkeypatch.setattr(actions, "edit_selection", edit_selection)
    monkeypatch.setattr(executor, "_agent_ready", lambda: True)
    monkeypatch.setattr(agent, "run_async", lambda task, on_done=None: started.append(task))
    monkeypatch.setattr(agent, "unavailable_reason", lambda: None)
    monkeypatch.setattr(agent, "is_running", lambda: False)
    real = executor._setting
    monkeypatch.setattr(executor, "_setting", lambda k, d=None: True if k == "agent_enabled" else real(k, d))
    said = "Great, can you change it to ANT as in an ant crawls across the page?"
    executor.execute(said)
    assert started == [said]


def test_the_brain_is_told_what_the_agent_just_did(monkeypatch):
    monkeypatch.setattr(agent, "_session", [(time.monotonic() - 70, "In cell F1, replace done with and",
                                             'Cell F1 now shows "and."')])
    block = actions.recent_actions_block()
    assert "1 min ago the screen agent did: In cell F1, replace done with and" in block
    assert 'Cell F1 now shows "and."' in block
