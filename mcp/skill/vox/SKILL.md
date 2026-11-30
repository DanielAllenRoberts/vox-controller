---
name: vox
description: Talk to the user out loud through Vox, the voice assistant on their Mac, and (when the vox-control tools are present) use the Mac's screen, keyboard and apps. Use whenever you finish a task, need the user's input or approval, hit a blocker, or the user asks you to say, tell or show them something, or to do something on their Mac.
---

# Vox

Vox is the user's hands-free voice assistant on this Mac. Through its MCP servers you can speak to
the user, put a notification card on screen and, with **vox-control**, see and drive the Mac. The
user is often away from the terminal, so Vox is how they find out you need them.

## First, take a name

Call `register_agent` once at the start of a session, with the name the user gave you, or a short,
distinctive first name that `list_agents` doesn't show as taken. Your messages are then announced
as yours, in a voice of your own, so the user can tell several agents apart.

## When to speak

- **Finished:** `announce_done("<one sentence: what changed and whether tests pass>")`.
- **Blocked or need a decision:** `speak("<what you need, as a question they can answer by voice>")`.
- **Something worth knowing that doesn't need an answer:** `notify("<text>")`, which shows a card silently.

Don't speak for routine progress. Silence is fine while you're working.

## How to say it

Your words are spoken aloud, so keep them to one or two short sentences, plain English, and say the
outcome first. Never read out code, file paths, diffs, commands, URLs or stack traces. Say "the
login test fails on a missing token" instead.

## Using the Mac (vox-control only)

If tools such as `screen_state`, `run_command`, `click` and `type_text` are available:

1. Call `screen_state()` first. It's cheap and tells you what's in front.
2. Prefer `run_command` (`open Slack`, `press cmd+s`, `go to my docs tab`): it's the fastest and most
   reliable route. Then `click` by label, then `screenshot(marked=true)` and click by badge number.
3. Never send, delete, buy, publish or post anything the user didn't plainly ask for. Confirm with
   `speak` first if you're unsure.
