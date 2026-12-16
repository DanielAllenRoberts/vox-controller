"""A request about the screen reaches the screen agent in the user's own words.

"Can you delete the text in this cell?" was routed to LOOK, which can only describe the screen, so
Vox read the cell's contents back instead of clearing it. With the agent on, LOOK hands the user's
words to the agent, which sees the screen and either answers or acts.
"""

from vox import agent, assistant, executor


def test_look_hands_the_users_words_to_the_agent(monkeypatch):
    started = []
    monkeypatch.setattr(assistant, "complete", lambda *a, **k: "LOOK: what cell, and what text is in it?")
    real = executor._setting
    monkeypatch.setattr(executor, "_setting", lambda k, d=None: True if k == "agent_enabled" else real(k, d))
    monkeypatch.setattr(agent, "unavailable_reason", lambda: None)
    monkeypatch.setattr(agent, "is_running", lambda: False)
    monkeypatch.setattr(agent, "run_async", lambda task, on_done=None: started.append(task))
    acted, msg = executor.execute("can you delete the text in this cell?")
    assert started == ["can you delete the text in this cell?"]
    assert acted and msg == "Let me look."


def test_a_click_on_something_with_no_name_goes_to_the_agent(monkeypatch):
    # "click on cell E3" in Google Sheets: no control is called E3, so the named lookups miss.
    from vox import actions, targets
    started = []
    monkeypatch.setattr(assistant, "complete",
                        lambda *a, **k: "NONE" if k.get("kind") == "click_axtree" else "CLICK: E3")
    real = executor._setting
    monkeypatch.setattr(executor, "_setting", lambda k, d=None: True if k == "agent_enabled" else real(k, d))
    monkeypatch.setattr(agent, "unavailable_reason", lambda: None)
    monkeypatch.setattr(agent, "is_running", lambda: False)
    monkeypatch.setattr(agent, "run_async", lambda task, on_done=None: started.append(task))
    monkeypatch.setattr(actions, "click_element", lambda *a, **k: "I couldn't find E3.")
    monkeypatch.setattr(targets, "visible_targets", lambda: [{"label": "Copy URL"}, {"label": "Share"}])
    monkeypatch.setattr(executor, "_click_by_vision", lambda *a: (_ for _ in ()).throw(AssertionError("slow path")))
    acted, _ = executor.execute("click on cell E3")
    assert started == ["click on cell E3"] and acted


def _agent_on(monkeypatch, started):
    real = executor._setting
    monkeypatch.setattr(executor, "_setting", lambda k, d=None: True if k == "agent_enabled" else real(k, d))
    monkeypatch.setattr(agent, "unavailable_reason", lambda: None)
    monkeypatch.setattr(agent, "is_running", lambda: False)
    monkeypatch.setattr(agent, "run_async", lambda task, on_done=None: started.append(task))


def test_an_answer_with_several_steps_goes_to_the_agent(monkeypatch):
    # Seen live: CLICK + press came back, only the click ran (on the wrong thing), nothing checked.
    started = []
    _agent_on(monkeypatch, started)
    monkeypatch.setattr(assistant, "complete", lambda *a, **k: "CLICK: A1\npress delete")
    acted, _ = executor.execute("Can you click on A1 and delete that text?")
    assert started == ["Can you click on A1 and delete that text?"] and acted


def test_one_step_and_list_answers_stay_on_the_quick_path():
    assert not executor._several_steps("CLICK: Compose")
    assert not executor._several_steps("SCHEDULE: reminder | 2026-12-16T09:00 | a | once\n"
                                       "SCHEDULE: reminder | 2026-12-16T10:00 | b | once")
    assert not executor._several_steps("The message is already typed.\npress return")
    assert executor._several_steps("open slack\nCLICK: New message")
