# Changelog

## 1.3.1

- The month's cost count goes up as Claude works, not only when a reply ends

## 1.3.0

- Switch chats, or start a new one, while Claude is still working: each chat carries on by itself
- The list of chats marks those working, those waiting for your answer and those that finished while you were elsewhere
- Changing the project folder no longer waits for the current reply

## 1.2.4

- Fixed: a single thought showed as two "Thinking" lines, one inside the other

## 1.2.3

- Messages waiting for Claude now show in one bar above the message box, with **Send now**, **Edit** and **Cancel** buttons
- Background commands moved into the **Agents** panel, which opens when one starts and counts it as running. **Clear finished** removes finished commands too
- Stopping a reply now says "Stopped." instead of showing an internal error
- Fixed: the folded steps line still said "Ran: ..." after a running command moved to the background

## 1.2.2

- Fixed: a step said "Ran: ..." while its command was still running. It now says "Running: ..." until it finishes, and "Running in background: ..." for a command sent to the background. Reading, editing and searching steps work the same way

## 1.2.1

- Fixed: clicking a built-in command in the `/` list (such as `/model` or `/config`) now opens it instead of doing nothing
- The Agents panel is tidier: each agent's steps are folded under one line, with a limited height
- Long command hints in the `/` list are cut short instead of running off the edge

## 1.2.0

- While Claude works, Enter sends a message that reaches Claude after the current step; Cmd+Enter sends it once Claude finishes; Esc stops
- Fixed: agents still working could be marked done and cleared; cleared agents can be shown again
- Fixed: a chat now opens at its latest message

## 1.1.0

- Run a command in the background while it's running, so Claude carries on in the same conversation
- A list of background commands, with their output and a Stop button
- Changing settings no longer ends background commands

- Plan first: an approval mode (or `/plan`) where nothing changes until you approve Claude's plan
- Edits show as colored diffs
- Claude's to-do list above the message box
- A monthly credit meter
- Chat search, and `/export` to Markdown

## 1.0.0

First release.

- Chat window for Claude Code on your own API key
- `/config` settings menu, project folder switcher and approval modes
- Agents panel, attachments, message editing and rewind
- Monthly cost count
- Built apps for Apple silicon and Intel Macs
