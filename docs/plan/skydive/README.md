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
| Adjustable cursor speed | Cursor jumps | **8. Vox's own on-screen pointer for every click (`overlay.cursor_travel`); `agent_cursor_speed`: instant / normal / slow** |
| One session across requests ("now do the same for…") | Each run starts from nothing | **9. Follow-ups: a run is told what the runs in the last 5 min did** |
| Starts the first step while you're still talking | Waits for the end of the utterance | later: needs streaming speech |
| Live video feed instead of screenshots | Screenshot after each reply | later: needs a realtime video model; see "Speed" |
| Default / Fastest speed tiers | `agent_effort` setting | — have it, roughly |
| (speed) | Screenshots sent as PNG, ~1.2 MB a step | **10. JPEG: ~290 KB a step, same image tokens** |
| Real-time safety checks | Prompt rules + denied apps | partly covered by 4 |

**Built:** 1–10, in `src/vox/agent_live.py` (input watching, steering, review, captions)
and `src/vox/agent.py` (the loop, `point` / `wait_for_user`, screenshot clean-up), with the HUD's
`agent` event in `app/Sources/Vox/System/HUD.swift`. Not yet tried live by voice.

## Use cases from the demos, and how far Vox is

From OpenAI's launch demos and community reports (github.com/Wanli-Lee/awesome-skydive,
voiceos.com's Skydive write-up). Vox is voice only, so every one is judged by voice.

| Use case (demo) | Vox today | To get there |
| --- | --- | --- |
| **Teach**: "where do I click to remove the background in Affinity", HEIC export one click at a time, arrow thickness in Excalidraw | `POINT:` for one control; the agent's `point` + `wait_for_user` (above), untested | Try live; make "show me how to…" route to the agent |
| **Draw while you explain** (Excalidraw: a box per team, an arrow per handoff, live as they talk) | Nothing | A "diagram as I talk" mode: each sentence updates a scene, pasted into Excalidraw as its own clipboard JSON rather than drawn with the mouse, so it's fast and exact |
| **Works out an unfamiliar app** (Affinity, Siri Shortcuts, Codex) | Agent sees screenshots + clicks by label | Give the agent the app's **menus** (they list everything it can do) and its labelled controls up front, as OpenSky does on Windows |
| **Its own mouse**: it works without taking your pointer | Clicks move your real pointer; `input_background_delivery` (post to the app, pointer untouched) exists but has never been tried | Test background delivery app by app, draw the agent's own cursor as an overlay, fall back to the real pointer where an app ignores posted clicks |
| **Never "what do you mean?"** | Fixed 2026-12-16: brain memory leak, router rules, a code safety net (eval 37→44/48; 48/48 on Haiku 5.5) | Watch vox.log |
| Email by voice: draft, subject, "underline only the word blue", review before send | APPS (Composio) for mail; TYPE/EDIT; agent with review | Mostly there |
| Forms, bookings, shopping, stopping before payment | Agent + review before pay/submit | Speed (below) |
| Inbox triage, Gmail filter, calendar holds from an email | APPS for mail and calendar | Mostly there |
| Find a moment in a video and pause there | Nothing | Needs live video; skip |
| Drawing in Illustrator, games | Nothing | Skip |

## Speed

Freefall (freefall.run, github.com/walidboulanouar/freefall, MIT) is the most complete open-source
version so far, and is built around not waiting. Two of its ideas are now in Vox (ideas only, no code
copied):

- **Act while the model is still writing** (`agent._run_inner`, streamed): each tool call runs as soon
  as it's written. "Stop" now also works in the middle of a reply. A call cut off by the token limit
  is never run.
- **Wait for the screen, not the clock** (`src/vox/settle.py`): go on once the screen has reacted and
  gone still. If nothing visibly changes, it waits as long as the old fixed sleep did.

Neither helps much on its own: in the logs up to 2026-12-27, all 110 model turns (20 runs) held
exactly one action, at ~3.9 s a turn. The prompt asked for a new screenshot after every action, though
one is attached anyway. It now asks for every step the model is already sure of in one reply. **Not yet
measured live**: compare calls per turn in vox.log before and after.

Later:

- Let the model mark a batch as finishing the task, so no extra "check" turn is needed.
- Freefall's **Background** mode (acts in one app while another stays in front) is the "own mouse" gap
  above. The safety checks must then look at the app being controlled, not the one in front.
- Freefall's countdown before a risky step ("Press Send in 3 s", Cancel / Now) acts if you say nothing.
  Vox's review does nothing without a yes: keep it that way.

## How each feature is checked

Each feature lands as its own commit on `skydive-features`, with a test that needs no screen, mic or
API key (fake model client, fake input), in `tests/test_agent_skydive.py`.
