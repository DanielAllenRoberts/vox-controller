# Skydive features for Vox

OpenAI launched **Skydive** on 14 Dec 2026: a mode in the ChatGPT Mac app that watches a live video
feed of the desktop and works the Mac by voice or text, fast enough to watch. **OpenSky**
(github.com/Abhishek764/opensky, MIT, ~3.8k lines of Python) is an open-source copy. Its code is
useful for seeing how the ideas can work, but it has no demos and few users, so take it as a source
of ideas, not as proof that anything works well.

Sources: OpenAI's launch post (openai.com/index/meet-skydive), MacRumors launch coverage, OpenSky's
`docs/SKYDIVE.md` and `docs/ARCHITECTURE.md`.

## What Skydive does, and where Vox stands

Vox's version of this is the screen agent (`src/vox/agent.py`, idea #57): Anthropic computer use in a
screenshot → act loop, with the AX click and the command DB offered first as faster tools.

| Skydive | Vox before this branch | Plan |
| --- | --- | --- |
| Type or speak, switch freely | Voice, typing in the menu bar (`/api/say`) | — have it |
| Clicks, types, opens apps, rearranges windows | Agent + AX clicks + command DB | — have it |
| On-screen stop button | ■ in the HUD (fixed on `fix/stop-button-no-phrase`) | — have it |
| **Stop with Esc pressed twice** | One Esc stops a run, so an Esc the agent itself sends, or one you press to close a popup, kills the run | **1. Esc twice** |
| **Moving the mouse takes control** | Agent keeps going while you use the Mac | **2. Pause while you use the mouse, carry on when you stop** |
| **Jump in to guide, refine, redirect while it works** | Anything said during a run is a new command ("I'm already doing something") | **3. Steer: speech during a run reaches the agent's next step** |
| **Pauses for review before sending a message or deleting files** | Prompt rule only ("never send unless asked") | **4. Review: Vox asks before a send / delete / pay / quit, out loud** |
| **Teach: circles where you should click** | Overlay can point (`overlay.point`), the agent can't use it | **5. Teach: a `point` tool, and "show me how to…"** |
| **On-screen text about what it's doing** | HUD pill shows Vox's state, not the agent's steps | **6. Captions: the agent's current step in the HUD** |
| Screen images and audio are never stored | Screenshots left in /tmp after a run | **7. Delete screenshots when a run ends** |
| Change overlay text / background colour | — | skip: low value |
| Adjustable cursor speed | Cursor jumps | **8. `agent_cursor_speed`: instant / normal / slow glide before a click** |
| One session across requests ("now do the same for…") | Each run starts from nothing | **9. Follow-ups: a run is told what the runs in the last 5 min did** |
| Starts the first step while you're still talking | Waits for the end of the utterance | later: needs streaming speech |
| Live video feed instead of screenshots | Screenshot after each step | later: needs a realtime video model; see "Speed" |
| Default / Fastest speed tiers | `agent_effort` setting | — have it, roughly |
| (speed) | Screenshots sent as PNG, ~1.2 MB a step | **10. JPEG: ~290 KB a step, same image tokens** |
| Real-time safety checks | Prompt rules + denied apps | partly covered by 4 |

**Built:** 1–10, in `src/vox/agent_live.py` (input watching, steering, review, captions)
and `src/vox/agent.py` (the loop, `point` / `wait_for_user`, screenshot clean-up), with the HUD's
`agent` event in `app/Sources/Vox/System/HUD.swift`. Not yet tried live by voice.

## Speed ideas from OpenSky (later)

- Run each tool call as soon as the model has finished writing it (streaming), not after the turn.
- Wait for the screen to settle by comparing frames, not fixed sleeps (0.2–0.5 s each now).
- Let the model mark a batch as finishing the task, so no extra "check" turn is needed.

## How each feature is checked

Each feature lands as its own commit on `skydive-features`, with a test that needs no screen, mic or
API key (fake model client, fake input), in `tests/test_agent_skydive.py`.
