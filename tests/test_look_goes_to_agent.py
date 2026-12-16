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
