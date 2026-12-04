<img src="assets/icon.png" alt="" width="96">

# Credit Code

A Claude Code-style chat window for macOS that runs on **your own Anthropic API key**, through the Claude Agent SDK. What you use is billed to that key's organization, so API credits there are what get spent.

This is an unofficial, independent project. It is not made, endorsed or supported by Anthropic. "Claude" and "Claude Code" are Anthropic's names.

![The Credit Code window](docs/screenshot.jpg)

## What it does

- Chat with Claude working in a project folder, reading that folder's `CLAUDE.md`
- Choose the model, effort and when to be asked before commands
- A `/config` menu for settings, driven by arrows, number keys or the mouse
- Slash commands, including your own and your skills
- An Agents panel to watch, start and stop agents
- Attach files, drag them in or paste screenshots
- Edit or regenerate a message, or rewind a chat and undo Claude's file changes
- A monthly cost count, or Anthropic's own figure if you add an Admin key, with an optional meter against your monthly API credit
- Plan first, then approve: nothing changes until you do
- Edits shown as colored diffs, and Claude's to-do list as it works
- Search chats, and export one to Markdown
- Run several chats at once: switch away while Claude works, and it carries on
- Send a running command to the background, and watch or stop background commands
- Keep the Mac awake while Claude works, if you want

## Install the built app

1. Install [Claude Code](https://code.claude.com/docs/en/setup), which does the actual work behind the window:
   ```bash
   curl -fsSL https://claude.ai/install.sh | bash
   ```
2. From [Releases](../../releases/latest), download the zip for your Mac: `arm64` for Apple silicon, `x86_64` for Intel.
3. Unzip it and move **Credit Code** to your Applications folder.
4. The app is not signed with an Apple developer certificate or notarized, so macOS blocks it the first time. Try to open it, then go to **System Settings → Privacy & Security** and choose **Open Anyway**.
5. Paste your API key in Settings. Keys come from [platform.claude.com](https://platform.claude.com).

Each release also has a `.sha256` file for each zip. Check a download with `shasum -a 256 -c <file>.sha256`.

## Or run it from source

You need Python 3.10 or newer. The SDK installed here brings its own copy of Claude Code.

```bash
python3 -m venv .venv && source .venv/bin/activate
```

```bash
pip install -r requirements.txt
```

```bash
python credit_code.py --install
```

That puts **Credit Code** in `~/Applications`. The installed app uses this Python environment, so keep it. Run `--install` again after updating. To try it without installing, use `python credit_code.py`.

## Using it

| Type | To |
|---|---|
| `/config` | open the settings menu |
| `/model`, `/effort`, `/permissions` | change that setting |
| `/plan` | have Claude plan before changing anything |
| `/export` | save the chat to Downloads as Markdown |
| `/folder` | change the project folder (or click the folder at the top) |
| `/clear` | start a new chat |
| `/` | see every command |

### Several chats at once

Open another chat, or start a new one, while Claude is working: the first one carries on. In the list of chats, a pulsing dot means a chat is working, an amber dot that it is waiting for your answer, and a green dot that it finished while you were elsewhere. Each chat keeps its own project folder. Each one that is working uses credits, and chats in the same folder can change the same files.

### Sending while Claude works

| Key | What happens |
|---|---|
| **Enter** | The message reaches Claude once the current command or step finishes. Nothing is stopped. |
| **Cmd+Enter** | The message is sent when Claude has finished. Slash commands always wait for this. |
| **Esc** | Stops the reply. Messages Claude hasn't received go back to the box. |

Waiting messages show above the message box, each with three buttons:

- **Send now** (↵): a running command or agent moves to the background and carries on, so Claude reads your message straight away. If there is nothing to move, or the message is a slash command, Claude's reply is interrupted and your message goes next.
- **Edit** (pencil): takes the message back into the box.
- **Cancel** (×): removes it.

### Background commands

While a command runs, open its step and choose **Run in background**: Claude carries on in the same conversation. Background commands are listed in the **Agents** panel, with their output and a **Stop** button. They keep running when you switch chats, and end when you delete their chat or quit. Claude Code may also stop one that is still running after 30 minutes.

### Approval modes

| Mode | What asks first |
|---|---|
| **Ask before commands** (default) | Commands, web access, other tools, and edits outside the project folder. Reading, edits inside the folder, and read-only commands that Claude Code allows by itself do not ask. |
| **Ask for risky commands** | Only commands matching a list of risky patterns (deleting, `sudo`, `git push`, publishing and the like). Everything else runs, including edits outside the folder. |
| **Never ask** | Nothing. |
| **Plan first** | Claude can read, and file edits are refused, until you approve its plan. Commands that need permission still ask. |

The risky list is pattern matching, not a sandbox: it can miss things. Your Claude Code settings (user and project), including allow rules, hooks and MCP servers, apply here too.

## Costs

The figure in the sidebar is the app's own estimate unless you add an Admin key. It uses prices written into the code, which can go out of date. The credit meter (in `/config`) counts the calendar month, while API credits renew on your billing date. The [Console](https://platform.claude.com/cost) is what you are actually charged.

## Your data

| Where | What |
|---|---|
| `~/.credit-code/config.json` | settings and your keys, in plain text, readable only by your account |
| `~/.credit-code/uploads/` | files you attach |
| `~/.credit-code/shots/` | pictures Claude looked at, removed after 30 days |
| `~/.credit-code/log.txt` | the app's log |
| `~/.claude/` | chat history, kept by Claude Code |

The window talks to a small server on `127.0.0.1:8766`, which only answers requests carrying a secret made at each launch. Your messages and files Claude reads go to Anthropic's API.

Turning on **Awake with the lid closed** asks for your Mac's password once and adds `/etc/sudoers.d/credit-code`, which lets your account run only `pmset -a disablesleep 0` and `1`. To remove it:

```bash
sudo rm /etc/sudoers.d/credit-code
```

## Development

```bash
python -m unittest discover -s tests
```

To build the app on your Mac (output goes to `dist/`):

```bash
pip install -r requirements.txt -r requirements-build.txt && python scripts/build.py
```

The built app leaves out the copy of Claude Code that ships inside the SDK, and uses the one installed on the Mac.

## Releasing

1. Change `VERSION` in `credit_code.py` and add the version to [CHANGELOG.md](CHANGELOG.md).
2. Publish a GitHub release tagged `v` plus that version, such as `v1.2.0`.

[GitHub Actions](.github/workflows/release.yml) then tests, builds for Apple silicon and Intel, checks that each built app starts, and attaches the zips to the release. A tag that does not match the version fails the build.

## License

[MIT](LICENSE). Bundled third-party code is listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Use of the Claude Agent SDK and Claude Code is governed by [Anthropic's terms](https://www.anthropic.com/legal/commercial-terms).
