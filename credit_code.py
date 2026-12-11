#!/usr/bin/env python3
"""Credit Code: a Claude Code-style chat window on your Mac that runs on your own API key
(the Claude Agent SDK), so what you use is billed to that key's organization.

From source, in a Python 3.10+ environment:
    pip install -r requirements.txt
    python credit_code.py --install
That installs it as "Credit Code" in your Applications folder. After that, open it like any app.
Or download a built app from the repository's Releases page.
"""

import asyncio
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import time
import uuid
import webbrowser
from datetime import datetime
from pathlib import Path

APP_NAME = "Credit Code"
VERSION = "1.3.1"

HOME = Path.home()
DATA = HOME / ".credit-code"
CONFIG = DATA / "config.json"
UPLOADS = DATA / "uploads"
SHOTS = DATA / "shots"  # (pictures Claude read, screenshots most: kept to view, SHOTS_DAYS)
SHOTS_DAYS = 30
MAX_UPLOAD = 30 * 1024 * 1024
EFFORTS = [("low", "Low effort"), ("medium", "Medium effort"), ("high", "High effort"), ("xhigh", "Extra high effort"), ("max", "Max effort")]
# Approval modes: ask before any command that changes things; ask only before risky ones; never ask; or plan first
# (nothing changes until the plan is approved).
MODES = {"ask": "Ask before commands", "risky": "Ask for risky commands", "never": "Never ask", "plan": "Plan first"}
# (Not acceptEdits: it lets rm, mv and the like through on its own, before this app sees them. In "default" every
# command and edit comes here, can_use_tool: edits allowed, commands by the mode.)
SDK_MODE = {"ask": "default", "risky": "default", "never": "bypassPermissions", "plan": "plan"}
AGENT_TOOLS = ("Agent", "Task")
ATTACH = "\n\nAttached files (read them with the Read tool):\n"  # (as the window writes it)
ASYNC_AGENT = "Async agent launched"  # (an agent's call answered at once: it is still working)
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
CREDITS = (0, 100, 200, 500)  # the monthly API credit the meter counts against, in dollars (0: no meter)
NO_ASK_TOOLS = {"Agent", "Task", "TaskOutput", "TaskStop", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "Edit", "Write", "MultiEdit", "NotebookEdit", "TodoWrite", "Read", "Glob", "Grep", "LS"}
# What "risky" means: deleting or overwriting work, rewriting git history, publishing, admin rights, piping the web
# into a shell, touching the system.
import re
RISKY = re.compile(r"""(^|[;&|(`$]\s*|\bxargs\s+|\bsudo\s+)(
    rm\b | rmdir\b | sudo\b | su\b | dd\b | mkfs | diskutil\b | shred\b | truncate\b |
    chmod\s+-R | chown\b | killall\b | pkill\b | kill\b | launchctl\b | shutdown\b | reboot\b |
    git\s+(push|reset\s+--hard|clean|checkout\s+--|restore|rebase|filter-branch|branch\s+-D|tag\s+-d|stash\s+(drop|clear)|commit\s+--amend) |
    gh\s+\S+\s+(delete|merge|close) | gh\s+(release|repo)\b |
    npm\s+(publish|unpublish) | netlify\s+deploy | wrangler\s+(deploy|publish|delete|secret) | fly(ctl)?\s+(deploy|destroy|secrets) |
    brew\s+(uninstall|remove) | pip3?\s+uninstall | find\b.*\s-delete | mv\b.*\s/ | curl\b.*\|\s*(ba|z)?sh | wget\b.*\|\s*(ba|z)?sh
)""", re.X)
REDIRECT_OUT = re.compile(r">\s*(/|~)(?!dev/null)")


def risky(cmd):
    cmd = cmd or ""
    return bool(RISKY.search(cmd) or REDIRECT_OUT.search(cmd))


IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp")
PORT = int(os.environ.get("CREDIT_CODE_PORT") or 8766)
MODELS = [
    ("claude-opus-5-5", "Opus 5.5"),
    ("claude-sonnet-5-5", "Sonnet 5.5"),
    ("claude-haiku-5-5", "Haiku 5.5"),
]


# ---------------------------------------------------------------- install
def make_icns(png, out):
    """The Mac icon file, from the 1024 px picture (macOS's own sips and iconutil)."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "icon.iconset"
        iconset.mkdir()
        for px in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                name = f"icon_{px}x{px}{'@2x' if scale == 2 else ''}.png"
                subprocess.call(["sips", "-z", str(px * scale), str(px * scale), str(png), "--out", str(iconset / name)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.check_call(["iconutil", "-c", "icns", str(iconset), "-o", str(out)])


def install():
    DATA.mkdir(mode=0o700, exist_ok=True)
    try:
        import aiohttp  # noqa: F401
    except ImportError:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "aiohttp"])
    try:
        import webview  # noqa: F401  (pywebview: the app's own window)
    except ImportError:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "pywebview"])
    try:
        import claude_agent_sdk  # noqa: F401
    except ImportError:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "claude-agent-sdk"])
    me = DATA / "credit_code.py"
    if Path(__file__).resolve() != me.resolve():
        shutil.copy2(__file__, me)
    app = HOME / "Applications" / f"{APP_NAME}.app"
    macos = app / "Contents" / "MacOS"
    macos.mkdir(parents=True, exist_ok=True)
    (app / "Contents" / "Info.plist").write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>{APP_NAME}</string>
<key>CFBundleDisplayName</key><string>{APP_NAME}</string>
<key>CFBundleIdentifier</key><string>app.creditcode.local</string>
<key>CFBundleShortVersionString</key><string>{VERSION}</string>
<key>CFBundleVersion</key><string>{VERSION}</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleExecutable</key><string>run</string>
<key>CFBundleIconFile</key><string>AppIcon</string>
</dict></plist>
""")
    res = app / "Contents" / "Resources"
    res.mkdir(parents=True, exist_ok=True)
    import base64
    png = DATA / "icon.png"
    png.write_bytes(base64.b64decode(ICON_PNG))
    make_icns(png, res / "AppIcon.icns")
    run = macos / "run"
    run.write_text(f"""#!/bin/bash
# Starts {APP_NAME}'s local server (or just opens the window if it's already running).
cd "$HOME"
exec "{sys.executable}" "{me}" --open >> "{DATA}/log.txt" 2>&1
""")
    run.chmod(run.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    subprocess.call(["touch", str(app)])
    print(f"Installed: {app} (version {VERSION})")
    print(f"Open it from Spotlight (Cmd+Space, type '{APP_NAME}'), or drag it to your Dock.")
    subprocess.call(["open", str(app)])


# ---------------------------------------------------------------- the built app
CLI_HELP = ("Claude Code isn't installed. This app uses it to do the work: install it in Terminal with\n"
            "curl -fsSL https://claude.ai/install.sh | bash\nthen send your message again.")


def prepare_bundle():
    """Run as the built app (opened from Finder): output goes to the log, and the usual places Claude Code is
    installed in are on the PATH, which Finder leaves out."""
    DATA.mkdir(mode=0o700, exist_ok=True)
    log = open(DATA / "log.txt", "a", buffering=1)
    sys.stdout = sys.stderr = log
    extra = [str(HOME / ".local" / "bin"), "/opt/homebrew/bin", "/usr/local/bin"]
    have = os.environ.get("PATH", "").split(os.pathsep)
    os.environ["PATH"] = os.pathsep.join(have + [d for d in extra if d not in have])
    os.chdir(HOME)


def ssl_context():
    """Certificates for the cost API, checked against the Mac's own: a built app's Python can't count on finding
    its usual certificate files."""
    import ssl
    try:
        import truststore
    except ImportError:
        return ssl.create_default_context()
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def smoke_test():
    """A build check (no window, nothing sent to the API): everything imports, and the local server answers only
    a request that carries its secret."""
    import aiohttp
    import claude_agent_sdk  # noqa: F401
    import webview  # noqa: F401
    from aiohttp import web
    ssl_context()

    async def go():
        chat = Chat()
        runner = web.AppRunner(make_app(chat))
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", PORT).start()
        base = f"http://127.0.0.1:{PORT}"
        try:
            async with aiohttp.ClientSession() as s:
                async with s.get(base + "/ping") as r:
                    assert r.status == 200, r.status
                async with s.get(base + "/") as r:
                    assert r.status == 403, r.status
            async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as s:
                async with s.get(base + "/", params={"k": chat.token}) as r:
                    page = await r.text()
                    assert r.status == 200 and APP_NAME in page and VERSION in page, r.status
                for path in ("/api/state", "/static/marked.js", "/static/purify.js"):
                    async with s.get(base + path) as r:
                        assert r.status == 200, (path, r.status)
        finally:
            await runner.cleanup()

    asyncio.run(go())


# ---------------------------------------------------------------- config
def load_config():
    c = {"api_key": "", "folder": str(HOME), "model": MODELS[0][0], "effort": "high", "mode": "ask", "spend": {}}
    try:
        c.update(json.loads(CONFIG.read_text()))
    except Exception:
        pass
    if c["mode"] not in MODES:
        c["mode"] = "ask"
    return c


def save_config(c):
    DATA.mkdir(mode=0o700, exist_ok=True)
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(c, indent=1))
    os.chmod(tmp, 0o600)
    tmp.replace(CONFIG)


COST_API = os.environ.get("CREDIT_CODE_COST_API") or "https://api.anthropic.com/v1/organizations/analytics/cost"


class Awake:
    """Keeps the Mac from sleeping while Claude works (or while the app is open): `caffeinate` against sleeping
    after a while, and, if asked, `pmset disablesleep` against sleeping when the lid closes. The latter needs
    admin rights: a one-line rule in /etc/sudoers.d that lets this user run just those two pmset commands, put
    there once with the Mac's password prompt."""
    RULE = Path("/etc/sudoers.d/credit-code")
    PMSET = "/usr/bin/pmset"

    def __init__(self):
        self.caf = None
        self.lid = False
        self.failed = None

    @staticmethod
    def supported():
        return sys.platform == "darwin"

    def lid_allowed(self):
        # The rule itself, not `sudo -l`: an admin account is "allowed" pmset by the usual admin rule (with a
        # password), so asking sudo said yes without the rule, the prompt never came and the lid setting failed.
        return self.supported() and self.RULE.exists()

    def allow_lid(self):
        """The admin rule, with the Mac's own password prompt. Returns an error message, or None."""
        import getpass
        user = getpass.getuser()
        if not re.fullmatch(r"[A-Za-z0-9._-]+", user):
            return "Your account name has characters this can't use safely."
        line = f"{user} ALL=(root) NOPASSWD: {self.PMSET} -a disablesleep 1, {self.PMSET} -a disablesleep 0"
        sh = (f"t=$(/usr/bin/mktemp) && printf '%s\\n' '{line}' > $t && /usr/sbin/visudo -cf $t >/dev/null && "
              f"/usr/bin/install -m 0440 -o root -g wheel $t {self.RULE} && rm -f $t")
        script = 'do shell script "' + sh.replace("\\", "\\\\").replace('"', '\\"') + '" with administrator privileges'
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
        if r.returncode != 0:
            return "Not allowed: " + (r.stderr.strip() or "the password prompt was cancelled.")
        return None if self.lid_allowed() else "The rule didn't take."

    def set(self, awake, lid):
        if not self.supported():
            return
        if awake and not self.caf:
            # -i: no sleeping after a while; -w: ends by itself if this app does.
            self.caf = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
        elif not awake and self.caf:
            self.caf.terminate()
            self.caf = None
        lid = bool(awake and lid)
        if lid != self.lid:
            if subprocess.call(["sudo", "-n", self.PMSET, "-a", "disablesleep", "1" if lid else "0"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0:
                self.lid = lid
            elif lid:
                self.failed = "Couldn't keep the Mac awake with the lid closed: turn the option off and on to allow it again."

    def off(self):
        try:
            self.set(False, False)
        except Exception:
            pass


AWAKE_MODES = {"off": "Sleep as usual", "working": "Stay awake while Claude works", "open": "Stay awake while the app is open"}


def stop_children():
    """On quitting: end everything this app started (Claude Code, and any command it was running, which would
    otherwise go on by itself), so nothing keeps working, or changing files, after the window is gone."""
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return
    kids = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            kids.setdefault(int(parts[1]), []).append(int(parts[0]))
    todo, found = [os.getpid()], []
    while todo:
        for c in kids.get(todo.pop(), []):
            found.append(c)
            todo.append(c)
    import signal
    for pid in reversed(found):
        try:
            os.kill(pid, signal.SIGTERM)
        except Exception:
            pass


def quit_now(awake):
    awake.off()
    stop_children()
    os._exit(0)


def agent_report(text):
    """An agent's report without Claude Code's wrapper around it (the hand-back notice before, the agent id and
    token counts after)."""
    t = text or ""
    m = re.search(r"The report follows:\s*", t)
    if m and t.lstrip().startswith("[Subagent"):
        t = t[m.end():]
    t = re.sub(r"\s*agentId:\s*\S+.*$", "", t, flags=re.S)
    return t.strip()


CTX_EVERY = 4.0  # s: the context meter's refresh during a reply, at most this often


def now_iso():
    return datetime.now().astimezone().isoformat()


def month_key():
    return datetime.now().strftime("%Y-%m")


# ---------------------------------------------------------------- the chat
def short(s, n=160):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def tool_summary(name, inp, folder):
    def rel(p):
        p = str(p or "")
        return p[len(folder) + 1:] if folder and p.startswith(folder + "/") else p
    if name == "Read" and f"/{DATA.name}/uploads/" in str(inp.get("file_path", "")):
        return f"Looked at {os.path.basename(inp['file_path'])}"
    if name in ("Read", "Write", "Edit", "MultiEdit", "NotebookEdit"):
        verb = {"Read": "Read", "Write": "Wrote", "Edit": "Edited", "MultiEdit": "Edited", "NotebookEdit": "Edited"}[name]
        return f"{verb} {rel(inp.get('file_path') or inp.get('notebook_path'))}"
    if name == "Bash":
        return f"Ran: {short(inp.get('command', ''), 200)}"
    if name in ("Grep", "Glob"):
        return f"Searched: {short(inp.get('pattern', ''), 120)}"
    if name in ("WebFetch",):
        return f"Read web page: {short(inp.get('url', ''), 120)}"
    if name in ("WebSearch",):
        return f"Searched the web: {short(inp.get('query', ''), 120)}"
    if name in ("Task", "Agent"):
        return f"Agent: {short(inp.get('description', ''), 120)}"
    if name == "TodoWrite":
        return "Updated its to-do list"
    return f"{name}: {short(json.dumps(inp), 140)}"


DIFF_LINES, DIFF_WIDTH = 160, 300


def edit_diff(name, inp):
    """An edit as lines to show: ([[sign, text], ...], added, removed), sign "+", "-", " " or "@" (a gap or a note).
    None for other tools."""
    import difflib
    if name == "Edit":
        pairs = [(inp.get("old_string"), inp.get("new_string"))]
    elif name == "MultiEdit":
        pairs = [(e.get("old_string"), e.get("new_string")) for e in inp.get("edits") or [] if isinstance(e, dict)]
    elif name == "Write":
        pairs = [("", inp.get("content"))]
    else:
        return None
    lines, added, removed = [], 0, 0
    for n, (old, new) in enumerate(pairs):
        if n:
            lines.append(["@", "⋯"])
        for k, d in enumerate(difflib.unified_diff(str(old or "").splitlines(), str(new or "").splitlines(), lineterm="", n=2)):
            if k < 2:  # (the two file name lines)
                continue
            if d.startswith("@@"):
                if lines and lines[-1][0] != "@":
                    lines.append(["@", "⋯"])
                continue
            added += d[0] == "+"
            removed += d[0] == "-"
            lines.append([d[0], d[1:DIFF_WIDTH + 1]])
    if len(lines) > DIFF_LINES:
        lines = lines[:DIFF_LINES] + [["@", f"⋯ {len(lines) - DIFF_LINES} more lines"]]
    return (lines, added, removed) if lines else None


def tool_event(b_id, name, inp, folder):
    ev = {"type": "tool", "id": b_id, "summary": tool_summary(name, inp, folder)}
    d = edit_diff(name, inp)
    if d:
        ev.update(diff=d[0], added=d[1], removed=d[2])
    return ev


BACKGROUNDED = re.compile(r"(?:running in (?:the )?background|backgrounded[^\n]{0,60}?) with ID: ([A-Za-z0-9_-]+)")
OUTPUT_FILE = re.compile(r"Output is being written to: (.+?\.output)")
SHELL_TAIL = 20000  # characters of a background command's output shown


class Todos:
    """Claude's to-do list, followed from its tool calls: TodoWrite (the whole list each time), or TaskCreate and
    TaskUpdate (one item at a time, an item's number coming back in TaskCreate's result)."""

    def __init__(self):
        self.items = {}    # number -> {"text", "status"}
        self.waiting = {}  # TaskCreate calls not yet answered: call id -> text

    def list(self):
        return [dict(v) for v in self.items.values()]

    def use(self, b_id, name, inp):
        """The list after this call, or None if it didn't change."""
        if name == "TodoWrite":
            self.items = {str(n): {"text": str(t.get("content") or ""), "status": t.get("status") or "pending"}
                          for n, t in enumerate(inp.get("todos") or [], 1) if isinstance(t, dict)}
            return self.list()
        if name == "TaskCreate":
            self.waiting[b_id] = str(inp.get("subject") or inp.get("description") or "Task")
        if name == "TaskUpdate":
            key = str(inp.get("taskId") or "")
            item = self.items.get(key)
            if not item:
                return None
            if inp.get("status") == "deleted":
                del self.items[key]
            else:
                item["status"] = inp.get("status") or item["status"]
                item["text"] = inp.get("subject") or item["text"]
            return self.list()
        return None

    def result(self, b_id, text, error=False):
        subject = self.waiting.pop(b_id, None)
        m = re.search(r"#(\d+)", text or "")
        if subject is None or error or not m:
            return None
        self.items[m.group(1)] = {"text": subject, "status": "pending"}
        return self.list()


def chat_markdown(log):
    """The chat shown, as a Markdown document: messages, replies, and a line for each step."""
    out = ["# Chat", ""]
    for ev in log:
        t = ev.get("type")
        if t == "user":
            out += ["## You", "", ev.get("text", ""), ""]
        elif t == "text":
            out += [ev.get("text", ""), ""]
        elif t == "tool":
            out += ["- " + ev.get("summary", "").replace("\n", " "), ""]
        elif t == "compacted":
            out += ["*(Chat condensed here.)*", ""]
    return "\n".join(out)


def result_images(content):
    """The pictures in a tool's result (Claude reading a screenshot: base64 image blocks), saved once each under SHOTS
    by their hash: their addresses, for the page to show (it dropped them: only the text was kept)."""
    import base64
    import hashlib
    out = []
    for c in content if isinstance(content, list) else []:
        src = c.get("source") if isinstance(c, dict) and c.get("type") == "image" else None
        if not isinstance(src, dict) or src.get("type") != "base64" or not src.get("data"):
            continue
        ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}.get(src.get("media_type"))
        if not ext:
            continue
        try:
            raw = base64.b64decode(src["data"])
            name = hashlib.sha256(raw).hexdigest()[:24] + ext
            SHOTS.mkdir(parents=True, exist_ok=True)
            f = SHOTS / name
            if not f.exists():
                f.write_bytes(raw)
            out.append("/shots/" + name)
        except Exception:
            continue
    return out


def prune_shots():
    """Pictures older than SHOTS_DAYS: gone (a chat reopened later shows the step without its picture)."""
    cut = time.time() - SHOTS_DAYS * 86400
    for f in SHOTS.glob("*") if SHOTS.is_dir() else []:
        try:
            if f.stat().st_mtime < cut:
                f.unlink()
        except OSError:
            pass


def result_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


def _tok(u):
    return (u.get("input_tokens") or 0, u.get("output_tokens") or 0, u.get("cache_read_input_tokens") or 0,
            u.get("cache_creation_input_tokens") or 0)


def learn_rates(cfg, calls, cost):
    """A reply's cost over its tokens: a cost per weighted token, by model (input 1, output 5, cache read 0.1, cache
    write 2 with the 1-hour cache, as the API prices them), kept to estimate a reply that ends in an error before its cost comes."""
    if not calls or cost <= 0 or len({m for m, _ in calls}) != 1:
        return
    w = sum(i + 5 * o + 0.1 * r + 2 * c for i, o, r, c in (_tok(u) for _, u in calls))
    if w > 0:
        cfg.setdefault("rates", {})[calls[0][0]] = cost / w


# $ per million tokens: input, output, cache read. Cache writes: 1.25x input (5 min), 2x (1 hour).
PRICES = {"opus-5-5": (4, 20, 0.2), "sonnet-5-5": (2, 10, 0.1), "haiku-5-5": (0.1, 0.5, 0.01)}


def price(calls):
    total = 0.0
    for model, u in calls:
        i, o, r = next((v for k, v in PRICES.items() if k in model), PRICES["opus-5-5"])
        cc = u.get("cache_creation") or {}
        w5, w1 = cc.get("ephemeral_5m_input_tokens"), cc.get("ephemeral_1h_input_tokens")
        if w5 is None and w1 is None:
            w5, w1 = 0, u.get("cache_creation_input_tokens") or 0
        total += ((u.get("input_tokens") or 0) * i + (u.get("output_tokens") or 0) * o
                  + (u.get("cache_read_input_tokens") or 0) * r + (w5 or 0) * 1.25 * i + (w1 or 0) * 2 * i) / 1e6
    return total


def estimate(cfg, calls):
    rates = cfg.get("rates", {})
    total = 0.0
    for model, u in calls:
        rate = rates.get(model) or {"opus": 5e-6, "sonnet": 3e-6, "haiku": 1e-6}.get(next((k for k in ("opus", "sonnet", "haiku") if k in model), ""), 5e-6)
        i, o, r, c = _tok(u)
        total += rate * (i + 5 * o + 0.1 * r + 2 * c)
    return total


NOT_TYPED = ("<", "[Request interrupted")  # (Claude Code's own notes among the messages)


def is_prompt(sm):
    """A message the person typed (not a tool's result, not the CLI's own <…> notes)."""
    if sm.type != "user":
        return False
    c = (sm.message or {}).get("content")
    if isinstance(c, str):
        return not c.startswith(NOT_TYPED)
    return isinstance(c, list) and any(b.get("type") == "text" and not b.get("text", "").startswith(NOT_TYPED) for b in c) \
        and not any(b.get("type") == "tool_result" for b in c)


def prompt_text(sm):
    c = (sm.message or {}).get("content")
    if isinstance(c, str):
        return c
    return "\n".join(b.get("text", "") for b in c if b.get("type") == "text" and not b.get("text", "").startswith(NOT_TYPED))


def is_queued(e):
    """A saved message that the user sent while Claude was working."""
    a = e.get("attachment") or {}
    p = a.get("prompt")
    return e.get("type") == "attachment" and a.get("type") == "queued_command" and a.get("commandMode") == "prompt" \
        and isinstance(p, str) and bool(p) and not p.startswith("<") and not e.get("isMeta") and not a.get("isMeta")


def history(sid, folder):
    """A chat's whole history, compacted parts included. The SDK's get_session_messages stops at the last compact
    (what Claude itself still sees); this goes on through each compact to the messages before it, and puts a marker
    (type "compact") where the summary took over."""
    from types import SimpleNamespace
    from claude_agent_sdk._internal import sessions as ss
    content = ss._read_session_file(sid, folder) if ss._validate_uuid(sid) else None
    if not content:
        return []
    entries = ss._parse_transcript_entries(content)
    out, end = [], len(entries)
    while end > 0:
        chain = ss._build_conversation_chain(entries[:end])
        if not chain:
            break
        part = []
        for e in chain:
            if e.get("isCompactSummary"):
                part.append(SimpleNamespace(type="compact", uuid=e.get("uuid"), message=None, parent_tool_use_id=None))
            elif is_queued(e):
                part.append(SimpleNamespace(type="queued", uuid=e.get("uuid"), parent_tool_use_id=None, ts=e.get("timestamp"),
                                            message={"content": e["attachment"].get("prompt")}))
            elif ss._is_visible_message(e):
                sm = ss._to_session_message(e)
                try:
                    sm.ts = e.get("timestamp")  # (when it was sent: the window's time stamps)
                except Exception:
                    pass
                part.append(sm)
        out = part + out
        root = chain[0]
        if root.get("type") == "system" and root.get("subtype") == "compact_boundary" and root.get("uuid") in (x.get("uuid") for x in entries):
            end = next(i for i, x in enumerate(entries) if x.get("uuid") == root["uuid"])
        else:
            break
    return out


QUIET_CLOSE = 60  # a chat out of view with nothing left to do keeps its Claude Code this long (a follow-up of Claude's own may come)


class Hub:
    """What the chats share (settings, windows, the sleep blocker) and which one is on screen. A chat that is still
    working, or has something to show, stays open while another is looked at."""
    def __init__(self, first=None):
        self.cfg = load_config()
        self.sockets = set()
        self.awake = Awake()
        self.commands = []          # slash commands: [{name, desc, hint}]
        self.agent_types = ["general-purpose", "Explore", "Plan"]
        self.warned = False
        self.token = None
        self.lock = asyncio.Lock()  # (one message to the windows at a time, so a switch of chats can't mix two)
        self.chats = []             # the open ones
        self.shown = first or Chat(self)
        if first:
            self.chats.append(first)

    def find(self, ref):
        return next((c for c in self.chats if c.ref() == ref), None)

    def running(self):
        """The agents working in any chat."""
        return set().union(*[c.running for c in self.chats])

    def update_awake(self):
        mode = self.cfg.get("awake", "off")
        working = any(c.busy or c.running or c.background() for c in self.chats)
        before = (bool(self.awake.caf), self.awake.lid)
        self.awake.set(mode == "open" or (mode == "working" and working), self.cfg.get("awake_lid", False))
        return before != (bool(self.awake.caf), self.awake.lid)

    async def write(self, ev):
        dead = []
        for ws in list(self.sockets):
            try:
                await ws.send_json(ev)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.sockets.discard(ws)

    async def broadcast(self, ev):
        async with self.lock:
            await self.write(ev)

    def running_cost(self):
        """What the replies under way have cost so far, from their calls' tokens (counted for good when each ends)."""
        return sum(price(c.turn_tokens) for c in {*self.chats, self.shown} if c.busy or c.bg)

    def spend(self):
        """The month's count with the replies under way, for the window: {month, running}."""
        run = round(self.running_cost(), 4)
        return {"month": round(self.cfg.get("spend", {}).get(month_key(), 0.0) + run, 4), "running": run}

    async def activity(self):
        """A chat started, finished or wants an answer: the list of chats shows it."""
        await self.broadcast({"type": "activity", **self.spend()})

    async def replay(self, send):
        """The shown chat as it stands, to a window."""
        c = self.shown
        ref = c.ref() if c.log or c.busy else None
        await send({"type": "reset", "session": ref, "quiet": bool(ref)})
        await send({"type": "replay", "on": True})
        done = {ev.get("id") for ev in c.log if ev.get("type") == "tool_result"}
        for ev in c.log:
            if ev.get("type") == "tool" and ev.get("id") not in done and (c.busy or ev.get("id") in c.running):
                ev = dict(ev, running=True)
            elif ev.get("type") == "agent_start" and ev.get("agent") in c.running:
                ev = dict(ev, live=True)
            await send(ev)
        await send({"type": "replay", "on": False})
        if c.partial_think:
            await send({"type": "think_delta", "text": c.partial_think})
        if c.partial:
            await send({"type": "delta", "text": c.partial})
        await send({"type": "busy", "busy": c.busy})
        await send(c.queued())
        if c.ctx:
            await send({"type": "context", **c.ctx})
        await send({"type": "spend", **self.spend()})
        for _, ev in list(c.pending.values()):
            await send(ev)

    async def show(self, chat):
        old = self.shown
        if chat not in self.chats:
            self.chats.append(chat)
        async with self.lock:
            self.shown = chat
            chat.unread, chat.quiet_since = False, None
            await self.replay(self.write)
            returned, chat.returned = chat.returned, None
            if returned:  # (messages that never went, handed back now that their chat is in view)
                await self.write({"type": "returned", "text": returned})
        if old is not chat and old.quiet():
            self.drop(old)
        if chat.folder != self.cfg["folder"]:  # (a chat from another project: the window follows it there)
            self.cfg["folder"] = chat.folder
            save_config(self.cfg)
            await self.broadcast({"type": "settings"})
        await self.activity()

    def drop(self, chat):
        """A chat with nothing left to do leaves: it is on disk, and in the list. The task ending its Claude Code."""
        if chat in self.chats:
            self.chats.remove(chat)
        chat.gone = True
        return asyncio.create_task(chat.shut())

    async def new(self):
        await self.show(Chat(self))

    async def open(self, ref):
        chat = self.find(ref)
        if chat is self.shown:
            return
        if chat is None:
            if ref.startswith("new-"):
                return
            chat = Chat(self)
            chat.load(ref)
        await self.show(chat)
        asyncio.create_task(chat.warm())

    async def delete(self, ref):
        """Before a chat is deleted: whatever it is doing ends."""
        chat = self.find(ref)
        if not chat:
            return
        if chat is self.shown:
            await self.new()
        chat.steers, chat.later, chat.jump, chat.halted = {}, [], None, True
        if chat.task and not chat.task.done():
            chat.task.cancel()
            await asyncio.wait([chat.task], timeout=10)
        await self.drop(chat)  # (gone before the saved chat is deleted, so nothing writes it back)
        await self.activity()

    def listed(self):
        """The open chats the list of chats marks: those working, waiting for you or not yet seen."""
        return [c for c in self.chats if c.state() or (c is not self.shown and c.log)]

    async def tidy(self):
        """Claude Code closed for chats out of view that have been quiet a while (the chat itself stays until seen)."""
        now = time.monotonic()
        for c in list(self.chats):
            if c is self.shown or not c.quiet() or not c.client:
                c.quiet_since = None
            elif c.quiet_since is None:
                c.quiet_since = now
            elif now - c.quiet_since >= QUIET_CLOSE:
                await c.close_client()

    async def tidy_forever(self):
        while True:
            await asyncio.sleep(10)
            try:
                await self.tidy()
            except Exception as ex:
                print(f"tidy: {ex}", flush=True)

    async def close_all(self):
        for c in list(self.chats):
            await c.close_client()


class Chat:
    """One conversation: its Claude Code, its events and whatever it has running."""
    def __init__(self, hub=None):
        self.hub = hub or Hub(self)
        self.cfg = self.hub.cfg
        self.sockets = self.hub.sockets
        self.awake = self.hub.awake
        self.key = uuid.uuid4().hex[:12]
        self.pinned = None          # its project folder, once it has begun
        self.partial = ""           # the reply, and its thinking, as far as they have streamed
        self.partial_think = ""
        self.unread = False         # finished while out of view
        self.returned = None        # messages that never went, to hand back when it's in view
        self.quiet_since = None
        self.shown_state = ""
        self.gone = False
        self.started = time.time()
        self.client = None
        self.session_id = None      # the conversation
        self.task = None
        self.busy = False
        self.log = []               # its events (replayed when it is shown again, or the window reopened)
        self.pending = {}           # permission id -> (future, event)
        self.always = set()
        self.agents = {}
        self.bg_agents = set()
        self.running = set()
        self.last_total = None      # the connection's running total; None until its first reply
        self.seen_calls = set()     # API calls counted (message ids)
        self.ctx = None             # the context meter: {pct, total, max, auto}
        self.turn_tokens = []       # this reply's calls: (model, usage), for a reply that errors before its result
        self.fork = None            # an edit's branch point: {from, at, drops} until its first reply
        self.turn_done = None       # set when the message being answered has its reply
        self.reader = None
        self.agents = {}            # running agents: the Agent call's id -> its task id (to stop it)
        self.running = set()        # agents still working (the Mac stays awake for them too)
        self.bg_agents = set()      # those started in the background (their call returns at once)
        self.connecting = None
        self.shells = {}            # this chat's commands: the Bash call's id -> its state
        self.steers = {}            # sent while Claude works, for its next step: uuid -> {text, fresh}
        self.later = []             # waiting for Claude to finish: [{id, text}]
        self.sent = None            # set once the message being answered has reached Claude Code
        self.halted = False         # this turn was stopped or failed: waiting messages go back to the box
        self.between = False        # a reply has ended, and a message sent during it is about to start the next
        self.jump = None            # "send now": messages to send once the interrupted reply has ended
        self.bg = False             # Claude is working on a turn of its own
        self.restart_due = False    # a settings change waiting for background commands to end
        self.todos = Todos()

    @property
    def folder(self):
        return self.pinned or self.cfg["folder"]

    @property
    def commands(self):
        return self.hub.commands

    @commands.setter
    def commands(self, v):
        self.hub.commands = v

    @property
    def agent_types(self):
        return self.hub.agent_types

    @agent_types.setter
    def agent_types(self, v):
        self.hub.agent_types = v

    def ref(self):
        """Its name in the list of chats: the saved chat's id, or a stand-in until Claude Code gives it one."""
        return self.session_id if self.session_id and not self.fork else "new-" + self.key

    def state(self):
        if self.pending:
            return "asking"
        if self.busy or self.running or self.background():
            return "working"
        return "unread" if self.unread else ""

    def quiet(self):
        """Nothing running, nothing waiting, nothing unseen."""
        return not (self.state() or self.steers or self.later or self.jump or self.returned or self.between)

    def title(self):
        return short(next((ev["text"].split(ATTACH)[0] for ev in self.log if ev.get("type") == "user"), "New chat"), 70)

    async def shut(self):
        """Its Claude Code ended, once any start under way has finished."""
        if self.connecting:
            async with self.connecting:
                pass
        await self.close_client()

    # -- to the window(s)
    def update_awake(self):
        return self.hub.update_awake()

    async def emit(self, ev, keep=True):
        t = ev.get("type")
        if t in ("agent_start", "agent_done") and "ts" not in ev:
            ev["ts"] = now_iso()  # (live; a saved chat's events carry their own, or None)
        if t in ("agent_start", "agent_done", "busy"):
            if t == "agent_start" and not ev.get("hist"):
                self.running.add(ev["agent"])
            elif t == "agent_done":
                self.running.discard(ev["agent"])
            if self.update_awake():
                await self.hub.broadcast({"type": "awake", "on": bool(self.awake.caf), "lid": self.awake.lid})
        async with self.hub.lock:
            if keep:
                self.log.append(ev)
            if t == "delta":
                self.partial += ev["text"]
            elif t == "think_delta":
                self.partial_think += ev["text"]
            elif t == "thinking":
                self.partial_think = ""
            elif t in ("text", "tool", "done", "error") or (t == "busy" and not ev["busy"]):
                self.partial = self.partial_think = ""
            # (settings, commands and the list of chats belong to the window, whichever chat they came from)
            if self is self.hub.shown or t in ("awake", "settings", "commands", "agent_types", "sessions"):
                await self.hub.write(ev)
            elif t == "returned":
                self.returned = "\n\n".join(x for x in (self.returned, ev["text"]) if x)
        if t in ("busy", "agent_start", "agent_done", "shell", "perm", "perm_done"):
            await self.changed()

    async def changed(self):
        now = self.state()
        if now == "" and self.shown_state == "working" and self is not self.hub.shown:
            self.unread, now = True, "unread"  # (it finished out of view)
        if now != self.shown_state:
            self.shown_state = now
            if self in self.hub.chats:
                await self.hub.activity()

    async def set_busy(self, b):
        self.busy = b
        await self.emit({"type": "busy", "busy": b}, keep=False)

    # -- commands, and those running in the background
    def background(self):
        return [c for c in self.shells.values() if c["bg"] and c["status"] == "running"]

    async def shell_event(self, b_id):
        c = self.shells[b_id]
        await self.emit({"type": "shell", "id": b_id, "command": c["command"], "status": c["status"], "bg": c["bg"],
                         "stoppable": bool(c["task"])})
        if self.update_awake():
            await self.emit({"type": "awake", "on": bool(self.awake.caf), "lid": self.awake.lid}, keep=False)
        await self.changed()

    async def shell_result(self, b_id, text, error):
        """A Bash call answered: finished, or gone to the background (its answer says where its output goes)."""
        c = self.shells.get(b_id)
        if not c or c["status"] != "running":
            return
        moved, out = BACKGROUNDED.search(text or ""), OUTPUT_FILE.search(text or "")
        if moved and not error:
            c.update(bg=True, task=c["task"] or moved.group(1), output=out.group(1) if out else c["output"])
        else:
            c["status"] = "failed" if error else "completed"
        await self.shell_event(b_id)

    async def shell_ended(self, b_id, status, output=None):
        c = self.shells[b_id]
        c["output"] = output or c["output"]
        if c["status"] == "running":
            c["status"] = "stopped" if status == "killed" else status
            await self.shell_event(b_id)

    async def to_background(self, b_id):
        """A running command moved to the background, as Ctrl+B does in Claude Code: its call returns at once and
        Claude carries on in the same conversation (nothing is interrupted, so its prompt cache stays)."""
        c = self.shells.get(b_id)
        if not c or c["bg"] or c["status"] != "running" or not self.client:
            return
        try:
            if not await self.background_call(b_id):
                await self.emit({"type": "note", "text": "That command can't move yet. Try again in a moment."}, keep=False)
        except Exception as ex:
            await self.emit({"type": "error", "message": f"Couldn't move that command to the background: {ex}"}, keep=False)

    async def background_call(self, tool_id):
        """Asks Claude Code to move a running call to the background. False if it can't."""
        r = await asyncio.wait_for(self.client._query._send_control_request({"subtype": "background_tasks", "tool_use_id": tool_id}), 10)
        return (r or {}).get("backgrounded") is not False

    def foreground(self):
        """The calls Claude is waiting on that can carry on by themselves: commands and agents."""
        return [i for i, c in self.shells.items() if c["status"] == "running" and not c["bg"]] \
            + [i for i in self.running if i not in self.bg_agents]

    async def stop_shell(self, b_id):
        c = self.shells.get(b_id)
        if not c or c["status"] != "running" or not c["task"] or not self.client:
            return
        try:
            await self.client.stop_task(c["task"])
        except Exception as ex:
            await self.emit({"type": "error", "message": f"Couldn't stop that command: {ex}"}, keep=False)

    def shell_output(self, b_id):
        """The end of a background command's output, from the file Claude Code writes it to."""
        path = (self.shells.get(b_id) or {}).get("output")
        if not path:
            return ""
        try:
            with open(path, "rb") as f:
                f.seek(max(0, os.fstat(f.fileno()).st_size - SHELL_TAIL))
                return f.read().decode("utf-8", "replace")
        except OSError:
            return ""

    # -- messages sent while Claude works, as Claude Code takes them
    def queued(self):
        return {"type": "queue", "items": [{"id": k, "text": v["text"], "when": "next"} for k, v in self.steers.items()]
                + [{"id": m["id"], "text": m["text"], "when": "later"} for m in self.later]}

    async def steer(self, uid):
        """To Claude Code now, marked "next": it reaches Claude once the command or step under way has finished,
        before Claude's next move, without stopping anything."""
        if self.sent:
            await self.sent.wait()
        m = self.steers.get(uid)
        if not m or not self.client:
            return

        async def one():
            yield {"type": "user", "message": {"role": "user", "content": m["text"]}, "parent_tool_use_id": None,
                   "priority": "next", "uuid": uid}
        try:
            await self.client.query(one())
        except Exception as ex:
            self.later.insert(0, {"id": uid, "text": self.steers.pop(uid, m)["text"]})
            await self.emit({"type": "error", "message": f"Couldn't send that yet, so it waits for Claude to finish: {ex}"}, keep=False)
            await self.emit(self.queued(), keep=False)

    async def picked_up(self, uid):
        """Claude has a message that was sent during its work: it joins the chat here."""
        m = self.steers.pop(uid)
        self.between = False
        await self.emit({"type": "user", "text": m["text"], "ts": now_iso(), "queued": not m["fresh"]})
        await self.emit(self.queued(), keep=False)

    async def withdraw(self, uid):
        """Take a waiting message back, if Claude doesn't have it yet. True if it's gone."""
        if uid not in self.steers:
            return False
        if self.client and (not self.sent or self.sent.is_set()):
            try:
                r = await asyncio.wait_for(self.client._query._send_control_request(
                    {"subtype": "cancel_async_message", "message_uuid": uid}), 10)
                if (r or {}).get("cancelled") is False:
                    return False
            except Exception:
                return False
        return self.steers.pop(uid, None) is not None

    def waiting(self, uid):
        """A queued message's text, or None once it has gone."""
        m = self.steers.get(uid) or next((m for m in self.later if m["id"] == uid), None)
        return m and m["text"]

    async def unqueue(self, uid, edit=False):
        """A queued message cancelled, or (edit) taken back into the message box."""
        text, before = self.waiting(uid), len(self.later)
        self.later = [m for m in self.later if m["id"] != uid]
        if len(self.later) == before and uid in self.steers and not await self.withdraw(uid):
            await self.emit({"type": "note", "text": "Claude already has that message."}, keep=False)
            text = None
        await self.emit(self.queued(), keep=False)
        if edit and text is not None:
            await self.emit({"type": "edit_queued", "text": text}, keep=False)
        if self.between and not self.steers:
            await self.finish_turn()

    async def send_now(self, uid):
        """A queued message sent now. A running command or agent moves to the background and carries on, so Claude
        reads the message straight away. With nothing to move (or for a / command, which runs between replies),
        Claude's reply is interrupted and the message goes next."""
        if self.sent:
            await self.sent.wait()
        text = self.waiting(uid)
        if text is None or not self.busy or not self.client:
            return
        move = self.foreground()
        if move and not self.pending and not text.startswith("/"):
            if uid not in self.steers:
                self.later = [m for m in self.later if m["id"] != uid]
                self.steers[uid] = {"text": text, "fresh": False}
                await self.emit(self.queued(), keep=False)
                await self.steer(uid)  # (there before the call returns)
            try:
                if all([await self.background_call(i) for i in move]):
                    return
            except Exception:
                pass
            if self.waiting(uid) is None:
                return
        if uid in self.steers:
            if not await self.withdraw(uid):
                await self.emit({"type": "note", "text": "Claude already has that message."}, keep=False)
                await self.emit(self.queued(), keep=False)
                return
        else:
            self.later = [m for m in self.later if m["id"] != uid]
        others = []
        for k, v in list(self.steers.items()):
            if await self.withdraw(k):
                others.append(v["text"])
        self.jump = [text, *others]
        await self.emit(self.queued(), keep=False)
        if not self.busy:
            await self.after_turn()
            return
        self.halted = True
        await self.interrupt()

    async def give_back(self):
        """Waiting messages back to the box (except any Claude turns out to have already)."""
        texts = []
        for uid, m in list(self.steers.items()):
            if await self.withdraw(uid):
                texts.append(m["text"])
        texts = (self.jump or []) + texts + [m["text"] for m in self.later]
        self.steers, self.later, self.jump = {}, [], None
        await self.emit(self.queued(), keep=False)
        if texts:
            await self.emit({"type": "returned", "text": "\n\n".join(texts)}, keep=False)

    async def after_turn(self):
        """Claude has finished: the next waiting message goes, unless the turn was stopped or failed."""
        if self.busy:
            return
        if self.jump:
            first, *rest = self.jump
            self.jump, self.halted = None, False
            if re.fullmatch(r"/clear\s*", first):
                await self.new_chat()
                return
            await self.send(first)
            for text in rest:  # (sent during the same work as before: for its next step)
                await self.send(text)
        elif self.halted:
            await self.give_back()
        elif self.later:
            m = self.later.pop(0)
            await self.emit(self.queued(), keep=False)
            if re.fullmatch(r"/clear\s*", m["text"]):
                await self.new_chat()
            else:
                await self.send(m["text"])

    async def finish_turn(self):
        self.between = False
        if self.turn_done:
            self.turn_done.set()
        if self.bg:
            self.bg = False
            await self.set_busy(False)
            await self.emit({"type": "sessions"}, keep=False)
            await self.after_turn()

    # -- the SDK
    async def can_use_tool(self, name, inp, ctx):
        from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny
        key = f"Bash:{inp.get('command')}" if name == "Bash" else name
        mode = self.cfg.get("mode", "ask")
        if name == "ExitPlanMode":
            return await self.approve_plan(inp)
        fp = str(inp.get("file_path") or inp.get("notebook_path") or "")
        outside = name in ("Edit", "Write", "MultiEdit", "NotebookEdit") and fp and not os.path.abspath(fp).startswith(
            (os.path.abspath(self.folder) + os.sep, str(UPLOADS) + os.sep))
        if mode == "plan":
            plans = os.path.abspath(HOME / ".claude" / "plans") + os.sep
            if name in EDIT_TOOLS and not (fp and os.path.abspath(fp).startswith(plans)):
                return PermissionResultDeny(message="Plan mode: change nothing until the user approves the plan.")
        if mode == "never" or (mode != "plan" and key in self.always) or (name in NO_ASK_TOOLS and (not outside or mode == "plan")) or (mode == "risky" and not (name == "Bash" and risky(inp.get("command")))):
            return PermissionResultAllow(updated_input=inp)
        pid = uuid.uuid4().hex
        fut = asyncio.get_running_loop().create_future()
        ev = {"type": "perm", "id": pid, "tool": name, "summary": ("Run this risky command?" if risky(inp.get("command")) else "Run this command?") if name == "Bash" else tool_summary(name, inp, self.folder) + "?",
              "detail": inp.get("command") or inp.get("url") or json.dumps(inp, indent=1)[:3000]}
        self.pending[pid] = (fut, ev)
        await self.emit(ev, keep=False)
        allow, always = await fut
        self.pending.pop(pid, None)
        await self.emit({"type": "perm_done", "id": pid}, keep=False)
        if allow:
            if always:
                self.always.add(key)
            return PermissionResultAllow(updated_input=inp)
        return PermissionResultDeny(message="The user said no to this. Ask them what to do instead.")

    async def approve_plan(self, inp):
        """Claude's plan, put to the user: approved (with how to ask from then on), or sent back with what to change."""
        from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny
        from claude_agent_sdk.types import PermissionUpdate
        plan = inp.get("plan") or ""
        if not plan and inp.get("planFilePath"):
            try:
                plan = Path(inp["planFilePath"]).read_text()
            except OSError:
                pass
        pid = uuid.uuid4().hex
        fut = asyncio.get_running_loop().create_future()
        ev = {"type": "plan", "id": pid, "plan": plan or "(Claude sent no plan text.)"}
        self.pending[pid] = (fut, ev)
        await self.emit(ev, keep=False)
        allow, answer = await fut
        self.pending.pop(pid, None)
        await self.emit({"type": "perm_done", "id": pid}, keep=False)
        if not allow:
            more = f" They said: {answer}" if isinstance(answer, str) and answer else ""
            return PermissionResultDeny(message="The user wants to keep planning. Revise the plan; change nothing yet." + more)
        self.cfg["mode"] = answer if answer in ("ask", "risky") else "ask"
        save_config(self.cfg)
        await self.emit({"type": "settings"}, keep=False)
        return PermissionResultAllow(updated_input=inp, updated_permissions=[
            PermissionUpdate(type="setMode", mode=SDK_MODE[self.cfg["mode"]], destination="session")])

    def options(self):
        from claude_agent_sdk import ClaudeAgentOptions
        # The key alone: nothing that would make it bill your plan's login (or another token) instead.
        env = {"ANTHROPIC_API_KEY": self.cfg["api_key"], "ANTHROPIC_AUTH_TOKEN": "", "CLAUDE_CODE_OAUTH_TOKEN": "",
               # Keep the cached conversation an hour, not 5 minutes: a pause to read or test no longer re-buys it all.
               "CLAUDE_CODE_PROMPT_CACHE_TTL": "1h",
               # Summarize a long chat at ~600k tokens instead of near 1M: every step re-reads the whole chat.
               "CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(self.cfg.get("compact_at", 600000))}
        return ClaudeAgentOptions(
            cwd=self.folder,
            model=self.cfg["model"],
            effort=self.cfg.get("effort") or None,
            thinking={"type": "adaptive", "display": "summarized"},  # (its reasoning, summarized, as Claude Code shows it)
            system_prompt={"type": "preset", "preset": "claude_code"},
            setting_sources=["user", "project", "local"],
            permission_mode=SDK_MODE[self.cfg.get("mode", "ask")],
            can_use_tool=self.can_use_tool,
            disallowed_tools=["AskUserQuestion"],
            add_dirs=[str(UPLOADS)],
            max_buffer_size=64 * 1024 * 1024,  # (an image read back is one message: the 1 MB default fails on screenshots)
            include_partial_messages=True,
            extra_args={"replay-user-messages": None},  # (says when Claude takes a message sent during its work)
            resume=self.fork["from"] if self.fork else self.session_id,
            resume_session_at=self.fork["at"] if self.fork else None,
            resume_drops_turn=self.fork["drops"] if self.fork and self.fork.get("drops") else None,
            fork_session=bool(self.fork),
            enable_file_checkpointing=True,  # (what Rewind's "undo Claude's file changes" goes back with)
            env=env,
        )

    async def close_client(self):
        self.ctx = None
        r, self.reader = getattr(self, "reader", None), None
        if r and r is not asyncio.current_task():
            r.cancel()
        if self.client:
            try:
                await self.client.disconnect()
            except Exception:
                pass
        self.client = None
        self.last_total = None      # the connection's running total; None until its first reply
        self.restart_due = False
        self.between = False
        for b_id, c in list(self.shells.items()):
            if c["status"] == "running":
                c["status"] = "stopped"
                await self.shell_event(b_id)

    def context_soon(self):
        """The context meter again during a reply (after a step of the main chat's), at most every CTX_EVERY s, one at a
        time: it showed only at each reply's end."""
        now = time.monotonic()
        if (getattr(self, "ctx_task", None) and not self.ctx_task.done()) or now - getattr(self, "ctx_at", 0.0) < CTX_EVERY:
            return
        self.ctx_at = now
        self.ctx_task = asyncio.create_task(self.context_meter())

    async def context_meter(self):
        try:
            u = await asyncio.wait_for(self.client.get_context_usage(), 10)
            self.ctx = {"pct": round(u.get("percentage") or 0), "total": u.get("totalTokens"), "max": u.get("maxTokens"),
                        "auto": u.get("isAutoCompactEnabled")}
        except Exception:
            return
        await self.emit({"type": "context", **self.ctx}, keep=False)

    async def load_commands(self):
        """The slash commands Claude Code offers here (its own, your custom ones, skills), for the window's menu."""
        try:
            info = await asyncio.wait_for(self.client.get_server_info(), 10) or {}
        except Exception:
            return
        cmds = [{"name": c.get("name"), "desc": short(c.get("description") or "", 110), "hint": c.get("argumentHint") or ""}
                for c in info.get("commands") or [] if c.get("name")]
        cmds.append({"name": "clear", "desc": "Start a new chat", "hint": ""})
        self.commands = sorted({c["name"]: c for c in cmds}.values(), key=lambda c: c["name"])
        await self.emit({"type": "commands"}, keep=False)

    async def warm(self):
        """Started with the window: Claude Code up before the first message, its commands and the chat's context in."""
        if self.gone or self.client or self.busy or not self.cfg.get("api_key") or not Path(self.folder).is_dir():
            return
        try:
            await self.ensure_client()
            await self.load_commands()
            if self.session_id:
                await self.context_meter()
        except Exception:
            await self.close_client()

    async def ensure_client(self):
        self.connecting = self.connecting or asyncio.Lock()
        async with self.connecting:  # (the warm-up and a first message at once: one Claude Code, not two)
            await self._connect()

    async def _connect(self):
        if self.client:
            return
        self.pinned = self.folder
        from claude_agent_sdk import ClaudeSDKClient
        try:
            self.client = ClaudeSDKClient(self.options())
            await self.client.connect()
        except Exception as ex:
            if not (self.fork and "resume-drops-turn" in str(ex)):
                raise
            self.fork.pop("drops", None)
            self.client = ClaudeSDKClient(self.options())
            await self.client.connect()
        self.reader = asyncio.create_task(self._read(self.client))

    async def send(self, text, when="next"):
        if self.busy:
            uid = str(uuid.uuid4())
            if when == "later" or text.startswith("/"):  # (a command runs between turns)
                self.later.append({"id": uid, "text": text})
            else:
                self.steers[uid] = {"text": text, "fresh": False}
                asyncio.create_task(self.steer(uid))
            await self.emit(self.queued(), keep=False)
            return
        if not self.cfg.get("api_key"):
            await self.emit({"type": "error", "message": "Add your API key in Settings first."}, keep=False)
            return
        if not Path(self.folder).is_dir():
            await self.emit({"type": "error", "message": f"The project folder {self.folder} doesn't exist. Set it in Settings."}, keep=False)
            return
        if self.restart_due and not self.background():
            await self.close_client()
        self.pinned = self.folder
        await self.emit({"type": "user", "text": text, "ts": now_iso()})
        self.halted = False
        self.sent = asyncio.Event()
        await self.set_busy(True)
        self.task = asyncio.create_task(self._run(text))

    def step_events(self, agent, role, blocks):
        """An agent's own messages as its card's steps (blocks as dicts or SDK objects)."""
        out = []
        for b in blocks if isinstance(blocks, list) else []:
            g = (lambda k, d=None: b.get(k, d)) if isinstance(b, dict) else (lambda k, d=None: getattr(b, k, d))
            kind = g("type") or {"ToolUseBlock": "tool_use", "ToolResultBlock": "tool_result", "TextBlock": "text"}.get(type(b).__name__)
            if role == "assistant" and kind == "tool_use":
                out.append({"type": "agent_step", "agent": agent, "kind": "tool", "id": g("id"),
                            "summary": tool_summary(g("name"), g("input") or {}, self.folder)})
            elif role == "assistant" and kind == "text" and (g("text") or "").strip():
                out.append({"type": "agent_step", "agent": agent, "kind": "text", "text": g("text")})
            elif role == "user" and kind == "tool_result":
                out.append({"type": "agent_step", "agent": agent, "kind": "result", "id": g("tool_use_id"), "error": bool(g("is_error")),
                            "preview": short(result_text(g("content")), 600), "images": result_images(g("content"))})
        return out

    def agent_start(self, b_id, inp):
        inp = inp or {}
        return {"type": "agent_start", "agent": b_id, "desc": inp.get("description") or "Agent",
                "kind": " · ".join(x for x in [inp.get("subagent_type") or "general-purpose", (inp.get("model") or "").capitalize(),
                                               f"{inp['effort']} effort" if inp.get("effort") else "",
                                               "own branch" if inp.get("isolation") == "worktree" else ""] if x), "prompt": inp.get("prompt") or "",
                "bg": bool(inp.get("run_in_background"))}

    async def stop_agent(self, agent):
        task = self.agents.get(agent)
        if task and self.client:
            try:
                await self.client.stop_task(task)
            except Exception as ex:
                await self.emit({"type": "error", "message": f"Couldn't stop that agent: {ex}"}, keep=False)

    async def _run(self, text):
        """One message: sent, then waited on until the reader has its reply (or an error)."""
        self.turn_tokens = []
        self.turn_done = asyncio.Event()
        try:
            await self.ensure_client()
            if not self.commands:
                await self.load_commands()
            await self.client.query(text)
            self.sent.set()
            await self.turn_done.wait()
        except asyncio.CancelledError:
            self.halted = True
            await self.emit({"type": "note", "text": "Stopped."})
            await self.close_client()
        except Exception as ex:
            await self.turn_error(ex)
        finally:
            for fut, _ in list(self.pending.values()):
                if not fut.done():
                    fut.set_result((False, False))
            if self.sent:
                self.sent.set()
            await self.set_busy(False)
            await self.emit({"type": "sessions"}, keep=False)
            await self.after_turn()

    async def _read(self, client):
        """Everything Claude Code sends, for as long as it runs: replies to messages, and between them the agents
        working in the background and Claude's own turns when one of them finishes."""
        from claude_agent_sdk import AssistantMessage, ResultMessage, StreamEvent
        self.bg = False
        try:
            async for m in client.receive_messages():
                if isinstance(m, (AssistantMessage, StreamEvent)) and not m.parent_tool_use_id:
                    self.between = False
                    if not self.busy:
                        self.bg = True  # (Claude picking up on its own: an agent in the background has finished)
                        self.halted = False
                        self.sent = None
                        self.turn_tokens = []
                        await self.set_busy(True)
                await self.handle_msg(m)
                if isinstance(m, ResultMessage):
                    for waiting in self.steers.values():
                        waiting["fresh"] = True
                    if self.steers and not self.halted:
                        self.between = True  # (it starts the next turn: not finished yet)
                    else:
                        await self.finish_turn()
                    if self.client is not client:
                        return
        except asyncio.CancelledError:
            raise
        except Exception as ex:
            if self.client is client:
                await self.turn_error(ex)
                await self.finish_turn()

    async def turn_error(self, ex):
        self.halted = True
        text = str(ex)
        if type(ex).__name__ == "CLINotFoundError":
            text = CLI_HELP
        est = price(self.turn_tokens)
        if est:
            mk = month_key()
            self.cfg.setdefault("spend", {})[mk] = round(self.cfg["spend"].get(mk, 0.0) + est, 4)
            save_config(self.cfg)
            await self.emit({"type": "done", "cost": round(est, 4), "month": self.cfg["spend"][mk], "session": self.session_id}, keep=False)
        print(f"{time.strftime('%Y-%m-%d %H:%M')} error after {len(self.turn_tokens)} calls, counted ~{est:.4f}: {text[:300]}", flush=True)
        self.turn_tokens = []
        if "credit balance" in text.lower():
            text += " (Check that the key is from the Console organization that got the credits.)"
        await self.emit({"type": "error", "message": text})
        await self.close_client()

    async def handle_msg(self, m):
        from claude_agent_sdk import (AssistantMessage, ResultMessage, StreamEvent, SystemMessage, TextBlock,
                                      ThinkingBlock, ToolResultBlock, ToolUseBlock, UserMessage)
        from claude_agent_sdk.types import (TaskNotificationMessage, TaskProgressMessage, TaskStartedMessage,
                                            TaskUpdatedMessage, TERMINAL_TASK_STATUSES)
        if isinstance(m, StreamEvent):
            e = m.event or {}
            dt = e.get("delta", {}).get("type") if e.get("type") == "content_block_delta" else None
            if m.parent_tool_use_id is None and dt == "text_delta":
                await self.emit({"type": "delta", "text": e["delta"]["text"]}, keep=False)
            elif m.parent_tool_use_id is None and dt == "thinking_delta":
                await self.emit({"type": "think_delta", "text": e["delta"].get("thinking", "")}, keep=False)
        elif isinstance(m, AssistantMessage):
            if m.usage and m.message_id and m.message_id not in self.seen_calls:
                self.seen_calls.add(m.message_id)
                self.turn_tokens.append((m.model or self.cfg["model"], dict(m.usage)))
                await self.hub.broadcast({"type": "spend", **self.hub.spend()})  # (the count goes up as Claude works)
                if not m.parent_tool_use_id:
                    self.context_soon()
            if m.parent_tool_use_id:
                for ev in self.step_events(m.parent_tool_use_id, "assistant", m.content):
                    await self.emit(ev)
                return
            for b in m.content:
                if isinstance(b, ThinkingBlock) and b.thinking.strip():
                    await self.emit({"type": "thinking", "text": b.thinking})
                elif isinstance(b, TextBlock) and b.text.strip():
                    await self.emit({"type": "text", "text": b.text})
                elif isinstance(b, ToolUseBlock):
                    await self.emit(tool_event(b.id, b.name, b.input or {}, self.folder))
                    items = self.todos.use(b.id, b.name, b.input or {})
                    if items is not None:
                        await self.emit({"type": "todos", "items": items})
                    if b.name == "Bash":
                        self.shells[b.id] = {"command": short((b.input or {}).get("command", ""), 300), "status": "running",
                                             "bg": bool((b.input or {}).get("run_in_background")), "task": None, "output": None}
                        await self.shell_event(b.id)
                    if b.name in AGENT_TOOLS:
                        self.agents.setdefault(b.id, None)
                        ev = self.agent_start(b.id, b.input)
                        if ev["bg"]:
                            self.bg_agents.add(b.id)
                        await self.emit(ev)
        elif isinstance(m, UserMessage):
            if m.uuid in self.steers and not m.parent_tool_use_id:
                await self.picked_up(m.uuid)
                return
            if not isinstance(m.content, list):
                return
            if m.parent_tool_use_id:
                for ev in self.step_events(m.parent_tool_use_id, "user", m.content):
                    await self.emit(ev)
                return
            for b in m.content:
                if isinstance(b, ToolResultBlock):
                    await self.emit({"type": "tool_result", "id": b.tool_use_id, "error": bool(b.is_error),
                                     "preview": short(result_text(b.content), 600), "images": result_images(b.content)})
                    await self.shell_result(b.tool_use_id, result_text(b.content), bool(b.is_error))
                    items = self.todos.result(b.tool_use_id, result_text(b.content), bool(b.is_error))
                    if items is not None:
                        await self.emit({"type": "todos", "items": items})
                    if b.tool_use_id in self.agents and not b.is_error and result_text(b.content).lstrip().startswith(ASYNC_AGENT):
                        self.bg_agents.add(b.tool_use_id)
                    if b.tool_use_id in self.agents and b.tool_use_id not in self.bg_agents:
                        await self.emit({"type": "agent_done", "agent": b.tool_use_id, "status": "failed" if b.is_error else "completed",
                                         "summary": short(agent_report(result_text(b.content)), 6000)})
        elif isinstance(m, TaskStartedMessage):
            if m.tool_use_id in self.shells:
                self.shells[m.tool_use_id]["task"] = m.task_id
                await self.shell_event(m.tool_use_id)
            elif m.tool_use_id:
                self.agents[m.tool_use_id] = m.task_id
        elif isinstance(m, TaskProgressMessage):
            if m.tool_use_id:
                u = m.usage or {}
                await self.emit({"type": "agent_progress", "agent": m.tool_use_id, "now": m.description, "tools": u.get("tool_uses"),
                                 "tokens": u.get("total_tokens")}, keep=False)
        elif isinstance(m, TaskNotificationMessage):
            shell = m.tool_use_id if m.tool_use_id in self.shells else next((i for i, c in self.shells.items() if c["task"] == m.task_id), None)
            if shell:
                await self.shell_ended(shell, m.status, m.output_file)
            elif m.tool_use_id:
                await self.emit({"type": "agent_done", "agent": m.tool_use_id, "status": m.status, "summary": m.summary or ""})
        elif isinstance(m, TaskUpdatedMessage):
            st = (m.patch or {}).get("status") or m.status
            shell = next((i for i, c in self.shells.items() if c["task"] == m.task_id), None)
            if shell and st in TERMINAL_TASK_STATUSES:
                await self.shell_ended(shell, st)
            agent = next((a for a, t in self.agents.items() if t == m.task_id), None)
            if agent and st in TERMINAL_TASK_STATUSES:
                await self.emit({"type": "agent_done", "agent": agent, "status": "stopped" if st == "killed" else st, "summary": ""})
        elif isinstance(m, SystemMessage):
            if m.subtype == "init" and (m.data or {}).get("agents"):
                self.agent_types = list(m.data["agents"])
                await self.emit({"type": "agent_types", "list": self.agent_types}, keep=False)
            sid = (m.data or {}).get("session_id")
            if m.subtype == "init" and sid:
                new = sid != self.session_id or bool(self.fork)
                self.session_id = sid
                self.fork = None
                if new:
                    await self.emit({"type": "session", "id": sid}, keep=False)
                    await self.hub.activity()
            src = (m.data or {}).get("apiKeySource")
            if m.subtype == "init" and src and src != "ANTHROPIC_API_KEY" and not self.hub.warned:
                self.hub.warned = True
                await self.emit({"type": "error", "message": f"Heads up: this isn't using your API key (it's using: {src}), so it may not draw from the credits."})
        elif isinstance(m, ResultMessage):
            self.session_id = m.session_id or self.session_id
            total = m.total_cost_usd or 0.0
            if self.last_total is None:
                # A reopened, edited or restarted chat's total starts from the whole chat's earlier cost:
                # price this reply from its own calls instead.
                delta = price(self.turn_tokens)
            else:
                delta = total - self.last_total if total >= self.last_total else price(self.turn_tokens)
            self.last_total = total
            mk = month_key()
            self.cfg.setdefault("spend", {})[mk] = round(self.cfg["spend"].get(mk, 0.0) + max(0.0, delta), 4)
            learn_rates(self.cfg, self.turn_tokens, delta)
            toks = [_tok(u) for _, u in self.turn_tokens]
            tin = sum(i + r + c for i, _, r, c in toks)
            cached = round(100 * sum(r for _, _, r, _ in toks) / tin) if tin else None
            self.turn_tokens = []
            save_config(self.cfg)
            print(f"{time.strftime('%Y-%m-%d %H:%M')} reply cost {delta:.4f} (total_cost_usd {m.total_cost_usd}) month {self.cfg['spend'][mk]:.4f}", flush=True)
            msg = {"type": "done", "cost": round(max(0.0, delta), 4), "month": round(self.cfg["spend"][mk] + self.hub.running_cost(), 4), "session": self.session_id, "cached": cached, "ts": now_iso()}
            if m.is_error:
                if self.halted:  # (stopped here: not a problem to report)
                    await self.emit({"type": "note", "text": "Interrupted to send your message." if self.jump else "Stopped."})
                else:
                    self.halted = True
                    msg["error"] = "; ".join(m.errors or []) or (m.result or m.subtype)
            await self.emit(msg)
            await self.context_meter()

    async def stop(self):
        if not self.busy:
            return
        self.halted = True
        await self.give_back()
        await self.interrupt()

    async def interrupt(self):
        """Claude's reply ended where it is."""
        if self.between:
            await self.finish_turn()
            return
        try:
            if self.client:
                await asyncio.wait_for(self.client.interrupt(), 5)
                return
        except Exception:
            pass
        if self.task:
            self.task.cancel()

    async def new_chat(self):
        if self.busy:
            await self.stop()
        await self.close_client()
        self.shells = {}
        self.session_id = None
        self.fork = None
        self.pinned = None
        self.log = []
        self.todos = Todos()
        self.always = set()
        self.agents = {}
        self.bg_agents = set()
        self.running = set()
        await self.emit({"type": "reset", "session": None}, keep=False)
        self.unread, self.shown_state = False, ""
        if self is not self.hub.shown:  # (cleared out of view: nothing of it is left to see)
            self.hub.drop(self)
        await self.hub.activity()

    async def export(self):
        if not any(ev.get("type") == "user" for ev in self.log):
            await self.emit({"type": "note", "text": "Nothing to export yet."}, keep=False)
            return
        folder = HOME / "Downloads"
        path = folder / f"credit-code-chat-{datetime.now():%Y%m%d-%H%M%S}.md"
        try:
            folder.mkdir(exist_ok=True)
            path.write_text(chat_markdown(self.log), encoding="utf-8")
        except OSError as ex:
            await self.emit({"type": "error", "message": f"Couldn't export the chat: {ex}"}, keep=False)
            return
        await self.emit({"type": "note", "text": f"Chat saved to {path}"}, keep=False)

    def events(self, msgs):
        """A saved transcript as the window's events."""
        out, agents = [], set()
        self.todos = Todos()
        reply_ts = None  # (the reply's last message: its time goes under the reply)

        def stamp():
            nonlocal reply_ts
            if reply_ts:
                out.append({"type": "stamp", "ts": reply_ts})
            reply_ts = None

        for sm in msgs:
            if sm.parent_tool_use_id:
                continue
            if sm.type == "compact":
                stamp()
                out.append({"type": "compacted"})
                continue
            msg = sm.message or {}
            content = msg.get("content")
            if sm.type == "queued":
                out.append({"type": "user", "text": content, "ts": getattr(sm, "ts", None), "queued": True})
                continue
            if sm.type == "assistant":
                reply_ts = getattr(sm, "ts", None) or reply_ts
            if sm.type == "user":
                if is_prompt(sm):
                    stamp()
                    out.append({"type": "user", "text": prompt_text(sm), "ts": getattr(sm, "ts", None)})
                elif isinstance(content, list):
                    for b in content:
                        if b.get("type") == "tool_result":
                            out.append({"type": "tool_result", "id": b.get("tool_use_id"), "error": bool(b.get("is_error")), "ts": getattr(sm, "ts", None),
                                        "preview": short(result_text(b.get("content")), 600), "images": result_images(b.get("content"))})
                            items = self.todos.result(b.get("tool_use_id"), result_text(b.get("content")), bool(b.get("is_error")))
                            if items is not None:
                                out.append({"type": "todos", "items": items})
                            if b.get("tool_use_id") in agents:
                                if result_text(b.get("content")).lstrip().startswith(ASYNC_AGENT):
                                    for e in out:
                                        if e["type"] == "agent_start" and e["agent"] == b.get("tool_use_id"):
                                            e["bg"] = True
                                next(e for e in reversed(out) if e["type"] == "tool_result")["full"] = short(agent_report(result_text(b.get("content"))), 6000)
            elif sm.type == "assistant" and isinstance(content, list):
                for b in content:
                    if b.get("type") == "thinking" and (b.get("thinking") or "").strip():
                        out.append({"type": "thinking", "text": b["thinking"]})
                    elif b.get("type") == "text" and b.get("text", "").strip():
                        out.append({"type": "text", "text": b["text"]})
                    elif b.get("type") == "tool_use":
                        out.append(tool_event(b.get("id"), b.get("name"), b.get("input") or {}, self.folder))
                        items = self.todos.use(b.get("id"), b.get("name"), b.get("input") or {})
                        if items is not None:
                            out.append({"type": "todos", "items": items})
                        if b.get("name") in AGENT_TOOLS:
                            agents.add(b.get("id"))
                            out.append(dict(self.agent_start(b.get("id"), b.get("input")), ts=getattr(sm, "ts", None)))
        stamp()
        # Each agent's result, and its own steps (kept in the chat's subagents folder)
        done = {}
        for ev in out:
            if ev["type"] == "tool_result" and ev["id"] in agents:
                done[ev["id"]] = ev
        for a, ev in done.items():
            out.append({"type": "agent_done", "agent": a, "status": "failed" if ev["error"] else "completed", "summary": ev.get("full") or ev["preview"],
                        "ts": ev.get("ts")})
        return out

    def agent_history(self, sid):
        from claude_agent_sdk import get_subagent_messages, list_subagents
        out = []
        try:
            for aid in list_subagents(sid, directory=self.folder):
                for sm in get_subagent_messages(sid, aid, directory=self.folder):
                    if sm.parent_tool_use_id:
                        out += self.step_events(sm.parent_tool_use_id, sm.type, (sm.message or {}).get("content"))
        except Exception:
            pass
        return out

    def load(self, sid):
        """A saved chat read in."""
        self.session_id = sid
        self.pinned = self.cfg["folder"]
        try:
            self.log = self.events(history(sid, self.folder))
            starts = {ev["agent"]: ev for ev in self.log if ev["type"] == "agent_start"}
            steps = [ev for ev in self.agent_history(sid) if ev["agent"] in starts]
            self.log = [ev for ev in self.log if not (ev["type"] == "agent_done" and starts[ev["agent"]]["bg"])] + steps
            for a, st in starts.items():
                if st["bg"]:
                    last = [ev["text"] for ev in steps if ev["agent"] == a and ev["kind"] == "text"]
                    self.log.append({"type": "agent_done", "agent": a, "status": "completed", "summary": last[-1] if last else "", "ts": None})
        except Exception as ex:
            self.log = [{"type": "error", "message": f"Couldn't read that chat: {ex}"}]

    async def edit(self, index, text):
        """Edit (or, with the same text, regenerate from) the chat's index-th message: the chat branches off just
        before it, as Claude Code's edit does (the original stays in the list)."""
        from claude_agent_sdk import get_session_messages
        if self.busy or not text.strip():
            return
        msgs = []
        if self.session_id:
            try:
                msgs = history(self.session_id, self.folder)
            except Exception:
                msgs = []
        prompts = [i for i, sm in enumerate(msgs) if not sm.parent_tool_use_id and is_prompt(sm)]
        await self.close_client()
        self.shells = {}
        self.always = set()
        self.agents = {}
        self.bg_agents = set()
        self.running = set()
        if index <= 0 or index >= len(prompts) + (0 if prompts else 1) or not msgs:
            # The first message (or nothing saved to branch from): a fresh chat with it.
            self.session_id, self.fork, self.log = None, None, []
            self.todos = Todos()
        else:
            at = prompts[index]
            self.fork = {"from": self.session_id, "at": msgs[at - 1].uuid, "drops": msgs[at].uuid}
            self.log = self.events(msgs[:at])
        await self.emit({"type": "reset", "session": None, "quiet": True}, keep=False)
        for ev in self.log:
            await self.emit(ev, keep=False)
        await self.send(text.strip())

    async def rewind(self, index, files):
        """Take the chat back to just before its index-th message: that message and all after it leave the chat
        (the next message branches off there, as an edit does), and, if asked, Claude's file changes since then
        are undone (Claude Code's file checkpoints)."""
        if self.busy or not self.session_id:
            return
        try:
            msgs = history(self.session_id, self.folder)
        except Exception:
            return
        prompts = [i for i, sm in enumerate(msgs) if not sm.parent_tool_use_id and is_prompt(sm)]
        if not 0 <= index < len(prompts):
            return
        at = prompts[index]
        err = None
        if files:
            await self.close_client()
            fork, self.fork = self.fork, None  # (the whole chat, where the checkpoints are)
            try:
                await self.ensure_client()
                await asyncio.wait_for(self.client.rewind_files(msgs[at].uuid), 60)
            except Exception as ex:
                err = f"The chat was rewound, but Claude's file changes couldn't be undone ({short(str(ex), 160)}). Chats from before this update have no saved file states."
            self.fork = fork
        await self.close_client()
        self.shells = {}
        self.always, self.agents, self.bg_agents, self.running = set(), {}, set(), set()
        if index == 0:
            self.session_id, self.fork, self.log = None, None, []
            self.todos = Todos()
        else:
            self.fork = {"from": self.fork["from"] if self.fork else self.session_id, "at": msgs[at - 1].uuid, "drops": msgs[at].uuid}
            self.log = self.events(msgs[:at])
        await self.emit({"type": "reset", "session": None, "quiet": True}, keep=False)
        for ev in self.log:
            await self.emit(ev, keep=False)
        await self.emit({"type": "rewound", "error": err}, keep=False)


# ---------------------------------------------------------------- web server
def make_app(chat):
    from aiohttp import web, WSMsgType
    hub = chat.hub

    async def index(_):
        return web.Response(text=PAGE.replace("{{VERSION}}", VERSION), content_type="text/html")

    async def ping(_):
        return web.Response(text="ok")

    official = {"at": 0.0, "body": None}

    async def official_cost(req):
        """This month's cost as Anthropic counts it (the Console's number), from the cost API. It needs an Admin key;
        Anthropic's figures run a few hours behind."""
        import aiohttp
        key = chat.cfg.get("admin_key") or ""
        if not key:
            return web.json_response({"usd": None})
        if official["body"] and time.time() - official["at"] < 600 and not req.query.get("fresh"):
            return web.json_response(official["body"])
        start = time.strftime("%Y-%m-01T00:00:00Z", time.gmtime())
        hdr = {"x-api-key": key, "anthropic-version": "2026-10-21", "anthropic-beta": "analytics-usage-cost-2026-08-24"}
        cents, refreshed, page = 0.0, None, None
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
                for _ in range(20):
                    q = {"starting_at": start, "limit": "1000"}
                    if page:
                        q["page"] = page
                    async with s.get(COST_API, params=q, headers=hdr, ssl=ssl_context()) as r:
                        d = await r.json(content_type=None)
                        if r.status != 200:
                            msg = (d.get("error") or {}).get("message") if isinstance(d, dict) else None
                            return web.json_response({"usd": None, "error": f"{r.status}: {msg or 'the cost API refused'}"})
                    cents += sum(float((row.get("cost") or {}).get("amount") or 0) for row in d.get("data") or [])
                    refreshed = d.get("data_refreshed_at") or refreshed
                    page = d.get("next_page") if d.get("has_more") else None
                    if not page:
                        break
        except Exception as ex:
            return web.json_response({"usd": None, "error": f"Couldn't reach the cost API: {ex}"})
        official.update(at=time.time(), body={"usd": round(cents / 100, 2), "asof": refreshed})
        return web.json_response(official["body"])

    async def state(_):
        chat = hub.shown
        c = hub.cfg
        k = c.get("api_key") or ""
        return web.json_response({
            "hasKey": bool(k), "hasAdmin": bool(c.get("admin_key")), "keyHint": (k[:10] + "…" + k[-4:]) if k else "", "folder": c["folder"],
            "folderOk": Path(c["folder"]).is_dir(), "model": c["model"], "models": MODELS, "effort": c.get("effort", "high"), "efforts": EFFORTS, "mode": c["mode"], "modes": list(MODES.items()),
            "credit": c.get("credit", 0),
            "recent": [f for f in c.get("recent", []) if Path(f).is_dir()],
            "month": hub.spend()["month"], "running": hub.spend()["running"], "session": chat.ref() if chat.log else None, "busy": chat.busy, "ctx": chat.ctx, "agentTypes": chat.agent_types,
            "steps": c.get("steps", "collapse"), "hiddenAgents": [a for a in c.get("hidden_agents", []) if a not in hub.running()],
            "awakeOk": Awake.supported(), "awake": c.get("awake", "off"), "awakeModes": list(AWAKE_MODES.items()), "awakeLid": bool(c.get("awake_lid")),
            "awakeNow": {"on": bool(hub.awake.caf), "lid": hub.awake.lid}, "awakeErr": hub.__dict__.pop("awake_err", None),
        })

    async def config(req):
        body = await req.json()
        c = hub.cfg
        restart = moved = False
        if body.get("api_key"):
            c["api_key"] = body["api_key"].strip()
            restart = True
        if "admin_key" in body and body["admin_key"].strip():
            c["admin_key"] = "" if body["admin_key"].strip() == "-" else body["admin_key"].strip()
            official["body"] = None
        if body.get("folder"):
            f = os.path.expanduser(body["folder"].strip())
            if f != c["folder"]:
                c["recent"] = list(dict.fromkeys([f, c["folder"], *c.get("recent", [])]))[:6]
                c["folder"] = f
                moved = True  # (a chat keeps its folder: the new one starts a new chat, and any at work carry on)
        if body.get("effort") in [e for e, _ in EFFORTS] and body["effort"] != c.get("effort"):
            c["effort"] = body["effort"]
            restart = True  # (taken at start: the chat goes on where it was, at the new effort)
        if body.get("model") in [m for m, _ in MODELS] and body["model"] != c["model"]:
            c["model"] = body["model"]
            for chat in list(hub.chats):
                if chat.busy:
                    chat.restart_due = True
                elif chat.client:
                    try:
                        await chat.client.set_model(c["model"])
                    except Exception:
                        restart = True
        if body.get("mode") in MODES and body["mode"] != c["mode"]:
            c["mode"] = body["mode"]
            for chat in list(hub.chats):
                if chat.busy:
                    chat.restart_due = True
                elif chat.client:
                    try:
                        await chat.client.set_permission_mode(SDK_MODE[c["mode"]])
                    except Exception:
                        restart = True
        if body.get("credit") in CREDITS:
            c["credit"] = body["credit"]
        if body.get("steps") in ("collapse", "show"):
            c["steps"] = body["steps"]
        if body.get("awake") in AWAKE_MODES:
            c["awake"] = body["awake"]
        if "awake_lid" in body:
            want = bool(body["awake_lid"])
            if want and not await asyncio.get_running_loop().run_in_executor(None, hub.awake.lid_allowed):
                err = await asyncio.get_running_loop().run_in_executor(None, hub.awake.allow_lid)
                if err:
                    hub.awake_err, want = err, False
            c["awake_lid"] = want
        if "awake" in body or "awake_lid" in body:
            hub.update_awake()
            if hub.awake.failed:
                hub.awake_err, hub.awake.failed = hub.awake.failed, None
        if isinstance(body.get("hide_agents"), list):  # (finished agents taken off the Agents panel)
            ids = [str(x) for x in body["hide_agents"] if isinstance(x, str) and len(x) < 100]
            ids = [x for x in ids if x not in hub.running()]  # (one still working stays on the list)
            c["hidden_agents"] = (c.get("hidden_agents", []) + [x for x in ids if x not in c.get("hidden_agents", [])])[-3000:]
        if body.get("unhide_agents"):
            c["hidden_agents"] = []
        if "spend_set" in body:  # (the month's count set by hand; replies add to it from here)
            try:
                v = round(max(0.0, float(body["spend_set"])), 4)
                c.setdefault("spend", {})[month_key()] = v
            except (TypeError, ValueError):
                pass
        save_config(c)
        if restart:
            for chat in list(hub.chats):
                if chat.busy or chat.background():
                    chat.restart_due = True
                    if chat is hub.shown and not chat.busy:
                        await chat.emit({"type": "note", "text": "That change applies once the background commands have ended."}, keep=False)
                else:
                    await chat.close_client()
        if moved:
            await hub.new()
        return await state(req)

    async def pick_folder(_):
        """The Mac's own "choose a folder" window. {folder: None} if cancelled."""
        if sys.platform != "darwin":
            return web.json_response({"folder": None})
        r = await asyncio.get_running_loop().run_in_executor(
            None, lambda: subprocess.run(["osascript", "-e", 'POSIX path of (choose folder with prompt "Choose a project folder")'],
                                         capture_output=True, text=True))
        f = r.stdout.strip()
        return web.json_response({"folder": (f.rstrip("/") or "/") if r.returncode == 0 and f else None})

    async def sessions(_):
        from claude_agent_sdk import list_sessions
        folder = hub.cfg["folder"]
        if not Path(folder).is_dir():
            ss = []
        else:
            try:
                ss = list_sessions(directory=folder, limit=60, include_worktrees=False)
            except Exception:
                ss = []
        out = []
        for s in ss:
            title = s.custom_title or s.summary or s.first_prompt or "Chat"
            out.append({"id": s.session_id, "title": short(title, 70), "when": s.last_modified})
        # Open chats: marked in the list, and added to it if not saved yet (or from another project)
        have, extra = {x["id"]: x for x in out}, []
        for c in hub.listed():
            row = have.get(c.ref())
            if row:
                row["state"] = c.state()
            else:
                title = c.title() + ("" if c.folder == folder else " · " + (Path(c.folder).name or c.folder))
                extra.append({"id": c.ref(), "title": title, "when": int(c.started * 1000), "state": c.state()})
        return web.json_response(sorted(extra, key=lambda x: -x["when"]) + out)

    async def rename(req):
        from claude_agent_sdk import rename_session
        body = await req.json()
        if not body["id"].startswith("new-"):
            rename_session(body["id"], body["title"], directory=hub.cfg["folder"])
        return web.json_response({"ok": True})

    async def delete(req):
        from claude_agent_sdk import delete_session
        body = await req.json()
        chat = hub.find(body["id"])
        sid = chat.session_id if chat and not chat.fork else body["id"]
        folder = chat.folder if chat else hub.cfg["folder"]
        await hub.delete(body["id"])
        if sid and not sid.startswith("new-"):
            delete_session(sid, directory=folder)
        return web.json_response({"ok": True})

    async def upload(req):
        # A file dropped, pasted or picked: kept in ~/.credit-code/uploads/<id>/, its path put in the message (Claude
        # reads it with its Read tool: images and PDFs included).
        reader = await req.multipart()
        field = await reader.next()
        if field is None or not field.filename:
            raise web.HTTPBadRequest(text="no file")
        # (A plain name: macOS's screenshots carry a narrow no-break space before "AM", which Claude retypes as an
        # ordinary space and then can't find the file.)
        base, ext = os.path.splitext(os.path.basename(field.filename))
        base = re.sub(r"[^A-Za-z0-9._-]+", "-", base).strip("-.") or "file"
        ext = re.sub(r"[^A-Za-z0-9.]+", "", ext)[:10]
        name = base[:80] + ext.lower()
        d = UPLOADS / uuid.uuid4().hex[:12]
        d.mkdir(parents=True, exist_ok=True)
        path, size = d / name, 0
        with open(path, "wb") as f:
            while chunk := await field.read_chunk(1 << 16):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    f.close()
                    shutil.rmtree(d, ignore_errors=True)
                    raise web.HTTPRequestEntityTooLarge(max_size=MAX_UPLOAD, actual_size=size)
                f.write(chunk)
        return web.json_response({"path": str(path), "name": name, "url": f"/uploads/{d.name}/{name}",
                                  "image": name.lower().endswith(IMAGE_EXT)})

    async def ws_handler(req):
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(req)
        async with hub.lock:
            await hub.replay(ws.send_json)
            hub.sockets.add(ws)
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                m = json.loads(msg.data)
            except Exception:
                continue
            t = m.get("type")
            chat = hub.shown
            if t == "send" and m.get("text", "").strip():
                await chat.send(m["text"].strip(), "later" if m.get("when") == "later" else "next")
            elif t == "unqueue" and m.get("id"):
                await chat.unqueue(m["id"], bool(m.get("edit")))
            elif t == "send_now" and m.get("id"):
                await chat.send_now(m["id"])
            elif t == "stop":
                await chat.stop()
            elif t == "stop_agent" and m.get("agent"):
                await chat.stop_agent(m["agent"])
            elif t == "new":
                await hub.new()
            elif t == "background" and m.get("id"):
                await chat.to_background(m["id"])
            elif t == "stop_shell" and m.get("id"):
                await chat.stop_shell(m["id"])
            elif t == "export":
                await chat.export()
            elif t == "edit" and isinstance(m.get("index"), int):
                await chat.edit(m["index"], m.get("text", ""))
            elif t == "rewind" and isinstance(m.get("index"), int):
                await chat.rewind(m["index"], bool(m.get("files")))
            elif t == "open" and m.get("id"):
                await hub.open(str(m["id"]))
            elif t == "perm" and m.get("id") in chat.pending:
                fut, _ = chat.pending[m["id"]]
                if not fut.done():
                    fut.set_result((bool(m.get("allow")), str(m.get("answer") or "")[:4000] if "answer" in m else bool(m.get("always"))))
        hub.sockets.discard(ws)
        return ws

    import hmac
    import secrets
    token = chat.token = hub.token = os.environ.get("CREDIT_CODE_TOKEN") or secrets.token_urlsafe(32)
    hosts = (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    @web.middleware
    async def guard(req, handler):
        """Only this app's own window: no other website open on the Mac (which could reach this local server) may
        use it. The address must be this Mac's own (no DNS rebinding), a request from another site is refused, and
        every request needs the secret this launch made, handed to the window as a cookie."""
        if req.headers.get("Host", "") not in hosts:
            return web.Response(status=403, text="Forbidden")
        origin = req.headers.get("Origin")
        if origin and origin not in tuple("http://" + h for h in hosts):
            return web.Response(status=403, text="Forbidden")
        if req.path == "/ping":
            return await handler(req)
        if req.path == "/" and hmac.compare_digest(req.query.get("k", ""), token):
            r = web.HTTPFound("/")
            r.set_cookie("creditcode", token, httponly=True, samesite="Strict", path="/")
            raise r
        if not hmac.compare_digest(req.cookies.get("creditcode", ""), token):
            return web.Response(status=403, text=f"Open {APP_NAME} from its icon.")
        resp = await handler(req)
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    app = web.Application(middlewares=[guard])

    async def tidying(_):
        task = asyncio.create_task(hub.tidy_forever())
        yield
        task.cancel()

    app.cleanup_ctx.append(tidying)
    app.router.add_get("/", index)
    app.router.add_get("/ping", ping)

    async def open_link(req):
        if req.query.get("u") == "cost":
            webbrowser.open("https://platform.claude.com/cost")
        return web.Response(text="ok")

    app.router.add_get("/api/open", open_link)

    async def commands(_):
        return web.json_response(hub.commands)

    async def warm(_):
        asyncio.create_task(hub.shown.warm())
        return web.Response(text="ok")

    app.router.add_get("/api/commands", commands)

    async def static(req):
        import base64
        body = base64.b64decode({"marked.js": MARKED_JS, "purify.js": PURIFY_JS}[req.match_info["name"]])
        return web.Response(body=body, content_type="application/javascript", headers={"Cache-Control": "max-age=86400"})

    app.router.add_get(r"/static/{name:marked\.js|purify\.js}", static)
    app.router.add_post("/api/warm", warm)
    app.router.add_get("/api/state", state)

    async def shell(req):
        return web.json_response({"text": hub.shown.shell_output(req.query.get("id", ""))})

    app.router.add_get("/api/shell", shell)
    app.router.add_get("/api/official", official_cost)
    app.router.add_post("/api/config", config)
    app.router.add_post("/api/folder", pick_folder)
    app.router.add_get("/api/sessions", sessions)
    app.router.add_post("/api/rename", rename)
    app.router.add_post("/api/delete", delete)
    app.router.add_get("/ws", ws_handler)
    app.router.add_post("/api/upload", upload)
    UPLOADS.mkdir(parents=True, exist_ok=True)
    app.router.add_static("/uploads", str(UPLOADS))
    SHOTS.mkdir(parents=True, exist_ok=True)
    prune_shots()
    app.router.add_static("/shots", str(SHOTS))
    return app


def serve(open_browser):
    """The chat in its own window (pywebview), its server on a thread behind it; closing the window quits.
    Without pywebview: the server alone, in the browser."""
    import threading
    from aiohttp import web
    url = f"http://127.0.0.1:{PORT}/"
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            return  # (already open)
    try:
        import webview
    except ImportError:
        webview = None
    if webview is not None and sys.platform == "darwin":
        try:
            from Foundation import NSBundle
            info = NSBundle.mainBundle().infoDictionary()
            info["CFBundleName"] = APP_NAME
            from AppKit import NSApplication, NSImage
            if (DATA / "icon.png").exists():
                NSApplication.sharedApplication().setApplicationIconImage_(NSImage.alloc().initWithContentsOfFile_(str(DATA / "icon.png")))
        except Exception:
            pass
    chat = Chat()
    app = make_app(chat)
    import atexit
    import signal
    if chat.awake.lid_allowed():
        chat.awake.lid = True
        chat.awake.set(False, False)  # (a lid setting a crash may have left on)
    chat.update_awake()
    import faulthandler
    faulthandler.enable()  # (a crash's last steps into log.txt)
    # Quitting by any road (Cmd+Q, the Dock, closing the window) ends here, at once: letting Python wind down
    # with the server and Claude still running on their threads is what made macOS say "Python quit unexpectedly".
    atexit.register(quit_now, chat.awake)
    signal.signal(signal.SIGTERM, lambda *_: quit_now(chat.awake))
    signal.signal(signal.SIGHUP, lambda *_: quit_now(chat.awake))

    async def on_stop(_):
        chat.awake.off()
        stop_children()
        await chat.hub.close_all()

    app.on_shutdown.append(on_stop)
    print(f"{time.strftime('%Y-%m-%d %H:%M')} {APP_NAME} {VERSION} on {url}", flush=True)
    url += "?k=" + chat.token  # (the window's way in: see make_app's guard)
    if webview is None:
        if open_browser:
            threading.Timer(0.6, webbrowser.open, [url]).start()
        web.run_app(app, host="127.0.0.1", port=PORT, print=None)
        return

    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def run_server():
        asyncio.set_event_loop(loop)
        runner = web.AppRunner(app)
        loop.run_until_complete(runner.setup())
        loop.run_until_complete(web.TCPSite(runner, "127.0.0.1", PORT).start())
        ready.set()
        loop.run_forever()
        loop.run_until_complete(runner.cleanup())

    threading.Thread(target=run_server, daemon=True).start()
    ready.wait(15)
    win = webview.create_window(APP_NAME, url, width=1180, height=820, min_size=(640, 480), text_select=True)
    win.events.closed += lambda: quit_now(chat.awake)
    webview.start()
    loop.call_soon_threadsafe(loop.stop)
    time.sleep(0.5)
    quit_now(chat.awake)


# ---------------------------------------------------------------- the page
PAGE = r"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Credit Code</title>
<script src="/static/marked.js"></script>
<script src="/static/purify.js"></script>
<style>
:root{--bg:#f8f9fb;--panel:#ffffff;--side:#eef0f4;--fg:#1a1e27;--soft:#333947;--muted:#727a8a;--line:#dde1e8;--hover:#e3e6ed;
--accent:#0f8f7c;--accent-fg:#fff;--user:#e9ecf2;--code:#eef0f4;--err:#c2412d;--ok:#5b8a3c;--amber:#c98a1b;
--sans:ui-sans-serif,-apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",sans-serif;--serif:ui-serif,"New York",Georgia,serif;--mono:ui-monospace,"SF Mono",Menlo,monospace}
@media (prefers-color-scheme:dark){:root{--bg:#1b1e24;--panel:#252932;--side:#15171c;--fg:#e9ebf0;--soft:#c8cdd8;--muted:#8d95a5;--line:#333845;--hover:#2c313c;
--accent:#2fbfa5;--accent-fg:#06231e;--user:#111318;--code:#15171c;--err:#e5745f;--ok:#8fbf6a;--amber:#e0a63c}}
*{box-sizing:border-box}html,body{height:100%;margin:0}
body{background:var(--bg);color:var(--fg);font:15px/1.6 var(--sans);display:flex;-webkit-font-smoothing:antialiased}
button{font:inherit;color:inherit;cursor:pointer}
select{font:inherit;color:inherit}
#side{width:256px;background:var(--side);border-right:1px solid var(--line);display:flex;flex-direction:column;flex-shrink:0}
#side header{padding:16px 14px 10px;display:flex;align-items:center;gap:8px}
#side h1{font:600 16px var(--serif);margin:0;flex:1;letter-spacing:-.01em}
#newBtn{margin:0 10px 8px;padding:8px 10px;border:0;background:none;border-radius:8px;text-align:left;display:flex;gap:8px;align-items:center;font-weight:500}
#newBtn:hover{background:var(--hover)}#newBtn i{width:22px;height:22px;border-radius:50%;background:var(--accent);color:var(--accent-fg);display:grid;place-items:center;font-style:normal}
#list{flex:1;overflow:auto;padding:0 8px 8px}
.grp{font-size:12px;color:var(--muted);padding:12px 10px 4px;font-weight:500}
.item{display:flex;align-items:center;border-radius:8px}
.item button.t{flex:1;min-width:0;text-align:left;border:0;background:none;padding:6px 10px;border-radius:8px;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;font-size:14px;color:var(--soft)}
.item:hover{background:var(--hover)}.item.on{background:var(--hover)}.item.on button.t{color:var(--fg);font-weight:500}
.item .x{border:0;background:none;color:var(--muted);padding:4px 8px;visibility:hidden;font-size:12px}.item:hover .x{visibility:visible}
.item .mark{width:8px;height:8px;border-radius:50%;margin-left:10px;flex-shrink:0}.item .mark+.t{padding-left:7px}
.item.working .mark{background:var(--accent);animation:pulse 1.2s ease-in-out infinite}.item.asking .mark{background:var(--amber)}.item.unread .mark{background:var(--ok)}
#side footer{padding:10px 14px 14px;border-top:1px solid var(--line);font-size:12px;color:var(--muted);display:flex;align-items:center;gap:8px}
#side footer #spend{flex:1;line-height:1.4}#spendIn{width:72px;font:inherit;color:var(--fg);background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:1px 4px}#side footer a{color:var(--muted)}
#setBtn{border:0;background:none;color:var(--muted);font-size:18px;padding:4px 6px;border-radius:6px}#setBtn:hover{background:var(--hover);color:var(--fg)}
main{flex:1;display:flex;flex-direction:column;min-width:0}
#top{display:flex;align-items:center;gap:10px;padding:12px 20px;min-height:52px}
#title{font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;color:var(--soft)}
#folder{font:12px var(--mono);color:var(--muted);background:var(--side);border:1px solid var(--line);border-radius:6px;padding:2px 8px;max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;direction:rtl}
#menu{display:none;border:1px solid var(--line);background:var(--panel);border-radius:8px;padding:4px 8px}
#feed{flex:1;overflow:auto;padding:8px 0 24px}
.wrap{max-width:760px;margin:0 auto;padding:0 24px}
.msg{margin:0 0 18px}
.hero{text-align:center;margin:18vh 0 0}.hero h2{font:400 30px var(--serif);margin:0 0 8px;letter-spacing:-.01em}.hero p{color:var(--muted);margin:0;font-size:14px}
.hero .spark{color:var(--accent);font-size:28px;display:block;margin-bottom:10px}
.ubox{display:flex;flex-direction:column;align-items:flex-end;margin:6px 0 4px}
.user{background:var(--user);padding:10px 16px;border-radius:16px;white-space:pre-wrap;max-width:85%;margin:0}
.user img{max-width:240px;max-height:170px;border-radius:8px;display:block;margin-top:8px}
.user .file{font-size:13px;margin-top:6px;color:var(--muted)}
.acts{display:flex;gap:2px;margin:4px 0 12px;align-items:center}.acts button{opacity:0;transition:opacity .15s}.ubox:hover .acts button{opacity:1}
.acts .ts{font-size:11.5px;color:var(--muted);padding:2px 8px}
.acts button{border:0;background:none;color:var(--muted);font-size:12px;padding:2px 8px;border-radius:6px}.acts button:hover{background:var(--hover);color:var(--fg)}
.bot{font-size:15.5px;line-height:1.65}
.bot p{margin:0 0 .8em}.bot p:last-child{margin-bottom:0}.bot ul,.bot ol{padding-left:1.4em;margin:.2em 0 .8em}.bot li{margin:.2em 0}
.bot h1,.bot h2,.bot h3{font-family:var(--serif);font-weight:600;line-height:1.3;margin:1em 0 .4em}.bot h1{font-size:1.4em}.bot h2{font-size:1.2em}.bot h3{font-size:1.05em}
.bot pre{background:var(--code);border:1px solid var(--line);padding:12px 14px;border-radius:10px;overflow:auto;font:13px/1.5 var(--mono)}
.bot code{font:13.5px var(--mono);background:var(--code);padding:1px 5px;border-radius:5px}.bot pre code{padding:0;background:none;font-size:13px}
.bot table{border-collapse:collapse;margin:.4em 0 .9em;font-size:14px}.bot td,.bot th{border-bottom:1px solid var(--line);padding:6px 12px 6px 0;text-align:left}.bot th{font-weight:600}
.bot a{color:var(--accent)}.bot blockquote{border-left:3px solid var(--line);margin:0 0 .8em;padding-left:12px;color:var(--soft)}
.tool{margin:0 0 4px;font:13px/1.5 var(--mono);color:var(--muted)}
.tool .ptag{font:12px var(--sans);color:var(--soft);flex-shrink:0}
.thumbs{display:flex;flex-wrap:wrap;gap:8px;margin:6px 0 8px 27px}.thumbs img{max-height:180px;max-width:min(100%,360px);border-radius:8px;border:1px solid var(--line);cursor:zoom-in;background:var(--code)}
.viewer{position:fixed;inset:0;z-index:100;background:rgba(0,0,0,.86);display:flex;flex-direction:column;align-items:center;justify-content:center;cursor:zoom-out;padding:24px}
.viewer img{max-width:100%;max-height:calc(100% - 28px);object-fit:contain;border-radius:6px;box-shadow:0 8px 40px rgba(0,0,0,.5)}.viewer .vnote{color:#ccc;font:12px var(--sans);margin-top:8px}
.tool summary{cursor:pointer;list-style:none;display:flex;gap:8px;align-items:baseline;padding:3px 8px;border-radius:6px;overflow:hidden}
.tool summary::-webkit-details-marker{display:none}.tool summary:hover{background:var(--hover);color:var(--soft)}
.tool summary .tx{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.dot{width:7px;height:7px;border-radius:50%;background:var(--muted);flex-shrink:0;transform:translateY(-1px);animation:pulse 1.2s ease-in-out infinite}
.tool.ok .dot{background:var(--ok);animation:none}.tool.bad .dot{background:var(--err);animation:none}.tool.bad summary{color:var(--err)}
@keyframes pulse{50%{opacity:.3}}
.tool pre{white-space:pre-wrap;margin:4px 0 8px 23px;padding:8px 10px;background:var(--code);border-radius:8px;font-size:12px;max-height:260px;overflow:auto;color:var(--soft)}
.tool + .bot,.think + .bot,.steps + .bot{margin-top:10px}
.steps{margin:0 0 6px;font:13px/1.5 var(--mono);color:var(--muted)}
.steps > summary{cursor:pointer;list-style:none;display:flex;gap:8px;align-items:baseline;padding:3px 8px;border-radius:6px;overflow:hidden}
.steps > summary::-webkit-details-marker{display:none}.steps > summary:hover{background:var(--hover);color:var(--soft)}
.steps > summary::after{content:"›";font-family:var(--sans);transition:transform .15s}.steps[open] > summary::after{transform:rotate(90deg)}
.steps .scount{flex-shrink:0;color:var(--soft)}.steps .slast{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;opacity:.8}
.steps.ok > summary .dot{background:var(--ok);animation:none}.steps.bad > summary .dot{background:var(--err);animation:none}
.steps .sitems{margin:2px 0 6px 10px;padding-left:8px;border-left:2px solid var(--line)}
.think{margin:0 0 6px;color:var(--muted);font-size:13.5px}
.think summary{cursor:pointer;list-style:none;display:inline-flex;gap:6px;align-items:center;padding:3px 8px;border-radius:6px;font-style:italic}
.think summary::-webkit-details-marker{display:none}.think summary:hover{background:var(--hover)}
.think summary::after{content:"›";font-style:normal;transition:transform .15s}.think[open] summary::after{transform:rotate(90deg)}
.think div{white-space:pre-wrap;margin:4px 0 8px 8px;padding-left:12px;border-left:2px solid var(--line);max-height:320px;overflow:auto;line-height:1.55}
.note{color:var(--muted);font-size:13px;text-align:center}
.chk{display:flex!important;align-items:center;gap:8px;font-weight:400!important;margin-top:8px!important}.chk input{width:auto!important;margin:0}
#awakeChip{font-size:12px;color:var(--amber)}
.note.compact{display:flex;align-items:center;gap:10px}.note.compact::before,.note.compact::after{content:"";flex:1;border-top:1px dashed var(--line)}
.err{color:var(--err);font-size:14px;background:color-mix(in srgb,var(--err) 9%,transparent);border-radius:10px;padding:10px 14px}
.cost{color:var(--muted);font-size:12px;display:flex;gap:6px;align-items:center;margin:-6px 0 22px}
.regen{border:0;background:none;color:var(--muted);border-radius:6px;padding:2px 8px;font-size:12px}.regen:hover{background:var(--hover);color:var(--fg)}
.typing{display:flex;align-items:center;gap:10px;color:var(--muted);font-size:13px}
.spark-spin{color:var(--accent);font-size:17px;display:inline-block;animation:spin 2.4s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}
.perm{border:1px solid var(--line);border-radius:14px;padding:14px 16px;background:var(--panel);box-shadow:0 1px 3px rgba(0,0,0,.06)}
.perm .q{font-weight:600;margin-bottom:8px}
.perm pre{white-space:pre-wrap;background:var(--code);padding:10px 12px;border-radius:8px;font:12.5px var(--mono);max-height:200px;overflow:auto;margin:0 0 12px}
.perm .row{display:flex;gap:8px;flex-wrap:wrap}
.btn{border:1px solid var(--line);background:var(--panel);border-radius:8px;padding:6px 14px;font-size:14px}.btn:hover{background:var(--hover)}
.btn.main{background:var(--fg);color:var(--bg);border-color:var(--fg)}.btn.main:hover{opacity:.9}
#composer{padding:6px 0 18px}
#box{background:var(--panel);border:1px solid var(--line);border-radius:18px;padding:12px 12px 8px 16px;box-shadow:0 2px 12px rgba(0,0,0,.05)}
#box:focus-within{border-color:color-mix(in srgb,var(--muted) 60%,var(--line))}
#input{width:100%;border:0;outline:0;resize:none;background:none;color:var(--fg);font:15px/1.5 var(--sans);max-height:40vh;min-height:26px;display:block}
#input::placeholder{color:var(--muted)}
#bar{display:flex;align-items:center;gap:4px;margin-top:8px}
#bar .sp{flex:1}
.pill{border:0;background:none;border-radius:8px;padding:4px 8px;color:var(--muted);font-size:13px;appearance:none;-webkit-appearance:none;cursor:pointer;max-width:200px}
.pill:hover{background-color:var(--hover);color:var(--fg)}
select.pill{padding-right:20px;background-image:linear-gradient(45deg,transparent 50%,currentColor 50%),linear-gradient(135deg,currentColor 50%,transparent 50%);background-position:calc(100% - 10px) 52%,calc(100% - 6px) 52%;background-size:4px 4px;background-repeat:no-repeat}
select.pill.warn{color:var(--err)}
#attach{font-size:18px;padding:0 9px;line-height:1.4}
#send{width:32px;height:32px;border:0;border-radius:10px;background:var(--accent);color:var(--accent-fg);display:grid;place-items:center;font-size:17px;line-height:1;margin-left:4px}
#send.stop{background:var(--fg);color:var(--bg);font-size:12px}
#ctx{display:flex;align-items:center;gap:5px;font-size:12px;color:var(--muted);padding:0 6px}#ctx:empty{display:none}
#ctx svg{transform:rotate(-90deg)}#ctx.mid{color:var(--amber)}#ctx.hi{color:var(--err)}
#chips{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px}#chips:empty{display:none}
.chip{display:flex;align-items:center;gap:6px;background:var(--side);border:1px solid var(--line);border-radius:10px;padding:4px 6px;font-size:13px;max-width:260px}
.chip img{width:40px;height:40px;object-fit:cover;border-radius:6px}.chip span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.chip button{border:0;background:none;color:var(--muted);padding:0 4px}
#cmds{position:absolute;bottom:100%;left:24px;right:24px;margin-bottom:8px;background:var(--panel);border:1px solid var(--line);border-radius:12px;max-height:300px;overflow:auto;box-shadow:0 8px 30px rgba(0,0,0,.15);display:none;padding:4px}
#cmds.on{display:block}
#cmds div{padding:6px 10px;cursor:pointer;font-size:13px;display:flex;gap:12px;border-radius:8px}#cmds div.sel,#cmds div:hover{background:var(--hover)}
#cmds b{white-space:nowrap;font:500 13px var(--mono);max-width:55%;overflow:hidden;text-overflow:ellipsis;flex-shrink:0}#cmds span{color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#composer .wrap{position:relative}
#toBottom{position:absolute;bottom:100%;left:50%;transform:translateX(-50%);margin-bottom:10px;width:34px;height:34px;border-radius:50%;border:1px solid var(--line);background:var(--panel);color:var(--soft);display:grid;place-items:center;font-size:17px;line-height:1;box-shadow:0 2px 10px rgba(0,0,0,.12);z-index:5}
.rewind{border:1px solid var(--line);border-radius:14px;padding:12px 14px;background:var(--panel);margin:8px 0 12px;font-size:14px;color:var(--soft);width:100%}
.rewind .q{font-weight:600;color:var(--fg);margin-bottom:4px}.rewind .row{display:flex;gap:8px;justify-content:flex-end;margin-top:10px}
#quoteBtn{position:fixed;z-index:50;border:1px solid var(--line);background:var(--panel);color:var(--fg);border-radius:8px;padding:4px 10px;font-size:13px;box-shadow:0 4px 14px rgba(0,0,0,.18)}
#quoteBtn:hover{background:var(--hover)}#quoteBtn[hidden]{display:none}
#toBottom:hover{background:var(--hover);color:var(--fg)}#toBottom[hidden]{display:none}
#foot{font-size:11.5px;color:var(--muted);text-align:center;margin-top:8px}
.editbox{width:100%}.editbox textarea{width:100%;min-height:90px;border:1px solid var(--line);border-radius:14px;padding:12px 14px;font:inherit;background:var(--panel);color:var(--fg);resize:vertical;outline:0}
.editbox .row{display:flex;gap:8px;justify-content:flex-end;margin:8px 0 12px}
body.drag::after{content:"Drop files to attach";position:fixed;inset:12px;border:2px dashed var(--accent);border-radius:18px;display:flex;align-items:center;justify-content:center;font:400 24px var(--serif);background:color-mix(in srgb,var(--bg) 88%,transparent);pointer-events:none}
dialog{border:1px solid var(--line);border-radius:16px;background:var(--panel);color:var(--fg);max-width:520px;width:92vw;padding:22px 24px}
dialog::backdrop{background:rgba(0,0,0,.35)}
dialog h3{font:600 19px var(--serif);margin:0 0 6px}
dialog label{display:block;margin:16px 0 6px;font-weight:500;font-size:14px}
dialog input[type=text],dialog input[type=password],dialog select{width:100%;padding:9px 12px;border:1px solid var(--line);border-radius:10px;background:var(--bg);color:var(--fg);font:inherit;outline:0}
dialog small{color:var(--muted);font-size:12.5px;display:block;margin-top:4px}
#agentsBtn{display:flex;align-items:center;gap:6px;flex-shrink:0}#agentsBtn b{font-weight:600;color:var(--accent)}#agentsBtn .spark-spin{font-size:13px}
#agents{width:340px;flex-shrink:0;background:var(--side);border-left:1px solid var(--line);display:none;flex-direction:column;min-height:0}
body.agents-open #agents{display:flex}
#agents header{display:flex;align-items:center;padding:14px 14px 8px}#agents h2{font:600 15px var(--serif);margin:0;flex:1}
#agentsClear{border:0;background:none;color:var(--muted);border-radius:6px;padding:2px 8px;font-size:12px;margin-right:2px}#agentsClear:hover{background:var(--hover);color:var(--fg)}#agentsClear[hidden]{display:none}
.ahide{border:0;background:none;color:var(--muted);border-radius:6px;font-size:12px;padding:1px 6px;margin-left:2px;opacity:0}.acard:hover .ahide{opacity:1}.ahide:hover{background:var(--hover);color:var(--fg)}
.adone{font-size:12px;color:var(--muted);margin-bottom:4px}
#agentsClose{border:0;background:none;color:var(--muted);border-radius:6px;padding:2px 8px}#agentsClose:hover{background:var(--hover);color:var(--fg)}
#anew{margin:0 12px 10px;background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:8px 10px}
#anew.need{animation:need .6s}@keyframes need{0%,100%{border-color:var(--line)}30%,70%{border-color:var(--accent)}}
#anew textarea{width:100%;border:0;background:none;resize:vertical;font:inherit;font-size:14px;color:var(--fg);outline:none;min-height:40px}
#anew .row{display:flex;align-items:center;gap:6px;flex-wrap:wrap}.abranch{font-size:12px;color:var(--muted);display:flex;align-items:center;gap:4px;cursor:pointer}#anew .sp{flex:1}#anew .btn{padding:4px 12px;font-size:13px}
#ascroll{flex:1;min-height:0;overflow:auto;padding:0 12px 16px}
.aempty{color:var(--muted);font-size:13px;margin:8px 4px}
.acard{background:var(--panel);border:1px solid var(--line);border-radius:12px;margin:0 0 8px;overflow:hidden}
.acard.flash{box-shadow:0 0 0 2px var(--accent)}
.ahead{display:flex;align-items:center;gap:8px;padding:9px 12px 2px;cursor:pointer}
.ahead .aname{flex:1;font-weight:500;font-size:14px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.atype{font:11px var(--mono);color:var(--muted);background:var(--side);border-radius:5px;padding:1px 6px;flex-shrink:0}
.ameta{font-size:12px;color:var(--muted);padding:0 12px 9px 27px;cursor:pointer;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.acard.ok .ahead .dot{background:var(--ok);animation:none}.acard.bad .ahead .dot{background:var(--err);animation:none}.acard.stopped .ahead .dot{background:var(--muted);animation:none}
.abody{display:none;border-top:1px solid var(--line);padding:8px 10px 10px;font-size:13px}.acard.open .abody{display:block}
.asteplist>summary{cursor:pointer;font-size:12px;color:var(--muted);margin:0 0 4px}.asteps{max-height:260px;overflow:auto}
.abody .tool pre{max-height:120px;overflow:auto}.abody .tool{font-size:12px}.abody .tool summary{padding:2px 4px}.abody .tool pre{margin-left:19px}
.abody .atext{color:var(--soft);margin:4px 4px 6px;white-space:pre-wrap;font-size:13px}
.aprompt{margin:0 0 6px;color:var(--muted)}.aprompt summary{cursor:pointer;font-size:12px}.aprompt div{white-space:pre-wrap;margin:4px 0 6px;padding:6px 8px;background:var(--code);border-radius:8px;max-height:200px;overflow:auto;color:var(--soft)}
.aresult{border-top:1px dashed var(--line);margin-top:6px;padding-top:8px;font-size:13.5px}
.astop{border:1px solid var(--line);background:none;border-radius:6px;font-size:12px;padding:1px 8px;color:var(--muted);margin-left:4px}.astop:hover{color:var(--err);border-color:var(--err)}
@media (max-width:1100px){body.agents-open #agents{position:fixed;right:0;top:0;bottom:0;z-index:5;box-shadow:-8px 0 24px rgba(0,0,0,.12)}}
@media (max-width:760px){#side{display:none}#menu{display:block}.user{max-width:100%}}
.ic{display:block;flex-shrink:0}
.logo{color:var(--accent)}.ver{font:11px var(--mono);color:var(--muted)}
.hero .spark .ic,.spark-spin .ic{margin:0 auto}
.spark-spin{display:inline-grid!important;place-items:center;line-height:0}.spark-spin[hidden]{display:none!important}
.user .file{display:flex;align-items:center;gap:5px}
#side footer{flex-wrap:wrap}#side footer #spend{min-width:0}
#awakeChip{order:-1;flex-basis:100%;justify-content:center;display:flex;align-items:center;gap:4px;border:1px solid color-mix(in srgb,var(--amber) 45%,transparent);border-radius:999px;padding:2px 8px;font-size:11px}#awakeChip[hidden]{display:none}
#setBtn,#attach,#agentsClose,.item .x,.chip button,.ahide{display:grid;place-items:center}
#attach{width:30px;height:30px;padding:0;flex-shrink:0}
#send{flex-shrink:0}
#bar .pill{min-width:0;text-overflow:ellipsis}
#ctx{flex-shrink:0}
#anew .row{margin-top:6px}
#anew select.pill{flex:1;min-width:0;max-width:none;border:1px solid var(--line)}
#anew #atype{flex:0 1 160px}
button#folder{cursor:pointer;flex-shrink:1;min-width:0}button#folder:hover{color:var(--fg);background:var(--hover)}
#cfg{position:absolute;bottom:100%;left:24px;right:24px;margin-bottom:8px;background:var(--panel);border:1px solid var(--line);border-radius:12px;max-height:min(420px,65vh);overflow:auto;box-shadow:0 8px 30px rgba(0,0,0,.2);padding:4px;z-index:20;outline:0}
#cfg[hidden]{display:none}
#cfg .mh{display:flex;justify-content:space-between;gap:12px;padding:6px 10px;font-size:12px;color:var(--muted)}#cfg .mh b{color:var(--fg);font-size:13px}
#cfg button{display:flex;align-items:center;gap:10px;width:100%;border:0;background:none;border-radius:8px;padding:7px 10px;font-size:13.5px;text-align:left}
#cfg button.sel{background:var(--hover)}#cfg .n{width:14px;color:var(--muted);font:12px var(--mono);flex-shrink:0}
#cfg .l{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#cfg .v{color:var(--muted);max-width:60%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}#cfg .on{color:var(--accent);width:14px;flex-shrink:0}
#search{margin:0 10px 4px;padding:5px 10px;border:1px solid var(--line);border-radius:8px;background:var(--panel);color:var(--fg);font:13px var(--sans);outline:0}
#search:focus{border-color:var(--accent)}
.tool .stat{font:12px var(--mono);flex-shrink:0}.stat i{font-style:normal;color:var(--ok)}.stat b{font-weight:400;color:var(--err);margin-left:6px}
.diff{margin:4px 0 8px 23px;padding:6px 0;background:var(--code);border-radius:8px;font:12px/1.5 var(--mono);max-height:320px;overflow:auto}
.diff div{white-space:pre;padding:0 10px;min-width:max-content;color:var(--soft)}
.diff .add{background:color-mix(in srgb,var(--ok) 18%,transparent)}.diff .del{background:color-mix(in srgb,var(--err) 18%,transparent)}.diff .gap{color:var(--muted)}
#todos{background:var(--side);border:1px solid var(--line);border-radius:12px;margin-bottom:8px;padding:6px 12px;font-size:13px}#todos[hidden]{display:none}
#todos summary{cursor:pointer;color:var(--muted)}#todos ul{list-style:none;margin:4px 0 2px;padding:0;max-height:160px;overflow:auto}
#todos li{display:flex;gap:8px;align-items:baseline;padding:1px 0}#todos li::before{content:"";width:8px;height:8px;border:1.5px solid var(--muted);border-radius:50%;flex-shrink:0}
#todos li.in_progress{color:var(--fg);font-weight:500}#todos li.in_progress::before{border-color:var(--accent);background:var(--accent)}
#todos li.completed{color:var(--muted);text-decoration:line-through}#todos li.completed::before{border-color:var(--ok);background:var(--ok)}
.perm .plan{max-height:46vh;overflow:auto;margin-bottom:12px}.perm textarea{width:100%;margin-bottom:10px;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--fg);font:14px var(--sans);resize:vertical;outline:0}
.meter{height:5px;border-radius:99px;background:var(--line);margin:3px 0;overflow:hidden}.meter i{display:block;height:100%;background:var(--accent)}.meter.mid i{background:var(--amber)}.meter.hi i{background:var(--err)}
#side footer #spend.metered{white-space:normal}
#shells{margin-bottom:6px;font-size:13px}#shells[hidden]{display:none}
#shells>summary{cursor:pointer;color:var(--muted);font-size:12px;margin:0 4px 6px}
.sh{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:8px 10px 8px 12px;margin:0 0 8px}
.sh .shrow,.sh .shfoot{display:flex;align-items:center;gap:8px}.sh code{flex:1;min-width:0;font:12px var(--mono);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sh .shfoot{margin:4px 0 0 15px;gap:6px}.sh .shs{flex:1;color:var(--muted);font-size:12px}.sh .shfoot button[hidden]{display:none}
.sh button.shgone{border:0;background:none;color:var(--muted);display:grid;place-items:center;padding:1px 4px}.sh button.shgone[hidden]{display:none}.sh.completed .dot{background:var(--ok);animation:none}.sh.failed .dot{background:var(--err);animation:none}.sh.stopped .dot{animation:none}
.sh button,.bgbtn{border:1px solid var(--line);background:var(--panel);border-radius:6px;font:12px var(--sans);padding:2px 9px;color:var(--soft)}.sh button:hover,.bgbtn:hover{background:var(--hover);color:var(--fg)}
.sh pre{margin:8px 0 0;padding:8px 10px;background:var(--code);border-radius:8px;font:12px/1.5 var(--mono);max-height:200px;overflow:auto;white-space:pre-wrap}
.bgbtn{margin:4px 0 8px 23px}
#queue:empty{display:none}#queue{margin-bottom:8px;max-height:156px;overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:5px 8px 5px 16px}
.qm{display:flex;align-items:center;gap:8px;font-size:13.5px;min-height:34px}
.qm b{font-weight:500;flex-shrink:0}.qm.more b{visibility:hidden}.qm span{flex:1;min-width:0;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;color:var(--muted)}
.qm button{border:0;background:none;color:var(--muted);display:grid;place-items:center;width:30px;height:30px;border-radius:8px;flex-shrink:0;padding:0}.qm button:hover{background:var(--hover);color:var(--fg)}
#agentsShow{border:0;background:none;color:var(--muted);border-radius:6px;padding:2px 8px;font-size:12px}#agentsShow:hover{background:var(--hover);color:var(--fg)}#agentsShow[hidden]{display:none}
</style></head>
<body>
<nav id="side">
  <header><svg class="ic logo" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9.5"/><path d="M8 9l3 3-3 3M13 15h4"/></svg><h1>Credit Code</h1><span class="ver" title="Version">v{{VERSION}}</span></header>
  <button id="newBtn"><i><svg class="ic" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg></i> New chat</button>
  <input id="search" type="search" placeholder="Search chats" aria-label="Search chats" autocomplete="off">
  <div id="list"></div>
  <footer><div id="spend"></div><span id="awakeChip" hidden title="Keeping the Mac awake"><svg class="ic" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5L19 19M19 5l-1.5 1.5M6.5 17.5L5 19"/></svg>Keeping the Mac awake</span><button id="setBtn" title="Settings" aria-label="Settings"><svg class="ic" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/></svg></button></footer>
</nav>
<main>
  <div id="top"><select id="menu"></select><div id="title"></div><button id="folder" title="Project folder: click to change"></button><button id="agentsBtn" class="pill" title="Agents: Claude's helpers, each working on a part of the task"><span class="spark-spin" hidden><svg class="ic" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3a9 9 0 1 1-9 9"/></svg></span>Agents<b id="agentsN"></b></button></div>
  <div id="feed"><div class="wrap" id="msgs"></div></div>
  <div id="composer"><div class="wrap">
    <div id="cmds"></div>
    <div id="cfg" tabindex="-1" role="menu" hidden></div>
    <button id="toBottom" hidden title="Scroll to the latest"><svg class="ic" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 5v14M6 13l6 6 6-6"/></svg></button>
    <div id="queue"></div>
    <details id="todos" hidden open><summary></summary><ul></ul></details>
    <div id="box">
      <div id="chips"></div>
      <textarea id="input" rows="1" placeholder="How can I help?"></textarea>
      <div id="bar">
        <button id="attach" class="pill" title="Attach files: or drag them in, or paste a screenshot"><svg class="ic" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg></button><input type="file" id="file" multiple hidden>
        <select id="model" class="pill" title="Model"></select>
        <select id="effort" class="pill" title="Effort: how hard it thinks (higher is slower and costs more)"></select>
        <select id="mode" class="pill" title="Approvals: file edits and read-only commands never ask"></select>
        <span class="sp"></span><span id="ctx"></span>
        <button id="send" title="Send (Enter)" aria-label="Send"><svg class="ic" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 19V5M6 11l6-6 6 6"/></svg></button>
      </div>
    </div>
    <div id="foot">Enter to send · ⌘Enter to send when Claude finishes · Shift+Enter for a new line · / for commands</div>
  </div></div>
</main>
<aside id="agents">
  <header><h2>Agents</h2><button id="agentsShow" hidden title="Put cleared agents back on this list">Show cleared</button><button id="agentsClear" hidden title="Take finished agents off this list">Clear finished</button><button id="agentsClose" title="Close"><svg class="ic" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button></header>
  <div id="anew">
    <textarea id="atask" rows="2" placeholder="Give an agent a task…"></textarea>
    <div class="row"><select id="amodel" class="pill" title="The agent's model"><option value="">Chat's model</option><option value="opus">Opus</option><option value="sonnet">Sonnet</option><option value="haiku">Haiku</option></select><select id="aeffort" class="pill" title="The agent's effort"><option value="">Chat's effort</option><option value="low">Low effort</option><option value="medium">Medium effort</option><option value="high">High effort</option><option value="xhigh">Extra high effort</option><option value="max">Max effort</option></select></div>
    <div class="row"><select id="atype" class="pill" title="Kind of agent"></select><label class="abranch" title="The agent works on its own copy of the repo, on its own branch; Claude merges it back when it's done"><input type="checkbox" id="abranch"> Own branch</label><span class="sp"></span><button id="astart" class="btn main">Start agent</button></div>
  </div>
  <div id="ascroll">
    <details id="shells" hidden open><summary></summary><div></div></details>
    <div id="alist"><p class="aempty">When Claude splits work among agents, each shows up here as it runs. You can also start one yourself.</p></div>
  </div>
</aside>
<dialog id="settings"><form method="dialog" id="setForm">
  <h3 style="margin-top:0">Settings</h3>
  <small>Credit Code {{VERSION}}</small>
  <label for="key">API key</label>
  <input type="password" id="key" placeholder="sk-ant-…" autocomplete="off">
  <small id="keyHint"></small><br>
  <small>From platform.claude.com → API keys, in the organization that got the monthly credits. Kept only on this Mac.</small>
  <label for="admin">Admin key (optional)</label>
  <input type="password" id="admin" placeholder="sk-ant-admin…" autocomplete="off">
  <small id="adminHint"></small><br>
  <small>For the exact monthly cost, as the Console shows it. Console → Settings → Admin keys. It can only read and manage the organization, not chat. Type - to remove it.</small>
  <label for="steps">Claude's steps</label>
  <select id="steps"><option value="collapse">Fold them into one line per stretch of work</option><option value="show">Show every step</option></select>
  <div id="awakeBox">
  <label for="awake">Sleep</label>
  <select id="awake"></select>
  <label class="chk"><input type="checkbox" id="awakeLid"> Even with the lid closed</label>
  <small id="awakeHint">The lid option asks for your Mac's password once. With the lid closed the Mac runs warm: keep it out of a bag, and plugged in.</small>
  </div>
  <label for="dir">Project folder</label>
  <input type="text" id="dir">
  <small id="dirHint"></small>
  <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:18px">
    <button class="btn" value="cancel">Cancel</button><button class="btn main" id="saveSet" value="save">Save</button>
  </div>
</form></dialog>
<script>
const $ = (s) => document.querySelector(s);
const ICON = {now: '<svg class="ic" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 5v5a4 4 0 0 1-4 4H5M10 9l-5 5 5 5"/></svg>', pen: '<svg class="ic" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L8 18l-4 1 1-4z"/></svg>', x: '<svg class="ic" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>', up: '<svg class="ic" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 19V5M6 11l6-6 6 6"/></svg>', stop: '<svg class="ic" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="7" y="7" width="10" height="10" rx="2" fill="currentColor" stroke="none"/></svg>', file: '<svg class="ic" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/></svg>', mark: '<svg class="ic" width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9.5"/><path d="M8 9l3 3-3 3M13 15h4"/></svg>', spin: '<svg class="ic" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3a9 9 0 1 1-9 9"/></svg>'};
const msgs = $("#msgs"), feed = $("#feed"), input = $("#input"), sendBtn = $("#send");
let userCount = 0, liveThink = null, thinkText = "", commands = [], cmdSel = 0;
function showCtx(c) {
  const el = $("#ctx"); if (!c) { el.innerHTML = ""; return; }
  el.className = c.pct >= 85 ? "hi" : c.pct >= 65 ? "mid" : "";
  const r = 6, C = 2 * Math.PI * r, f = Math.min(100, c.pct) / 100;
  el.innerHTML = "<svg width='16' height='16' viewBox='0 0 16 16'><circle cx='8' cy='8' r='" + r + "' fill='none' stroke='var(--line)' stroke-width='2.2'/><circle cx='8' cy='8' r='" + r + "' fill='none' stroke='currentColor' stroke-width='2.2' stroke-dasharray='" + (C * f) + " " + C + "' stroke-linecap='round'/></svg>" + c.pct + "%";
  el.title = "Context used: " + (c.total || 0).toLocaleString() + " of " + (c.max || 0).toLocaleString() + " tokens" + (c.auto ? " · condenses itself when full (or type /compact)" : "");
}
async function loadCommands() { try { commands = await (await fetch("/api/commands")).json(); } catch { commands = []; } cmdMenu(); }
function cmdMatches() {
  const v = input.value; if (!v.startsWith("/") || /\s/.test(v)) return [];
  const q = v.slice(1).toLowerCase();
  return LOCAL_COMMANDS.concat(commands.filter((c) => !isLocal(c.name))).filter((c) => c.name.toLowerCase().includes(q)).sort((a, b) => (b.name.toLowerCase().startsWith(q)) - (a.name.toLowerCase().startsWith(q))).slice(0, 40);
}
function cmdMenu() {
  const box = $("#cmds"), list = cmdMatches(); box.innerHTML = "";
  if (!list.length) { box.classList.remove("on"); return; }
  cmdSel = Math.min(cmdSel, list.length - 1);
  list.forEach((c, k) => { const r = document.createElement("div"); if (k === cmdSel) r.className = "sel";
    r.innerHTML = "<b>/" + escapeHtml(c.name) + (c.hint ? " " + escapeHtml(c.hint) : "") + "</b><span>" + escapeHtml(c.desc) + "</span>";
    r.onmousedown = (e) => { e.preventDefault(); pickCmd(c); }; box.appendChild(r); });
  box.classList.add("on"); box.querySelector(".sel")?.scrollIntoView({ block: "nearest" });
}
function pickCmd(c) { if (isLocal(c.name)) return menuCommand("/" + c.name); input.value = "/" + c.name + " "; $("#cmds").classList.remove("on"); input.focus(); grow(); }
function editMsg(box) {
  if (busy) return;
  const [t, files] = splitAttach(box.dataset.text);
  const old = box.innerHTML; box.innerHTML = "";
  const ed = div("editbox"); const ta = document.createElement("textarea"); ta.value = t; ed.appendChild(ta);
  const row = div("row"); const c = document.createElement("button"); c.className = "btn"; c.textContent = "Cancel"; c.onclick = () => { box.innerHTML = old; rewire(box); };
  const sv = document.createElement("button"); sv.className = "btn main"; sv.textContent = "Send";
  sv.onclick = () => { const text = ta.value.trim(); if (!text) return; ws.send(JSON.stringify({ type: "edit", index: +box.dataset.idx, text: files.length ? text + ATTACH + files.map((f) => "- " + f).join("\n") : text })); };
  ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); sv.click(); } if (e.key === "Escape") c.click(); });
  row.append(c, sv); ed.appendChild(row); box.appendChild(ed); ta.focus();
  box.querySelector(".editbox").scrollIntoView({ block: "nearest" });
}
function rewire(box) { const b = box.querySelectorAll(".acts button"); const [t] = splitAttach(box.dataset.text); b[0].onclick = () => navigator.clipboard?.writeText(t); b[1].onclick = () => editMsg(box); b[2].onclick = () => rewindMsg(box); }
function fmtTs(s) {  // "4:10 PM" today, "Mon 4:10 PM" this week, "Nov 29, 4:10 PM" before
  const d = new Date(s); if (isNaN(d)) return ""; const now = new Date(); const t = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (d.toDateString() === now.toDateString()) return t;
  if (now - d < 6 * 864e5) return d.toLocaleDateString([], { weekday: "short" }) + " " + t;
  return d.toLocaleDateString([], { month: "short", day: "numeric", ...(d.getFullYear() !== now.getFullYear() ? { year: "numeric" } : {}) }) + ", " + t;
}
let rewoundText = null;
function rewindMsg(box) {
  if (busy || box.querySelector(".rewind")) return;
  const r = div("rewind", "<div class='q'>Rewind to here?</div><div>This message and everything after it leave the chat. The message goes back in the box, to change or send again.</div>" +
    "<label class='chk'><input type='checkbox'> Also undo Claude's file changes since then</label><div class='row'><button class='btn'>Cancel</button><button class='btn main'>Rewind</button></div>");
  const [cancel, go] = r.querySelectorAll("button");
  cancel.onclick = () => r.remove();
  go.onclick = () => { rewoundText = box.dataset.text; ws.send(JSON.stringify({ type: "rewind", index: +box.dataset.idx, files: r.querySelector("input").checked })); r.innerHTML = "<div>Rewinding…</div>"; };
  box.appendChild(r); r.scrollIntoView({ block: "nearest" });
}
// Select text in the chat to reply to it: a "Reply" button by the selection puts it in the box as a quote.
const quoteBtn = document.createElement("button"); quoteBtn.id = "quoteBtn"; quoteBtn.textContent = "❝ Reply"; quoteBtn.hidden = true; document.body.appendChild(quoteBtn);
function selectedQuote() {
  const s = getSelection(); if (!s || s.isCollapsed || !s.rangeCount) return null;
  const r = s.getRangeAt(0); const n = r.commonAncestorContainer; const el = n.nodeType === 1 ? n : n.parentElement;
  if (!el || !msgs.contains(el) || el.closest(".editbox, .rewind")) return null;
  const t = s.toString().trim(); return t ? { t, rect: r.getBoundingClientRect() } : null;
}
document.addEventListener("mouseup", () => setTimeout(() => {
  const q = selectedQuote(); if (!q) { quoteBtn.hidden = true; return; }
  quoteBtn.hidden = false; quoteBtn.style.left = Math.max(8, Math.min(innerWidth - 100, q.rect.left + q.rect.width / 2 - 40)) + "px";
  quoteBtn.style.top = Math.max(8, q.rect.top - 40) + "px";
}, 0));
feed.addEventListener("scroll", () => { quoteBtn.hidden = true; }, { passive: true });
quoteBtn.onmousedown = (e) => e.preventDefault();  // (keeps the selection)
quoteBtn.onclick = () => {
  const q = selectedQuote(); quoteBtn.hidden = true; if (!q) return;
  const quote = q.t.split("\n").map((l) => "> " + l).join("\n") + "\n\n";
  input.value = (input.value.trim() ? input.value.replace(/\s*$/, "\n\n") : "") + quote; getSelection().removeAllRanges();
  input.focus(); input.setSelectionRange(input.value.length, input.value.length); grow();
};
let st = {}, ws, busy = false, live = null, liveText = "", current = null, tools = {};
const md = (t) => (window.marked && window.DOMPurify) ? DOMPurify.sanitize(marked.parse(t)) : t.replace(/[&<>]/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;"}[c])).replace(/\n/g, "<br>");
const atBottom = () => feed.scrollHeight - feed.scrollTop - feed.clientHeight < 120;
const toBottom = document.getElementById("toBottom");
function showToBottom() { toBottom.hidden = atBottom(); }
feed.addEventListener("scroll", showToBottom, {passive: true});
new ResizeObserver(showToBottom).observe(msgs);
toBottom.onclick = () => feed.scrollTo({top: feed.scrollHeight, behavior: "smooth"});
let stepGroup = null;
function isStep(el) { return el.classList.contains("tool") || el.classList.contains("think"); }
// A picture full-window: click or Escape closes it; the arrows go through the chat's pictures.
function viewImage(u) {
  const all = [...document.querySelectorAll("#msgs .thumbs img, #agents .thumbs img")].map((i) => i.getAttribute("src")).filter((x, i, a) => a.indexOf(x) === i);
  let k = Math.max(0, all.indexOf(u));
  const v = div("viewer"); v.innerHTML = "<img><span class='vnote'></span>"; document.body.appendChild(v);
  const show = () => { v.querySelector("img").src = all[k]; v.querySelector(".vnote").textContent = all.length > 1 ? (k + 1) + " of " + all.length + " · ← → · Esc closes" : "Esc or click closes"; };
  const key = (e) => { if (e.key === "Escape") close(); else if (e.key === "ArrowRight" && k < all.length - 1) { k++; show(); } else if (e.key === "ArrowLeft" && k > 0) { k--; show(); } };
  const close = () => { v.remove(); removeEventListener("keydown", key, true); };
  v.onclick = close; addEventListener("keydown", key, true); show();
}
function refreshGroup(g) {
  if (!g) return; const items = g.querySelector(".sitems"), tl = items.querySelectorAll(":scope > .tool"), n = tl.length;
  const running = items.querySelector(":scope > .tool:not(.ok):not(.bad)"), bad = items.querySelectorAll(":scope > .tool.bad").length;
  const last = tl[tl.length - 1], tx = last ? last.querySelector(".tx").textContent : "Thinking";
  const lastBad = !!(last && last.classList.contains("bad"));  // (a failed step along the way is normal: a search that finds nothing)
  g.classList.toggle("ok", !running && !lastBad); g.classList.toggle("bad", !running && lastBad);
  const pics = items.querySelectorAll(":scope > .tool.pic .thumbs img").length;
  g.querySelector(".scount").textContent = n ? n + (n === 1 ? " step" : " steps") + (bad ? " · " + bad + " failed" : "") + (pics ? " · " + pics + (pics === 1 ? " picture" : " pictures") : "") : "Thinking";
  g.querySelector(".slast").textContent = n ? tx : "";
}
function add(el) {
  if (st.steps !== "show" && isStep(el)) {
    if (!stepGroup || !stepGroup.isConnected) {
      // (a thought on its own is its own line: folding it would say "Thinking" twice. Another step folds the two.)
      const t = $("#typing"), prev = t ? t.previousElementSibling : msgs.lastElementChild;
      const lone = prev?.classList.contains("think") ? prev : null;
      if (!lone && el.classList.contains("think")) { el.open = false; return addRaw(el); }
      stepGroup = document.createElement("details"); stepGroup.className = "steps";
      stepGroup.innerHTML = "<summary><span class='dot'></span><span class='scount'></span><span class='slast'></span></summary><div class='sitems'></div>";
      if (lone) { msgs.insertBefore(stepGroup, lone); stepGroup.querySelector(".sitems").appendChild(lone); } else addRaw(stepGroup);
    }
    stepGroup.querySelector(".sitems").appendChild(el); refreshGroup(stepGroup); if (atBottom()) feed.scrollTop = feed.scrollHeight; return el;
  }
  if (!el.classList.contains("typing")) stepGroup = null;
  return addRaw(el);
}
function addRaw(el) { if (!el.classList.contains("hero")) msgs.querySelector(".hero")?.remove(); const stick = atBottom(); const t = document.getElementById("typing"); t ? msgs.insertBefore(el, t) : msgs.appendChild(el); if (stick) feed.scrollTop = feed.scrollHeight; return el; }
function div(cls, html) { const d = document.createElement("div"); d.className = cls; if (html != null) d.innerHTML = html; return d; }
function endLive() { if (live && !liveText) live.remove(); live = null; liveText = ""; }

// -- agents, and commands running in the background
let agents = {}, shells = {};
const alist = $("#alist");
function agentsCount() {
  const all = [...Object.values(agents), ...Object.values(shells)], run = all.filter((a) => a.status === "running").length;
  $("#agentsN").textContent = all.length ? (run ? run + " running" : all.length) : "";
  $("#agentsBtn .spark-spin").hidden = !run;
  $("#agentsClear").hidden = !all.some((a) => a.status !== "running");
}
// Finished agents and commands taken off the list stay off it (kept in the app's settings), in this chat and when it's reopened.
async function hideAgents(ids) {
  if (!ids.length) return;
  for (const id of ids) { agents[id]?.el.remove(); delete agents[id]; shells[id]?.el.remove(); delete shells[id]; }
  if (!Object.keys(agents).length) clearAgents(); shellCount();
  await saveCfg({ hide_agents: ids });
  agentsHidden();
}
$("#agentsClear").onclick = () => hideAgents([...Object.entries(agents), ...Object.entries(shells)].filter(([, a]) => a.status !== "running").map(([id]) => id));
function showAgents(on) { document.body.classList.toggle("agents-open", on); try { localStorage.setItem("agentsOpen", on ? "1" : ""); } catch (e) {} }
function agentMeta(a) {
  const secs = Math.round(((a.end || Date.now()) - a.start) / 1000), t = secs < 60 ? secs + "s" : secs < 3600 ? Math.floor(secs / 60) + "m " + (secs % 60) + "s" : Math.floor(secs / 3600) + "h " + Math.floor(secs % 3600 / 60) + "m";
  const showT = !a.hist || (a.startTs && a.end);
  const n = a.tools ? a.tools + (a.tools === 1 ? " step" : " steps") : "";
  const sl = a.el.querySelector(".asteplist"); sl.hidden = !a.tools && !sl.querySelector(".atext"); sl.querySelector("summary").textContent = (n || "Notes") + (a.status === "running" ? " so far" : "");
  const st = { running: "Working", completed: "Done", failed: "Failed", stopped: "Stopped" }[a.status] || a.status;
  a.meta.textContent = [a.kind, st, a.startTs ? fmtTs(a.startTs) : "", showT ? t : null, n, a.status === "running" ? a.now : ""].filter(Boolean).join(" · ");
  if (a.startTs) a.meta.title = "Started " + a.startTs.toLocaleString() + (a.endTs ? ", finished " + a.endTs.toLocaleString() : "");
}
function agentCard(id, ev) {
  if (agents[id]) return agents[id];
  if ((st.hiddenAgents || []).includes(id)) return null;
  alist.querySelector(".aempty")?.remove();
  const el = div("acard"); el.id = "ag-" + id;
  el.innerHTML = "<div class='ahead'><span class='dot'></span><span class='aname'></span></div><div class='ameta'></div>" +
    "<div class='abody'><details class='aprompt'><summary>Task it was given</summary><div></div></details><details class='asteplist'><summary></summary><div class='asteps'></div></details><div class='aresult bot' hidden></div></div>";
  const a = { el, start: Date.now(), status: "running", tools: 0, now: "", steps: {}, meta: el.querySelector(".ameta"), hist: replaying && !ev?.live };
  agents[id] = a;
  const tog = () => el.classList.toggle("open"); el.querySelector(".ahead").onclick = tog; a.meta.onclick = tog;
  alist.prepend(el); return a;
}
function startAgent(ev) {
  const a = agentCard(ev.agent, ev); if (!a) return;
  if (ev.ts) { a.startTs = new Date(ev.ts); a.start = a.startTs.getTime(); }
  a.el.querySelector(".aname").textContent = ev.desc; a.el.querySelector(".aname").title = ev.desc;
  a.kind = ev.kind + (ev.bg ? " · background" : "");
  a.el.querySelector(".aprompt div").textContent = ev.prompt;
  if (!a.el.querySelector(".astop")) { const b = document.createElement("button"); b.className = "astop"; b.textContent = "Stop"; b.title = "Stop this agent";
    b.onclick = (e) => { e.stopPropagation(); ws.send(JSON.stringify({ type: "stop_agent", agent: ev.agent })); }; a.el.querySelector(".ahead").appendChild(b); }
  const t = tools[ev.agent]; if (t) { t.classList.add("agentline"); t.querySelector("summary").onclick = (e) => { e.preventDefault(); openAgent(ev.agent); }; }
  agentMeta(a); agentsCount();
  if (!replaying) showAgents(true);
}
function openAgent(id) { const a = agents[id]; if (!a) return; showAgents(true); a.el.classList.add("open", "flash"); a.el.scrollIntoView({ block: "nearest" }); setTimeout(() => a.el.classList.remove("flash"), 1200); }
function agentStep(ev) {
  const a = agentCard(ev.agent); if (!a) return; const box = a.el.querySelector(".asteps");
  if (ev.kind === "tool") {
    const d = document.createElement("details"); d.className = "tool"; d.innerHTML = "<summary><span class='dot'></span><span class='tx'></span></summary>";
    d.querySelector(".tx").textContent = ev.summary; d.querySelector("summary").title = ev.summary; a.steps[ev.id] = d; box.appendChild(d); a.tools++;
  } else if (ev.kind === "result") {
    const d = a.steps[ev.id]; if (d) { d.classList.add(ev.error ? "bad" : "ok");
      if (ev.images?.length) { const row = div("thumbs"); for (const u of ev.images) { const im = document.createElement("img"); im.src = u; im.loading = "lazy"; im.title = "Click to view"; im.onclick = (e) => { e.stopPropagation(); viewImage(u); }; row.appendChild(im); } d.appendChild(row); d.open = true; }
      if (ev.preview) { const p = document.createElement("pre"); p.textContent = ev.preview; d.appendChild(p); } }
  } else if (ev.kind === "text") { box.appendChild(div("atext", escapeHtml(ev.text))); }
  if (a.el.classList.contains("open")) box.lastElementChild?.scrollIntoView({ block: "nearest" });
  agentMeta(a);
}
function agentDone(ev) {
  const a = agents[ev.agent]; if (!a || (a.status !== "running" && !ev.summary)) return;
  a.status = ev.status === "completed" ? "completed" : ev.status;
  if (ev.ts) { a.endTs = new Date(ev.ts); a.end = a.endTs.getTime(); } else if (!a.hist) a.end = a.end || Date.now();
  a.el.classList.add(a.status === "completed" ? "ok" : a.status === "stopped" ? "stopped" : "bad");
  a.el.querySelector(".astop")?.remove();
  if (!a.el.querySelector(".ahide")) { const h = document.createElement("button"); h.className = "ahide"; h.innerHTML = ICON.x; h.title = "Take it off this list";
    h.onclick = (e) => { e.stopPropagation(); hideAgents([ev.agent]); }; a.el.querySelector(".ahead").appendChild(h); }
  if (ev.summary) { const last = a.el.querySelector(".asteps")?.lastElementChild; if (last && last.classList.contains("atext")) last.remove();
    const r = a.el.querySelector(".aresult"); r.hidden = false; r.innerHTML = (a.endTs ? "<div class='adone'>Finished " + escapeHtml(fmtTs(a.endTs)) + "</div>" : "") + md(ev.summary); }
  agentMeta(a); agentsCount();
}
function clearAgents() { agents = {}; alist.innerHTML = "<p class='aempty'>When Claude splits work among agents, each shows up here as it runs. You can also start one yourself.</p>"; agentsCount(); }
setInterval(() => { for (const a of Object.values(agents)) if (a.status === "running") agentMeta(a); }, 1000);
function fillTypes(list) { const s = $("#atype"), v = s.value; s.innerHTML = ""; for (const t of list || []) { const o = document.createElement("option"); o.value = t; o.textContent = t; s.appendChild(o); } s.value = (list || []).includes(v) ? v : "general-purpose"; }
$("#agentsBtn").onclick = () => showAgents(!document.body.classList.contains("agents-open"));
$("#agentsClose").onclick = () => showAgents(false);
// Start agent: while Claude works, the request waits in this chat's queue until the reply ends; with no task typed,
// the task box says so (it did nothing).
$("#astart").onclick = () => {
  const task = $("#atask").value.trim();
  if (!task) { const t = $("#atask"); t.focus(); t.placeholder = "Type the agent's task here first…"; $("#anew").classList.remove("need"); void $("#anew").offsetWidth; $("#anew").classList.add("need"); return; }
  const type = $("#atype").value || "general-purpose";
  const branch = $("#abranch").checked, model = $("#amodel").value, effort = $("#aeffort").value;
  const msg = JSON.stringify({ type: "send", when: "later", text: "Start a " + type + " agent (the Agent tool, subagent_type \"" + type + "\"" +
    (model ? ", model \"" + model + "\"" : "") + (effort ? ", effort \"" + effort + "\"" : "") +
    (branch ? ", isolation \"worktree\" so it works on its own branch" : "") + ") on this task, then tell me what it found" +
    (branch ? ". When it's done, review its changes and merge its branch into the current branch and remove its worktree and branch, unless something in them is wrong: then tell me instead" : "") + ":\n\n" + task });
  ws.send(msg);
  $("#atask").value = ""; $("#atask").placeholder = "Give an agent a task…";
};
$("#atask").onkeydown = (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) $("#astart").click(); };
try { if (localStorage.getItem("agentsOpen")) showAgents(true); } catch (e) {}
let replaying = false;

function handle(ev) {
  switch (ev.type) {
    case "agent_start": startAgent(ev); break;
    case "agent_step": agentStep(ev); break;
    case "agent_progress": { const a = agents[ev.agent]; if (a && a.status === "running") { a.now = ev.now || ""; agentMeta(a); } break; }
    case "agent_done": agentDone(ev); break;
    case "agent_types": fillTypes(ev.list); break;
    case "replay": replaying = ev.on; if (!ev.on) toEnd(); break;
    case "awake": showAwake(ev); break;
    case "reset": clearAgents(); showTodos([]); clearShells(); stepGroup = null; liveThink = null; showCtx(null); userCount = 0; msgs.innerHTML = ""; tools = {}; live = null; liveText = ""; current = ev.session; markList(); if (!ev.session && !ev.quiet) welcome(); break;
    case "user": endLive(); { const box = div("ubox"); const d = div("msg user"); const [t, files] = splitAttach(ev.text); d.textContent = t;
      box.dataset.text = ev.text; if (!ev.queued) box.dataset.idx = userCount++;
      for (const f of files) { if (/\.(png|jpe?g|gif|webp)$/i.test(f)) { const i = document.createElement("img"); i.src = "/uploads/" + f.split("/uploads/")[1]; d.appendChild(i); } else { const s = div("file", ICON.file + " " + escapeHtml(f.split("/").pop())); d.appendChild(s); } }
      box.appendChild(d); const acts = div("acts"); const eb = document.createElement("button"); eb.textContent = "✎ Edit"; eb.onclick = () => editMsg(box);
      const cb = document.createElement("button"); cb.textContent = "Copy"; cb.onclick = () => navigator.clipboard?.writeText(t);
      const rw = document.createElement("button"); rw.textContent = "↺ Rewind"; rw.title = "Take the chat back to before this message"; rw.onclick = () => rewindMsg(box);
      if (ev.queued) acts.append(cb); else acts.append(cb, eb, rw); if (ev.ts) { const s = document.createElement("span"); s.className = "ts"; s.textContent = fmtTs(ev.ts); s.title = new Date(ev.ts).toLocaleString(); acts.appendChild(s); } box.appendChild(acts); add(box); } break;
    case "stamp": if (ev.ts) { const r = div("msg cost"); r.textContent = fmtTs(ev.ts); r.title = new Date(ev.ts).toLocaleString(); add(r); } break;
    case "rewound":
      if (rewoundText != null) { const [t] = splitAttach(rewoundText); input.value = t; input.focus(); grow(); rewoundText = null; }
      if (ev.error) add(div("msg err", escapeHtml(ev.error)));
      break;
    case "think_delta":
      if (!liveThink) { liveThink = document.createElement("details"); liveThink.className = "msg think"; liveThink.open = true; liveThink.innerHTML = "<summary>Thinking…</summary><div></div>"; add(liveThink); thinkText = ""; }
      thinkText += ev.text; liveThink.querySelector("div").textContent = thinkText; if (atBottom()) feed.scrollTop = feed.scrollHeight; break;
    case "thinking": {
      let d = liveThink; liveThink = null;
      if (!d) { d = document.createElement("details"); d.className = "msg think"; d.innerHTML = "<summary></summary><div></div>"; add(d); }
      d.open = false; d.querySelector("summary").textContent = "Thinking"; d.querySelector("div").textContent = ev.text; break; }
    case "context": showCtx(ev); break;
    case "commands": loadCommands(); break;
    case "delta":
      if (liveThink) { liveThink.open = false; liveThink.querySelector("summary").textContent = "Thinking"; liveThink = null; }
      if (!live) live = add(div("msg bot"));
      liveText += ev.text; live.innerHTML = md(liveText); if (atBottom()) feed.scrollTop = feed.scrollHeight; break;
    case "text":
      if (live) { live.innerHTML = md(ev.text); live = null; liveText = ""; } else add(div("msg bot", md(ev.text))); break;
    case "tool": {
      endLive();
      const d = document.createElement("details"); d.className = "tool"; const s = document.createElement("summary"); s.innerHTML = "<span class='dot'></span><span class='tx'></span>"; s.querySelector(".tx").textContent = ev.summary; s.title = ev.summary; d.appendChild(s);
      if (ev.diff) showDiff(d, ev);
      d.dataset.done = ev.summary; tools[ev.id] = d; setTool(d, replaying && !ev.running ? "done" : "running"); add(d); break; }
    case "tool_result": {
      const d = tools[ev.id]; if (!d) break; d.classList.add(ev.error ? "bad" : "ok");
      setTool(d, shells[ev.id]?.status === "running" ? "bg" : "done"); refreshGroup(d.closest(".steps"));
      if (ev.images?.length) { d.classList.add("pic"); d.querySelector("summary .tx").insertAdjacentHTML("afterend", "<span class='ptag'>🖼 " + (ev.images.length > 1 ? ev.images.length + " pictures" : "picture") + "</span>"); const row = div("thumbs"); for (const u of ev.images) { const im = document.createElement("img"); im.src = u; im.loading = "lazy"; im.title = "Click to view"; im.onclick = () => viewImage(u); row.appendChild(im); } d.appendChild(row); d.open = true; refreshGroup(d.closest(".steps")); }
      if (ev.preview && (ev.error || !d.querySelector(".diff"))) { const p = document.createElement("pre"); p.textContent = ev.preview; d.appendChild(p); } break; }
    case "perm": perm(ev); break;
    case "plan": plan(ev); break;
    case "todos": showTodos(ev.items); break;
    case "shell": shellState(ev); break;
    case "queue": showQueue(ev.items); break;
    case "edit_queued": editQueued(ev.text); break;
    case "returned": input.value = [ev.text, input.value.trim()].filter(Boolean).join("\n\n"); grow(); updateSend(); break;
    case "settings": refreshSettings(); break;
    case "perm_done": { const p = document.getElementById("perm-" + ev.id); if (p) p.remove(); break; }
    case "done":
      endLive();
      if (ev.error) add(div("msg err", "Problem: " + escapeHtml(ev.error)));
      { const row = div("msg cost"); row.innerHTML = [ev.ts ? fmtTs(ev.ts) : "", ev.cost ? (ev.cost < 0.01 ? "under $0.01" : "$" + ev.cost.toFixed(2)) + " this reply" + (ev.cached != null ? " · " + ev.cached + "% from cache" : "") : ""].filter(Boolean).join(" · ");
        if (ev.ts) row.title = new Date(ev.ts).toLocaleString();
        const rb = document.createElement("button"); rb.className = "regen"; rb.textContent = "↻ Regenerate"; rb.title = "Ask the last message again";
        rb.onclick = () => { const boxes = document.querySelectorAll(".ubox[data-idx]"); const last = boxes[boxes.length - 1]; if (last && !busy) ws.send(JSON.stringify({ type: "edit", index: +last.dataset.idx, text: last.dataset.text })); };
        row.appendChild(rb); document.querySelectorAll(".regen").forEach((x) => x.remove()); add(row); }
      if (!replaying) { st.month = ev.month; st.running = 0; showSpend(); loadOfficial(); loadList(); }
      break;
    case "compacted": endLive(); add(div("msg note compact", "Chat condensed here · Claude works from a summary of everything above")); break;
    case "note": endLive(); add(div("msg note", escapeHtml(ev.text))); break;
    case "error": endLive(); add(div("msg err", escapeHtml(ev.message))); break;
    case "busy": setBusy(ev.busy); break;
    case "session": current = ev.id; loadList(); break;
    case "activity": st.month = ev.month; st.running = ev.running; showSpend(); loadList(); break;
    case "spend": st.month = ev.month; st.running = ev.running; showSpend(); break;
    case "sessions": loadList(); break;
  }
}
function showDiff(d, ev) {
  const stat = document.createElement("span"); stat.className = "stat"; stat.innerHTML = "<i>+" + (+ev.added) + "</i><b>\u2212" + (+ev.removed) + "</b>"; d.querySelector("summary").appendChild(stat);
  const box = div("diff"), cls = { "+": "add", "-": "del", "@": "gap" };
  for (const [sign, text] of ev.diff) { const l = div(cls[sign] || ""); l.textContent = (sign === "@" ? "" : sign + " ") + text; box.appendChild(l); }
  d.appendChild(box);
}
function showTodos(items) {
  const box = $("#todos"); box.hidden = !items.length; const ul = box.querySelector("ul"); ul.innerHTML = "";
  if (!items.length) return;
  const done = items.filter((t) => t.status === "completed").length, now = items.find((t) => t.status === "in_progress");
  box.querySelector("summary").textContent = "To-do \u00b7 " + done + " of " + items.length + " done" + (now ? " \u00b7 " + now.text : "");
  if (done === items.length) box.open = false; else if (!done) box.open = true;
  for (const t of items) { const li = document.createElement("li"); li.className = t.status; li.textContent = t.text; ul.appendChild(li); }
}
function plan(ev) {
  const d = div("msg perm"); d.id = "perm-" + ev.id;
  d.innerHTML = "<div class='q'>Ready to start on this plan?</div><div class='plan bot'></div><textarea rows='2' placeholder='To keep planning, say what should change (optional)'></textarea><div class='row'></div>";
  d.querySelector(".plan").innerHTML = md(ev.plan);
  const b = (label, allow, answer, main) => { const x = document.createElement("button"); x.className = "btn" + (main ? " main" : ""); x.textContent = label;
    x.onclick = () => { ws.send(JSON.stringify({ type: "perm", id: ev.id, allow, answer: answer ?? d.querySelector("textarea").value })); d.remove(); }; d.querySelector(".row").appendChild(x); };
  b("Approve, ask before commands", true, "ask", true); b("Approve, ask for risky commands", true, "risky"); b("Keep planning", false);
  add(d); feed.scrollTop = feed.scrollHeight;
}
async function refreshSettings() {
  st = await (await fetch("/api/state")).json();
  $("#model").value = st.model; $("#effort").value = st.effort; $("#mode").value = st.mode; $("#mode").classList.toggle("warn", st.mode === "never"); fitBar(); showFolder(); showSpend(); loadList();
}
function filterChats() {
  const q = $("#search").value.trim().toLowerCase(); let head = null, shown = 0;
  const close = () => { if (head) head.hidden = !shown; };
  for (const el of $("#list").children) {
    if (el.classList.contains("grp")) { close(); head = el; shown = 0; continue; }
    el.style.display = !q || el.querySelector(".t").textContent.toLowerCase().includes(q) ? "" : "none"; if (!el.style.display) shown++;
  }
  close();
}
$("#search").oninput = filterChats;
$("#search").onkeydown = (e) => { if (e.key === "Escape") { e.target.value = ""; filterChats(); input.focus(); } };
// A step reads "Running: ..." until it has finished, then "Ran: ..." (a command sent to the background keeps saying so while it runs)
const PENDING = [["Ran: ", "Running: "], ["Read web page: ", "Reading web page: "], ["Searched the web: ", "Searching the web: "], ["Searched: ", "Searching: "], ["Looked at ", "Looking at "], ["Read ", "Reading "], ["Wrote ", "Writing "], ["Edited ", "Editing "]];
function setTool(d, state) {
  const done = d.dataset.done || "", p = PENDING.find(([a]) => done.startsWith(a));
  const text = state === "done" || !p ? done : state === "bg" ? (p[0] === "Ran: " ? "Running in background: " : p[1]) + done.slice(p[0].length) : p[1] + done.slice(p[0].length);
  const tx = d.querySelector("summary .tx"); if (tx) { tx.textContent = text; tx.parentElement.title = text; }
  d.classList.toggle("running", state !== "done");
}
// -- commands: a running one offers "Run in background" when opened; background ones are listed in the Agents panel
function shellState(ev) {
  const step = tools[ev.id];
  if (step) {
    let b = step.querySelector(".bgbtn");
    if (ev.status === "running" && !ev.bg) {
      if (!b) { b = document.createElement("button"); b.className = "bgbtn"; b.textContent = "Run in background"; b.title = "Let this command carry on by itself so Claude can continue";
        b.onclick = () => { if (ws?.readyState === 1) ws.send(JSON.stringify({ type: "background", id: ev.id })); }; step.querySelector("summary").after(b); }
    } else b?.remove();
    if (ev.bg) { step.classList.toggle("ok", ev.status !== "failed"); step.classList.toggle("bad", ev.status === "failed"); if (step.classList.contains("ok") || step.classList.contains("bad")) setTool(step, ev.status === "running" ? "bg" : "done"); refreshGroup(step.closest(".steps")); }
  }
  if (!ev.bg || (st.hiddenAgents || []).includes(ev.id)) return;
  let c = shells[ev.id];
  if (!c) {
    c = shells[ev.id] = { el: div("sh", "<div class='shrow'><span class='dot'></span><code></code></div><div class='shfoot'><span class='shs'></span></div><pre hidden></pre>") };
    const btn = (row, cls, label, run) => { const x = document.createElement("button"); x.className = cls; x.innerHTML = label; x.onclick = run; c.el.querySelector(row).appendChild(x); return x; };
    c.out = btn(".shfoot", "shout", "Output", () => { const p = c.el.querySelector("pre"); p.hidden = !p.hidden; c.out.textContent = p.hidden ? "Output" : "Hide"; readShell(ev.id); });
    c.stop = btn(".shfoot", "shstop", "Stop", () => ws.send(JSON.stringify({ type: "stop_shell", id: ev.id })));
    c.gone = btn(".shrow", "shgone", ICON.x, () => hideAgents([ev.id])); c.gone.title = "Take it off this list";
    if (!replaying && ev.status === "running") showAgents(true);
    $("#shells > div").appendChild(c.el);
  }
  c.status = ev.status; c.el.className = "sh " + ev.status; const code = c.el.querySelector("code"); code.textContent = code.title = ev.command;
  c.el.querySelector(".shs").textContent = { running: "Running", completed: "Done", failed: "Failed", stopped: "Stopped" }[ev.status] || ev.status;
  c.stop.hidden = ev.status !== "running" || !ev.stoppable; c.gone.hidden = ev.status === "running";
  if (!c.el.querySelector("pre").hidden) readShell(ev.id);
  shellCount();
}
function shellCount() {
  const all = Object.values(shells), run = all.filter((c) => c.status === "running").length, box = $("#shells");
  box.hidden = !all.length; box.querySelector("summary").textContent = "Background commands \u00b7 " + (run ? run + " running" : "none running");
  agentsCount();
}
function clearShells() { shells = {}; $("#shells > div").innerHTML = ""; shellCount(); }
async function readShell(id) {
  const c = shells[id]; if (!c) return; const p = c.el.querySelector("pre"); if (p.hidden) return;
  try { const r = await (await fetch("/api/shell?id=" + encodeURIComponent(id))).json(); const end = p.scrollHeight - p.scrollTop - p.clientHeight < 30; p.textContent = r.text || "No output yet."; if (end) p.scrollTop = p.scrollHeight; } catch (e) {}
}
setInterval(() => { for (const [id, c] of Object.entries(shells)) if (c.status === "running") readShell(id); }, 2000);
// -- a chat opens at its latest message (and stays there while its pictures load, until you scroll)
let endUntil = 0;
function toEnd() { endUntil = Date.now() + 1500; const go = () => { if (Date.now() < endUntil) feed.scrollTop = feed.scrollHeight; }; go(); requestAnimationFrame(go); setTimeout(go, 150); setTimeout(go, 600); }
msgs.addEventListener("load", () => { if (Date.now() < endUntil) feed.scrollTop = feed.scrollHeight; }, true);
for (const e of ["wheel", "touchstart", "mousedown"]) feed.addEventListener(e, () => { endUntil = 0; }, { passive: true });
// -- messages waiting for Claude: send one now, edit it or cancel it
function showQueue(items) {
  const box = $("#queue"); box.innerHTML = "";
  items.forEach((m, k) => {
    const row = div("qm" + (k ? " more" : ""), "<b></b><span></span>");
    row.querySelector("b").textContent = items.length + (items.length === 1 ? " message queued" : " messages queued");
    const t = row.querySelector("span"), when = m.when === "next" ? "Goes after this step" : "Goes when Claude finishes";
    t.textContent = splitAttach(m.text)[0]; t.title = when + "\n\n" + t.textContent; row.querySelector("b").title = when;
    const btn = (icon, label, tip, msg) => { const x = document.createElement("button"); x.innerHTML = icon; x.title = tip; x.setAttribute("aria-label", label);
      x.onclick = () => { if (ws?.readyState === 1) ws.send(JSON.stringify({ ...msg, id: m.id })); }; row.appendChild(x); };
    btn(ICON.now, "Send now", "Send now (a running command moves to the background; otherwise Claude's reply is interrupted)", { type: "send_now" });
    btn(ICON.pen, "Edit", "Edit", { type: "unqueue", edit: true });
    btn(ICON.x, "Cancel", "Cancel", { type: "unqueue" });
    box.appendChild(row);
  });
}
function editQueued(text) {  // back into the message box, its files with it
  const [t, files] = splitAttach(text);
  for (const f of files) attached.push({ path: f, name: f.split("/").pop(), url: "/uploads/" + f.split("/uploads/")[1], image: /\.(png|jpe?g|gif|webp)$/i.test(f) });
  input.value = [t, input.value.trim()].filter(Boolean).join("\n\n"); chips(); grow(); updateSend(); input.focus();
}
function stopReply() { if (ws?.readyState === 1) ws.send(JSON.stringify({ type: "stop" })); }
function updateSend() {
  const stop = busy && !input.value.trim() && !attached.length;
  sendBtn.innerHTML = stop ? ICON.stop : ICON.up; sendBtn.title = stop ? "Stop (Esc)" : busy ? "Send after this step (Enter) · when Claude finishes (\u2318Enter)" : "Send (Enter)";
  sendBtn.setAttribute("aria-label", stop ? "Stop" : "Send"); sendBtn.classList.toggle("stop", stop);
}
function agentsHidden() { $("#agentsShow").hidden = !(st.hiddenAgents || []).length; }
$("#agentsShow").onclick = async () => { await saveCfg({ unhide_agents: true }); try { localStorage.setItem("agentsOpen", "1"); } catch (e) {} location.reload(); };
function escapeHtml(s) { return String(s).replace(/[&<>"]/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c])); }
function welcome() {
  const hr = new Date().getHours(), h = div("hero");
  h.innerHTML = "<span class='spark'>" + ICON.mark + "</span><h2>" + (hr < 12 ? "Good morning" : hr < 18 ? "Good afternoon" : "Good evening") + "</h2><p></p>";
  h.querySelector("p").textContent = st.hasKey ? (st.folderOk ? "Working in " + st.folder.replace(/^\/Users\/[^/]+/, "~") + " · reads its CLAUDE.md" : "Set the project folder in Settings.") : "Add your API key in Settings to start.";
  add(h);
}
function perm(ev) {
  const d = div("msg perm"); d.id = "perm-" + ev.id;
  d.innerHTML = "<div class='q'>" + escapeHtml(ev.summary) + "</div><pre></pre><div class='row'></div>";
  d.querySelector("pre").textContent = ev.detail || "";
  const row = d.querySelector(".row");
  const b = (label, allow, always, main) => { const x = document.createElement("button"); x.className = "btn" + (main ? " main" : ""); x.textContent = label;
    x.onclick = () => { ws.send(JSON.stringify({ type: "perm", id: ev.id, allow, always })); d.remove(); }; row.appendChild(x); };
  b("Allow", true, false, true); b("Always allow this in this chat", true, true); b("No", false, false);
  add(d); feed.scrollTop = feed.scrollHeight;
}
function setBusy(b) {
  busy = b; $("#astart").title = b ? "Claude is working: the agent starts when this reply ends" : "";
  updateSend();
  let t = document.getElementById("typing"); if (b && !t) { t = div("msg typing", "<span class='spark-spin'>" + ICON.spin + "</span><span>Working…</span>"); t.id = "typing"; msgs.appendChild(t); feed.scrollTop = feed.scrollHeight; } else if (!b && t) t.remove();
}
const ATTACH = "\n\nAttached files (read them with the Read tool):\n";
function splitAttach(text) {
  const i = text.indexOf(ATTACH); if (i < 0) return [text, []];
  return [text.slice(0, i), text.slice(i + ATTACH.length).split("\n").map((l) => l.replace(/^- /, "").trim()).filter(Boolean)];
}
let attached = [], uploading = 0, sendAfterUpload = false;
function chips() {
  const box = $("#chips"); box.innerHTML = "";
  attached.forEach((a, k) => { const c = div("chip"); if (a.image) { const i = document.createElement("img"); i.src = a.url; c.appendChild(i); } else c.insertAdjacentHTML("beforeend", ICON.file);
    const n = document.createElement("span"); n.textContent = a.name; const x = document.createElement("button"); x.innerHTML = ICON.x; x.onclick = () => { attached.splice(k, 1); chips(); };
    c.append(n, x); box.appendChild(c); });
  if (uploading) box.appendChild(div("chip", "Uploading…"));
  updateSend();
}
async function attachFiles(files) {
  for (const f of files) {
    uploading++; chips();
    try {
      const fd = new FormData(); fd.append("file", f, f.name || "pasted.png");
      const r = await fetch("/api/upload", { method: "POST", body: fd });
      if (!r.ok) throw new Error(r.status === 413 ? "over 30 MB" : "status " + r.status);
      attached.push(await r.json());
    } catch (e) { add(div("msg err", "Couldn't attach " + escapeHtml(f.name || "file") + ": " + escapeHtml(e.message))); }
    uploading--; chips();
  }
  if (!uploading && sendAfterUpload) { const later = sendAfterUpload === "later"; sendAfterUpload = false; send(later); }
}
$("#attach").onclick = () => $("#file").click();
$("#file").onchange = (e) => { attachFiles([...e.target.files]); e.target.value = ""; };
let dragN = 0;
addEventListener("dragenter", (e) => { if (e.dataTransfer?.types?.includes("Files")) { dragN++; document.body.classList.add("drag"); e.preventDefault(); } });
addEventListener("dragleave", () => { if (--dragN <= 0) { dragN = 0; document.body.classList.remove("drag"); } });
addEventListener("dragover", (e) => e.preventDefault());
addEventListener("drop", (e) => { e.preventDefault(); dragN = 0; document.body.classList.remove("drag"); if (e.dataTransfer?.files?.length) attachFiles([...e.dataTransfer.files]); });
input.addEventListener("paste", (e) => { const fs = [...(e.clipboardData?.files || [])]; if (fs.length) { e.preventDefault(); attachFiles(fs); } });
function send(later) {
  if (menuCommand(input.value)) return;
  if (!busy && /^\/clear\s*$/.test(input.value.trim())) { input.value = ""; grow(); ws.send(JSON.stringify({ type: "new" })); return; }
  if (uploading) { sendAfterUpload = later === true ? "later" : "next"; return; }
  let text = input.value.trim(); if (!text && !attached.length) return;
  if (!text) text = "Have a look at this.";
  if (attached.length) text += ATTACH + attached.map((a) => "- " + a.path).join("\n");
  ws.send(JSON.stringify({ type: "send", text, when: later === true ? "later" : "next" })); input.value = ""; attached = []; chips(); grow(); updateSend();
}
function grow() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, innerHeight * 0.4) + "px"; }
input.addEventListener("input", grow);
input.addEventListener("keydown", (e) => {
  const open = $("#cmds").classList.contains("on");
  if (open && (e.key === "ArrowDown" || e.key === "ArrowUp")) { e.preventDefault(); const n = cmdMatches().length; cmdSel = (cmdSel + (e.key === "ArrowDown" ? 1 : n - 1)) % n; cmdMenu(); return; }
  if (open && (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey))) { const c = cmdMatches()[cmdSel]; if (c && input.value.trim() !== "/" + c.name) { e.preventDefault(); pickCmd(c); return; } }
  if (open && e.key === "Escape") { $("#cmds").classList.remove("on"); return; }
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#cmds").classList.remove("on"); send(e.metaKey || e.ctrlKey); }
  if (e.key === "Escape" && busy) { e.preventDefault(); stopReply(); }
});
input.addEventListener("input", () => { cmdSel = 0; cmdMenu(); });
sendBtn.onclick = () => { if (busy && !input.value.trim() && !attached.length) stopReply(); else send(); };
input.addEventListener("input", updateSend);
$("#newBtn").onclick = () => ws.send(JSON.stringify({ type: "new" }));

async function loadList() {
  const list = await (await fetch("/api/sessions")).json();
  const box = $("#list"); box.innerHTML = "";
  const menu = $("#menu"); menu.innerHTML = "<option value=''>+ New chat</option>";
  const day = (t) => { const d = new Date(t), n = new Date(); const k = Math.round((new Date(n.getFullYear(), n.getMonth(), n.getDate()) - new Date(d.getFullYear(), d.getMonth(), d.getDate())) / 864e5); return k <= 0 ? "Today" : k === 1 ? "Yesterday" : k < 7 ? "Previous 7 days" : k < 30 ? "Previous 30 days" : "Older"; };
  let lastG = ""; titles = {};
  for (const s of list) {
    titles[s.id] = s.title;
    const g = day(s.when); if (g !== lastG) { box.appendChild(div("grp", g)); lastG = g; }
    const it = div("item" + (s.state ? " " + s.state : "")); it.dataset.id = s.id;
    const mark = { working: "Working", asking: "Waiting for your answer", unread: "Finished: not seen yet" }[s.state];
    const t = document.createElement("button"); t.className = "t"; t.textContent = s.title; t.title = s.title + "\n" + (mark || new Date(s.when).toLocaleString());
    t.onclick = () => ws.send(JSON.stringify({ type: "open", id: s.id }));
    t.ondblclick = async () => { const n = prompt("Rename chat", s.title); if (n) { await fetch("/api/rename", { method: "POST", body: JSON.stringify({ id: s.id, title: n }) }); loadList(); } };
    const x = document.createElement("button"); x.className = "x"; x.innerHTML = ICON.x; x.title = "Delete chat";
    x.onclick = async () => { if (confirm("Delete this chat?")) { await fetch("/api/delete", { method: "POST", body: JSON.stringify({ id: s.id }) }); loadList(); } };
    if (mark) { const d = document.createElement("i"); d.className = "mark"; d.title = mark; it.appendChild(d); }
    it.append(t, x); box.appendChild(it);
    const o = document.createElement("option"); o.value = s.id; o.textContent = (mark ? "\u25cf " : "") + s.title; menu.appendChild(o);
  }
  markList(); filterChats();
}
let titles = {};
function markList() { $("#title").textContent = current ? (titles[current] || "") : ""; for (const it of document.querySelectorAll(".item")) it.classList.toggle("on", it.dataset.id === current); $("#menu").value = current || ""; }
$("#menu").onchange = (e) => ws.send(JSON.stringify(e.target.value ? { type: "open", id: e.target.value } : { type: "new" }));

let official = null;
function showSpend() {
  const o = official && official.usd != null, used = o ? official.usd + (st.running || 0) : st.month || 0;  // (Anthropic's figure, plus the replies under way)
  $("#spend").innerHTML = (o && !st.running ? "$" : "≈ $") + used.toFixed(2) + " this month<br>" + (o ? "" : "<a href='#' id='spendEdit'>Edit</a> · ") + "<a href='#' id='costLink'>Console</a>";
  if (!o) $("#spendEdit").onclick = (e) => { e.preventDefault(); editSpend(); };
  $("#spend").title = o ? "From Anthropic's cost report" + (official.asof ? ", up to " + new Date(official.asof).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "") + ". It runs a few hours behind; this app's own count is ≈ $" + (st.month || 0).toFixed(2) + "."
    : (official && official.error ? "Cost API: " + official.error + ". Showing this app's own count." : "This app's own count. Add an Admin key in Settings for the exact figure.");
  $("#costLink").onclick = (e) => { e.preventDefault(); fetch("/api/open?u=cost"); };
  $("#spend").classList.toggle("metered", !!st.credit);
  if (st.credit) {
    const pct = Math.min(100, 100 * used / st.credit);
    const m = div("meter" + (pct >= 90 ? " hi" : pct >= 70 ? " mid" : "")); m.setAttribute("role", "meter"); m.setAttribute("aria-valuenow", Math.round(pct));
    m.innerHTML = "<i style='width:" + pct + "%'></i>"; const left = document.createElement("div"); left.textContent = "$" + Math.max(0, st.credit - used).toFixed(2) + " left of $" + st.credit;
    $("#spend").append(m, left);
    $("#spend").title += " The meter counts the calendar month; your credit renews on your billing date, so check the Console for the real balance.";
  }
}
function editSpend() {
  const s = $("#spend"); s.title = "";
  s.innerHTML = "This month: $<input id='spendIn' type='number' min='0' step='0.01'> <a href='#' id='spendOk'>Save</a> · <a href='#' id='spendNo'>Cancel</a>";
  const i = $("#spendIn"); i.value = (st.month || 0).toFixed(2); i.focus(); i.select();
  const save = async () => { const v = parseFloat(i.value); if (isFinite(v) && v >= 0) await saveCfg({ spend_set: v }); showSpend(); };
  $("#spendOk").onclick = (e) => { e.preventDefault(); save(); };
  $("#spendNo").onclick = (e) => { e.preventDefault(); showSpend(); };
  i.onkeydown = (e) => { if (e.key === "Enter") save(); else if (e.key === "Escape") showSpend(); };
}
async function loadOfficial(fresh) { if (!st.hasAdmin) { official = null; return showSpend(); } try { official = await (await fetch("/api/official" + (fresh ? "?fresh=1" : ""))).json(); } catch (e) { official = null; } showSpend(); }
async function loadState() {
  st = await (await fetch("/api/state")).json();
  const m = $("#model"); m.innerHTML = ""; for (const [id, name] of st.models) { const o = document.createElement("option"); o.value = id; o.textContent = name; m.appendChild(o); }
  m.value = st.model; const ef = $("#effort"); ef.innerHTML = ""; for (const [id, name] of st.efforts) { const o = document.createElement("option"); o.value = id; o.textContent = name; ef.appendChild(o); } ef.value = st.effort; const md2 = $("#mode"); md2.innerHTML = ""; for (const [id, name] of st.modes) { const o = document.createElement("option"); o.value = id; o.textContent = name; md2.appendChild(o); } md2.value = st.mode; md2.classList.toggle("warn", st.mode === "never"); fitBar(); showFolder();
  agentsHidden(); loadOfficial(); fillTypes(st.agentTypes); showAwake(st.awakeNow);
  if (!st.hasKey) openSettings();
}
const ruler = document.createElement("canvas").getContext("2d");
function fit(sel) {
  const o = sel.options[sel.selectedIndex]; if (!o) return;
  const c = getComputedStyle(sel); ruler.font = c.fontWeight + " " + c.fontSize + " " + c.fontFamily;
  sel.style.width = Math.ceil(ruler.measureText(o.textContent).width + parseFloat(c.paddingLeft) + parseFloat(c.paddingRight) + 4) + "px";
}
function fitBar() { for (const id of ["#model", "#effort", "#mode"]) fit($(id)); }
addEventListener("change", (e) => { if (e.target.closest?.("#bar") && e.target.tagName === "SELECT") fit(e.target); });
// -- the settings menu (/config), as Claude Code's: arrows or numbers to move, Enter to choose, Esc to go back
const tilde = (f) => f.replace(/^\/Users\/[^/]+/, "~");
let menuPath = null, menuSel = 0, menuRows = [];  // (menuPath: null closed, "" the top list, else a setting's choices)
function settingsList() {
  const pick = (key, label, list) => ({ key, label, now: st[key], choices: list.map(([id, name]) => ({ id, name })) });
  const out = [
    { key: "folder", label: "Project folder", now: st.folder, choices: [...new Set([st.folder, ...(st.recent || [])])].map((f) => ({ id: f, name: f.split("/").filter(Boolean).pop() || f, path: tilde(f) })).concat({ id: null, name: "Choose another folder…" }) },
    pick("model", "Model", st.models), pick("effort", "Effort", st.efforts), pick("mode", "Approvals", st.modes),
  ];
  if (st.awakeOk) out.push(pick("awake", "Sleep", st.awakeModes), { key: "awake_lid", label: "Awake with the lid closed", now: st.awakeLid, choices: [{ id: false, name: "Off" }, { id: true, name: "On (asks for your password once)" }] });
  out.push({ key: "credit", label: "Monthly credit meter", now: st.credit, choices: [{ id: 0, name: "Off" }, { id: 100, name: "$100 (Max)" }, { id: 200, name: "$200 (Ultra)" }, { id: 500, name: "$500 (largest Team)" }] });
  out.push({ key: "steps", label: "Claude's steps", now: st.steps, choices: [{ id: "collapse", name: "Folded into one line" }, { id: "show", name: "Show every step" }] });
  return out;
}
function openMenu(path = "") {
  menuPath = path; $("#cmds").classList.remove("on");
  const item = settingsList().find((x) => x.key === path);
  if (item) { menuSel = Math.max(0, item.choices.findIndex((c) => c.id === item.now));
    menuRows = item.choices.map((c) => ({ name: c.name, value: c.path, on: c.id === item.now, run: () => choose(item, c.id) })); }
  else { menuPath = ""; menuSel = 0;
    menuRows = settingsList().map((x) => ({ name: x.label, value: x.choices.find((c) => c.id === x.now)?.name || "", more: true, run: () => openMenu(x.key) }))
      .concat({ name: "Export this chat", value: "", run: () => { closeMenu(); ws.send(JSON.stringify({ type: "export" })); } }, { name: "API keys…", value: st.hasKey ? "Saved" : "Not set", more: true, run: () => { closeMenu(); openSettings(); } }); }
  drawMenu(item ? item.label : "Settings", item ? "Enter to choose · Esc to go back" : "↑↓ to move · Enter to choose · Esc to close");
}
function drawMenu(title, hint) {
  const box = $("#cfg"); box.innerHTML = "<div class='mh'><b></b><span></span></div>"; box.querySelector("b").textContent = title; box.querySelector("span").textContent = hint;
  menuRows.forEach((r, k) => { const b = document.createElement("button"); b.type = "button"; b.setAttribute("role", "menuitem");
    for (const [cls, text] of [["n", k < 9 ? k + 1 : ""], ["l", r.name], ["v", r.value && r.value.length > 48 ? "…" + r.value.slice(-47) : r.value || ""], ["on", r.on ? "✓" : r.more ? "›" : ""]]) { const e = document.createElement("span"); e.className = cls; e.textContent = text; b.appendChild(e); }
    b.onmousemove = () => { menuSel = k; markMenu(); }; b.onclick = r.run; box.appendChild(b); });
  box.hidden = false; box.focus(); markMenu();
}
function markMenu() { $("#cfg").querySelectorAll("button").forEach((b, k) => { b.classList.toggle("sel", k === menuSel); if (k === menuSel) b.scrollIntoView({ block: "nearest" }); }); }
function hideMenu() { menuPath = null; $("#cfg").hidden = true; }
function closeMenu() { hideMenu(); input.focus(); }
async function choose(item, id) {
  closeMenu();
  if (item.key === "folder") {
    if (id === null) id = (await (await fetch("/api/folder", { method: "POST" })).json()).folder;
    if (!id || id === st.folder) return;
    await saveCfg({ folder: id }); ws.send(JSON.stringify({ type: "new" })); await loadList(); return;
  }
  if (id === item.now) return;
  await saveCfg({ [item.key]: id });
  if (item.key === "steps") return location.reload();
  showSpend();
  $("#model").value = st.model; $("#effort").value = st.effort; $("#mode").value = st.mode; $("#mode").classList.toggle("warn", st.mode === "never"); fitBar(); showAwake(st.awakeNow);
  if (st.awakeErr) add(div("msg err", escapeHtml(st.awakeErr)));
}
$("#cfg").addEventListener("keydown", (e) => {
  const n = menuRows.length;
  if (e.key === "ArrowDown" || e.key === "ArrowUp") { menuSel = (menuSel + (e.key === "ArrowDown" ? 1 : n - 1)) % n; markMenu(); }
  else if (e.key === "Enter" || e.key === "ArrowRight") menuRows[menuSel].run();
  else if (e.key === "Escape" || e.key === "ArrowLeft") { const was = menuPath; if (was) { openMenu(); menuSel = Math.max(0, settingsList().findIndex((x) => x.key === was)); markMenu(); } else closeMenu(); }
  else if (/^[1-9]$/.test(e.key) && +e.key <= n) menuRows[+e.key - 1].run();
  else return;
  e.preventDefault(); e.stopPropagation();
});
addEventListener("mousedown", (e) => { if (menuPath !== null && !e.target.closest("#cfg, #folder, #cmds")) hideMenu(); });
$("#folder").onclick = () => openMenu("folder");
const MENU_COMMANDS = { config: "", model: "model", effort: "effort", permissions: "mode", folder: "folder" };
const ACTIONS = { plan: () => choose(settingsList().find((x) => x.key === "mode"), "plan"), export: () => ws.send(JSON.stringify({ type: "export" })) };
const LOCAL_COMMANDS = [["plan", "Plan first: change nothing until you approve"], ["export", "Save this chat as Markdown in Downloads"], ["config", "Settings menu"], ["model", "Choose the model"], ["effort", "Choose the effort"], ["permissions", "Choose when to ask before commands"], ["folder", "Change the project folder"]].map(([name, desc]) => ({ name, desc, hint: "" }));
function menuCommand(text) { const m = /^\/([a-z]+)\s*$/.exec(text.trim()); if (!m || !isLocal(m[1])) return false; input.value = ""; grow(); $("#cmds").classList.remove("on"); if (Object.hasOwn(ACTIONS, m[1])) ACTIONS[m[1]](); else openMenu(MENU_COMMANDS[m[1]]); return true; }
function isLocal(n) { return Object.hasOwn(MENU_COMMANDS, n) || Object.hasOwn(ACTIONS, n); }
function showFolder() {
  const f = st.folder.replace(/^\/Users\/[^/]+/, "~"), name = f.replace(/\/+$/, "").split("/").pop();
  $("#folder").textContent = "\u200e" + f + "\u200e";  /* the marks keep "~/" in front in this cut-from-the-left box */
  input.placeholder = name && name !== "~" ? "How can I help with " + name + "?" : "How can I help?";
}
async function saveCfg(body) { st = await (await fetch("/api/config", { method: "POST", body: JSON.stringify(body) })).json(); showFolder(); }
$("#model").onchange = (e) => saveCfg({ model: e.target.value });
$("#effort").onchange = (e) => saveCfg({ effort: e.target.value });
$("#mode").onchange = (e) => { e.target.classList.toggle("warn", e.target.value === "never"); saveCfg({ mode: e.target.value }); };
function awakeUi() {
  $("#awakeBox").hidden = !st.awakeOk; const a = $("#awake"); a.innerHTML = "";
  for (const [id, name] of st.awakeModes || []) { const o = document.createElement("option"); o.value = id; o.textContent = name; a.appendChild(o); }
  a.value = st.awake; $("#awakeLid").checked = st.awakeLid; $("#awakeLid").disabled = st.awake === "off";
  if (st.awakeErr) $("#awakeHint").textContent = st.awakeErr;
}
const AWAKE_HINT = "The lid option asks for your Mac's password once. With the lid closed the Mac runs warm: keep it out of a bag, and plugged in.";
$("#awake").onchange = async () => { await saveCfg({ awake: $("#awake").value }); awakeUi(); showAwake(st.awakeNow); };
$("#awakeLid").onchange = async () => { $("#awakeHint").textContent = $("#awakeLid").checked ? "Waiting for your Mac's password…" : AWAKE_HINT;
  await saveCfg({ awake_lid: $("#awakeLid").checked }); if (!st.awakeErr) $("#awakeHint").textContent = AWAKE_HINT; awakeUi(); showAwake(st.awakeNow); };
function showAwake(n) { const c = $("#awakeChip"); c.hidden = !n || !n.on; c.title = n && n.lid ? "Keeping the Mac awake, even with the lid closed" : "Keeping the Mac awake"; }
$("#steps").onchange = async () => { await saveCfg({ steps: $("#steps").value }); location.reload(); };
function openSettings() { awakeUi(); $("#steps").value = st.steps || "collapse"; $("#admin").value = ""; $("#adminHint").textContent = st.hasAdmin ? "Saved (leave empty to keep it)" : ""; $("#key").value = ""; $("#keyHint").textContent = st.hasKey ? "Saved: " + st.keyHint + " (leave empty to keep it)" : ""; $("#dir").value = st.folder; $("#dirHint").textContent = st.folderOk ? "" : "This folder doesn't exist yet."; $("#settings").showModal(); }
$("#setBtn").onclick = openSettings;
$("#setForm").addEventListener("submit", async (e) => {
  if (e.submitter?.value !== "save") return;
  await saveCfg({ api_key: $("#key").value, admin_key: $("#admin").value, folder: $("#dir").value }); loadOfficial(true); await loadList(); if (!current) { msgs.innerHTML = ""; welcome(); }
});

function connect() {
  ws = new WebSocket("ws://" + location.host + "/ws");
  ws.onmessage = (e) => handle(JSON.parse(e.data));
  ws.onclose = () => { setBusy(false); setTimeout(connect, 1500); };
}
loadState().then(() => { loadList(); connect(); input.focus(); showCtx(st.ctx); loadCommands(); fetch("/api/warm", { method: "POST" }); });
</script>
</body></html>
"""


# The app's icon (1024 px PNG).
ICON_PNG = "iVBORw0KGgoAAAANSUhEUgAABAAAAAQACAYAAAB/HSuDAAEAAElEQVR42uzdd5xf113n//c5937r9NEUS1ZxL7IkW5a7ZSux45aQQBIUAiEhBEJgF5awbIXfrvDusssSdoGFBRIgxAnZFEESUuzYcRPudtxtWe6W5KY2mvbt957z++N+ZzSSZVuWRtJ87/f1fDxm400x1ndm7j3nfT6fz5EAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA4DAxfAQAeLYAADAneT4CACzSARyF58Raq7XNf2f79j3PjqEhr/VL91mgXOv42AAAOGRWWjfj/7vRaM0+7+Ap69c7ggMABAAADuQ5YLR2rZne3E9v6q/1B7OIWHjBBQUbhvmxicDLxTxnAAA44C1/8u602bzb/eDNYwf3N1lntXajmQ7sD/G9DoAAAEArb/T33uS/5Wn94uXv6xuzk75g/Mk+UKePFcroPC+fMcZ44/yZ3theee8l33ymmJOMMZ2eNQYAAAfH+1gyGyUfT73FjUxD3j/grWkYb4w3/lFjNGpi52wm90SYy7st84vjWr8+fsuqgjeuBQgGAAIAAK39u73OTKf/G97l3myjv/CCCwpxo3PQqX6ic+qzMiu8/BIrs8TJdxjpFElexvQZayUvGWtnrE/2s2ZwXmz+AQA4xEX6jPft9L9vZr6DXfMV7OXjeEzWOu/c6zL2dePdqIx9TM69pDCz2cT1bbUg/8pbVBVYrVmT/M03DHlpvSMUAAgAAMzV3+W1a+2eNP+Nyf/8VauKxhTnNXx4unHxuZJOkjVLFPsTZTRobVBIagSsNLWp983FRbLR9/Ley0jycm/5HDHG8HwBAECHWgXg3mYwoJFp1gZMJQPG7HkNGzP9Tndx7OT9iKzdKOd2ygaPeW8eDxQ/VbPZV98kGEhCgWRt4SUx4wcgAACgozEUaKp8b8MGt+8Lef6qnyh6N77EmfA0L3e28e48L50uaZ61QdFYk6wH5JPTeu8lOdc8tvczFhXNRIDnBQAArXFjgJ9ZhuenWwCNsUk4YKdDAu+9fBw57/2IMeZJI/uw5B9rOPdkLPvM2KMbRt/0wOEtqgsBEAAAmK0T/v1s+BcuvaC/ngtXSuZCL3u2kc6R/AIThEHygnf7bvTdnk3+9Gk9zwMAANIeEOypKvDNdUAwFQwYY5KTABfLe7dT3jwqa+8xcg+F1v/41R/fsfUN65M1a4JmhQAtAwABAAAdyin/nrK7vUr6+89bszCM/LnG61JvtNJ7v9zasN9Ym2zynWv2Bfp4xguejT4AAHirYMDPqBYwxloZY+W9k4visrHmCck8aay/w0Txfa8/cudG7Xv7wJrbLdUBAAEAAB3gtT1rbrf7nvLPX7WqGLuOM73MVfJ+tTE6zwRhl2kO4Us2+9Mn+2z2AQDAoQcDe4UCNjC22T4gycVRLJmHjHS3l781DDN3vfrALbveUB3AQEGAAACA3njSv2FDPPPl2H/emoWZhq7w1lwi5y83RotNEMp7J++c5Fy8V1LP7zMAADislQJ+al6QkTGBsYGMNfLOy7t4l5e50xjdbl180xuqA9asCQkDAAIAoH1/99asCfbd9B+z8tLTY2PeZ+Wv9j455Zc0VdLvmyX9bPgBAMDcCQSMrIy1xgYyxshFjVgyD8n6DT4Ovr3j5IH79mpnXLMmpE0AIAAA2mOQ39KlXtfueeEdc9ZlS2Mbv9dKH/Ten2/DMPDe733Kn2z4LR8hAACY8y0DxoRTYYD3Tt77p+T9D7x/Qxiw3wMRAAQAQOtauzaQpJnJd/95axYGkT6616Y/KZ+TvI845QcAAC1eHeDl5ZJWAWumhgl67zcaY673zn5l+8O3PqaZc5DWbjTcJgAQAACte9o/4yU276KLumw5/KC15sPe+3fZIOxOTvrZ9AMAgFRLrieaCgNsIBc1YmPMfU76dhzq6yP3b3hZMw9P1q/3+157DIAAANAcHegXTf0bg2ddcpE15pNe9hpj7UI179eVc5GMjMSmHwAAtF0YMN0m4OJowsvcZoz92+0TuRv13A9r+1RRUhUAEAAAc/e0f2jZZcPKxh8wXp+UzEXGWnkXyyc9/eKkHwAAiJkBydrJ2tDYIPm3nN8ko6/Hxn9j14MbNmnvqgCCAIAAADjqG//p3v6hlZetMHIfd959PAjD4WZfv28m3Wz6AQAA3jwMMCYIrDFWzkU1yX5D1v399hOGb51ebxEEAAQAwNHd+K8NhlZtu8w782+N/GXWhoFLSvzjGSX+AAAA0AG1CHgZE9ggTHIB7x+P5f/EZar/MHL//ePMCQAIAIAj8/uSXFWT9PefdHVuuKv8MRnzm5JZIWPk4+ZAP2MCfr8AAAB0aFUBRtbYwMgYeRe/7GX+1sbZv9j22I+2EwQABADAYd/4Dy27bNhn4l8zMj9jrT3Ne9cs8xdl/gAAALOfBTh5eWNtYIJAPo63Sea7iv3/2fbYhicIAgACAOCwbfyt9KsmCIZ97ORdTJk/AADAkawKsDawNpBzcV3Gf9VE5n8TBAAEAMBh2fi7eOoKP2MlsfEHAAA48kFALGNCG4QEAQABAHDow/3eYuNPfz8AAMCcmROQDAzcbxCwZk2oDRtibg0ACAAA7XO3bCxJfave0xO6xm+x8QcAAGjVIMB8NW7U/+eux+9+musDAQIAYIqdvnJm6dLscG7g573Mv7dBeIqLIzb+AAAArRgEhKFcFI/Jmj9W3f7V9idu3bbvoQ9AAAC0abn/wFmXXmON/UNr7TLvnLyL2fgDAAC0dBBgAxsGcrHbbuT/27bajs9r48a6Zh4AAQQAQMolvWCRJA2vWLPMB/pDY+w1kpeP41jGGIb7AQAApGRYoLWhsYG8c0847/7dzkf++QZJtAWAAABIt3VWutZL8sMrLhzyNvP/yZrPGNmsd1EzAeY6PwAAgDRWBJggCCQj790NJta/2+fGANoCQAAApPFav+GVl37Ke/NfbRAscHGk5jUyAR8TAABAqnMAJ0kmCK13rm68+cN6EP7R7gdvHqMaAAQAgNI13X94xerzFQa/b0xwuXexvHOxjLH8HgAAALRTDpAc/tgwIx9Hz0hat+3hDV+XtFerKEAAALTikL+lS7ODmXm/Y6z5XWNt6KOIAX8AAAC0BcQmCEIZKx/HX49N9Nu7Hr77VTEkEClG2TOUylP/jRudNm70gysuuaoz0/GtIAjXeuesklP/kM0/AACA2vuwyBgr75yc8yYMlxvZj3cec1yt9Prm+yR5rVkTavNmQgBQAQDM9V7/vlXv6cnE9f9qrPkNSfIx1/oBAABAb94WYG1gbSDn4htd7P7VzsfufEZUA0BUAABz0NpA2ui0ebMbXHHJVYFx37Jh8F4fx07OeTb/AAAAeFPJXCjvXRybIDjFGPOJzvnHlagGABUAwFzTHNYy79SLuoJC+Pv7nPqHfEAAAADQoVYDcFMAUoA7z9HaP7/r1llt2BANr1h9flDM3G7D8Dd8HDsfx47NPwAAAPTOqwECee9d1IiMDa6ygb17eOWajzZvlvJau5YqalABAOgoXe83dNal62T0/xljQk79AQAAoFmuBjA2kI/jr1eqlV+f2PTALq4LBAEAoCNb8j+w6pL5NjZ/Z8PgKhdFkveu2b8FAAAAzOaVgc5mMoGP3bPOxb+449E776IlAGIIIKDD3LKyzmjzdfHgikuusjLXmyA4y0eNSMYYNv8AAADQYboy0MdxZKwdlDGf6Bg+bqJ06/X3SJq6gpoQAAQAgGaz5H/jRidt8INnXvJ7NrR/Y6QuH8dxs+SfahYAAAAc3psCnHOSApsJry4OL15qe4duq//zj0rcEgBaAIBZ7vcfOO2S+TY/XfLvGGQJAAAAHZ2WgNhmMiEtASAAAGbz53PtWqv16+PBM1dfbGyw3lg7v1nyz6A/AAAAHM0BgZEJglDeRF7xr29/+I7PN/dXRhLVACAAAPTOrqj0kvzQyks+YxT8ueRC71wsY2hdAQAAwFwIAZyMMSYIjYvjz+/oMb+e3A6wNpCSG6sAAgDgLTUfmGvWhINj/s9tEHzGx5GX955BfwAAAJirtwS4OL7LVfzanZvueI2rAkEAAOjArvjrXnpBfz6X/a4NgotdoxE3N/78vAIAAGCuVgPEJgwDOf+anPupbY/ecb9WrcrowQcbfDgQtwAA+9/8zzvr0nNzmfAGY+1ZPoqmSv7Z/AMAAEBz/JaA2FjbLWs+2jm4cFvpkfsebN5mxecDAgBg383/4IpLrrLGfMcYe6yPIob9AQAAoJVSgOZVgSZvbPiTHcOLxkq33nCP1q2z2rDBiBsCQAsAmPSfTPofOnP1p00QfsE7Jznn6PcHAACAWnUugLyzYTaI48Zf73jkjl/RnkHX3BAAAgCoTSf9rzXS+njwrEv/2Br7We9ilwSjbP4BAACQgqsCw0zoXXxjLXY/O/b4nbu1dm2g9dwQAAIAtN81f06SBs+65AtBkPm0i+pxc+PPzyUAAABSEwLYTDZ0UfxAzcVXEQLgaG/CgCNr3ToryfUsX903dNaabwQ2/LRr1COJYX8AAABQ2oYDhq5Rj0xgzs2FwS0DKy5cqfXJldd8OKACAOnf/F97retZvrovZ4MbbRic6xp1hv0BAABA7XBNoPd+d+zrV+165J4HpgZh8+GAAACp3/ybwJ7ro0ZDxmT4cAAAANAWIUAQBF4iBAABAFKs2ee0z+afk38AAAC0WwjgTBDYvUKAVasyevDBBh8OxAwAsPkHAAAAlJaZANbHsTNSX2CyN84769Jz9eCDDWYCgAAAqdn8D6y4cGUuDG4xgWHzDwAAAEKAOHbGqy8w5saBMy/+iDZsiAgBQAsAWn7zP7T80uUKzQZjTJ+PoljGBHw4AAAAEO0ATtZaYwO5Rv2TOx6/6zraASAqAKBWHPjXLPs3gflqc/MfsfkHAAAANF0JIOecd3FsgvAvaAcAAQBafNq/uVHWLPdRI07K/j2fDwAAACBJ8lMhgDHyxcDoxnlnXXgu7QAQLQBoxc2/CQJ6/gEAAIB3dDtAgysCQQAAtUJFCZt/AAAAYLZCgOZcLT4czAb6sTGLm/916lke97L5BwAAAHQwMwGMnHPG2qIxwU/nB469pXL7ja9o7dpAGzfSSwsqADBHfo7WrrVavz4eOnP1P9gw82HXqDdkTIaPBgAAANA7rQSITRgG3vkXa7FbNfb4nbvVrLblw4EYAoijuvlfsybQ+vXx4FkXf8EE4Yddox6x+QcAAAAOuhIg8FEUG2uOz1lzY/fSC/qldezfQAUAjrLmYJLBFav/OMhmP+vqNcr+AQAAAM1SJUAmE7gounfHo3delNyoZZrXBwCiAgBHfvM/dObqT9sg+Kxr1CIZw1wJAAAAQLNUCdBoREEQXjB41iWfl4zXmjUBB7kQQwBxVDb/y1e/x4Theu9iJxnLwwgAAACY1RDAeucaQSZ7bmFwgSnfd8etWrUqo9deYx4ACABwBKxdG+j66+N5yy46x4bBd+RdXt5LxlBRAgAAAMx+47b1LoqtDS/rGDz21dIj9z+gNWtCbd5MCAACAOjwto1sXKvupbW+bCb4kbF2geLYs/kHAAAADufsNmMkL2OD93cMHHtT6YE7t3A9IJgBgMN93Z+RrvW5TPgDY4PjfRTFbP4BAACAI7AWd957ea8w/P7wivOO1/r1sdatYy0OAgDocPT9J9f9rVj9V0EYXuCjiKF/AAAAwBGcByDnvLGm35vcN+evWlXUtdzuBgIA6DD0/W/YEA2defFngjD8FRc1uO4PAAAAOBo3A0RRZMPwnDgq/IV0rWveDACIGQCYnc3/+vXx0LKLLjRB+K3mxH+uHwEAAACOUiWAi10jyGTOLg4dO1a67467GQqIAxwmAejtqkT80LLzh3yYfUzSoLzzzSv/AAAAABwdXvKxsWEY+ejKkUfu+tHUwR0fDWgBgA7y9N9I8j7IfMXYYEjOOTb/AAAAgObCzQDWe+cD2a8MLTt/WOvXO/Z4IACADnLoX6j16+PBMy/+PRtmrvBJ3z9tIwAAAMBc2c8554wNhn2Q+Yok3zzAA8QMAOgd9f1ff33cf9bFVwQ2/FsfN2KG/gEAAACagzcDxJHNZE8uDh1ryrf+8DbmAYAZANBB9f0H2UdlNCTvPRUjAAAAwFzlY2PDgHkAEBUA0Ds7/bfauNEXjzn+WyYIVyienvoPAAAAQHP3bNfKXNU5OP8rpdtvmpw62OOzgZgBAL1F3//Qiov+sw3o+wcAAABabh6Abc4DWLOG/R5EBQD0Vn3/AysuXGlM5svexWpu/mkVAQAAANQi8wDC7MnFwWN3lu+/4z7mAUBUAODNaobmnXpRl1H4JRll5L1h8w8AAAC0VAgQuLgRGxv8j6Flq1dow4ZI69ax7wMBADSz9D/Q+vWxyZk/sGG4wsdxJGP4+QAAAABa7WDPe8mYLmd0nVatymjjRg72IIkWAEjTpf/zlq++PAjCP/NxI+LKPwAAAKCVWwFcFITZBcWGceXbuBoQBACYSgg3rtW8UxudQWi/L6lP3hsZQ0IIAAAAtG4IYLx3zphgdWF4wffL99/5qtauDbRxI7cCiBYAqI2v/NO1zuTMH5ggPNG72FH6DwAAAKSkFcCajPHB32rVqozWz7gvEAQAaMPS//Xr4/7lq99jbfgvXFyPufIPAAAASM9AQB9HkQ0zKwfr+d+V1sfJASDaevI72vV7v9Zq1Qt2sJ57wgTBKT7m9B8AAABIGS/JGVnn5JftfOzOZ7RundW11zIPQFQAQO1U+r8+Hqxnf9eGmVN8HMds/gEAAACltxVA+r+S1LwVAGIIINrBunVWf/EXbmD5JWdbY6/zPlZz88+DAAAAAEjnrQCxDcOTioMLd5Zv++F9DASkBQBtY20gLfWDK26+3djgEh9H9P4DAAAASnkrgDFe0pgawdIdGzdsa+4HaQUQLQBI8+A/rY8Hl9/8cRuEbP4BAAAAtcnhr3Pe2qDPh40/kOS1di0HwlQAIOXfb9OzfHVPzviN3phhee9FEAQAAAC0CR8bExjn4nftfPzuO6ZuBuNzERUAUAoH/8llvPuvCsJj5JzjZwAAAABor0YAGVljzJ9o6dqs1i/14mCYAABK3+C/9evdvOUXnWqt/YyPI678AwAAANR+AwF9HMc2CM8eDF75Oela1zwoBC0AUKoG/62Ph5ZffKOC4Ep6/wEAAIC25WSMjPfbq1F8xvjGe0cl+eYXRAUA0jD478yLrlQQXOkdm38AAACgrfeBznkThMfkwuC3JVEF0CbYBKoNqjw2rpVOKmQ7MvXvGmPmyXnJGKo/AAAAgPZtBTDeOy9jLigMLVxfue3GnVq3zmrDBqoARAUA1MqD/651g8WJn7FBeKqPY3r/AQAAABh5740Nskb6HUleGzdySCgqANDip/99qzLdgYv/n+T7lMz45BcbAAAAoArAyDtvrT29MLT4hvJtP3yFKgBRAQC19Ol/WK/8lgnCE71zsQzfcwAAAAB7qgBkbM7I/S9J0rV8KNwCgJb93nade3l/vlbdJGP65b3hew4AAABgbz42Nghi796969G7btfatYHWr4/5XEQFANRCp//y+Wr1N2wQDsg5z+YfAAAAwBv3/5JkZJ1fJ0lav5QWAFEBgNY8/X+6efrP9xsAAADAm6UAztjQxj6mCkBUAEAte/o/T845Nv8AAAAA3qIKwEuiCkBUAIDTfwAAAABUAUBUAECc/gMAAACgCgCiAgBH9vvZuWrNvEIj2sTpPwAAAICDqwKILtv16N23UQUgKgAwR61ZE0jyxUb8Lzn9BwAAAHDwVQDmP0kyVAEQAEBz9PR/w+2xTro65+U+4ZzzkmHzDwAAAOAd7CpM4F3sjTGX9K+89DTpWqd169g3pkTIR6D09P6vN/Fg4eKPWps5wUWNWMYEIq8DAAAA8E547xSGYdho/HtJn9TGjRwsihkAmFu/pUZr3hUM7mo8ZoLgdB87J0OFBwAAAICDaARIqgHqda+lY4/f+aLWyehaOT4a0QIAHe3T/0Ayft5o4xITBKd5F7P5BwAAAKCDPij2PrY2yGXlf0GS18a1HB4TAGBOaA7msLH5T5IxU4M7AAAAAOBgZwE4F3tJ/6Jz1ZoBrV/PgHECABx162Sla33fmRefIWMu8S72MibggwEAAABwSFUAzjkbhAP5evxBSb556xgIAHDU3L7GSvKh879ogyCUd7EoAAAAAACgQx8D4L3zxrtPS5I2vIsZAGIIII7y969z1Zp5hVr0pKwG5T3fVwAAAACzFQQ4YwLFxl++69G7btfatYHWr4/5XEQFAI6wpATH5+uND9owGJJz9OUAAAAAmM1CAGestTb2v8KHISoAcDSts5I0uOzGe02QOcfHkaP/HwAAAMCsRgBG8l4lZYNTdj54x2vNfSR9x6ICADqSV/9d6+adddMqY8NV3kUM/wMAAACg2R8G6OMgCDttI/o5SWIYIAEAjtY3MNKvGGutvBjIAQAAAOBwZADWeyfv9ItaujarDRuYAUAAgCOawq1fHw8uXdPpjXm/c7E4/QcAvKHJ71C+AADY806x3sXOBMEZ/ZmtZ0nySUUyCACgIzT8TybT+MnABsPJ1X8s1wAgPQst09yIG8nO/LJSYGf8q2n+d2d8WZN0ZUZOig/yK3KS82/+95/6Z5j5zzH1Nf3PzrcRAJSyYYAyVkFsPs2H0bpCPoIWtOFdTtogH/uPKWiO32ChBQAtNHq3uUme+lcvyfvkr2MvxbFkjHwcJRvyqbVXvE+3l7UygdkzhslIcl6mkJPtLCab+IMMIHwjkpus7D3mqfn33+8/h9nzvzWZoPluMlJo9/z19N/Lz7hi2jNGCgBaI5wOvIvljXn/vFMv6tq1fv0EwwC5BQBH5nvmB1ZdMt/U400yplveEwEAwJx6s87Y4Ku5uZeSjb0k34gl75PHd3OTbsJA8s3NezEnH8UKejsV9HUmIUBglV0ynJy6S1LsFAz2KBzokW8GBtP/fl+ngt7OZKNu3vEJj4w1cpW6ou2jyal+889gAitXqqqxdUfzn8NL1qqxdYdcqSoTBnKVmqLtozKBla/vCRF85Johh5GZ+ntmwuQfb6qKYPof1hMOAMCc5J2xoXU+ev/Ox+75vtauDbR+PfMARAUAdBjL/zdsiEwj+pgNMt0uakQyhu8jABytMv2Zm1bnpdglG+/YyTufbJzDQDJGtqcoeSkz3CeTCRXO61Iw0CNJyh43LMko6OlQ0NcpH8WyxZxMIZf8fU0zJJjJNUOEfTX/GczBnMs0/zdhZ0Hh/P79/rF14dK9l4PxnpYB34jkxstJWFCpK9q+WyYI1Hh5h1ylLlepqfHyTkle0WsjkvdykxX5Wpz8fZpBg6yRCYJmm8F+wgFPMgAAR6ENwEuSic2vSvq+1i/lYUwFAA6vdVa6VoPLLrzbBOH5Po5iBgACwJE40d97o+9jJ0V7b1pNNiNTzCno7VDQ3aFwfr+C7g5lFg0kG/5j+pMgoLMgkwmSk/Dmif50WX3s9pzoO5e0BEz/n/Z72r689gkg9vPPfIirvDcND7zfaz++V3n/1IyAZiWBmqGFmZoP4P30Z+bGypKRou2jcrWGold3KR4rqfHqLrnJiuKdY3LVuny5loQp8jLWSmHQDAns3t8XggEAOPwRgDFGXhOKw1N2bNzwOm0ABAA4bHt/WV0rN7Bi9SlG/nF5n+F7CACH8VTfOck5+SieLmE3gW322BcUDnQrHOpVONynzIJ5sp0FBQM9svmsTDE3vemd2vAqipMV0tSJ+V6babPP5t3P2Ny23PJwPyHCjPBi6s8VNMOBTLCnNaD5efl6Q75cUzxaUjxeUvT6bkXbdyt6bUTRrnG58bJcqbongAmDJBjYq2KAUAAAZv8Z72MbZgIXR7+44/G7v6Q1a0Jt2BDxwYgWAMyy29dYaYMz3v2kDcIs5f8AMBsb/j2bfR/FzVP95HIVm8/KdhQUzOtSZuFgstlfME/hvG4FvZ2ynXmZMExK35ubeh/Hyd+rXEsqJf2MDe/M+QDWvE0W38L57huGHb7Jn6dZ9eDjuLlXnzFt0BqZYl6ZrqIywbDMWcnMAR87uVJVbrysaNd4EghsH1Xj5R2KdozKTVblStVkGGLQrBYIgz2zE+T3VFIAAA4yA/CS82slfWlqQDmoAIAo/weAOfXGMzNOhmMn34imT/ZtPivb06FwqFeZhYPKLBpU5tgBBfO6ZDvysvls8r9v9tf7OE42sF576vHNvpteHHolgZ/xGU9djWj3bO6nWigaDbnJ6nQLQWPrjiQUeH1E8eikXKmWVK4GwXS1wPSQBKoEAOAg2gD8uOLMqbQBEACA8n8AmFsb/qny+0aUDMcLrGxXUeExSel+ZuGgsicco3Cor9mfHyanzVGzKqDZCrDfK/xwtI6f3hgMBHbPBt8a+SiWK1UVj0yo/uLrSSjwyk5Fr40oHp1IbmOwRiYTNtsQLIEAALyjNoD4kzsev+s62gBECwB0mMr/4w/aIEP5PwC8kw1/JlDQ25mc7B83rMyiIWWXDCuc1yWTzTSn18fyUZT0ntfqM0beT5XsWz7jOX0Lg6TYy8cN+VpjuirDZEJljh2YvmXBN6KkSuDlHWq8tE2NrdtV37xN0a5x+Vo1mUVAIAAAB9YGIPcRSV+mDYAKAOiwlP+7wWUX3maC8F2U/wPAzB5+L0XNwXH7bPizJy5Q9sT5yiwcVNDbmWzsnE/CgUYseffGzT5SWC0wo1IgDJJNfmCTmQITFUWv7VL9hddUe+5VNbZMBQKNJBDIZqavcpy+7hEAaAMw8m53XcGJY4/fuZs2AAIAzO73yQ+cdsl8k4mfkjE9zciN7x+A9j3ld80e/kYkGaOgt1PZJcPKnjhf2RMX7LXh981+f0VxcyNo9p5Gj/abLeD9ntkNgZXJhskmP3aK9w0EXnpd0Y4x+SiWCQOZbDh9g8Fe4QIAtNfD1BkbGmfin9j5yN3Xa+3aQOvXx3wuogUAh2jNmkAbNkQm4660Qdjjogan/wDa9pTf1eqSc7IdeWUWDip3+mLlTlqgzHHHKBzskQkC+alwoFaXr05t+Gd8gSBpeiBkson31fp0tm6yobInH6vcaYvV5b3i0UnVX9qm+ouvqfbUFjW27lA8UU5uaszNqA4gDADQXmGqM8aENvJrJV3PB0IAgNmyYchLkvH+sn1vWAaAVG/6fbNUv9485e8pqrjieOVOWajc6YsVDvfJduSTkv56Y69NHBt+HPSVkPsGAoWs8meeoMLZJ8nXGop2jav29MuqP/Oyqk9tUbxzTD6Om7MDwua8CFoFAKT+uWldMiD3Ip10dU7r19f5UGgBwCyV/2vVquJgLfeMrD1W3lH+DyDdm/56Q74eyeQyCud1K3faIuVXnKDMkiGFQ31J73a9Wf7vHCX90BFpGfB+z60B2VCSUbx7QvUt21V7aouqj7+gaNuoXKmatArkMoQBAFI/ZMWYwDtvzt35+B0P0QYgKgBwiNautVq/Pu6r5c401h7jfeyaY4kBILWb/szCAeWXHa/8mScqs3BAQVcxWWbUG/Llmrz8nv8t0/lxhFsGkqqURvIfFbLKLz9ehbNOlPvAhYq2jar6xIuqPvqC6i+9LjdRJgwAkOaANDaBDU0cXS7pIW3fThJPAIBD0vwlCo27xtgw8FEcyYjVLoAUb/pPUPa4Y2Q78vJRLF+P5EqVGdfxGYqgMHfaBWK/J5SyVpmFA8qecIy6rjpHjVd2vXUYwMwAACl4InrvJeffJ+mPuA6QFgBotq7/u+gWEwSXcf0fgJbVPP30jUi+2pDJZpRZOG//m/5aY09pv+VVBbXelYNT1wdmQ/la441hQKmatBLkMgwQBJCC6wD9rrrNnDT26IZRrgMkAMAh9v/PW3nRAhtpI9f/AWi9TX/ztD6Kk+n9xigz1KvCOacqfxabfrRxGPDki6rc97TqW7bJN5IqGJMJp6+4BICWuw7QRx/Y+dg932cOgGgBgA6p/1/On2eCTI+LG7HE6T8AzfnyaGNMchVfuSbvvIKeDnWcd6oKq05R7uRjFfR1Tm/63UR5z6affn6ktFXA1xvyUyFYs02g87KVqr/0uiqPvqDKA08r2j4q77xsPiuFAVUBAFrqOkDvzBWSvs8cAAIA6ND6/xWZdyuU5OQ5+wegOX3aL/laJFdvyBZzyq84QcXzTlP+tEUKh3slGblanU0/CAOqdSmwyp26SPkzjlP31eep9twrqjz4jCqPvKB4dDKZF5DP0iIAYK4HANY7J+P8xVqzJtSG22MKlgkAcDCSIRpGxp+dVP7zmwRgLk5Ht1Icy5VqkpGyi4amN/7Z44ZlwkC+Vk/+86mggE0/2j0MCJphQKUuLy9TyKh4zikqnnOKGtt2q/LA06o88rxqz73SHJSZTVoECAIAzL1nWjII0JiTOyfVOymzkzkAzADAQfb/dy+9oD9rzdMyZoD+fwCaY739vtGQrzZkuwrKLz1OHRcvVX7pcbJdBfl686o07/eemg5g/5rXA5pMKJPPyNcaqj3/qsr3bFTl4ecU7RyTCWcMDmRWAADNpTkAgVzs37PrybtvYw6AqACADqr/P+PNSmODAe8ilxyzAcBRnuTvm9eeea9wqE8dq89Q8fzTlT12IJlfVm3IjZeTkICNP/DO22iiSH6iIRmj3CkLlT99iaKdY6o+8pwmb39U9c3b5aNYtpjjOkEAc2gOgA2l6F2SbmMOAAEAdHD9/8aa85ObNeRkRAAAQEetdzmK5SoVmTBQfsUJ6rhoqfIrTlDQ0yHfiOXKM0r8Ax5XwKzMC2i2CARdBXW+Z5WKFy9T7emtKt+zUeUHn5WbLM+4QUDTVQQAcKSfXN57GeMvkDTVysynQgsADtzaQFofDyy74B+NDT/k4yiW4QYAAEd+E+JrdflGrKC7qMI5p6hj9TLlTjpWJhPIVepSHHPSD+gIXSlorUw+K2OM6i/vUPm+p1S680lF20dlrGkODSQIAHDEORlr5eOtxuWW7ti4YZI5AAQAeIf9//NXrSo2qpmnZYOF8s5JVAAA0JEpQ/aSrzXk41jZRYMqnne6OlafoXCoV975ZIJ5czMC4GjMCvDNwYCB4vGyKj9+RqU7n0iGBsYuuUrQWuYEANCRTCqNCbxvxOfu3HTvQ1q3zuraa3kIzTGcKM9J66y0wecGjj/BGPPbkg/Y/AM4Iv39klylJjmv7OIh9a69VH0/9x4VzjxRJhPKVxtSFO/p7wego9YiEMfy9YZMJlTupGPVsfoM5U5cIDdZUbxjTK5cS1oDaMkBcITmANggDGKveys7tj4iKdDmzQQAYgYA3s7ajUbrJR/75TYT5nzciCXK/wEcxo2/c3KTFZnAqrDiBHVddY5ypy2SzWflyjW5yXKy4bBs+oE5FwQ4L1eqSMaosOIE5Zcdp8aW7Zq45WGV731KbrwsU2heI+gYGAjgMEYAkqzxqyR9iY+DAAB6ZwMArdHZJmn78zRrADh8G/+ybEdenZcuV/HCpcovO17GGrlqXW6ykvz3KPUHWqOCp1yTjJRZPKR5n36fui4/W6V7N6p871PJnIB8ViZLEABAh20QoDf+LEmWQYDMAIDeSQvAtW7esgtvsDa4mgGAAA7Lxr9clS3mVTz/NHVdeY6yxx0jHzv5ai3J8DntB9TqQwNNLiuTyyjaPqrShkc1efujinaMEQQAODwVAMYYObfDdbiTRu6/f5xBgAQAeCcDAGuZTTLBIgYAAji8G/9h+UYsX6snjyA2/kC6ggDnZbKhTD6raMcYQQCAw/vQMTZWIzh/56Y7GAQoWgBwgAFAtVqcF5honuQIagDMXql/Ma/Od5+118bfTVaa/f3kjEAq5wQERj6K5cfLCroK6vnpS9Wx5kyCAACHgzM2COMgPl7SQ9q4kX2MuAUAb2XtWquNG33X4OKLTGB/MTn9N6zKARzcxt8nw8FMJlTH6mXq/9TV6rp8pWxHQb5SS64Is5aJ/kA7BAHWSM7JVxuyxZzyK05Q8dzTFHTkFb22S/HuSclamUwgKnYB6GBvArCBlfMvlHdsvUWDg9wEICoAoLcfAOgUnxmYUN7LyVD+D+CdbPyN5CU3WZEt5jjxB/COKwJsMSeFgRSzbgdwMIMA3ZmSxCBAZgDgba0NpPXxwLILr7NB8AkXRZGMIagBcGAbfyVTwE1g1bF62Rt7/KeuDQMA6U1nBEz86CHFo5OyHfnpNiIAOABOxlq5eFO+S2e/fO891eaWk7IiUQGA/Vrqm+/jJc0WPFbqAHQgpb2+kkzvLyw/Xl3vPV+FM0+Qr0ec+AM48IqAzoJ61q5R8bzTNH7D/Srft0muVEmCACmZEQAAb3nA7CVpwUQpzEumwn6GCgC8zfdj/qpVhUY1s1E2WMINAADe8olhrXytIV+tK3/6YnV/cLXyZxyXBALlKif+APQO+3cl52RyGZlsqPrmbRr//r0q371RMkamkJu+YhAA3vw6QBspcufvfOqeh7kJQFQA4C2X865Szg6GgQabMTsrdwBvFFgpiuUmSsouGVbXNeepeMHpsvmsXKmq6SGAAPBOVyKBlW9E8rWGMscOaN6vfkAdq5dr4vr7VHn0hSQcyGWStgByAABv3P87Y21Gxp0o6WFuAiAAgN70BgCj9esVWHu8saboXcQNAAC03wF/42UFvZ3qfd/56nzP2Qp6O+VKVblShY0/gNlrDag1pluL8kuXqHTXE5q4/n7VN29L2gIYFAjgjef/3khy1pwh6R+mhpyDAABvXn3Xz6cAYL99/qWqFFh1vvssdb/3PGWWDCcb//FyUhXA5h/AbD97TDJcVEbqfPdZKqw8SZM3P7RnUGBnoVnDSDkAgL1uBOyTJA0N8XAgAIDe4gpAa/wyYyxXAALQVLm/r0fy1boKK05Q1/svUGHFCfK1htxYKdn0BzwqAOjw3zIyXpbJZvYMCrz+fpXueiK5SaCYS0IA5gMA4ipALyMtlyStX8pDYS49zvkI5pCpdMy7433y8qRcBmjrJ3TyiHYTZQU9HZr3mZ/Q4L/9iPJnHCc3XpZvRMnGnycFAB3B+SPOy42VFA73ad6v/oSG/u1HlDtpQfJcimMCSYDKIdMMAucvvOCCgvR7zDUTFQDYn2Y65uWP5zcEoNzflaqy2VDdV5+n7g9coKCvO+nx92KBDWDODArMn3GcsqcsVOm2RzT23XsV7x6X7aAtAGjrCgB5yevYiUoux1WABAB4K2vWhGZXvcAHAahtT/2nF9XLj1fvT1+i3KmL5Ct1uYkyJ/4A5tygQFeuStaq6+rzVDj7ZI195y6V7nxC8j65NpAhgYDa8ypAY2zkuiSN8nHMHQEfwVzK0zf47o75vYHMf5VRvpmUsdQH2uzUP+gqqu9n3qW+j1+hoK8rGfwnz4A/AHP3+SXJV+uyHXkVLzhd2eOG1di6Q9H2UZlMOH2DCYB22dd4b2yY97Gur+zc8oLWrg20cSNPAVEBgH0EhUasWjbmkwDabMhfrSFFsTouPkO9H3mXwsFeyv0BtN6zLIrlx8vKn3mihk9brInr79P4D+6TL9dlivlkQCBDAgG1z8C5uM6nwBBA7M+6dckNANXsKTKmW8kUQE7/AaX9ei0jN15WZrhPg7+9VvN+7QMKujuScv9mVQAAtFZbgJUv1yTv1fPhSzS87uPKn3li8lxzjmomQG3RAOCNMZL1Z0uavu0MogIATRs3Nu/XUbcJbOh95KZr6gAolSdl1brkvbquPlc9H16toLMoV6pOD9gCALX6tYETFWWOHdDgv/6wJm95WGP/eIfiUlW2I5+EARQDAOmNACR52X4+CgIAvNVvSkAsDqgNemXdeFnZRYPq/djlKqw8Sa5cS0r+eQQAUNrCzoZkpK6rz1XujOM0+tVbVHn4OdliTgqCJAgAkNZpABxoEgBgv5plMdZH5xuTkffeydCiAaRyITx96n+Jgo683Hg5OS1j8w9AKa4GmNHuNHnLQ81qgEqzGoDZAEC6eOO9k/HufEnShnc5aQMfCwEA9tMuk+VTAJTiU/+hvU/9y1XK/XEYXyr+4MbJcF4DHaYQtN6QNLMa4GaqAQD2NiAAaOd9gmnIi544IJW9/udx6o+D6KBs/oXf5z/wMzbr+46M8ZICIxME7ywDmPrvei9F7o3/O6+9T2ln/t81U/+PZ4QNDigQTaoBPqLJm/etBmA2AJCK95eXjBTxYRAAYH82DPnmEMCV3njOX4AUTfjPLhpU78+/h1N/vOmIpL3+1Zg9b4AgSH6crJHCYM+P18yfH+/lZ27WvSRr5Cs1xZPld3b/enPzbzKhbGfhDf+sJrB730zhnLxv/s9iJx83/zlil5R0T1UhmBmvtf0FFlBbVwNcc65yy47T6N83qwE68snPmSMFAFr5VNN7L3mdMu/Ui7p2PX3t5J6UGAQAkLQ0Wf4ZM49lEZCChW0jkq811HHJcvX9/OUKejo59WeT39wMN5/yQXJdmgkDyRgZ29xcx07eOcl7xWNlyUi+Ule0bXcSHMWx6i9tSzbZgZUrVdXYumPPxtwnf+94tKR496RM8A7fKs7LFLIKh/r2nPYbyUdO4WCPwsGe5j+jV2bRYBIU1CMFfV0K+jrlo1i2uyiTa/65mmGFj5unulEk7/yeU96ZAQHhQHtXA/ybtRr/p7s1/t175OuxTCGX/JwDaM3xf0mq3dMIXGZGjRkIALDPbwplMkCLb/7dZEVBT6f6fvl96rj4DPlaQ26ywql/O2707Z5Nvgns9Abee8mXa3LliqLto/K1hhqv7JSv1hXtmlC0c1TGGDVe3dU84Y/lJirTZyc+ivd6cZh9QiXfrBIwgX3nc9WM5Ccril4becN/VN1nUNt0RYDzMoVc0scdO4XDfTK5jGwhp8zCAckYZZcMS9lQmaE+mXwmCQ6MSQIQ16weiOLkX53XXj0OBAPpD01ryU0BPT99qfIrTtDuL92o2rOvyHYX39h6AqCFNjc+MjbDLzABAN5iAckKB2jZkywvN15WYeVJ6vv59yizaFBuopz8Z2z+U7rZ93u+/4GVCTMzNsVOrtaQK1UU7xxXtHNM0esjinaNK941oXiirHh0Ur5cSypGYpecigdWZmqzmwmbh+NGppCd3hObmW0CXm+oqDRv8u8f8I9zYKRsuP/bnMw+QwanznRir3i8LGOk2jMvJ8GF1/RQNxMGkjWynQXZjrzCed3Jv86fp7C/S+Ex/QoHumU7CzLFXPI5er9PMOAIBZT+mwKyJy7Q4H/8WY39wx2a/NGDUhjIZEIGBALsbUAAkMoSAN5ugFr09Mp59a69VN0/tVrySRjAxj9F0/T32uwHyal+aCUZ+UYkN1FWY8f2ZKP/2ogar+1StHNM8c5xuVJVrtZINjDWJBv45gm9rJUpZPdsrmdu3Gf+9cx+aO8Pf8Lh33Iq4X6HB5owSFZ7QTC9R5cxe1VH+EpdUamq6NVdyR8jjqerJGxnQUFvp8KBHmUW9Csc7lc43KtwoFe2tyOpMDAmqYDYNxRozt1ACp6n5apMEKj/U1crd8pC7f7yTXLjZZmOPC0BQOvtbbzN5vnFnVsV55gr34d5p17UaYL4SdlgUdIAKnYOQIuU/IcDPer/1NUqrDolKdX2fu9haWjdDb+1Mplwuld/arMf7RhT45Wdqm/drsbLOxVt2y03VpJrRMkmxSb978nJd7MqYJ/N8JtvtNP+xptRSWDMnkqC2MnHzY391GcYBrJdRYWDPcocO6DsoiFlFg4oHO6T7emQzWWSb1nk5Kc++6kWDGNY6bRylY1zsl1FNV7ZqZG/uV7VjZtluwq0BAAtdf5vYu8bF+168scPaN06q2uvJQwQFQBo/oI0ApfJyvQ0V4MsWYBWKPkfK6mw6hT1f+pqhQM9cmOl5NSfk8gW3fA3T+ZzmWTj7r1cuabGyzvUeH1E9WdfUX3LDkXbm5v9WiOZmh8GSZlyYGUzub03tVObfMcdr2+8+WCfqoLAyASZ5NdnKizxXr5cVf35kmpPv5ysJzPhnlBgwYBypyxUZn6/wvn9CrqKySly3AwEonjP95ZQrrWCosDKTZQVDvVq8D98VGPf3KCJG+6XsqFMSEsA0AovV2OC0MVhjyRp40YewgQA2LvnMvTJ0RG/G4BapeT/I+9S909dJDnPoL9WPuHPZmSyoRQ7xRMVNV7apvqLr6n+8g7VX3w9Od2v1CXvkvL2qc3+9FV5M4b/sdGfvWsRZ/zOmSCQyZs9Vx/OCAUmb3tEJpdROK9L2eOOUWbRkLLHDSuzaEhBb6dMJpCPYvl6s0JAnpaBVnveWqO+T1yh7EkLtPs6WgKAltrjWM+QcwIAvOWgDNYjQOuV/Muz+Z/rpibYW5OU9DeH3E2d8Fc3blb9uVdV37xN0a4x+WojGb6XSQaQ2Y7cniuMpzf7bD6OytDF/YYCTtHOcTVeG5HuelImEyjo7VRm4aCyJy5QfukSZRYNKugsNO+gj5IKAeeaLQm0C6gFBgR2XHiGsouH97QETIVwtAQAc/khztOVAAAA1LL3VRfOPvmNJf/sHObmptE3T+OnBu2FgXytoWjnmGpPv6zaMy+r/lLzhL9U3RMOZAKZrsze1QKc7M/5UGA62DHJ1YRuoqLqYy+o8vBzGs9lFA70KLtkWNmTkkAgHO6T7SpO39igiOoAzfUAdt+WgB/en9wQQEsAABAAAMCssFY+iqR6pO6fuEC9P3eZFDlK/ud6aX8YyOaykjFy5ZpqT21RbdNWVTdtUWPLdsUT5WSvN3XC31Xc+3Tfs5loze//jPaB0MpkcsmtC84r2jmmxmu7VLr7yeQKwmP6lD9tsXKnLlLu1EUKejokI/laszqAMGButwT8wpXKLBrU7q/cLF+tyRRytAQAAAEAABz6lVS2s6C+z/yEOi46I9n4N/8zzK0BfiYTyuSSV1u8e1Llx15U5ZHnVH/hNTVe3SVfayTX92VD2Y7CPif8bBxSXQUys0JARnJOja07VH/+NZkfPqBwuE+ZJcMqrDhB+aVLFAz1yky1CtQbe98sAB31lgAvubGSOt99lrKLh7Xrr3+g+guvyXYXCQEAgAAAAA6y3HS8rNwJ89X/K+9T9oT5cuNlNv5zbGOXbPqz8s4p3j6q6lNbVHvmZVWf2qx4+6i888kpfzYjk8vsKednw9/2FQLJz0RWklc0Mq7G6yMq3/uUgt6OpCrglIXJ7ICFAzLZTBIG1BpUBmgO3RIwXlZmybCG/sPPaveXbkyqO5gLAAAEAADwjq/4Gy+rsPIkzfvV98t2F9n8a44M8pNPyvuzWSmwiraPqvr4k6o88pxqz76iePdk8m3MhTLFXDJZdeqUP2ZDgP23jJgwlMkkcx98taHy/U+rfO9Tsh15ZY8/RoUzT1T+zBOVXTwoGTOjTUAMENRRrtKqVGVyGc37jZ9S0N+liRvuTyo9wqD5zAAAEAAAgN6ktDR28jP6/X0jli9X2fwfzU2aS25ZMIWsTGAVj+4p768+/qKi7aNSYGWzmb1P/xjch4OZHxGY5NYHkzwPapu2qvrES7LfvUf5pUtUOOvEPW0CxsjV6lIUJ8fSliTgaMxpURzLl+PpuQCjX7lZrh7JZDNU+wAAAQAAvPmwP+O8+j91tTqvPEduvLRngQkd+dP+5kl+NiNXqqr29Msq3/OkKo+9qHjnqHzsZHLZGQP8KO3HYZgdUMgmgwSjWOUHNql8/6akTeCURepYfYZypyxS0NcpH8Xy1TrzAnSUKrdMcy7AZSuVWTBPO//024pHJ2WKDAcEAAIAANC+w/5qsl0FDfzmh5Q/fbHc6CSn/kfrFDYIZDuykqT6lu2qPvqCyvdvUn3zNvlGnIQChRnl/Wz6oSPQemKMbEdekknaBB7YpMqPn1Y41KvCuaeqsPIk5U4+ViaTka/Vmy0CVAUc8dktYyVlT1yg4f/yC9r1p99WddMW2Z4OQgAAIAAAgD0LxtypizTv196v8Jh+uQmu+DsaGyyTy8pkQ7mJisr3P63S3U+q+uRLchMVmWy4Z2gb5f042mFAMBUGSNHuCY1/9x5N3Phj5U5aoOKFZ6iw8iSFAz3y8YyqACqJjuBcgJqCrqIG//3PaPdXbtbkLQ/JdnfsueoTAAgAAKBNN/8TFXVcvEx9n7xStrMgX6LfX0fytN/aZFifNapv2a7K/U8np/0v75C8ZPOZ5Gov5/fu0wbmRJtAc4BgV3LDRO3pl1XduFnhQI8KK09W8cKlzaqAUK5Sk+KY9gAdoZaueiSFgfo//V6FA90a+87dyXBAaxgOCIAAAADUdpP+JTc6qa6rzlXfL10jX2vIV+ps/o/UUL9MKJvPylVqqj72gsp3b1T5oWemT/ttMafpE1dKd9EqtwkUsjIyiicqmvjRg5q8/RHlzzhOHRedofyZJyjo6ZRvRPK1Ou0BR2Soaywfxer56GUKers08sUbpGwoww0BAAgAAKD9Jv33ffIqdV19rnylliwGWYwf9k3SVJl/tGNM5Tse1+Ttj6i+ebt8FMsWc8lAv+kSf0Ct2c4SBjKZUPJe1cdeUOXR5xUO9alj9TIVzz9d2UWD8s412wPEs0eHeTjg7gl1XL5SwUC3dv3V9+QmqzKFLOEiAAIAAEj75t9H8d6T/sdKySKRBfjh2xAZyeQyMkGg+tbtKt+/SaXbH1W0Y0wmEyb/WT6bDPNjoB+UsqqAYjKwMh6d0Ng//rMmbrhfxQuWquOSZcqddKxMYOWq9eRnnzkBOmxzASYrKpx9sgb/9Vrt/NNvcUMAAAIAAEj/YKi6bEdeA59l0v+R2vjbYk7eeTW2bNPEzQ+pfN8muVIlub6P3n60VVVAKJPJSLHT5G0Pq/TPjym/7Dh1XX2ucqctki0W5Mo1goDDfkPAfA3/l1/Qzj/9tmpPb02eQ4QAAAgAACCFU6F7OjXwmx9S7tSFcuNlNv+He+PvvSqPvaCJHz6g2qatctV6Uubf2SzzZ9ENtWFVgJFsR0Fq/n5Un3hR2cXD6nzP2SpecLpsZ1GuXCUIOIxXvgY9HRr87Z/Wzj/5lqpPbZHtLFB9BIAAAADSNOk/d8qxGvjNDyno7WTzfwQ3/tXHX5T3Xjaf3bPIZqGNtv99SX4HbDEneam+Zbt2feEHmvjRg+q6YhVBwOEOAaoN2VxWQ7/zs9r9pZs08aMHZXs6CCUBEAAAQOtv/svKnbxQg7/9EdmOnHy5xub/SG78C7nk0gXn2fgD+20PaM7IyGfUeHmHdn3h+5r40Y/VdcU5BAE6vPNg5K36fukayRhN3Phj2Z5mdRIdSYBm785UEADg7S4W5pcFmKUFnpsoK3/6Yg189sOyxSzX/B32jf/9+9n4Ox5pwAG1B0gmmwzFTIKA7xEEHO4bYZo3MfR96mrJShM3PSjbkUsGwzKXBJilfQ0IAABAR2bYU9cVq9T3yauk2MvXIjb/s7VR0YFs/DlFAw76usxsRiaXfZsggKtLNRvXBHovX6mr/1PXKLNwSLu/9MPkVhJCAAAEAADQSpv/c9T3S9fI1xpJXycL5dnZmDQXxmz8gaMcBBRzya0BEs+3Qw4BJDdZVdc158pYo5Ev3kAIAIAAAABabvNfrSeLNxbHh1bB51zSo5zNqP7Saxpbv0GVR55LPlo2/sCRDwJu+rF61q5R4ayTkv9apZpsVg3PuoMLAZIgwI2W1HnlOZKRRv6WEAAAAQAAtN7mnwXxwYudFAay3R1qvLRN49ffp/J9T01f52fExh84WkHAzv+9Xvllx6vrfeercOaJ8rVGUvFkbbKhxUG/RzqvOEcSIQAAAgAwAxCYu4u20ZK6rmTzr9kc8NddVDw6qdFv3KvJmx5UPDop25GXLeSkmAcVcHRmcCRBgIxUeewFVZ98SR2rl6v7fecrc9yw3GRVimJmnsxGCOAJAQAuASAAAIC5efLP5n92NhfOy3Tkpdhp8taHNfGD+1R/aZtsZ162u5hUBTje6MBcuDXAFnOSlyZvfViVh55V55Wr1HXFKgW9nXKTlWTxTQvUwYcAV1IJAIAAAADY/Cud5f4mG8rks6o8+rwmvnevKo8+L5PNKOjtkHcu2fwD0Jyq1pEUdBfl6w2Nff12Ve59Sl3vO18dq5cn992Xa0kIwHOREAAAAQAfgaiSAVqUCaxiNv+zs4GwRra7qGjbbo1+6UaV7nhcip1sd1HeeTk2/sDcXj80bzqxvR2qv75bO//yeyrd9aR61q5R/rRF8pW6fBQl8wFwUCGAJwQAQAAAAEdvUTa1+e9n839o0/2LOSmKNX79fRr/7j2KRsZlOwqSaW4qALTM77SfruTJqPLkS6o++7K63n2Wen7yIgW9XXKl6vTEe7zzSjNJ2vW3N8gSAgAgAACAI78YY/OvQ5vu31lU7emtGvnKzao9vVWmkJXtavb5s64FWnc+QOxli3nJOY3fcL/KP35GfR99t4oXnSFFcXJbAEMCDzoEoBIAAAEAALD5b53BYV0FxRNljfzdbZq47RGpEScD/pynzx9IC5f8LtuuouLxknb8339S8e4n1fuzlym7ZDgZEthsAQIhAAACAABg868UDvnLZlS66wmNfutONbbukO3IS4WAjT+Q5t/9MJTJhCo/9Kxqz76i7veep65rzpPJZZIhgVQDEAIAIAAAgDnDsvnXIZ/6FxXtHNXur92m0p1PyGQCrvUD2u050FGQb0Ta/f9uVfmh59T/8fcod+qiZDYA1QCHGAIwzRkAAQAAzM5ia6KiritWsfnXIZz63/m4dn/tNkU7R2U7C8lClVN/QG3XFmCNbE+H6s+/qm2//1V1v/9Cdf/EhTK5gGqAgw0BvvhDmUKWKgAABAAAcMiLrPGy8kuXqP+TVyWDq9j866BO/e96Qiab2TPkD0D73gASu2TD6rxGv7lBlUdfoBrgYEOAq85V47VdGvvO3Qr6Onm+AiAAAIBDOfnPnbpQg7/14T0D6liU6u1O+EwYyOQ49QfwVs+K5LTadhffWA2QtfKVOtUAOoD2tPGS+n7ucvlqQxM3/XjPQFUAIAAAgAPf/PtyTblTFmro36yVLebkaxGbf719yb/tyMuVqxr58o80cfNDMvksp/4A3rpVaKoa4Bu3q/rkS+r/pfcqu2hQbqKS9LZTdbV/RpI38rWG+n/pGknSxC0PJYErz1wAcxCxLoA5+GQy8pW6gt5ODX72Q7Idefkqm38d4Ele5bEX9Pq6LyeL0K6CTMiEfwAH+Azp6VD16Ze17feu0/gN98sWsjKZkGfI24YAXr5aV/8vX6PCmSfKjZWongBAAAAAB7T5j2LZzrwGP/shBb2dzTJUNv96q9O7XEayVqPf3KDtn/uGGttGklN/5xlKBeCdVREVsvJRrJG/vUE7/vyfFI+XOdF+2xDAJM/bWqSBX/uAcqctYqAiAAIAAHjbU5TmlXSDn/2wcqeygDqgxXpXUdH23dr+B1/T6Ddvl8llk0CAxToAHWQ1QPOmgNLdT+r137tOlUeek+3pSOaIECq+dYDdkdfQv/mIwuG+5B1G9RoAAgAA2M/mX0a+Hqn/k1cpf/piufEym/8DKPkv3f2kXv8vX1H16a3NBbpnABUAzcZNAbaroHispO1/9M1mwJihJeDtQoBqXbazoIF/8QHZzoJ8FBMCACAAAIC9A4DmJOWPXa7uK89JBk+x+ddblvwHViPX3aQdf/ZtuWpdtphnUQ5g9p83mVAml9HoN27X9j/6puKxEi0BOoAhtifvc4MNGQAAAgAAaF73N1lR11XnquvqcxUzPOnASv7/x9c0/v17ZYs5mSCQHItxAIeB95JPBgRWHnlOr1/7ZVoCDuga27Lypy9W/yevkq9HkgwhAAACAABtLrRyYyV1XLhU8375vfK1BtdNvekC3L+x5L+bQX8AdOQCyM4ZLQHfaLYEhAFtR28aAlTUfeU56vvY5XLjJcmy9AZAAACgbZ9AVr5UU+7URer/xauSzb/znJDojf3+Jghk8lmNfJmSfwBzpCXgmxu0/Y++KVepyRRyPI/eJASIx0rquvpcdV11Lu1tAAgAALTxoKRGJNvFoKS3XWwXcnLVmrZ/7psa/969sgVK/gFoDrQEFJOWgP/yFdWffyVpCSAE0P6uCPT1SP2/cKXySxfLl6qEAAAIAAC04XV/PrnuLzymn6uS3qzctqdD9edf1ev/5StJz213cbodAADmQktAtG1U2/7g65q89eE9N5HwjNr/O+83eecBOLpCPoK5ZExSQc2JOnwcSPVqyNcb6v/UNcl1f5RE6s0Gbk3e+pBGvvwj+VpDtjMvxTGfD4A5FALEMvmMfBRr1+e/r/rW7er7uculRiwfRfS8a/9Vb9s/9w25aj2Zn0BYglTfJ8rPNxUAAMTE/4q6rjkv6YecZPOv/fX7F3Maue5G7fr89+WbC2xKawHMzeeWkwmsTCGr8e/do+1/+A3mlLzZ3Jvy1Nybq6UoZuYNAAIAACnf/I+XVTj7ZPX9XHMisuExpJn9/rmMXK2unX/2bY1/7x6Z6X5/EnQAaombSioPP6ttf/A11Tdvk+0sEALs+x4cLanj4mXq+dAlcqNcewuAAABAShc9vlRT9sT5GvjVD0iNeE9vJJLNfzGneDy5Xqt0x+P0+wNozbkA3UXVN7+ubf/j/6m6aYtsFyGA9r3+dqKsng+uVucVq+TGCAEAEAAAUMomIDci2a68Bn7l/Qq6i/KNSDLs/qcXzL3NYX//6e9Uf/5V2V6maQNo4WdaR16uVte2//5VTdzykIK+rqSSiTxzj0as/o9fodxpixkKCIAAAEDK1CP1/+I1yp44X26SK5D2Wih3FVS68wlt/6NvKh4vyRS5TxtACqqawkAmsBr54g3a/fVbZfLZpOqLlqYkGI9imVxGA7/2AdmugnwjJhgHQAAAQOkY+vfe89Vx0RlyY2Up5NGTDMb1sr2dmrj5Ie3403+Uq9Vlcgz7A6DUDDWVtTL5rHZ/7RaN/N0NMvlsMvmeECC5GaBSV2bBPPV/sjkUEAAIAAC0+uZ/eugfE//3DMsykslnNfKlH2rkizfIFnIsigGk83nnvIK+Lk3c8pC2/8+vJdffEXbueU9OVPYMBeRaXAAEAADUquWNtYbCgR7N+6X3Jgs99rbNa/6sbCGnkS/eoLHv3CVToCwWgNLf7tRZUOWhZ7X9f31Trlyj3WmvEKCsnp9arcKqkwnLARzeRw4fwdzYKklSfni4YOPMb8qYQnOjRCMYWvvHuhFp8Nc/qNwJC+QrNRY0zstkQvk41q6/uV6TtzysoKdDihmMBaBNnoHFnKLXRlR7aovyS5co6OuU6hED8LxkrFF+6XEq379JrlRNqsJ4N6DFf7KNsUby11V2vPKSNp5hpY38VIsKAABKZ+l/zwcvUeFsTjOmF77ZUK5a07b/8TVN3vpwcs0fp18A2kmUVALUX3hNr6+7TvXnX+OawKl5AFNVc7/8XslRNQeAAABAi/X993xwNZt/KZmGnQ3lKnVt/9w3VXvmZa75A9Dez8RiTq5c0/bPfV21Z15JQoB2H4K31/vzEt6fAAgAAHCC0bL3YVfr2v6HX082/10FKWLzD6DNQ4DcVDD6jSQE6OskGJ2uoFtNBR0AAgAAmvtX2zmneb/8XoUDPfK1Rnv3dTY3//XN27Tt97+q2vOvUuoKANqnNapS0/bPfUOlO55InpHO8S7lXQqAAACA6Ptvrc1/V0G151/Vtt//quqbt8l25Nn8A8D+QoBaXTv+5B81cfNDst1t3iL1hmo6BsUCIAAAMBf7FleeRN//zM3/M69o+x9+Xa5aZ/MPAG8VAoSBbDGnkb+5XhM3/Vi2p81DgKn36qqT1fNTF8tNlGkFAEAAAGAOMEa+ESno6VT/J66UfJufVMzc/H/u63KVukw2ZPMPAG8TAsgYmXyWEGB6lW7lJqvq/sBFyi87Tr5coxUAAAEAgDkQANQa6v/EFcosGpSv1tt3gfJmm3/n+TkBgLfjCQH2fr+qWR1hNe+X3ydbzCWfBRkAAAIAADpaJYoTZXVcvEwdFy9r7xLF2Ml25tn8A8BshwDdxfYNAayRr9SVWTSonp9eI1eqSpblOwACAABHY1FSbSizaFD9n7gymVJsTFvfaV1/aVvS88/mHwBmJQTY9dc/0ORtjySVAO16fWpg5SYq6rpylTouWS43wdWAAAgAAByla4r6P36lgt4O+UbUngGA8zK5jFypqp1/9T25UlUml2HzDwCHGgJYI5PLauS6m1TbtEW2u82vUY2d+j72nuRqwHrUvqE7AAIAADoq04m7rlylwtknte9pxPQd1nVt/8Ovq/7SNpmpHk0AwCzcDmDlo0jbP/dN1Z55RbarTUOA6asBu9X3c5fJ1xvMAgBAAADgSJX+15VdPJT0I1Zq7dmP6LxMprn5/9w3koVpJ1f9AcDhedbWtP1zX2/vZ22Q3AowPXdnskorAAACAAA6/KX/3qvv59+joDMvNdpwIvFep1LfUO2Zl9v3VAoAqLbSkbwZwNcb6vu5y2kFAEAAAEBHpvT/ilUqnH1y8/TBtF8AQl8qADBv5WhdvVuPaAUAQAAAgNL/I7L5V7IIZTI1AOgo3rjyDblKTSYM2i8EoBUAAAEAAEr/j8Rn4GS7O7T7q7do/IcPtPfd1ABwlEIA25lX7emt2vHH/yBZk2x+Pa0AVAIAIAAAIEr/Z3PRWdDEjQ9o4ob7FfR2sPkHgKP1PO4uqrpxi0a+dKNMNpTk2ysE2G8rAAkAAAIAALPwlGj70v/YyfZ2qHTPRu36wveTvlPv1X5HTgAwV57LsWxXXuM/fEC7v3qLbHeH5F3btgJ0rl4mV5oK53k3AXhzIR+B5mKTMQ9vzKEfSSPFsXp/7jIFnYX2O/1v9pzWntqikS/eIJPPJNGp43cVAI728znoLWrihvuUmd+vrveskpustFc/vJF8o6Hej16myhMvypVrMqFthtTAXNrbQFQAAFArnC6Uk9OFwsqTZ5wuqH2mTheyikcnteOP/yGZOt2OA6cAYM7uLZLBrCN/c70qjz6XDGZtp/YsY+RrkcLBXvX81Gr5WkMyLO8BEAAAOKgBQ5GC3i71fvQyKYrba8CQ9zKZQK5U1Y4//gfFo5MyhSybfwCYg1ezKhdq5198V7VNW2SKOcm59grrSxV1XXmOCstPkCtXk88EAAgAABx4AGDlaw31/NTFCgd7m6cKpr0WlZlQI3/3Q9Weai4oGfoHAJqT1VphoHiirJ1/8U9yExWZTNhegW3zj9rzkTWyuQxhNQACAADv5Mlg5MpVFZafoK4rz5ErtVlPZexke4ra/fc/UumuJ2SZ+A8Acz4EsMWcotdHtONP/iEJrK1pn/Zja+TLNeVPX6Kua85vv1kIAAgAABziQiobqucja9R281tiJ9vTocmbH9LE9ffJdhbY/ANAqwxt7cir+uRLGvnyTbLFfHsNw7NWrlRV93vPV2bxsHy1TisAAAIAADqAXsKqOt+9UvnTFstXau2zgHBepiOn2qYtGvnyTVKWi1IAoOVC3K6CJm56QBM3PSDb1UYhrpEUxQq6i+r90CXyhNcACAAAHMjgv3C4T90/ebFctd4+04Snhv6NlbXzL78rX2skE/+5SgkAWu55bot5jXz5JlWffEmmIy/Fvn1C/MmqihedoeLKk+VKNaoAABAAAHjz8kFfrav3Q5co7O+W6lF7Tf4PA+38q++q8epOJv4DQKvfDCBp559/R/HIuEyuzYYCOqfen3mXbCGbhB9kAAAIAAC8YfBfqarCmSeq45IV7TX4L3aynQXt/urNqjz0LH3/AJCGlq5cqHhkXDv//Dvy3rfPUEBr5Ct1ZY+fr+6rz2teC8iSHwABAADtfWJiAqvuD1wkE9j2GfwXO9muokp3PcHQPwBI1fPdJ0MBn3hRo9+4TbYjLznXPgMBq3V1XnGOwuG+9qvoA0AAAEBv0zNYUcfq5SqceaJcqdoePYPOy+SzaryyQyNf+qGUYegfAKQx5J24/r7kWteuYnuEvEZSPVI40K2eD10iV6lRBQBAksRqV3Owb23qCzhSi4RGrKCnU93vu0C+3miPzX+zR9Q7p11f+L7cWFmmI9c+g6IAoK1WvKFG/u6Hyi4ZVjjUJ19rg3dd81afjgvPUOm2R1R77lWZfIb5Njjy662Yj0FUAACYU2WCk1V1XXWOsscfI19tSMa0xYAk25HX6NdvU/XJze01JRoA2uxWAJMN5MbL2vWF78s71z7zAJyXzWfV8+FLk/YHXnMAS38+AqCNGSNfayh7/DHquvIcuck2GRS0b99/F33/ANAW8wCe3KzRr7fRPIDmgN/88uNVvHiZXLkmBQwDAAgAALTt5H9frav7fecr6O2Uojj9Q4Km+v5f3qGRv2v2/XMiAgBtEv4W9swD6C62T/jrvXo+cJFsLiNFvPQAAgAA7bn5L9eUX7pExQvPSAb/pf3av6m+/9hp119/X268LJMNJM9iCADaph85k8wDaGzdIZPPpr8nvhn2Z5cMq/OysxgICBAAAGjbRZCkng9fKtsOCyBpuu9//Lt3q/rES/T9A0BbzgMIFY+VNPLlm5Kqt3aoiDdWvt5Q9wcuVjjQLTW4FhAgAADQVqf/rlxTfsUJyi87Xq7cBtf+xU62M6/KQ89q7Nt3ts9VUACA/bwPCnveB51tMAfGSL55LWDnZSupAgAIAAConW6a9JIJrbrfd75MO0xC9pLJBHKlqka+8iP5djnxeWPBx4z5jya57cGYPX/9Jv9dAEjdM9E5mY68xr57t2pPb00qwlLfCmDlqnV1XrZS4fx++XqUvA8BtJWQj2BuL9IBHY57gScq6rp8pQpnnSQ3UU7/KYD3Mrmsdl13k+pbd8h2FeTb5PTfGCNrjIw18l7y3iuOY8VRtGfT772stQrDsPkjkvx3nXPyzEcAkOaZMHWnXV/8oY753Y9JYZCEAGndFBtJ9UjhQI96PniJdv7V92QzBXlPNRxAAAAgvSInW8yp+6pz5etR+o/Cm1OfJ+94XBM3P9gWpZ7GGFlr5b1Xvd5QtVZTo9FQGIayxqirq1N9Pd1yzc29NUbVWl27du+WvFRvNBSGgXLZnHK5rAJr5byXcywSAShdt8IUsqo9+7J2r9+geb90jdx4Od0DcQMrV6qq48KlGr/xgeYgxEx7zAECQAAAqC1P/8vquvxsZY8/Rm6yku7T/+awp2jHmHZ/7VbZXDbVZTZBYCUZVas1lSsVhWGoBccMadnpp2r50lN10vFLNH9oSAMD87RgaFBRc0MfWKvxyUltefkVjY1PatOzz+mZ51/Uw489oS0vv6ZypaJ8PqdiIS9jrOI45ncJgNITEhc18aMfq7jyJBXOOlFusiYFJvXBePdV52rnX31PRllqUAECAABK7el/Pjn9j+L0n/57yWQz2v21WxXtGJPtSufpv22GOGPjk3LO6cTjFuvSi87Xey9fo1UrV2h4cEDZ5qgHl/wYqBFFMzsA1N/fq1OOXywjyeoKxZJGxia0cdMzuuGWDbrljru18elnVavV1dPdpSAICAIAKDWl8cZo5Cs/0jEnLpDJhskNMSbFhwGVGlUAAAEAAHH6rzSW/k/e+bhsZz51m39jjAJrNTFZkpfXFe9arZ/5qZ/QFe9arWP6e+UkVeqRSuWKJpxvbvhNc/bf3ivbKJIqyZCAZEikNcrn87ro/FVac/4qjVf+pe6678da/90f6Ls/vEW7R8fU29MtSbQGAFDLtwLks6pv2a7Rf/jn9mgFiJLKB6oAAAIAAJz+Kx0n/3tK/002k7p1TRAEqtVqGpks6ZILz9XvfPZf6N2XXKSskSZqDY1MliUZWZvMAziQrCfYJxSI41iTpUjOe4VBoCvedbGuedfFeuTTz+h//+Xf6hvf+b6CIFBXR4ciqgEAqPWvBtyrFaBUS+8VuYGVqzALABDXAAJIe7lf9vhj5Kv19C5qpnv/95T+m2yY1LmnRBiGGh0b0+DAPP31n/yBvvfVv9EVl16kUrmikcmy4jhWEAQKAvuGk34dxDDBMAgkSeOlinZNlrX0tFP0xf/zP/Xdv/9rnbNyhXaO7G6GDLxSACgVrQDxREUKbboPxdutLRAAAQCgdpz8n/aXfOxkO/Mq3fVE6kr/rU2u9Nuxc5euumyNbvnW3+uXfuaD8jIanSzLWqsgCA5p06+3zJGSMKBUrmh8sqIrLr1IN3zti/qtX/sljU9MqNFoKGiGBQCgVm4F+Md/li3kpDS3OM2oAmiLwwEAya8+H4HmSuas/PBwwcbBb8qo0IyceQpjlq78qajz0jPVdcU58uVqenv/vaTQypVr2vkX/yRXqcmENhWn/4G1ajQaqlRr+k//5jf0Z3+wToVCQeOlyhE/fU8qA4wqtbpkjD5w+aU69eSTdMsdd2tsfFyFQo65AABa+vaY+guvqrD0eIXDfVIjloxJdeuDsVbl+zc2W+ZoA8Ds/UYZY4x8fF1l12svSWdYaSM/YKICAICOVIlflO5cyTnZQk6j//jPqm/dnpp+xiCwqtZqCjOh/vJz/1X/+bO/plK5qlqtrjAMj+ocAu+9dk6U9JGfuErf+tJf6oTjlmhsfFJhSL4MoFVXx0a+EWvkKzfJN+J0n4rvVQUwnyoAgAAAQDpe7Gek/8XuvEwxp9qmrZq89SHZjnSU/gfWqlqtqbOzU9/7+7/VJ9f+lHZOlOZMz70xRpkw1M6JkladtVy3fuurOuesFdo9On5UwwkAONT3SXXTFk3e9nBq3id624OC89J/UACAAABQ2k//O9rk9D+FJzbWGNUbDWVzWf3jl/5SF6xcrp0TJWXm4MY6E4Yanyyru7tL3/rSX+jMZUs1Nk4IAKDFK8r+YUNzQn42vRPyZ1YBnLBAvkYVAEAAAKBlX+jFc09L/+l/nAQdk7c+pOqmLTLFXGoWarV6XX907e/qwrOWa9f43Nz8TwmDQOVKTf29PfrC//p99fX2qlwuMxgQgFpypkwmUDxe0ug//rNM2p9jUwcG71klX4/SO/MAAAEAoDSXMAaBOi9aJu+cUnv67yWTDRVt262xf7pLNp9NxdTmMAy0a/eo/uNn/6U++dM/qZ3jJWUyYUv8c4+VKlqx9FR9+7rPq6urU+VKhRAAgFp1QF7p7idUfugZ2Y5ceqsArJWr1lVYeZLCwV6pHtEJABAAAGilcnhXqSm/4gTll58gX6mluPffyeSzGv3WHYpGxqVs2PL3NodBoJHRMb3vysv1H/7VZ7S7VGmJzf/Mf/7RibLOP2uZvvWlz6ubEABAi2+Od3/zNrlKQwpMy79j9Gb3UdUjhYN96rpspVy1lt4bgwACAABK46m4Neq55nwZm9LFSrPKwXbkVXnkeU3+86OyHYWWH9RkjFG1VteShcfqz/7g9xS16J8nDAPtmigRAgBo/Wq6Qlb1F17T+A/vky0WUlFl9uZVADV1vvsshYN9VAEABAAAWmYYXq2u7JJh5U5fLJfm3n8j+dhp7Ht3y8cuFQuVILCamJzU7/zWr+u4+cMqV+tzYtq/DnIwICEAgFQMBMxnNXHTA4q2jaSi0uytqwB6VTj75Ob6ga0CQAAAYM6/wX3s1HXFubL5XHqvLoqdbGdRpTseV+WR55Jrmlq8N9Naq/GJki658Dz99Puv1lilpkzY2ptlQgAASsNAwGyoaOe4Rr91h2whl94qAGPk65G6Lz9btjMvRY7vP0AAAGBOn4jX6souGlLHBUvlKlUpsOlcjIWB4tEJjf3gHplsJkWDmbx+91//ujoLecVxnIo/ESEAAKXktpnS3U+ounGzTCGlAwGnqghPWKDiuaeldx0BEAAASEv/nm9E6rhwaXIintbk3iWTmSdu+rHqL74mk89I3rf4rY1W4xMTuvzSi/Wui87TWCldG2RCAACpGLBbrWv0HzckrXWp7Y838s6p86JlMpkwvTcfAAQAAFq+d68RK+jpUMfqFXL1Rjp797yXyWdUf/E1jd/4gGxnSgYyGSPnvX7mg+9Xxlo5n74FFyEAAKVg8Gz18RdUuusJ2WJeilNaBVCpKb/8eOVOXti8EcDw/QcIAADMuQ1kra7iuacpM9wn1RvpPJ3wXiaT0fgP7lU8OiGFQcsPYzLGqFqt6cQlS3Tluy9Rqd5QkNLBS4QAAFr/fWs19t275Cq15FpApfQ2oSBQ56UrmhUABAAAAQCAufmyviTFL2vnZfJZ1V98TaV7N6bi2j8pKf8vV8q69KLzNNTbo3q9IWPSu9giBADQ8tcCvvS6SvdsTNrt0jhsd+pQ4ZyUHyoABAAAWrYvsR3K9Uzy/+z+5m1ylfRcb+i8VxiGeu8VlzVL/9O/yiIEANDKc2hMNquxb/+zop1j6bwWcEZbYeclK+RqDa4EBFIi5CPQ3JtuPvUFHPDPjZGcV+fFy2UyoXy1nr6yROdlizlVHn1elYeeTa5hSkHvpTFG9VpDC4aP0TlnLVc1imXbpNdy3xDgQ7/wGY1PTKpYKKTmBgQAKa24y4ZqvDqiyVseVu/PvFtuvJS+afnNwcLFC5Zq/Pr75RsuOTpkjYp3urcBFQAAZjmlrzeUGe5T4cwTm6f/Np1XHHqvsevvU5oOya0xqtaqWnb6KRoa6E99+f9bhgDXUQkAQK1zG00hp4lbH1K0YzS1VQC+1lBm0ZByZyxJ1hdt9H4CCAAAzNmE3tUa6rxkhYLeTqkRp6+C3HnZQk7Vx15Q9bEXktP/lFxLZKxRoxFp+RmnKWuMXBtet0QIAECteKqZDRXtGNXkrQ/L5nPpuJHmTYbvdl92tkxgOc0FCAAAHHVRrKCroOKFS+UbURuc/vtUBRzee4VhoBOPWyLXbAloR4QAANSKVQD5lFcBWCNfrSt3xhJljztGvtbgSkCAAADAUR3+V60rv+x4ZRYOJi9mTv9b7WBF1lodO/+YZN3YxusqQgAAVAHMQbGTLeTVcdEZyUEDbQAAAQAAHdURAJ2rl6f35DjFp//GGMWxU1dnpwb6+xQ51/a3LBECABBVAHOw1bCu4rmnpbfVECAAANAyw3mWDCu37Di5aj19ZXkpP/2XpDiO1d3VpfnHDKkRu7ZtASAEACCqAOb2sOFj+lU4+2S5Wp02AIAAAMBRuZ6n3lDhzJMUdHVIUczpv1r1AMkpiiKxnCIEAEAVwNxNAaSOc05N/ophgAABAAAd+Z68Yl4dFyyVbzTS15PXBqf/+/QD8DNNCABAVAHM3ZlDNeXOWKLM4qF0zhwCCAAAzPnhf6cvUfb4lE7lbZPT/6lZAIHlcUwIAEBUAcxdkVPQVVTH+Sm+dQggAAAwZ3fHzqnjgqUyYZC+k/E2Ov231qhWq2l8YlLWGKoqCQEAiCqAubn0sPL1SMXzTpMt5qXI8X0HCAAAHJE2vChW0Nup3OmL5eqN9KXwRvIu/af/3nuFYahdu3dry8uvKhsGyZ8XhAAA1LpVAA8r2rE7fVUAVvL1hsIF85Q9/pjm+sPwfQcIAAAc9vL/Wk2FlScpPKZfqqesD895mVxW9c3bVHtqs2w+m857lfcJAsbGx8Uy6mBDAMtEKgBz4WEuZQNFO3ar8tCz6Xx/OS+bzajz4uVSHM8ofwDQKkI+grlYQ8bDFG/9I2KMUce5p8lI8qnbNnqZwGripgfkqjXZroIUp/d3wlqp0Who07PPyyqpfCCaPdAQ4K/0oV/4VY1PTKhYKCiOYz4gAEf5FeZksqHGb35QHRcvl0KbsioAK1dvKL/iBAW9HfLVhhSYJPwA3nJvAyoAAOjg7uKNFA73KXfKwuQu3jRNj/dKTv+3bFfp3idlC3kp9qk//Q/CQM8894Li5kBAHGgIsFzfuu6v1N3VRTsAgLnBNd9jL7yq8gObmu8xl751yFCv8qctTt86BCAAADDnkvdaQ8XzTlfQ1y014pSV/zuZbEbl+zbKTVaTkxOl/bDIK5/N6aHHntDI+IQymZA5AIQAAFq9ks1aTd71uHwUp7JP3hijztUrCK0BAgAAh70/PhuquPJk+ShK3en/1ATliVsfbove/+Rb6pXLZbX15Vf15KZnlc+GcgQAhAAAWvtdXcip+vgLqj6ewptsjJGr1ZU7bZHCoV6pHokhNgABAIDDMRm/3lBm4aCyJ8yXT9v0Xedkc1lVHnomuUM5E7ZN21gQWJUqZd14ywZljEnmAIAQAEBLD+z1UazJux5v3tTjU3gbUZfyZxyfztuIAAIAAHOh/N/XIxXPPFG2o5C++3cDK1epaeLWh2QyYVsNjXGxUyGX180b7tR4taYww+aVEABAS4udbCGv8gNPq755m0wum7LXWjL4r3j2KTLWMgQQIAAAcLjK/wtnpbD833nZfFa1TVtUf+l1mVwmXeWSB9AGUCwW9OSmZ3T3/Q+qI5dV3AbtD4QAAFIttHKTFZXv2yiTDdPV1jbVBnDKQtoAAAIAAJT/650PAEj5wKS3rxY1qtdr+uZ3fqDAGAYBEgIAUBoG24Yq3bdR8WQlXYNtp9oA+mgDAAgAAFD+fzBX/23epvIDT6fvyqQDFMWxerq79d0bbtJjzzyvrkJejioAQgAAqXi/VVL5fqMNACAAACDK/w/uhCS5+q/SFlf/6U2HAQYaG5/Q//rzL8iYdpqCQAgAIMUpQFor3GgDAAgAAFD+/46FgeKJikpp7JF8h+I4Vm9Pt77+re/qtrvvV09HQVEc8ztACABAzLihDQAAAQDQNuX/jXSW/08tjJ54UY2tO5KFEcfeCsNA/+2P/kzVWl1hYJkHQAgAQC1+y025qtLdTyS33KTqmT7VBnAybQAAAQAAzdZVQrmsCitTWP6vZL8/eedjbHI11RHh1NXRobvue0Dr/vBP1VPIUwVACACgxVvdbC6r8gObFI9OSpkgPWH3VBvAqYsUDvfRBgAQAAA45GA9ihUMdCuzaEi+kaIAwEsml1Fj8zZVn3hRNp9tq6v/9DYDAfv7evVnn/+ivvmDmzTQ1aFGFPHBEAIAaNWkO5tR4/URVR56VjaXTVkbgJPt6VT2+GPkGuk7qAAIAAAc8fL//OnHKegqSlGcnmTdOZlsRpVHn1M8UZZCNmP7rhjzhbw++zvX6t5HnlBPZ5FKAEIAAC2dAkilH29K/ipVN/l6GWNUPPOkGakAAAIAAAf9Ui2k8aUaWLlSRaV7npTJZOgb1L75iFcum9Xu3aP6pd/8dxoZHVMxn1MUEQIQAgBo2Zk3T25WY/O2dM28aR5W5NJ4WAEQAADQES+r60hfWZ3zsrms6i++rvrUQojyf+3vVoDu7k49/+JmffgXfk0Tk5Pq6SoSAhACAFCr3npTUuXR52SymfTcemMkH0XT7Yq0AQAEAAAOYbBO/rTFKRys46XAqnTX48lcA8tC4c1EUayerk7d/9Ajet9HP6XHNm5SLyEAIQCA1qzqy2RUuudJuVJFClK0DI+TYL949slSHBMAAAQAAA4mAJBzyp+2WCYI0lMi75WcgoxOqPzY87JpOgU5jEMB+3p79PiTT+l9H/2UHnjkCfV3FRkMOJshQCchAAAd9uo3k8uo/tI21V94LV3Vb8bIR5FypyxK3usx73WAAABvb2zGBokvvhpOtlhQ/vTj5BsNydrUnIDYXFa1p7cq3jYqZULJ8f1+u6+oEamnu1uTE5P60Cc+o/seeVzzuB1g9kKALzdDgHJFgQ34meOLL74Oz5cx8vVIlYeflQlTFO5bI19vKLt4SOGCAfmpqkW+53zR4UkAAOAA++kakcJj+hXO729e/6f0lP9bo/JDz8rHjjJBvZN2gEiFQkHjExP60Cd+lRDgcIQAtAMA0GG+AScTqvzY83LlmhSmqQ3AyXYWlDtpQXPdwjYDIAAAcOATdRuRCsuOk+0sSJFLT/l/JlS0fVSVR5+XzWcp/z+IwYBFQgBCAAAt+x40uYwaW3ao9tRm2Vw2RUNwjeS8imeeJGMst/sABAAA3un1f7mTFiZ9dKmZ/u9k81lVH31e0fZm+T/rA0IAQgAAbbX6NvKNSKV7NzYHAaZnDoBrRMosHpbtah5eUOQHEAAAOLDr/4K+TmVPmN8so0vJG9QY+dip9NCzzcn/7P4JAQgBAKjt2gBsLqvqxs2KRyakMEjH69BIimIFgz3KLB5K1/oFIAAAcFgT9HpDmePnKxzqTU//v5eUDRVt263aM1uTskfKAwkBCAEAqP3aAJQN0vk+jJNKv8Ky4wkAAAIAAAd8/V8UK3/ysTJhmJ7eQOdksxnV0nbiQQhACAAAB1MR55zKaauIa65hcicdK5NJ0RoGIAAAcFjvCc6Eyp28UIrjFJX/J1/Vp7dM/zUIAQgBALTzbQC151+VK1WbswBSNAdg0ZCCvk4pinnfAwQAAN62f66vU5lFQ3JpKZ/zksJA8ciEqk++JJvNMP2fEKAFQ4BOQgAAs3cbQCaj6OUdqr/wmkw2k47T8rSuYwACABzenRJfbftlJNdoKLNoMF3Jufeyuaxqz2xVtH23lA2a/Y58zeZXHEcqFvIanxjXhz7xGUKAWQ8BPt8MAcoKpid388UXX3wd5FcguXpD5YeflQmD9MwBaFYy5k9ZKEVTc4z4frf3FwgAALx1//8pi1LWO+cla1R+6Fl55zgN0JGqBCAEODwhAO0AAGbpyt9sqMpjzyVtAGFKrgScmgNw8kLmAAAEAAB0oP3/UYr6/wMrV6qq9vwrEouBwy4iBDiiIQA/zQAO7p0vmTBU9PpuNV7f3dwsKxVtADPnAPg0rWcAAgCIBgC+ZuvLGLkolm32zaXm+j/nk+n/z7+q+is7ZTIZee/5fuvwFtpFcaxCoaCxiQl9kBDgsIQAXV1dKs0IAfjiiy++3tmXl0KruFRV5dHnZDKhvE9PBcDMOQDe8P1u5y9WHgQAAN4kMfeNSNnFw6lKzL33UiZU9anN8tW6TMApgI5COwAhwOyHAN+mHQDAbLwjA6vqky/KR7GMTcc70k9VNJ66SIqdDBUAAAEAgH0D8yQxz54wPzkFSEmZvAmsXLWu6saXpLScbhACEAIQAgDQ7JR+mmxG9c2vK9o+mrQBpOA9Ob2mOX6BTGBTs6YBCAAAzOopgAkCZRcPpyct914mDBTvHFN987bmwobvNSEAIQAA7PWeHJlU7cXX0vOeNJKPYmWO6ZftKsjHDAAGCAAA7NUv5yMn211U7vj5qen/987LZDOqbtqieLwsm6ZrjggBCAEIAQDMyhLAy8ur+tjzyXogJTcB+ChWONSrzIKB9Mw1AggAAMxm/39mfr+Ced3pmZhrkq/qpi3Jxp+XPyEAIQAAaO+wXFImVO25V+TKVdkgHdcB+tjJ5rPKnXisFEXMAQAIAADs1SsXx8osHJTNZeSdS0Vjo21e/1d/8VUpG9IDSAhACAAA+5sDEIZqbNutxrbdMmGK2uWcV3bxkGSsaAEECAAAvOElOZyel6STTCZU4/URNV7fLRvS/08IQAgAAG8amJerqj3/ajIw16XocOPYQdlsmJLDDYAAAMBslckVcsqdsCA1ZXLJ9X8ZVZ98SW6yIhOmo6SREACEAABmPwLwkjGqPvpcMhTYpKm9cZ7Cwd70tDcCBAAAZmMAYNDboXC4v/mCTEfy712s2jNbpcBy/R8hACEAALxVG0AmVG3z63Lj5SQ0b/X3pjHJAUdXQZkF81KzvgEIAAAcekIeRwqH+xV0FdKRkHsvE1q58Ypqm1/n+j9CAEIAQgAAB3htbuPVnal5b3qX/Lkyi4elKGYQIEAAAMAYI0VO2UVDMmkZlNc8yWi8ulPxzjEZrv8jBCAEIAQA8NbrgcDKVRuqPfeKFAapqJxL5gA4ZRcPy1ANCBAAANjTFp9dMpyaU3LvvRSGqj3/qlylLhPwqCEEIAQgBADwtu9Oa1R79uXk5Dwt1wFHsTILBmQKOfnYiz4AgAAAaPP7f5MBgJmFQ+kpjzNJOWNj63bJ8qInBCAEIAQAcEAHAmGgxmu75Cs1KTCpGJ7r41jhQLfCed0ScwAAAgBA7T4AMHaynXmF87rl4zS8GGdeZ/RK8zojSv4IAQgBCAEAvG37XNi8PndbSq7PnVrndOQVDvSkZJ0DEAAAOKQBgLHCed2ynXn52KVgAGAKFzCEAIQAhAAAjmiA/mpqAvTpQYDz50mxYxAgQAAAtPsAwFjZxcOy+Zy8c+koYcwEarw+kqoSRkIAQgBCAAC00B382iB7/PzkkIMlAUAAALQ15xUO9ycvep+SIUbGqPbM1vQMMSIEIAQgBABwRIfoviJXqaViiG5yE0CscLBXJhPQFggQAADtPACwWRZ37IAUp2MAoLFGvh6pvvl1KeTKH0IAEAIAeGdtdIGibSOKR0syoW39a3SN5GOncLBXtrMg7+LWb3cECAAAHNQb0XmZQk7hQI8Uu9YfjOOTQCOeKCvatlsmoP8/dSHAxwkBCAEAHP73aEXRtpF0vEebFQBBV0FhX5d85Pg+AwQA2Kt/mq/2+JLko1hBZ4peiF4yQaBox6ji3aWkdNF5vtcp+IqjWMU8IcBhCwGu+7y6O7tULlcU2ICfOb74auMvY4x8LVJ9647UVNL5qQOPec0DD9a87fXFUoEAAMCMkriBnqQkLm79krikdzFQY+sOuWpdxvKIEZUAOJAQYOVyffsrVAIA2LNGqG9+Pdk8GaWo5XFQimLmAwEEAECb3gAQxwqP6U+G4qSlV95I9c3b9kwzBiEADrwSgBAAEF0AM8L0WorCdOeVmd8vWUt7IEAAAKhtbwDIzJ+Xmpfh9ADArdsZAEgIAEIAADrEdrqUDAJM7aEHQAAAoG3L4dI4uAiEAIQAABioO0ttj7HCwfS0PQIEAGAKIF96ZxMAnUw2VNBVaP0rfmZeXbR9RPHopExomn8uvtL6FceRioW8xifG9cGP/wohwGEJATpVrpQVBJafOb74aqMvYyVfb6i+ZZsUpuTE3HnZfFZBR15yju9zu617QQAAiAGAsh15hYM98lGcjn55axXtGJWvNyRreOir3SoBCAFmPwT4ApUAQBuLto00E/bWvwrQx062s6BwXorWPQABAIADDQDknILeTpl8NrkqTym4ASCwary6Sz52TPglBCAEIAQAMBvv1LRMzffJQUE42JOKdQ9AAADgnb0HY6egp1O2mJd3ruXfg6aZ7jde3SUFDAAkBCAEIAQAcMiDAHeOyZWqMkHrDwL03suEVsFAj+QcIwAAAgBAbXYFoFNmwTwZm5LNsjXytbqi7aNSwKOFEIAQgBAAwCEJrOKxScVjk6l4rxpjpKi59gm4CQAgAADUflN+g96OpFfep2BicWDlJiuKdo3JBAHt/4QAhACEAAAO9b1aqiramaL3qvMKejqSQIN1AkAAALTXFYChMouHUnIFYLNUcdeY3GQlFaWKIAQgBABwNBlr5KM4Pa11RvJRpHCoT0F3R3MQIH0AAAEA0Da/fUY2m1GaShWj7aPytXrzBgAQAhACEAIAOFTR6yN7BgingMkEUshzCyAAANQ2AwDko1hBT4cyx8yTb0Qt/1Kfnlb82gg3AIAQgBAAAO/WN1//dHcoOz8d6x+AAADAO64CUEqGGvrYKdo5JlluAAAhACEAgNlpr0sGAbpyVcampG/eGDb+AAEA0EaM5KNYmeF+2a6ifOxavwfOJAOL4p3jlP+DEIAQAMCsrdSt4tFJ+Vqj+X71KbgKMEhmIFExCBAAAGqn6b7ZMOmDa/XTcp8sUFy5qniilJxQAIQAhAAAZumK3Ybi0UkpDe9X35yBlM9KjmpBgAAAaBfOKxjokUwayvl8Mqm4Wk8WKFztA0IAQgAAs3NYMBWwj5eaN+yo5VsGFTsFAz0yIS2DAAEAoHaYAWgk5xQO9sqk4VofL5kwULR9VK5U5QpAEAIQAgCYzRk7zqnx8o50XAUoSc4rHOxNKhpYLgAEAIDaabpPim42cLW6fL3Bnb4gBCAEADCbM3aclyvX0vV+9Z71AkAAALTJtt95mUyo3AkLpChu+QE409cUbd0h7xjoA0IAQgAAs/6OfXmHfBTL2NYfGuwbkbILBhT0dMpHMUEAQAAAtEdfX9qGFLlqXYo9V/uAEIAQAMBsV9mVa+mrbKBdECAAANrhJS7nZQo5Bb2dknPp6E+MnOKdY+npTwQhACEAgLnynrVW8XhJrlxNQd98+tZBAAEAAL11C4CT7cgr7OuSj13rn5gbSc4p2jHavKMYIASYqyFAGBICAC03LiiwindPyldqzRYA39otAM7JFvMK+1OyDgIIAAC87fs8ipO+N4b5AIQARzAEGB+fJAQAWrWCME0Fds7J1Xm+AwQAQFtM83UK+7pkO/KSa/GNs/cyYaB4rKT6qztlMiFX+oAQYI6GAN/5yhd0wvFLNEYIALTge3YyPe/Z5vXBmaHepB2AAwSAAABI9bs8dgp6u2QKOfk09b45dv4gBJirIcDIRFlnn7lct/3T13XOyhXaPTquMAz5cICWqrRL0c0G1ioc6mUGAEAAALTNLic902+NkavWuMoHhABzWBgGGp8sq7u7S9/+8ud11vKlGh0bpxIAaKEAwE1WU/WeTVUrJEAAAOAtpWUad7OML9q2W268JBNYrvUBIcAcDgHKlZr6e3v1+f/9BxqY169qrS7L8E5Ac/sWACMfxWps2Z6u23a4mQQgAADSP8PHSFGs3AnHyGRC+bSUzVvL6T8IAVokBBidLOvsM07VF//sc2o0GmR2QMtsmC1rIQAEAAAv8TnS0gAQAqg1ZgIE2jle0tVrLtZ//K1f18juUVoBAN61rIUAAgAAOpz3+qZlkE8YqPbC6/KNqHk/MUAI0AqDAUdLFf2Hf/Wret9Vl2tsbEIBi3GAdy1rISD1GAE8Vx+GPBTT+/31yU0A6RtquOfPB8z6j1gUq5gvaHx8Qh/8+V/Rt7/yBZ2/crl2TZSUYZq9DuZKUueSf/1vv/vvdMfd9yuOXHLVOL/DwJxcO6SuAiB2yQ1CrB049IKoAADSfJ+vtem7+5ZBPjgiOVM0oxLg07rvYSoBDu3X1mqiXNWZp52kX/zYRzQ2Pq6A32VgbpfMp2HdYCQ5p6CvS7aQ4ypAQFQAEJOJuCzN1/gqMAoHU3L3rZm6mqjSvJ+YGB9HIgTIT4cA3/7KX1MJcEj7CatyvaF/+xuf0Xd+8EONjIwqkwnTM2UcUIqqdspV+UaUihDAx0kAYIq55BahMKD8KNV7G2ZFiQoAoM0fhZFLzSTf5Gqibem6mggtNBOASoBD/R2u1ho6dnCefvFjP6PJ0iSzAACu3D1yLQCsGwACAKBdkvx0PUkY/gdCgNa9xdOqGsf60Pvfq3n9/Wo0Im71BOZmYpeuK3d5zgAEAAABAABCgCMdABiVK3UtPfl4vWv1hZoslWQtywMArIcAAgAAmpVBAGm7BYAKPhACtPw1Y1bS1e95t9zU9QAAeN+yHgIIAADo4Ev3nJct5hX0dSVDAE1K/lz0DIMQQK1+I0AlivWuiy/UgvnHqF5vpOeWEiBN64g0vG/Tuh4CCAAA7Ms7J1PIKejrkk9B6m2sla/UFO+eSIYSAYQALTsMsFara/Gi+Tpz2VJVqhVZZnsAvG9ZDwEEAAAoeZv+c1gjV64q3j0hWUsrAAgBWphzXqGk81etVBTFVAAAvG9ZDwEEAADE0BtaAEAIkNIqAC/pzGVnKAwDrvUEeN+yHgIIAABADAEEIUBKA4BG7LTo2Pnq6e6mCgDgfQuAAAAAAEKAtB4uRs5pcGCeisWCYkpzAQAgAAAAgBAgrZ+ZU7GY19DggKI4EgUAAAAQAAAA0IIhwC/rvkce10BXB6fb2n8LQBzH6uns0PzhITUaXAUIAAABAAAALRgCTEyW9MGPf1o33XGPivmsnCME2B8nKYoiNv8AAKRQyEcgZrvgiH5/PX8u4MiHAM4pn8/p9W3b9cJLW3TZ6gvEkHu95UAAz+82wBrxCK0feM4ABAAAAMwKa4yc9xobm9QX/vQP9emf/WmNlCoKuL7yTW/lspbPBgAAWgAAAGjBzf9kqaT/+0e/r0//7E9r12RZARvc/X9e1qhar2tiYlLWWqokAAAgAAAAoMU2/5/7ff3Kx9Zq10RZYRDw4eyH915hGGr36IRe2rJV2UxWngQAAAACAAAAWnLzH7L5f/MAIPncJidLajQYAggAAAEAAABs/lNbAZANA23e+rJ2jowokwmpAAAAgAAAAPY5NnRsEsDmPw0BgJX09HMvKI5iKgAA3rcACAAAaBau15I1qVmMmEwoW8yJaWFg89/6jyYv6e77f5xcBcDFXADvW9ZDAAEAgEO8W7sRyZVryYuv1f8ssZPt7lA43Ccfxc1NA8DmvyXL/7MZbRsZ1SOPP6l8Pi/HSSPA+5b1EEAAAOAQ0vvAyo2XFG3bLRMG6Thg857Tf7D5b3HOeRUyoe69/yG98NJmFXI5+v8B3reshwACAACajZI30m6Azf8cqwAIjNENt9ymOI5lKMsFwHoIIAAAgP2/xPkIwOa/lTf/+VxGm7ft0I9uv0MdxQ7FseODAXjXAiAAAID9bCAiNgtg89+q4tipI5vRD2++XS9t3qJ8Pkv5PzAnf1kdLXcACACA1vzNS8mvnpdMYJUZ6pOcl+F4Amz+W66lOBMGmqjW9NfXfbU5/I9AD5iLm/+gr0u2mE+uAkxD6bylBQA4GkI+gjm4oxLXLynV92w5uVIlFS89771krTJDPZKLJeP52cVhXi9aOe+am///zub/kE//Y/V0FfVnX/yqHn7scfX19iqOYz4YYI6V/nsXK+jrlCnk5CvpuEnIlWvyjcaMa0dZP6R7bwMqAIB23f9HsRpbtkmBTU2ZradfGEfs5J/N/2z3/r+6Y5c+92d/oWKhwOk/oDl9XUdKbgGQTBgo2rZbbrwkE1haGwBRAUBIxnMwvd9fr/SVvMV+z5+Nn10clq4ZI+eaZf9/xOZ/tnr/e4t5/c7/+Su9+urr6u/rVRRx+g/M2bVD7NN3KiLD2oECAFABAKB13t1Gip0yi4dlwkDe8ZTHYTr5Z/M/qxqNSPO6ivrG92/UX/7Ndert6WbzD8zxd2126l3LaTkAAgCgBQffKD1TxGxXIV1/JszNgX9s/jVbJ/89XR3a9OJmffY/rFMul+NDAVrgXRt0FZq9hKyFABAAAK0zNC+wqm/ZJh/FSaqfhj9XPUqmEgNs/jW3W4idsplAI7tH9alf/zcaGdmtXC4rx+8vMPd/f+uNVK2FGilbCwEEAAD0Zj1v8WQlGXjT6u88kwwADPuTq4m8c1zpAzb/c3jzbyR15LL6zf/4e7rnnvvV09PF1H+gBTbMyZW7/ZJz6dgwGyM3kZK1EEAAAOBt33thmJ6NskvuJjbFHFUAYPOvuXqFuFMmDNXTUdCv/rv/rPXf/p4GhgbVaER8OEArDFELrMKh3lS9Z02WWeSAuAUAaI8KAFeuyjei9IQAcSxFXB8GNv9ztee/kM9qfHxCv/yvfu//b+++4yW5yjv/f8+p6tw3T56RRjmNRhFJKKFAEogMwrJhbYLNj2Ab8LJer72w6/V6vV7nhM2CDRi8BkSOApGEEMo5a3LON3Xurjrn90f1vXNHcUaT7q3+vF8vWVYapL7VVfU85wm64Wvf0tDQoKKI4B+YM5yX76SkWsdI8l5xpUHVIEAFAKDUZ/FNGCjanpLdt8bIx062v6TM4mH5KKaUDwT/szH4r1T0pl99j754w9c0PDxE2T8wB5+zYUqes8YY+ShWe+N2KbBsNQBIAAA9ILDJb0rHZGKTCWRymbmdzADBf0qD/0qloje+/T26/a57tGDhAk7+gbn4nA0C2XyKnrPGSNzfARIAgHolm9+J5OqtFJW+GdlijgQACP5nYfD/hre/R3fcfY9GhofU7nT4cIC5uG63kJUJgnQ8Z1P5HgSQAADwrFl8KzdZU7R9TCYM5vw+X++8TBgoe8xCKXas8wHB/ywN/hn4B8zRbTtRrHDhoGx/ST6e49t2UvgeBJAAANCbpW8E/iD4J/gHcJiesTZdVXZpaoUESAAA2J/hN50N6Rh+Y4yRoljZ4xfLhKE8qwBB8E/wD+CQPmNzxy+WyaTgGdsdhtzZNpqOYcgACQAA+7v+xjXS1ftms6EUUAUAgn+CfwCH/hmbSdcspFYnWWtI9SBAAgDolRYA12glWe+5/uwzko8ihYuGZctF+ZgHOgj+Cf4B6BDO2cksXyjFcTrm7BiTDACk+R8gAQD0xhxALwVW7Y075KOUPMydl81nFZTyEi0AIPgn+Adw6IbmZTMK+gqpeL5OvQN1NnXfgSwHBgAJAKBnHupKzzqf2MmWCwrnD8hH8dyvagDBP8E/gNnyfC3lFc4fTNfzlb5/gAQA0EuBv8mEam/drXii1l2Bk45EgC0VeKiD4J/gH8AhDJRtIZeadwVjjXwnUnPtNikM5vwgZIAEAAAdSNl82noUs0vnSbFLR1sDCP4J/gEc9Rk7scL5A7J9RfnYpWPGjjGSd/x8ARIAgHqnny+wcpW6OttHu1n9FKwpcl7ByIBkLXN9QPBP8A/gkDxbncLus3XOH5ZPvf9M1hTtGE/F+w9AAgDA/vf1dSL5Vic9E/PjWJnFI8meYkr6eLgQ/BP8A9ChqBbMLBmRCWx65gZFcepWIQMkAAA8b1bfx06dLbukwM79gNlIPnZJmWK5wCpAgn+Cf4J/ADpEKwCXzk/HCkAvmTBQtGtcrtZMT1IDIAEAYH8CZnmveLyann6+OFbQV1Q43NftU+THTPBP8E/wD+AFvyg4L1PIKZw3IKXluWqM4smGfLvDQQFAAgBQD40B8FIYqL15Z2r24PqZLyoRw30I/gn+Cf4BHFxl3YzEegqeq1PvPp0UvfsAJAAA9GwWfO8mgJSUKoLg/6gH/zHBP9DTCYCUtdYZSS5F1Y8ACQAAPd8H57wyi0fYBEDwT/B/SIL/HME/0MsbAOJYmUXDqRmua4yRd07trbvTMf8IIAEA4EAyAMYa+WYryYQHNjUvK+GiIZlMIM+OX4J/HILg/zdmBP8dPhxAPbYBYFFKkupeMtbK1ZuKx6vJwQeAoyLkI5iFd8h9fo/U/pit6T4IKzLHL04KAOZyRVy3XzFcMKigr6i41uju+OVaTnfw7wj+j2jwz/cJ6I0NAC7ZAHDMfClKQ1udl6yVr7UVj1Uka7rvB9zTeie2ARUAgCjv87FTZ9toSlYBGvnIKRjsU7hgsNuvyM+5d07+30rwf9iCf8r+gV6bEeRjJ1vOK7NknnyUguepl0wQKNo9IVdnBSBAAgDo1VWAkqLto0rTiYXNZZU9ZkFKTixA8E/wD+AoPE/jWOG8QYXDfVJaEuqBVbRzTL7VTioAAJAAAHpuFWBg1d66Oz3rcLwkI2WXL6Lii+AfBP8A9AIPCKJYmaXzZQp5+Xiu9wjufefpbN0jHzsOCAASAECPbgII0rUJwBgjRU7ZY+bLZEN5RxYglcF/leCf4B/A4R2q65RbvlAmJdPyp9oe2QAAiCGAYAZgb0dUVvF4VfFEVXbRsBS7FOwtjhQuGlFQLjEIMFWXqpFz3eD/Lwn+D3nw/7YZwX+b4B/o7fJ/LxOGyhybonY6a+RbbUU7xvZuNeDVgBmAoAIA6LEeAJnAytWainaNywTB3L9JTg8CLCtcMMQgwDSd/E8F/39B8H9Yg39O/gExANDJlgopGgDYfd+pNhTtnkjH+w5AAgDAC3rOWyMfxeps3ZOakjjvnGw+q2xqVhcR/E+X/f/F/9J73k7wT/AP4LAPABzpT88AwOkNAONy1QYbAAASAAC1UWnaBDBV1pc/7VhKvwj+QfAPQAd2MKBOpNzJy2RLBbnYKRWldIFVtGuCDQAACQCATQAKA7U27JBvR6nYBJAML4qVWTpPNpeVd44fNME/CP4BHEDJfPbYBalJok9vPdqwgw0AAAkAgMEoJggU7RyTq9a7fXF+7g8C7ETKLJmnYGSg27/Iw57gn+Cf4B/A85f/O9lcVrkTl6SmjW6q3bG9cacUBGwAAEgAAD0+GTUIFFfqisarSV+c0jEI0PYXlTtxiXwnYhAgwT/BP8E/gP16fsYKFwwps3R+Sp6fPtkA0Gwr2j0hBYQeAAkAoMczACYw8vWmOpt3SWGQmnI/EwTKLV8kUe5H8E/wT/APYP8q6KJYmcUjsn1F+djN/Qo6L5kwUDQ6qWjXWHc1MD9qgAQA0NMJ/2TlT3vDjtRsAjDGSFGs7AmLZDKhvONpT/BP8E/wD2B/np25E5fIBDYdz85uq2Nn6265apMNAAAJAABTgwDbG3bIR+kYBDg1ByC7fJGCoT7mABD8E/wT/AN43jW6XiYTKnfqMampnpt6x+ls3JmedxyABACAQ1Eel6rseLePMRjqU3b5QuYAEPwT/BP8A9if5+Zwv7LHpue5OVXl2Fq/PTVVjgAJAACHZBBgNFpRtHsi2QSQopOM/MnLUjPJmOAfBP8ADmvl3LL5Kaqc81Jg5BstdbbslgKeLQAJAACSvGxg5WoNtdZskbLp6Jk3xkidSPkzj5fJZ5NhRiD4J/gHgGd+ZsZOhbNOlAmDdPT/O8lmQnW271Fn+x7ZTCjxKgCQAACg6TK/zoYd6TvNWL5Q4fxB5gAQ/BP8A8Cz8LGTzWWVP/3YdFXNBYE6W3bLN1pSYMQKAIAEAIDpITlWrY075TtpGQRo5CMn21dU7vjFzAEg+Cf4B4Dn6v+fP6DMknmpeV5676XAqr1xpzwrgQESAACeOggwVGfrbsXj1e6e3LmfJffey9hA+VPSM9GY4B8E/wAOR8Vc7rjFsv0l+cilomLOWCPfidRas1UKAwYAAiQAAMyIlGXCQPHopNobtstkwlRUySVzADrKn3m8bLmQvNRQBkDwT/APADPifyM5r8I5JyZT89MQKKf0vQYgAQDgkGfK22u3pydTbiXXiZRZPKLM4nlyEW0ABP8E/wAwM/x3sZMtF5Q7eZmUljZAL5lM+iobARIAAA55r1xrw3b5OC0DgLpzAMoFFc48Xmp30vFiQ/BP8E/wD+AQvYn7dkfZYxcpu3S+XCdKRfn/Pv3/aUlqACQAAByObHlrzVa5ybpMaFORLZ9abZQ//ViZgB5Agv/0BP9vJPgHcCiekVGk/GnHyOQyqVmZa4yRd17NxzZK1vDsB2aRkI9g1sWA6OE5AAoDRbsn1NmyS/lTj5WP2nO/ZN5IvtVW/vTlChYOK9oz0e0F5Go/EsF/pVrTxwn+D2nwP9kN/m/vBv9tgn8AL3j9n5fJZVV80anpWf/nvUxo5SZraq3fJmVCHvkAFQAAnjFWDqxcq63m6i3pmQMwtQ5woKzcCUtYB3iETl4I/o9M8M/JP4CDez5GCuYNKnvMgvQ8H6f6/7fsUrRrgv5/gAQAgOfsmbNGzcc3ybv0rM3z3ssYo+K5JyUnA2QADuvJv++W/RP8E/wDmM3Df5P+/8KK4xQMlOSiOD39/2Gg5uotcq2WTEC4AYgWADx/EwCZ0t6dAxCotT6ZA2Cn+gHn+AuBsSZ5yVl5goLBslyznbwQcCJwGMr+XTf4/xOC/0Me/P/6jOC/w4ezv/3NzxYggJ8vnX8yxqj0olOS539KkuNJ/79T8/Gp/n/Hey2xDUgAAHjOvbm70jYHIFlxGC4YUv705ard/ohMKc8z4TAN/CP4P9zBPyf/z/bSb42RsVbee3nvFcex4rh7qumTF0FrrcKQ14+5v+NFip7j52uk6WvBOUdS4Jmei+1I4aJh5U9dLt9qp6T8f6r/v67W+m3dmT/8uAESAACecw5AXGuquXqz8iuOT8rnU/BW4J2XDQIVzliu2q0PJScEvBUQ/BP8z/mgP7BWznu12201Wy3FnY5sGMoao76+Pg0NDsi55LturVGz1dKePWPJWjBuAXM2+nfOqf/Zfr6jY/JeijttmSBUPpdTLpedvlacc3yGRvKdSLkTlsgOluVrTSkNq/Km+v/XblVM/z9AAgDAAcwBeGJTt3c+Lb2ORmp3VFhxgmy5KB85hgES/BP8z1FBYCUZNZtN1esNhZlQSxYt0sozTtNZK07XSSccpyWLFmrevHlavHC+4m7AF1iryWpNa9dvUGAt8f+cjV2NojjS4oULtWjBvH1/vpWqNmzarInJih57YpWeXL1G9z74kDZu3qpGva5cPq9ioSBjTFI90MOfobxX8dyTpge3piLZ772UCdVcs0Wu2VIwUErNakOABACAw5o9b63ZqnisoqCQS8UcABkj1+koe+wC5U5cosaj62ULWckRAhD8E/zPmWvOJsO8JiYrcs7rpOOX6yWXXqxrX361XnTeOVq4YJ6y3YN9JynyUqcTTfeKe+81PDykU48/luA/BS0AnWf5+Z5ywnIZSfa11yiWNDpR0SOPPaHv3fQj/fDmn+uRx55Uq93SQH+/giDovUSAMXJRrGCoX4WVJ8q3O0mSPCXJfh/FajyyXgosrR8ACQAA+9U/lwkV7RxTe+1WFc89Rb7eSsVpuY+9bCmr4nmnqPHAaplijjYAgn+C/7lS6h9YVSpVeUmvuOoKXf/m1+kVV12hRSNDcpIa7Ui1ekMVt7dyyRjztEFxUSQ1SPylIlv93D9f361is8rn87rsxS/SlS9+kSY/8iHdevud+uLXvqlvfPcHGhsf1+DAgCT1TmuAkXyrrfw5JylcMJQ841NR/t+dY7RnQq0nN8tkM7T5ACQAAOxvBt11IjVXb1HxgtNTMwdgahtA6bxTNP6Vm+WiODWrDgn+Cf6V2nL/QK1WS+NjVV12yYv1Bx/5bV39ksuUNVKl1dFotT5dHZD8tj+/Jt/7dF8z5mnfr0otkvNeYRDo5Vddrldddbnuf++v68///hP6wle+oSAM1FcqKeqBagAjI+Ol8kVnyHTnIqRiA0C3grG9eZfiiYpMLkv/PzAb3yP5CIDZ20PXeGjt3pV5aZl63Ooos3yR8itPkG+203HqQfBP8J9SYRhqbHxCC+bN06f+/i/1nS/9q15xxWWq1RsardYVx7GCIFAQBCTz8NwbIqxVGCT3qclaQ3uqdZ1x+qn6zMf/Ut/+0md1wbnnaM/o6HQiKdXl/+2OwsUjKp53inyzlZryf++9FFg1Hlwj34lT898FkAAAcOSy6Bt2KN49nqopuklJqFHp/FMl51Oz9/hI9V97Efwf1uD/LoL/qWnu1hjt2b1Hr3r5Vfrxt2/Qu3/5LfIyGq/WZa0l6McLFnSTAbV6Q5PVhl5xxWX6/lc+r9/5wHs1Wamo0+koCILUVvj5dkeFM49XMNgnF8VKy7RfE1i5VkeNxzZIYUD/PyBaALCfgd8+v0fPzgGwQaB4oqbGIxvU/4r5cq2OTGDS9fIz1CfX6FY48KLwvFPX252O6rWG/vGv/jfB/+EM/tsR11q7o1a7rf/2Xz6i3/+Pv6U4jrWnUlMYhqkNzKCjNlRyvFpXEAT6iz/8L7rw/HP0wd/7mEZHx9XfX1YUpaslwDsvI5skwZWiJLj3srmMWht3qr1hh0wmk0wC5dEOJynmY6ACAMD+jVj2Xs3HN+z947S0AbQjhQuHlT99edIGwCHi8wZkzWZLmTCjT/39nxP8H47g/05O/ve51jIZfeKv/lT//SO/pVq9oWarrTDkzACHb86E9167KzX90utepa99/p914vHHaXKykq773NTzb9Gw8qel6/nnXdK62Fq9Ra7akCWxD5AAAPACTglyGTUeXqtoz6RsitoApioB+l9yDiXE+xmQ9ZXL+vaXPqt3/tKbCP4PR/A/QvD/tGvt+jdp92Qt/T3ZmDVzAjJhqN2Vml503ln66Xdu0IvOO0fj45OpST4Za+SbbZUuXqFgpF+uk6Ly/+76v9o9j0vWsOEHIAEA4IWvAxxXe902mVyK1ukYyTfbyp+xXOGiYfl2lJqXoEPdh91ud5TL5fTVf/tnXXze2do9WSP4J/g/YtdaJsOpP46sTBhqslJXf3+fvv5vn9LZK1doYmIyFfe9JLGfTcr/oyg9CfCp9X9jFbVWbWH9H0ACAMDBZtQbD6+TrE3PQB1j5DqxguF+lS5eId9sMy34WbTbbf3FH/83XXLeWdpDQEbwz7UG9cL2iUD1RkvDg4P6v3/7fzRvZFitVlt2Lj8nrJFrtJU/7RjlTztGrpGiLTheMtmMWqu2KB6rpGpwMUACAMBRWQdYv3+VXK0pE9rUTNQxxkhRpNL5p8rks0n/IPZdvzY6rt//yAf1zl96I6exBP9ca+i5JMB4ta7zV5ymf/n4X6rd7szpmNIYI8Vx8szLpeuZ5+Ula1S753H5iPV/AAkAADqYyak2E6qzbY862/bIZsJkmmo6FtrvPQ05JWWnITr4gVhjY+O69pqX6/c+/H6N1RrKMICN4J9rDeq1doBAuydretWVl+n3P/LbGh8bn5utAFNVb0N9qax6s4GVqzXUWr1FyoQk9AESAAB0EHl1E1q5akP1B1ZL2Uy69uo6L5PNqHz5WVIcp2cd0kGeErVabS0/Zqn+/s//WHHs0rUFguCfaw04wJkA47WGfu9D79err3mZJiYqCgI799r5Gi0VzztZmcUjcu1OeubedAcWt9ZsVXvTLtlchvJ/gAQAgINuAwhD1e95Ur6Vsl75qYnILzpN4YJBuQ7DAIPAqlap6Pf/04d03JKFqjfbTGAn+Odag3p5Ja7zyaPhjz/2eyoU8opjN6ceFd4lQ/L6Lj87GZiXoixbqt9RABIAAHSUsus2l1FrzRa1N+1MV3bdGLlOpHDBoEovOi3ZidzDLw/WWlUqNV126Yv11tdfq4lGSxkm/hP8c61BJKsq9abOPu1kvfPt12tisqIgCOZOu1uro+yJS5RfcVzq2t2mqxTv71YpUv4PkAAAwAP2uQ93ksFI5cvPksmEyVGPenv943/93Q+rXMwrjmMufoJ/rjVAUmCt6u2O/tMH36djly1Rs9meE2v0jDFSq6O+S86ULeblYycOKACQAADQ020AyTDAY1U4+0S5eqsnqwCCwKpSqeilV12uqy69SBO1xtw54SL451oDjkAg3Wx1tGz+iN759utVq1Zn/ywAY+TakcJFQypfdpZ8o5Wq5zfl/wAJAAAiy/6C+yMzofouP1smZf2RB1IL4ZzX9W9+gzKBlaOMkuCfaw14WutKM471ptddq+GRYXU60eyeBTBzzs3CodTNuaH8HyABAIAH7UFPSA4XDadrQvL+nmw1Wzrh+OV6xUuvUK3dmXNTrgn+udaAw58AMKo32lpxygm66vJLVK3VZvfgym5yO5Wbbij/B0gAABCldodgR3LflefItzo9VUoYBFaNRl1XXnaxFg4NqN3uzIneVoJ/rjXgaDwLraRrXn51t5/ezOL2tpYKZ5+o/GnHpm74H+X/AAkAADpS2fatam9MX7bdWCPfiVS+dKVsuSAXud750TqvMAj16le+TM57FrET/HOtAXqOJFYU68rLLtbixYtmbRIrGXDr1NcdcJu28vikKrFO+T9AAgDAkXjgNh5Yk74Hrkl6JbPLF6p86Ur5RkvqgdJkY4za7Y6WLFmkF517tppRLMtJCsE/1xrwrNdxq9XW8mOW6JyzVqjRbMy+69gYuWZbuZOXqXTRGXL1pkyanmdTBxJrt1H+D5AAAKDDXXKXzahy60Ny1Ua6Xii6ZyZyTn1XniMTBj2xEtBao2arqTPPOE0L5w9Tkk3wz7UG7E8li6SLXnSeXBTPuuvYWCPf6qjv8rNk+4vyqato85INVL3lQfl2pyc39wAkAAAc0ax7e902tdZskc1n0hUk9+BKQGOM4k6ks1acoawxTGQn+OdaA/bjWvaSzj5zhWwQzK7D55mr/y5dKV9P1+o/eS8TBorHK6rft0oml+mJZD1AAgDAUcu6Gyv5Tkf1e56QwjCpCkjZwYIJAg2+5pLkpcmnv6ojCAKdeMJxct0XW+xv8P/uGcF/hw+Haw09lADoxE7HLFusgYE+RdFsWQfYfUY3W+p/2Yu6W23StfpPXjL5rJqPblC0c0wmG1L+D8wxIR/BbOOU5GW4meJZnr3Oy+Qyqt72iAZff7lsIZtMQk7LC0Z3cnJ+xXHKHr9IrfXbZPPZ1J4weO9lrNHSxYv41h908M8nyLWG3kgASJFzmj9vnkrFgkbHJmRtOCvuAT5ysuWCyhevSO1GG++8Jn92n7yLldRicEfB82SNFPMxUAEA4KDK77Khou2jaj6xUSafS92z18dOtpDTwDUvljpxaieVG2MUx059fWXNGxlW5Jw4lD3Q4J+yf6419OY9walUzGvB/HmK4mhWVLSYwMrVmypfcqayxy2Wb7VTdvrfff/YOabmoxtS+f4BkAAAMHv7H71T9Y5HJXn5lD2Bp1+iLlup3IlL5Zvt1M4CiONYA/19WrxooTqxoyyb4J9rDdivhFasgXIpuZ47nVkRZ/vIyZbyGrj2EilKYfK6W4FYv2+V4vFKMqyX8n+ABACAI9QGkM+pfs/j6mzbI5tN3wqevS9SF8t3olTvK3fOJT2sXNoE/1xrwAE1TSb9/7Po9P/Ss5Q7cYlcM4VDbK2Rb3dUveUBydKuCpAAAHBEy/BsJlA8VlHttkdk8ll5l9IqgEvTXwUw3dQKgn+uNWBOXs+pT1o7L1vIqfn4JjWf3CRbyDH9HyABAOBID/RSEKh2z+PyzXY6Bw31SBWAMUaB5XZM8M+1BhzQ9SzNiuv5qaf/aUxY98I7B0ACAIDIxlMFcNhvwtao1WppslKRNYZ2SoJ/rjVgP6/nZrutSqUqa+1RvZ5Tn6yerjqcTG3VIUACAMDc68cLbOqGAab9xcp7rzAMtXvPmDZu2qJsGCSnLAT/BP9ca8DzXs9j4xWt27BR2Uz2qF3PPXH677xMIaf6vatSO3cIIAEAQHNmIm8+q9rdjyvaOSabCVP3UO6VWQATk5M9P5iN4J9rDdjPA2lZY1St1tTpHN0hgL3QqmaskY9iVW65XzJK5WEDQAIAwBwqywsV7RxX7e4nZPK5VJblpfkFy1qjqNPR40+ukp3qsyT4J/jnWgOeswIgGwZav3GTdu8ZVSYTHpXruRdO/+W8bC6r9tptaj6ynuF/AAkAAEf9RUheygSa/OFdco2mTJC+r3WaqwC897JhoCdWrVHcHdJG8E/wz7UGPM+1LOnJ1WsUx/FRu5Z74fS/F94xABIAAER2niqAI9lbmcvmdO8DD2rPROWonWQR/PdA0NTj1xqUqs1/XtJtd97V3QLI6f/hrTIcS3WVIUACAEc71cpv/HbAvxlj5DuxKrc8IBmTyv68faoATlgq12jtfQucw78555XLZrVx41Y98tiTymdDuR55wdon+P+Vd+v2O+7RyPCQOu2I7zXXGvDs5f/ZjHaMjuve+x9WLpeXi/2R/T5J8h0nW0z56b/zMvmcanc/oWhHd86Q89xP+e0FfWdAAgDAoXxIx06mmFft9kfV3rBdQT6bzgm9sZMt5DT8tpfLpOihEgRWjXpdN970I2WM6YlT2acF/5z8c60B+8E5r0Im1G133KN16zaokM8d8evY2CQhPfDaS5U7aalcI53DaU1g5RpNTd50l5RhcwhAAgDA7Poyh1auWlf11oekTJjOMr3uS1fxRaeqcM5JcvWmZG0KXmidcvm8fviTn2my2VKYCQj+wbUG6JkrAAJjdONNPzo6/f/GyLUjhfMHNXDNhfKNlkwKg385L5vPqvnwOrXXbZPNZRn+B5AAADDrSvVyWVV+cp/i8apsJkhnFYBPCi0HX3+ZTJiO/0bnvIrFgh557EndevvdKuWyimNH8A+uNeApwX8+l9GG7bt0009+pmKpdMSvX2ONfLOtgVddpHD+oFw7klI5UNNL1mjiB3fJR7HYHQqQAAAwC4f1mGxG0Y5R1e54VCafS2cCwBq5WlPF809V35XnylXqqZhKbK1Ru9XSl77ydQUpneNA8M+1BhzcPcSplM3oxpt+rPXrNyqfzx7ZsnRrFNdbyp2wRAOvvUSu3pSxNp3vE/msWqu3qPnQWtlCntN/gAQAgFm7sMcYVX5yn3yU1lOJ5CXMtzoafP1lCob75Dpz/3QiimL19ffr69/5vh54fLX6ink55wj+wbUGJDGpMmGgyWZL//fTn1cuf3SuW+O9Bt/8EtlCTj5yqTwZTyoKM6rc8qDiiapMSLgAkAAAoFnbs1fIqfn4RjUeWCNbTGnW3hi5ZlvZE5do4NUXy1cbqTiFCcNAkxMV/fnf/INMigbnEvxzrQGH4j7SV8jpM//2Jd33wEMqlYpHdotFYOWqTRXOOVnll5wtV2umovrsGVf/ZUNF28dU/fmDMsU8q/8AEgAAZndwLPk41vi3bpV36TydmJrC7KsNDbzqxcqeuESu2Z7zFQ9xHGtgsF9f+PI39OOf36GBUkFRFBP8g2sNovc/oy279ujP/vofVCwWj/zpf+xkC1kNX3/13lV4aZ0nlM9p8od3K9o+KpsN09lOCJAAAKC0VQE8sj7dk3uN5DqxguE+Db7hcvl2lIpJzEZSGAT6oz/9SzVabYWhnbOrlwj+udaAQ9n7/2d//XFt2br9iPf+m8DKVRsqX3628iuOl6+3Urn2T5LM1EahXzwkk8tw+g+QAAAwd3b3tjTxvTukTKC0HlWYwMpV6uq74hwVzz1ZcbUx59cCxs6p3FfSrb+4Q//tf/2FBgp5RXE8J1/YCf651oCD1elEGukr6ovfulH/+MnPaHCw/8hWq0yt/Zs3oKG3XiXfSG/w72MnWyyo+ouH1V6/XSaX5fQfIAEAYO48xPOq/vxBtVZtlsmn+CHuk7VMw7/yMtlsRkrBMLMoijU0PKS//fgn9cVv3ah5faU5FTjHzqmQz2pykuCfaw04uETiQF9Jj6/doA/97keVzeWOztDZRkuDb7lSmcUj8u30Dtg1oVVcqWni27dJYcB0EIAEAIC5V8bXUOWWB9NdxmeNXL2l/Irj1feKC+RqDSkVg5m88oW8Pvif/qtuu+9BDfSV5kSPtnNO2TBIgv+3EfxzrQEHcS/JBBodG9e73v872jM6plwue2QH/1k7/Xzpf8UFctW0PF+erX0wr+ZDa9Vau1U2n2P1H0ACAMCcG+RTyKn68wcVbR9L9yCf7gnN0FuuVLhwWL7VmfMnNM55ZbPZ5OX3fR/W6Pi4ioXcrA7MnHMykkq5rD74nz+m235xh+bNGyb451oDDu5ectsdGhjoU3ykW1S8l5FSVWGm5xkgPPGDu7otDgT/AAkAAHN0lc+oJn94t0whl94qgKkezeF+jfzqK+U7USq2H8RxrP7+stas26A3/sq7ValUNdBXVCeKZuW/ayYMNVAq6L0f+a/60le/qZEF89Vud/gucq0BB30vOeKJxO7gv/5Xv1jFc09Oqstsik//i3k17l+txn2rZAuc/gMkAADM6SqAyR/cpWhnuqsApqY0973kbJVedFpqSjWjKAnM7rz7Xr3qzW/XAw8/Ouv6tDudSH2lomq1mq7/jd/WJz/9eQ0NDSoieORaA+bivcQY+VZH4cIhDb3lSvkUrJl93tN/51K/PhgACQCgd6oAdo5p8qaUVwFM/SdHTiPvuEbBQFm+E6fiRSaKYg0ODurBhx/Ra677NX3vJ7doXn9J3nvFR7Ek1XuvKIo0r7+kNevW642/8m596Utf1fDw0JEv1UWqrzWk/VE1y+4lRvKdSCO/+kqFw/1yKR78t8/p//2rZYt5Tv+BlAv4CDRb1jErP7CwIOM+KGMK3d4rcrA4ZKWMnc07Vb50pYJiLuljTOPLjDHynUiZxSNSp6P6XY8lpYwpqHpwzqlQyKveaOj/femrcpKufsmlymYyarbaMsbIHKGfqVdSppvNZDRYzOuL3/iufvld79Oades1PDLEyT/XGjB37yXdarLSBadp5FdfKVdrygQpPy8LrHZ/8pvqbN0tk82w+g+H9GtujDHy/rOtiV3rpRVWepQLTFQAADhiVQB3pb4KwARWrlLXwOsuU37F8YprzdT0bcZxrGw2o2KxoP/+x3+mN/7Ku/To409ouFxUJhMqiiK5w3hKm5zSxTIyGi4XNT4+pg/+wf/Q23/jN1WpVtXXV6ZcXOJaA+bqvcQY+U6soL+okXe8Sj5K+TX+jKf/fK8BEgAAmAUw944wZbMZzXv3a5L/1hT1NDrn5L3XyLwR/eBHP9VLrnmjPvQH/0Njo2Ma6SupUMgrjp3iOJY/BD9j773iOFYUx8pkQo30FWW809996l918Utfq7/7p39WX19J2WyGsv8UVgIcyWsN6Q/6Z/29xBr5elPDv/wyZY9bnPT+217o/f85vf+AaAHAUWsB8N0WANECgEP7XpMJFI9OypYLKp53qlyzLZPWFxtj5FodZY9ZIB/Fqt/9RGpaAZ5api1JP7v1Nn3lG9/VZLWmhfPn6ZglC1XKZuSMVRRFiruB3L4fkXnGF/SptXDOJ/9MJgzVV8yrlM1o246d+uLXvqUP/u5H9enPf0FxHKuvr6w4dlSM9kBLwKG81pD+YH/O3UsCK1dpqPii0zTv3a+RrzfTO/V/6vS/lFfjvlUa+9KPU/eMBC0AeJ7AE7Pi5+AHjl05JBuvkbFD3acnPx8c2tLGKFbQV9SyP3u/gr6ifBSnd7DR1DfIWm396CfVfHJTKssbjaQgCNRstVSr1jQ8MqwrL7tEr3rF1brysou1/NhlykhykjpOiuJ4+hRu5k/eWqswDGStVTawCrr/zI49Y7rtjrv0vR/+RD/88c+0fuMm5fI5lYrF6RNi9M6D6lBca0i3OXkvMUY+drLZUEv/5L3KLBmRb3bSffrvvUw+q21/9BnV731StsTwPxwWzhhrvXNXT2x45CfSdYF0A+WCJABAAgBHsj8+nqhp+O2v0PDbXqF4opbu4UbOyRbzaj65SVs/+snkNMd0kwOpy+8YBYFVpxOpWq3JOaclixfpnJUrdNEF5+uclSu0bNkSzR8ZVqlU0kC5KDfjBtRsRxofH1elWtP6jZv05Ko1+sUdd+m+Bx/W2vUbFEexSqWi8rmcnPf0f/d0LvGFX2tI/8vMnLyXBFZuoqb573uDBl53mdxELRVrZJ/v9L9+75Pa9kefkclnOf0HCQASACABgNRXAfyf9yvoT3kVgCQfOwUDJY3+2w+053PfVzhYlo9dqoMz2y1bbbfbajSaiuNYQRBoYKBfxUJeCxcs0OKF8xV1P4cgsJqsVLV+w0Z1OpF2j44qiiIZY1TI55XP5ZK2Ck78cRDXGq0ASn3Z/5y8l3QHxxbPP02LP/prSd9/2q9VTv9BAqCnhXwEQI9uBPjhXRp++yvlxqsyQXpfdoxNVjoNvvEKNR5co8aj61M96Xhq0JYkhWGogYE+GRl5JXu2xyYmtWvPqO578OHpd1zvkyRANpOVtUZ95fJ0sOacY/87Ds21RnyhtB9lzLl7iTHy7UjhUJ/mvfvaJAhO+/FL7GT7Cqrfu2rG5H++nAAJAABK80AvU8xr4ru3qXzJSmWWzJNvd9J74mGSckeTDTT//W/U5t/7J/l2lLQ+pPw023uvKPbT77LGWoXWKpPJqFicGZElb+5uenCX22eMAnDorjX0QhZgLtxLfLeKxbc6GvmtNyu7fFH62+KkpOKh0dboF3/Y/Qz4egIkAHB0gzNeuHEE3npMJlA0WtHYN27Rwg9el2wESHEVgKyRb7SUXb5Iw7/8Mu38+NcUDJal2PfKj3zvUf+MCd0H9M8Ch/laQ49cG5pdM3H6rjpPfVecIzeZ/uDfx05Bf1GT379TjYfXyQ6UUt0SB+BZXov5CIAefBGLnWy5oOqtD6m9dquCYi79JYDdPs+BV1+s/qvOk5usp/+kBwDwjElh12gru3yR5r/7NfKtTvr7/iWZ0Mo1Whr/zi9kshkG/wEkAACoxzYCuHpLo1+9Wb5XhnN5SVGsee98tcKFQ3KtlK95AgA887PAe81/92sUDPXJt6P0JwDiZCvO5E13qbV2azL5n95/gAQAgB6rAijlVbn5ATXuX9WdAuxSf+rjWx2F8wa08H1vTP57ef8BAPVU8rtS1/AvXa3iBacprtTTvfJvaup/NlS0a0JjX7lZJsfaP4AEAIDeXUBppLGv35L6dYCa0QoQVxoqXni6ht96tVyFVgAA6And+3/pwtM1dF3v3P+9S9b+Tdx4u6LdE7LZkAQAQAIAQE9yXraUV/2eJ1S5+T7ZvmJPDASaOgEauu5qlS48XXGlkf4TIADo8b5/3+ooXDCoBe/voQow5xUUc2qv3abxb94qW8zLs9oVIAEAoLeTACaX0djXb1E8WpHNBL3xUuQlOacF73+jwvmDyRAo5gEAQHrv+bHTwvf13j3fG6PRr/5UrtGSCS2tb0CPC/gINFsKsZUfWFjw8h80MoXuzZloBEfkpchmQkVb98gWcypecJpcvSWT9hcjY6ROrGCoT7ml81W5+X6ZIODFCADSWPU1WdfIL79M/a96seJe2QITO9m+ghr3rdLuz3wvmfUT85DDEc4/yRjJf7Y1sWu9tMJKj3IRigoAAEe9P9DJ9BU0/t3b1F6zVbbQIwOCmAcAAL3T999r9/nAyjXaGv3Cj2QszzYAJAAAzKwCCAPFoxWNff0WmWwo3yPrgabnAfzS1DyAOvMAACBNff/zB7TgA721+cXHTrZcUPWWB9R4eJ1MMcfaPwAkAAA85WWhv6jKT+9T/b5VCsqF9K8FnCmKteCDb1F22QL5RkvitAQANKfbvLoB76L/eL3CkYHe6fv3XjYbKto9odEv/limQPAPgAQAgOdYF7Tn326Sa3d6Jwg2Rr4dKRwoa+GHrpPJZeWjqDfWIgJASqcruVpT83/9NSqsPEGu1uyd6i7nZQo5jX35p+ps2yPD2j8AJAAAPOtawGJOzUfWafL7d8qWC1LseqdPtNpU/ozjNP/XXyPfjrgeAGCu9r5XGhq49mINXHuxXC+teu3l5zgAEgAAODk4ECa0chM1DVxzkYZed5kc8wAAYO4F/7WmCitP0Pxff01y8t9jxVze92AlHwASAAAOsndwT4/2DgZW8URNI+98lUoXnC43UZNCbpUAMPvfaq18s61wuF+LPnK9ppLavdLONT3L58f39uYsHwAkAAAczPTgoio/uVe1Ox9Ldgf30kuEkdSJtfDD1yl38jK5apP1gAAw22e5RJFMNqPF//lXFA71987Qv5nJ++17NPqFH8vksz2zzQcACQAAhygI9s5rz2dvlGt1JBv0zPokGSPXiRT0l7Twt9+ioK8o14l650USAObiM6sdaf5vvEb5M0+Qqzd7q4Wr27635ws/Umf7HlkG/wEgAQDgQF8mgmJOrbVbNf61n8mWcvI9VAVgun2kuROXavHvv12KnXzs2AwAAJqFrVvjVc1/16s1cM1FcuPVHgv+nWwpr9qdj6nyk/tk+4rJ8woASAAA0AGuBLSlvMa+9jO11m6V7cF5AK5SV+HMEzT//3u91I56bpgUAMyFif+Dr7lUg6+7TPF4rbeCf5/MPnCtjvZ89sak7J/nFAASAABeYAZAskau1daez96YvFSYHjxZmqxr8LWXaviXrlY8VpkxD4DySgA4apFv9+S/eP4pWvCBN8o127038d852XJB41/7mVprtygo5hj8B+A5hXwEszGV6wksoNlXWvioJr57uwZff1kyGb+HTlhMYBWPVTT01qsVjU5q4sbbZfuKUsx3FQB0lJKzvt5QYcVxWvThtyYD/5zvrVktziko5tV8dL3GvvJT2VJe3sUkqDELYxuICgAAc264UCmv0X+/Se3122Xy2d5qBZgeMNXRgg+8ScXzT1M8XpUJA64NADgawX+jpWCoX4t/7+2y5aJ81GODWqdK/zuRdn3qW3JRJFlLrAWABACAQ7NeyISB4kpdu//l28lLlum9FVNyXr7V0aIPv1WFFccrnuyxXlMAOOpvrka+2ZYtFbT4996uYKhPvtFKgt9eLP3/6s1qPrpeQTFP6T8AEgAADqE4edmo3fmYJr47VQLveu/FM4plSwUt+eg7lD/12N5bNQUAR/seXMwn9+DTlsvXW713D55Z+v/Vn8qWCz21pQcACQAAtAIc8dOnoFzUot+5XkG5KN9skwQAAB3mKizv5ZttLXjvG3q3Cuuppf8dSv8BkAAAQCuADvvaqXpTmcUjWvKxd8gW80kSwHJLBYDDFfy7eksLfvMtKr/k7J6dw0LpPwASAABEK8BRSgLUmsqfunxvEqDV7q0hVABwpIL/RksLPvAmDV57sdxkvTerrij9B0ACAMCsaAUo9GArQDcJEE/WkiTAR7tJgCgmCQAAh3ADi2u2teD9b9LgtZcoHq/2ZvDvfVL6H1H6D4AEAICj2Qrwz99O3tB6NOY1YaB4sqbCiuO14L1vSFoBvE9OrQAAOqgk61hVQ6+7TIOvvbR3g39J3vmk9P/LP6X0HwAJAAA6Kq0AQbmg2l2PaeyGH8v2FeVj17tJgPGqyi85Wwt+8y1y9RZJAAA42OB/vKrB116qkXde29PB/9Tztn7XYxr9Um8/bwGQAACgo38iMfbln6r52HoFpXxvzgOYmgkwWdfgtRdrwQfeJNcgCQAABxX8X3uJFnzgTcl8FdPDFXeZUHGtoV3//O3kmcJjBQAJAABHrycx2cu865++objWlMIg+fO8tJIEAADuowefAMhltOfT31V7w47enbkDgAQAAM2igYA5NR7foNH/9wPZcqG3X06e7eWVwYAA8JwMwf++sX/sZPtLqvzsfk3c2MNbdwCQAAAwy0ROwUBJE9+5TdWf3ifbX+rt/sSnvsTWW2wHAIDnWvVnjaLRCsG/9ibXbSGr9sYd2v2pb8kUcr1bXQeABACAWchLyoTa+YlvqL1ph2yvlyl2kwADr75YCz/0VpkgkG931zYBAPYG/97L1Vsavu4qzX/fGwj+p6rGYqedf/cVReNVmUxIAgAACQAAs6xPMRsqnqhq5999JSlTtKa3X1gCq3iipoFXXKilf/hu2UIuGWYVcOsFgOngv9HSgve9UfPf+wb5BqtU1R2wu/tz31f9odVJax2l/wBIAADQLFxVZMsF1R9ard2f+z7zALo9rdF4RfnTlmvJx94hW8zLN9syJAEA9PQbqJHUDf4/8CYNvuYSxWOV5M/3cPA/1fdfvfl+jX/jFgX9JYJ/ACQAAMzyfcX9JY1/4xZVb76feQCSTBgonqwpf+pyLfnYO2ULecW1JkkAAD369mnlo1iu1tSCD7xZg9deoni8SnXUVN//ph3a+YlvyGQzSXsdAJAAAKBZPg/AZDPMA3hqEqBSV/6UY7T0j35dueMXK642SAIAUK+1RvlWWzaX1eLfe7sGrrmI4P8Z+v7jiapMlr5/AIfhNsxHMDtiA0nKDywseLkPGplCN+Nr+GgwZxMAYSA3WVd73Tb1X3nu3hecHi7tNNbItTrKLBhS+bKz1Hh4nTqbd8kWcux1BtAbwX+jJVssaMnH3qHSBacrnqyRCJWk2Mv2F7X7099V5af3Kuij9B/peCM0yYvfZ1sTu9ZLK6z0KC88ogIAQIrnATQeXKPd//p9Bf1FgtypPde1pmwhpyUffYcKK09UPFHn9AtA6oN/V28qGCxrycfeofxpyxWNVQj+Jfkolh0sJ33/X6fvHwAJAABzOQnQX9T4N3+uie/dkcwDiHipMVMlsPmslv7P39DAq16seJThVwBSnPgcryp/8jE65i9+U/mTl8lV6jIhhag+drKlvFqrNmnnP35dJkffPwASAADm/DyAULs++S21Vm9WUM73/FDAmUOwfBRr/vvfqOG3XiVXb+3tAwUApWQdaqWu8oVnaMlHf03hYF9yr+PkX/JeNhPKN9va+bdfVlypy2bo+wdAAgBASl5wdvzNDbzgPHUNlnPyjZbmv/cNWvD+N8o1WvJRLFluzwDmMGMkaxSPVTTwqhdryR++Szafk2sS/D9Tgrz55CYS5ABIAABIX4njLkoc9+8luc6aQABzuMIpjuXqLS0guannbJH7xs81ceMdsgO0yAEgAQAgbUOOBsqavPk+7f7nbysYYMiRnq1M9mO/puySEcU11gQC0JyccWKCQAt/+y0auo72pmd+HpZUvfl+7eJ5CIAEAACl+MQj6C9prHviEQyWeel5yotzNF5R/uRjtOxP36fCGccrnqwlJ2YMBwSgOZDIrDUVDJS19A/frYFrLlI0xoDTp1bEBeWCWqs2M/QPAAkAAL3V89h4eK1sMU8SYJ8kQDC9JnDpH/26Bq69RK5Sk7zj9AzALL1xJTNN4smaCmccp2P+/APKn3KM4vEqVUwzOS+TCRVP1rozcWrMxAFwxLF/ZfY8OpUfWFjwij9ojCl008G87SOVGQATBPLttmp3P66+l5wtWy5IUcQJ0dQNoTscUN6rfNlKhUNl1e5+POkZzQS8LALQrBpm6r1cta7Bay/Voo/8smw+K99qM+zvKclvGSNbyGr7n3xOjYfWyPYXSYAj9Ve+McZI+mxrYtd66VEral6oAADQg5yTyWcVjU1q+//+vHy7IxNyCvK04YDey1UaGrz2Ui39o99QMFBSXGvyUg1g9vT7tyP5KNaC33yzFvzmm5L1pu2IYX/PtBGnnNfOf/yaavc8LjtQkhj6B4AEAAD10gTkYl71h9dq1ye/KWVCcsLPtiFgqqz2z35ThRXHKx6v0lMLQEd/cGlDwUBJS//oNzR47aVylQbD/p7teVcuaOLbv9DEt3+RVL1x8g+AFgBaAJIWANdtARAtAFAvnIgEpbwaD66RzQQqXXymXK2ZlMBDM0tsXaujoJRX/5XnykeRGg+tlYyRoSUAwJFOTJokMVm+4HQt+a+/ptzyxXLVelKdRGLy6cNvB8uq3/2Ytv/Z/5Mt5flM0MMtAKIFgAQASABADEWSLebUeGC1gr6SCiuOl2+2OUF6prkA3XLR8sVnKrtsvhoPrJar1GXzWZIAAI7Iqb9vR1In0sjbXqH5H3iTbDYj32zRmvQswb8p5tR8fKO2/59/k/c+GYrI7RokAHAUhXwEAGbHZoCMdv7DV5RZMKjShWckZe68UOppw7YkxRM19b3kXOWOX6Kdf/dl1R9co6C/mDxSSQQAOEzBv6vUFS4Y0oIPvFnlC89QXKl1703cq/VMs24KOcVjFW37k88prtRl8rlkwCsAUAEgKgBEBQAIbmWNanc/rsLpxylcNCy1IyoBnqUawDXbCgfLSUtAZ29LAFsCABz6xOOMkv/f/zXlTz5GbrKWBP6U/D/zur8wlKs3te2P/1WdLbtligT/EBUAVAAwBBAAnvbCVKknpyVjFZkCL0zPOX271ZGPnea/5/Va9Ltvky3kklMmKicAHMr7TLOtef/hGi3+2DsVDJblKnUqtJ5jto2skclltP0vv6jGI+uS4J+hfwBIAADAc5dMumo9WQ/oSBY/b0vAFedq2f9+r4rnn6ZookpZLoCDG/QXWEUTNWUWjWjJf3unRt5+jXyzLd+JCP6fr6Utl9XOf/iK6vc8rmCwTPAPgAQAAOj5hiY9tl7b/uRzyYtmYClrf55Tunhy74v6vP9wjXzs5JotmYBOLwAHdj9RHMtV6uq/+jwt+5MZiUXD+tH9mfi/59Pf0fg3b5XtKxL8AxAzAMAMAEDPX0JpCzm1N+1UPFFV+ZKV8lGcJAF4+XyOLQGxFMcqXXC6imedpPaaLWpv3ilbyCafGzkUAM9x6m8Cq7hSl+0rauFvXaeRt71CMkau0aK1aD+D//Fv36o9n/9+MpiV6jWAGQAkAEACANj/JIApZNV4aE2SBLj4zCQJIMM343n2c7tGW9nFIypfdrbUidR8bIPknGw2pJICwDP3+sdOrtJQ6YLTteh336bSuSfLTdYleRnaiZ43+LcDJU189zbt/IevyhZyvMIBJABIAIAEAPCCKgGKOTUeWKO4Wlf5srPkW22qAPajGsC3OzJhoPKlK5U7aZlaqzaps2NMNpdNZgfw+AUwdepfbSgo5DTvXddq3q+/VkGpoLjWTE79ud8+92MqihUM9WnyB3dq59/cIFvMdyuuuMkCJABmp5CPAIDmQFnlxLd/odzyRRp8/WWKx6oMoXo+1krOKZ6oqXT+qcqfcoxG/99NmvjubZI1svmsPL2pQE+f+rsolqs0VbrwdM1792uVO26R4ko9GWTHPXb/gv/+kpqPrNOu//tNmXw3wUrpPwBRAQAqAICDGqtsshlVb39EwUBZxbNOlG+0pqfg4zlO96yRa3VkM6FKT60GyGaoBgB6sVXIWrlqXUExv/fUv9w99bec+h9Q8P/EBm39H5+Wb3VkMmytAagAEBUAAHAo1irJSDafrFaSkQavvUTxOJUA+93f65zczGqAf79Jk9+/U64VKSjm5Z2nZBXohVP/Vke+E6l04Rma985XK3fcYk79Dyb4/8NPy9WbMrms5KiqAiAqAEAFAHBIT7TDQNVfPKRgqI9KgBdYDWAyocqXrFRx5Ylqb9yhzqadMplAJgxIAgBpZI0kI1epK5w3oAXvf6Pm/dqrZEuc+h+S4D9P8A9QAUACACQAAJIAs3VdoPdyzbYyi0bUf9W5Cob61Xx0veJKXSaXYWUgkKZy/8DKNVryUazB116mhR++XoXTj5OrNSXnmPB/KIJ/5qkAJABECwAAHLbNADJGtpDTzr//iiTaAV7Y5G+TJE6M0eAbLlfx3JM1+u8/VOWW+2VsIFvI0hYAzPVy/3Yk12ipsOJ4jbz9lSqee7J8s50k+7hfEvwDEBUAoAIAmMOVAK7RSk64sf+ng0ZyjbbCwT71XX628ictU3vDNrW37ZEJrEyGtgBAc20DiPeKq3WFA2XN+7VXa8F7Xqfs0vmKKw3Je079Cf4BKgBEBQBm0awzAPtfCWAKOe2YUQkQjVc52XohQwLbHflWW6ULTldh5Yka/8YtGv/ubersHldQKkyvFQQwy/v8aw2ZfFYD17xYw7/0UmUWjcjVGvK1BvfGgwz+t8wI/lmjCuy/mI9AVACACgDgMFQChFQCHGQ1gJFvdyRjVDr/VJUvPlO+1VFrw3b5RiuZcm3IVAKzr6XHyjXb8u1IxXNP0aLfvk5Dr788+fP17v2QIX+HLPjn5B84sAoAL322QwUACQCQAABIAszSRICStoCglFffS85RYcUJinZPqL1pp3zsZLMZPidgtlTvdGLFtYbyxy3Wgl9/jea/81qFw/2Kq5T7H/Lgn1V/AAkAEgA45AkA5z5oRAIAOODemakkwK0PKRwkCXBItgU4J9doK7NoWAMvPV/ZJfPU2bxbne2jkjWyYZh89jzKgSMe+Mt5xZW6wqE+jbzlKi38rbcof/IxyXT/KE7+Hk79Dy74f5yTf+CgEwAyxsf6bKdCAkDMAACAw7MdYHomwGuYCXBItgU02/KS+q48V6ULz1Dllgc0+oUfqb11t2wxL5sN2RgAHKkT/9gpmqwpKOU18ssv1+CrL1Zm/qDiWkNxtc6JP8E/AIgKgLlUAeBpAQAOWTsAlQCHdD6Aa3VkjFFxxfEqX3qWgnJB7c07Fe2ZkAkC2QyPFOCwnfh7L1dtyGRDDbz0RVr4m2/SwNXny1ijuNvnbzjxJ/gHZmMLgKcCgAQASAAARyoJMFBW8ZyT5RvtfXrc8UI+1hnzAYo5lc4/TX2XriQRAByhwL//pedr4QfepIFXv1hBX1FxtUmf/6GKUmKncKhPzUfXa8v/IPgHSACQAAAJAGBuJgFue0Su0lD5wtOTtU3dVgEcgvkATRIBwNEI/F2tKTmXBP7czw5N8D9Q0sT379S2P/93+VaHgX8ACQASADhSCYC4mwDwJACAg50MaIxMNlD9nicUT9bUd+lK+SiWHEmAQ5Jgec5EwA5FeyZlAjsjEcAzH3iuVwETGAL/oxH8D5Y1/p3btONvbpACK5MJCf6BQ5oAiD/bqewhAUACAM+dAKACADhUeYCglFf9wTWKxyvqu/SspAogdrxAH9ZEwFkKynkqAoD9Grb5TCf+b9bAqy8m8D+cg2O9FA71afzbt2rH339Ftpib3rAA4FAmADwJgNkWeGJW/Bz8wLErh2LXXmOMHeqO0+bnAxwq1spV6yq96DQt+vD1suWCXLPNhoDD8FLtnZfNhrKFvDo7RjXxgzs08YM71dkxJpvNyBay8t7zkg0Cf2vk2pF8syVbLqrvsrM0+JpLlTtpqXwnkmu0kwQbQf+h5XyyyjSX1a5/+bbGvnGLbD6bfM5sMwEO6bfNGGvjOL66tuWJnyg5fI75WEgAgAQAcMT6aqPxqgorjtfSj70rGaJVb5IEOOyJgJw6O0ZVu/txjX/vdjVXbUoqAgo5GWPkKbVFL+lO63fNtlyzrcyiYQ284iL1XbpS2eMWy0fx3s0lBP6HIRxxMmEok8tox99/RePf/LmCoXJyJknwD5AAIAEAEgBA2pIAgeJaQ5nF87T4I9ercNpxiiZrJAGOUCIgrtRVve0RVX52n2r3rZKiSLZUSPabO88LONJ72m+MvPdyjZZ8FCt/yjHqv+Ic9V1+jjKLRuRabblWO9m2QeB/2Pr9g+59aPtffUG1ux+X7Ssy6R8gAUACACQAgLRXAsT1poK+kpb8/q+quPIERZN1kgBHIBFgAitbKkhRpNp9q1S5+T5V73hE8WRdNpeRzWWT5kCqApDCMn+TCVU8+2T1XXGuyhevUNBfkqs35doRJ/5HIvgv5hWNTWrrn3xOjYfXKhwsJ9thAJAAIAEAEgBA+pMArhNJsdOC971Rg6+9VPFYNfnW8RJ+2F/EjTWyhbyMNWqu36bqrQ+peuuDaq3fJhmTtAdQFYA5uyrTynsv32rLtTrKLBpW+cIz1PeSc5Q/fblMJiNXa0x/F7jnHJlJ/42H12nrn/yrorFJBcU8wT9AAoAEAEgAAOqxXlzFTq7d0fx3vUZDr79crtVJykEtX78jMYjLy8vmsrK5jOLJuqq3J+0BjUfWKa41ZfNZmWxmuncXmO29/b6T9PArDJQ/can6Lj+rW+Y/nPy1Zmu6GgZHZtK/LRdUu/txbf+rLyiu1BUUcgT/AAkAEgAgAQD0aomujBSPVzX42su04L1vSFbatSNe0I9Ke0BeimI112xV5Zb7Vb3tYXW27k7iq0JOJgyoCsCsK/H3zss1W1InVjDcr9L5p6rvinNVWHG8glJertFK7inGkFw8ksG/pKBc1Ni3b9XOj39VJpeRCUOSiQAJABIAIAEA0BJgFU3WVVx5gpb8/q8q6C8prjZkQnbXH9F3dudkjJHJZWWzoaLRSdXuflzV2x9R46E1iiaqstmMTC47HXiRDMBRGegnybc7cs22bC6j/GnLVb7wdJUvXqnMknnS1MA/yvyPvNjJZJJJ/zs//lWNfftWBeXiPokBACQASACABABAEiDZELBkvhb/zvUqnHm8otEKSYCjWRWQCWTzOcl7tdZvU/2eJ1T5+YNqrd0q3+7IZDPJqR7JABzup7RJKoJ8uyPfakvWKrN4ROWLV6p84enKn7ZcNpeRa7bl253kn7NUER3xW0cUKygXFU9Wtf0vu5P+ywXW/AEkAEACgAQAgOfYEFAuasH736j+K89TPFnb2y6AI/w2L8kn5bpmalZAtanm6k2q3/24avc9qfaGHfKdTlIVkA1llKxb42UfB98eZJIHdJT07ktSZsk8FVeeqNIFp6tw+nEKR/r37e3ntP/oDvsbKKu5apO2/82X1Fy1SWF/iX5/gAQAZgj5CABg3xdIW8jLNdva9qf/pvbGnRq5/mXynUg+ijjRO8onr1GzLRNYFc88QaWzT9ZwvanGw2tVvfVB1R9eq862PZJzMhkqA3Aw5f1evh0lJ/leCob7VD73FJUvXqHSi05TMNQnOS/XaiuaqE339puAwP9oDvsLB8qavPle7fz41xRX6goHyvIRsQYAkAAAgOfinEwYyGQC7f7Md9XZOaYF73mdTD4n12gxHPBoBmfdAMvVW/I+GRxYOv9UlS88Q9HopBqPrVftrsfUXL1Z7Y075FqdpCogm0nWCk5VFJAPgJ4yvd95+U6UbAKxRtnFI8qduFTFc09V8ewTlVk0Ihkj12wprtSTEj1juR9olvT7Z0ONfuUn2vWpb8nkMgpKeYJ/ACABAAA6sBOlkX5N3Hi72pt2aPHvXK/sMQsVTVZlAuYCHPWgTTOSAfIyhazKl5yp8qUr5WpNtVZvUfXux1S/70l1tu1RPFGTAiuby0hhmJR20yqgni7tdy4Z1NeJZfNZhfMHVVxxgkoXJuX9wVCfZCTf6sjVmsl1ZqwMlUCzp9+/VJBrtrXjb27QxI23KxgoSV6U/QMAMwCYAQDghc4FCBTXGgr6S1rw3jeo/yrmAszmeQFekrFWNp+VwkCu2lBn2x7V7n1CjQfXqLluq+LRSclr+uTQWJsUBZAQSG/AbzR9yj9V2m/LBeWOW6T8acepfOHpyh67UMFAWZKXa7alKE6uJ0Nf/6zt939yk7b/Lf3+gJgBABIAJAAAHEKBTXqCO5FGfvnlGrn+pfKxS0rMKQGepa8dfrpNwGRDmUxGimN1to+quWaL6vc9qeaqTeps2yNXa0pGSatAJkxmB3gSAqkI+KM4Cfidk8lllVkwpNzxi1U891TlT1mm7LIFMrmsFMdyrY58HE+X9/MUnp3fa1mjoFzQ5E/v085/TPr9g3KBkn+ABABIAJAAAHCIAwtJcaWm8oUrtPA336xwwZBcpS6RBNCcWCtozPRMABnJ1ZrqbNuj5qrNqt/3hFrrtqmzc0yu2ZaxRibcWyEgM6NlgJzArBvcp5kn/J1IvtsbHg73K3vsApXOPkmFM45XZsn8pEzcmuTva3Wmrw1ZHruzfkhrPis5r93/+j2Nff1nMrmMbCbk5B8gAQASACQAAOiwVQO4Sl3hgiEt/M03q3zhCsUVWgLm1nwHP90qkFQHhJLziidram/epeaTG9V8YqPaW3ers3V3UiHgfVIdkAmkIEjWvXnJi6TAUTnd916KnXwnTgJ572XzWWUWDiuzZJ7yJy5V/rTlyi1fqHC4XwpDKYrl2h0pprR/Tpb895fU2rRDO/72BtUfXK2gv9Rt/eHLB5AAAAmAuZsAWGuMHSQBAMz2uQC2Wy7sNHL9y2gJmOvVAd4nN9wwkM1kpDCQugPiOtv2JFsFNmyfbhmIJ+vynY4kM70xYjopMD1ckMDk4AJ9JYMenxrsR1FyYh8GCsoFhfMHlT95mbLHLkp+v2yBgr5i8jOMnXy7k7QBcMqfjpL/f/q64olqUvLPqT8wRxIA0UtrW578MQkAsQUAT33hsd4YE/FBAHPjNCo5DZZ2f+57aj6xkZaAuV5CLkmxl4u6KwaNJGuVXb5QuZOWyhgj12gpGquqs32P2hu2q7V+m1obdyjaOaZ4oibX6SS/jrVJYiAMpMDOCGRnJAV6PTkw9Zk/LdD38nEk34mTAN7vDfYzS+Ypu2yBcsctVu64RcosmadweEC2nJeMSRIE7c7eNZHdRMLMFZKYS/fZWDafk5zXzk98Iyn5z2YI/oE59lU2JiC+oQIAz8BK8n3HnPpTY4OXeOdiJVkyAJpjLQEXrVBcqU+fXCEdFQLySeWHCbon/mGQ/LVmezop0NqwXZ1te9TZskudXWOKx6uKaw0pcsmaApv88wpsUi0Q2KSKwMzIByRZAu3NGMzVtwuzT6A/Fe9775MBjbFLPr9OlPx3Op+saSzmFfQVFS4cUnbRSBL0H7NQ2aXzFI4MyBZzkrVJciBKEgXeueTnM1XSz9cuFW06QV9JrY07tOPvKPkH5uZuHmO8d+OK/cnVbU/unqp65qMhAYC9CQDXd8xpPzLWXk0CAJijLQHOaeStL9XwW66SCQPFjWYS8CFlwUk3kDXdOQJPSQoocoprDcXjVXV2jamzZZfaW/eos223orGK4vGKfLOjuN5MAlnnkmqB7tpJE1p5r+TPTcfRZp9/hekkgZ5l/sDBBklP643v/u+Zve9vT/t36n4mitz0wETfiaarZqa+KyaXnOLaQl7h/EFl5g0qszQ53c/MH1Q40i9bLu7dyDAj2Jdzyf9M92SfHv40VlcFsrmsKjffp52f/KbicUr+gTmcABgLgvwJExseGCcBQAIAz5wA+LGx9ioSAMAc3hIwWVPx7JO08LfeotzyRYon69NlyOiRpICS0/3pNgBrk3ee2CmuN5Pgf7yiaLyq9qYdcvWm2pt2ytWbisariscqkjFJomDq146i6cf2PnMmrEmGGPqndpVZKTB78wT7+bomo70n9E+5vH3k5OMZ7ZvdYFzeJ4mLwMp7r6C/JBMGsoWsMgtHJGuUO2GJbC6j7PJFCvpKyiwcSkr7+5OJ/MbaJNCPY/nISXHcrb4g2O+l4D8oF+SqDe369Hc0/r3bZAs52TBMqjwAzM0EgM2eOLHxoTESACQA8MwJgJ8Ya68kAQDM7WqAuNaULRc071deocHXXCIfxQwI7PHEgJkqi59R/m+CJDlguivpJMnVW3KNpuSl9uadkqS42lB7w/akZSB2aq7ZIh/FMkEgV2+qs31P0m7ip4J/o7jelKs1k8D6QN63vGQyYbfc2u99W4idguH+ZKJ+tzc/t3yRgr6iXLuTTN9fOCTfjpRZMk82n90b4HslFRLdIM87J0VxktzotkfsE+iLMv6e4pxkrYJyUdU7H9WuT31TrQ07kmGOU6s3AczZFoDAZk8gASCGAOLZIgff4UMAUrCrupiXOpF2/MNX1Hh0nea/+7XdAYE1TjJ7dZr9zJkC0VQA3N4bY09dE4FJgmZJxXkn7/017HnSVCjfDZ6NSRIH8WRt7zXlk7kU8eikotHJJGngD+BYwHnZYk6ZRSNJX/7UL+u8gmJetpSfPo01YSBjbPevu+m/f6qv33svV28lf73uZxTKTAX4U1P5DfF+L5/6F/PyUaTd//o97fnij2SsUdhfpOQfSMVj0EQylqCfCgA83RWhdHPUt+y0/2mC4A+8iyLJkKAB5nrwZ43cZDIgcP47X63+K8+Ta3Xk2lQD4HkqBzTznMTvcwg6Pd3eKymff8q1lMwPsC98/oTr9u4/5S3BOyfFM5ICfu/8genAXn5GgouTfDz/qX/jkXXa+alvqvHIWgV9pelEFIA5LTbWBt7FP6tseuLKqRQzH4uoAMDTMjJteYpjgNQEcc4r6Csqnqhq65/+m6p3Pqb573y1wgXDVANgv1bkTf0/5jnS+D6Kn/YXfJxUGBx4BO6fPXA3Zp/NFuYZr12uZ+znqX8n0u7P3ajRL/9EvhMp7C9z6g+krAlA3kQ6sGk0IAHQa/GCyxha/4H0TbUOQwWZUJUf36PGw2s1/53Xqv8qqgFwiBMGTw3EX1ByiXc06LCe+ocDZTUeWaudn/ymGo+sU1AuyhRyBP9AOoMb4s1Zhkhz1thgJPnswPxBI/1St/6TiABIUxrce9lCVq7e1OTP7ld76y4VzjhO4fCAfKv9HIEcAKTj1F/ea88XbtKOv/uyol1jChn0B6T1W++MsdbIfb01uedG6TorPcoXXVQA4GnMHo5ggF6oBsh0qwHWUQ0AQL116r+2e+qf59QfSD07mvx+J7ENCQA8S3hgJEN2DEj9arhkV3o8WdXW//N5Ve96VPPfca0yC4cVV+vTw90AYK7e57zzCkp5+VZHuz/3vb29/gPdXn9H8A+kHxM9xRYAPMfPwpcXnzJPVk8aY4e69XD8jIDUr4kzctW6guF+jfzSSzV47aWSvOJ6ssOdtgAAc24VajaULeRVveMR7f7Md9Rcs1VBKS9ZS+AP9Ejkb4y1cayX17Y+9kMlrecxH4uoAMC+gkwujuMWsxmAXqsG6CvK1Zra+fGvqnr7Ixp5+zUqrjxBcbUhH8W0BQCYGwd9RgoHyups262d//g1Tfz4HhnnFfYXOfUHelLER0ACAM/B9LlSc0KtzcaYM7ynAgDordkAgWx/SfX7V6nx+AYNvf5yDb3hCoWDJcWVenI7oC0AwGwt9y/mJe80/r3btOffb1Jn224FfSXJiF5/oOcmHxvjnWuYTHbLjKWAoAUAT2Elub5lp/zY2OAq71wsNjUAvXdjtlbeOcWVunLHL9bIL79cfS85V97Fco22jDW0BQCYZeX+OdUfXqc9n79RtXufkM3nZLMhgT/QywkA78azhcHlo6vvnJxqd+ajERUAeMY5gON8CEAvL85JXpjDwT51tu3Rtv/zb5r86X2a9x+uUf7kZXKNllw7oi0AwFG9TxlrFfaX1Nk9rl2f/o4mbrxDvt1R2F+Sd57gH+jlBICRkTRpggkqmmcZTpdnlSsCaYPL9c9bYay9IokCDG/4QA+X1ZowkMlm1F6/TZWf3iPXaCt33GJlhvvl21HyEk41AAAdwT5/7xWUC1LkNPGju7XjL/9dtbsel81nZXJZ+vwBOGOtlfMPjK978hNKqpw5/ScBgKfbYCT5XN+85caYN3S/KCQAABIByUu1l2r3PK7abQ/L5HPKH7dYtrtiS160BQA4/H3+hZxMNqP6vU9qx9/eoLFv/Ew+csmE/+5QUwDcMYwx1nv/43ZlzzdIAJAAgJ5zBoDP9M8btMa8o/s94Y0ewPRLdVDIKa41VbnlfjUeWafMyICyxy6UCYKkLcCQCABwGPr8M6GCUkGtDdu061Pf0u5Pf0fx6KSCcjG557DqG8CMJiFjAivvv9mu7PnpVJUznwsJAOgZhzL63NDCorx/t5IZDbzJA9i3GiCwCgo5dbaPavJH96i9dY+yy+Yrs3A4OaWLYhIBAA7NdhJrFPYVFI1VNfrlH2vn392g1qpNsuWCTBgQ+AN4ppDGG2Ot5D/Xntxz31SVM58LWwDwLAmA+fPPKDez0RoZu6B77MfPCcDTdVcCumpTJp/VwCsv1PB1Vyszf5BBgQAOesCfLeXl6y1N/OBOjd7wY0W7x2VLhelNJQCgZ5sBYKx87C+rbH38NiWHzjEfCwkAPHsbgMrLTrnF2uASVgEC2O+1gbWmMgsGNfCKizRwzUXKLBhSXG0kp3gkAgA87yu7k2Rky3m5RluVn92v8W/9XK01W2RyWdb6AdABrACs+Fz+pNraB3eyAlCsAcTzJmViI23nowBwQGsD+4uKK3Xt/tfvafJHd2v4+pep7/KzFfSX5GokAgA8T+BfKkjOq37PE9rz7zep/tAa2VxWQbko71nrB+CAVgCOFStRvcaBs5gBAO3PKsB8//zTZeyVrAIEcEDzAaztDgpsqPrzB1W753GZwCq3fJGCvqJ8J5ru6wVA4C+vpKw/DFS790nt+sTXtOffb1K0e1JhX1Gylsn+AA58BaD3945tf/yTYgMACQBov1YBZvpGFhhjr+s+dUkAADjAQYGBbD6raPekqrc+RCIAwPMH/l+4SZ2tu2WLeZkMA/4AHMQGAOe/167s+S4bAEQLAPanb0Yy3jzgvWtKJkfSDMAL2tkde5lcRraQVXvDDu34qy9q/Fs/1+BrL6M1AKDUX7V7ntD4N36m2n1PSs7LlvJJJyID/gDoYGfMmTv4KBgCiAPYBDBy6ql97apfzSYAAIfmzmJkrJFrtOU7kXInLZ1OBNhSYW8iwBrWBwJK4VR/mSTAd161+54k8Aegw7sBwF1e2frEL8QGABIA0H5vAuhbdurNxtrL2AQA4EgkAoJyYe/6QBIBwNwP/LvVPbaYl+JYtftWEfgDOAIbAPyEz+VOYQOAmAEAHcggwDjXN+88Y+2FDAIEcMhnBIQzZwQ8qNq9T0reK5w3oMzIgOScfBQnOQASAcDcav9xXsYahX1F+VZHtbsf165//pb2/PuMHv9sJunxZ8AfgEN4BzLGGsk9Vt0w/2+lDZ7gX8wAwAHl0O4RlRoAjsSMgPXbtf1vblBm4ZAGXnmRBl5xkTILh+TaHblGW8YYiYGBwKwP/G02lC3k5Cp1jd94u8a/9XO11myRrJUt5JKEnnO8kwM4LA1HMsYabx6Ubo6k6wLpBsr/SQDg+d3sJCmWfSB0LpIMlRoADnsiICxkFU/Wtftfb9TE9+9U6YLTNfiqFyt/8jHycSzXaMl7L2MsaUlgtnDJAZvJZRXks+psH9XEl3+iys8fVHv9NpkwUFAuystz4g/gSOkeYu7kbUHMAMABDAIcOuH8gag9uVoK5jEIEMARnRHQjuQaLQV9RZUvPlN9V5yr4jkny4SBXLMl34mZEwDoKJf5B1Y2n5WsVWv1Zk3efJ8qP7tfne17ZHNZ2VxW3hP0A9CRHABoneLLq5ue/LkYAEgCAHohgwBvMtZezSBAAEcjEeBjJ1dryGQzyp+6XP0vPV/li89UMNgn3+7It9rJo4T2AODIlvnnc3KNluoPrtHE929X/cHViidqssW8bDaU57QfwFEYACj53T72p1e3PbmbAYAkAHBArgilm6O+Zaf+L2OD/+JdFEmGlg0AR/5BEVh55+UaLcl7ZRYNq//q89V32dnKLl8keSVVAawRBA7LK7X3TsYYmVxWJhMq2jmq2l2Pafz7d6i9dqt8FCeD/brfVQJ/AEdBbKwNvHM/r2x+4nIlh5msGBEzALDfbvZJst/cbZLqf96oARy1VWKSZIs5SUbRnknt/tz3NfbNn6u48kQNXPNiFVeeoKBckmu25dud5B+0LC8BdBC9/d57mUygoFCUj2K11mzVxA/uUO3OxxTtHJXJhElSIJ8M9pv6rgLAUSlRkpG8uS/54yvs1FwziAoA7P8cgMKyk5eGMo9LtswcAACzqj0gcnKNphQEyp+4VH2Xn63yJSuVWTIviV8aTfmIqgDggEr8vZcxJpnYHwaKRydVu+cJVX56nxqPrFVcb8rmc5T5A9CsqwAwNnA+fmN185NfF/3/JADwQn8+19m+ZfffaUxwnvfOqTsbAABmxS3KmiRoabXl2pHC4X6VLjhd5RevUGHlSQoHSnLtjnyrMx3YkAwA9i3xl08OyUw2I5PLyrc7aj62XtW7HlP1Fw+qs3W3ZKxsIUuZP4BZ3P+veuTjUxtbVm+mBYAEAF6QZHdm/7JTPitrf9W7mDkAAGZ3VUAnlmu2JGOUW75I5cvOVvnilcoes0Amm5FvzWgRYJ0g1OMl/vIyYZBM8ndSZ8eo6vc9ocmf3qvm4xvkWh3ZfFY2m9m7xg8AZuX0f2Odd09W8/4srV7dZvgfCQDoIAYBLjn1HSawn/YuiiXDJgAAs/upYpJCpaQqoKOgXFDuxKXqu+I8lc47VZmFw5JVMi8gipMHEckA9FJff3d9nwmsotGKGo+u0+SP71Hj0XWKRivJXy/kkqQap/0AZj0fGRuGcvFnJ7c8+Y6pQ0w+FzEEEAdqanCG+YVzriXZLMk0AHOlnFnZjIJ8Vj52qj+8TvUH1igY7lPhjOM1cPX5KpxxvMLhvmTDQItkAHog6C/mZMJAcbWhxsPrNHnzvard+4Q6O0YlJ9l8VkFfUV7Juj8f88wHoDlzqBx7/5PkD3fyFKcCAAd7nlZacvId1gYvYg4AgDnJGhkZ+SiWa7YlI2UWj6h41kkqX3C68mccrwzJAKT1pL8b9DdXb1btrsdUu/dJtTdul293kin+2Uzyz3lHnh+A5mb/v6/F1pzS2PTE1qlh5nw0JACgF94GUF520t8Yk/lt7yLmAABIQYuAl29Hcq2OjDXPnAzwfrpNIBkzwABBzOLtV97LSzL2uYN+1+rIZjMyuYyMMfKeEn8AmvPT/72P761uWXWhksF/3NRIAOAgBJLiviUnvUY2/Kb3zosKAABpGhzonz0ZUDjjeAVDZcmYZJNAJ5J33W0ClkcYjvLKvu61aDJBMsHfGsW15nMH/fT1A0hh/793nT+rbln9u1OHl3wuJABwcD8jP7B8+WDUya0zxgx23xr42QFIfTIgu3iecicuVen8U1VYeaIy8wdl89lk20CrLe9ct1WA6gAcoVN+LxlrZHIZ2UxGPo4VjU6q+eQmVe98VM1Vm9TeuIOgH4B6ZwOAtc77q2pbnvipuoeXfCwkAHBwrCRfWnrKN62xr/Hexd0vFwCkPhkwtTYwGCgru3yRyheeocLpy5U7brFsuZgEZe2nVAcYkRDAIRho2e3ln3HKL2vlW221N+1Uc1U36H9yk6LRSfk4ls0Q9APosf5/77dm8tEZY2vXTtD/L7YA4FC4wnZLaX4kY16TNAzyYgsgxaXV3ennJhPKdgek+XZHjYfXqnH/Kpl8VtljFih/yrEqnXeKcscvUWbBkIJ8Tj6Ok4RAFJMQwAsM+CWFgWwmK5MJ5KNY0e4JtTbtUP3+VWo8ul6t9dvkqnXJWplsJpnwb/YG/UzwB6CeOP03gZO7qxv8c/ovKgCgQ1YB4MqLTzlN1twvKSt5fnYAenObQDfISmYCdCRrFfQXlTtuiYpnnaj8Kccqd9wihcP9MplQPnZPSQiIlgF0S/r1lIA/kwT8sVM8WZs+5a8/vFbNJzYqGqvIdyKZTCCby8pYmxxzMcgPQG/eSGNjwyCO3TvrW5/4DP3/JABwGH5W5SUn32VscD5tAAC4K3aTAZIUx3KtJMg3mVDhcL9yyxepcNpy5U87VrnlT0kIdKLplgEZyaibEOCp2Ds9/GEgkwllwqcE/E9uUuPx9Wqt3arOzjG5ZlsmSE75TRhMt6fIEfADoPxf8vXYmpNZ/0cCADpM6wCXnvLnxgb/kXWAAKBnrw6Ium0Asds3IXD6cuVOWqbsknnKLBxOBgp6L0VOrtORIrf3RJgqgXQE+0bTZfrTAXwnUrRnUu0tu9Rav12NR9eptW5GwG9N8vdnguSU33PKDwB6hvV/zrk7alufvLQb+Ds+FhIA0CFeB7j05Itkgl9478Q6QAB49uqA5FD/GRICYaCgr5jMEDj5GOWWL1L2mIXKLpuvoK+YnAg7Lx9F8p1Yip1890AjqRRgnsBsK+OXpoL9ZD3k1Mm+Cax87OQaLXW27lZ78061NmxXc/VmtdZvUzxWketEyZA/An4AOOD1f7GPfre+edWfUf5PAgCH6+d1xhmZ0kTnISN7iuQdSQAA2N+EgEmKFb2XYifX7sh34iT4y2WUWTis7NL5yh23SLnjFit7zAKF84cUlApSGCSHG7FLkglxLMV+eibrdGJAtBEcmUC/e6ofWJkwkILuyX432I/2TEyf7rfWb1Nn8061t+6Wa7SSJNDTSvoJ+AHgBYxO7RhvV1a2Pv7k1MwyPhYSANBhaQP4M2ODj9AGAAAH8fTrzhBIBsE5+U6czAWInYy1ssWcwnmDyiwYUnbpPOVOXKrMwmFlFgwr6C/KFvPJCXM3oeA7sbx3UuT2DVRnJgWoHHj210jtG+RPJ1YCI2OtFAYyQfeE3sXyzY7ial2dnWOKdo2ruXar2hu3K9o9oc6OUcXVRjITYqrfv7vCL0kCEfADgA5N+f8l3T9H8E8CADpsbQAnvVgmvJU2AAA4XFUCklx3WGAUd5MCSWm5LReVGelXuGBI2WULknkCi0eSmQKFnIK+4vTptI9d99eJu6vh4m6c2w12p4LcmU/ktCUJpoJsP/1/pv+UmfpvDW1SiRGGSQl/ECTJlNjL1ZtyjaY63cC+s3mX2pt3qrNzVJ2d44qrdflmO9nwEHSrAjKhFCS/JsE+AFD+DxIAaWgDeNDInkobAAAcwaSA91IcTycFfBzL2CTgDPqKsuWCMvMGFS4YUmb+kDJL5yscLCuzaEQmEygYKCdBb2iTk+zYTQemvt1Jfu+SioJklrLfJ259Wm4gmVb49KHLhyqJ8GxB8z5/vjsVf8abxVRlRRLM22RWdCYJ7mUkEwTJf1snlowUT9bkO7E6O0cVT9bV2rhD8VhF7S07FY9XFY1OytWacs22vEs+cwXBdJ8/J/sAQPk/SACIbQAAgMPz5HyWxIDz8p2oe9rvugFqoGCgJBMGyi6dLxkpt3yxTCGnzPykxcB7r+wxC2SMkS3kZUt5eeeSkvduAC0lv+a+G5hj+cg9Ld73Ljk9f0ELmab+mang/amvfN1KiH3Y5LRdppvAiCLJWPlOR/FETQqsOtt2yzU7cvWmWhu2S96ruXqz5L0620flGq3kNL/VHdY4o89fwTME+lNVFAT7AKCjUP5/Z23rkxeL8n8SADjsrCRXOubEFcaF90o+w88RAGZZYqD7//ru8Lqk9H8qOdBtL3A+OQkPklkEwWCf5L3CoT6FIwNy7U4yc2DhcNLLHlrlT1iaDCT0SZAfDvcrHO6X4nh61oB3XkFxRhLhgB8RyfAC34kUT9a6a567f95auXpTne17JGMln5Tdt9ZvV1ypyWQziis1tdZvlwmD5O/dtkcKrOKJWvLfLyW/N3sTDCYT7v3j7jrH6UKD6RYCAn0AmBUJABsE3kXvqW5Z9UlJoSTK/0kA4IgkAZaccru19iLvXaxkPgAAYLa2EsxIEkz94cyTbB8l5fCKktYCGSWbBpzb+8+FwfRMQe+8bCmvoJhPTt2nsg5xPJ0Y8LF7Ae0AMwL9bXuSsv0Zp/++PZUYmPGPRPH0v0Oyiq9bOTBVLeA1HdzP7P2fjukJ8gFAc6P03xgvX1G2c3Jt3bodemG1ZjiKKB2fk66w0s3OW/9lGXPR9B4qAMCcGIT3TG9KZmrVYBDImKwkP2O94NQv42ce0kuxVzRRe1quoTVZU3PNloP7d7bdoXxPy2UY2WJueohh8u/yTP+eZsZk/+5n4Lye/RMAAMxyzhgTeOd/1g3+6f0XFQA4cj83Xzz22MUmzj9hZPo0vTQJANCT1QX7NOqbQzAIcEbwvl9/HgCQ/gSAtXLRaytbV39b3Q1lfCyac6Xk0JycvGnrGzduk9fPuqWUZN8AoFerC/b5beq03R3kb/4Zfm2CfwDo4fJ/653blu0Lbmb4HwkA6OhUb1i5f6KaAwAAAMBhjP9jY61k/L/veeKJSrKZjJQwCQAcSU6SGbDNHznn1nRrPcnCAQAAADjETOCdi7x1/5L88c3EHSQAoCPfBhBs3ry5IeM/b6w1kueLCAAAAECHdPWfsUbe3VLbtOYRhv+RAICOahWAAus/52PXlExAKQ4AAAAAHeKBs976T2l6IxlIAOAoJQCuCyY3rV4j47/WrQKIyQEAAAAAODTxhglcHK+pBZ2vJnPHbmby/xwW8BHMdY9aST7TPzhqZH9V8oaBgAAAAAB0SIb/BdbL/V1n09ofSgop/xcVADiqYkmmdtKaW5xzTxhj6ckBAAAAcChW/wXexe3A+s+J1X8kADCLfo43K/LS/54xIBAAAAAAXihnjDVe/v9Nblq9Rkn1OAkAEgCYLSsB++LJL3vndkjGkgQAAAAAcBCMJAXW/QMfBQkAaNatBLQ7duyoeaN/YiUgAAAAAB3c6j/rnfvp5Ka193bjRob/iSGAmF1Mvi//kPPhu4xsaWbmDgAAAAD2//jfyJv43Z3K2LpuAoAKY1EBAM2uKoDK1q17JH1j70pAAAAAAND+txcba5yLH6+dtOaW7oEicQUJAMzSJIAxvv3n3rkWswAAAAAAHGhMYYwx1pg/1c2KiBlJAECzehigrW7b8Lj3+qKxgWUWAAAAAIADOP23Lo6fqBT9F7rxIvEECQBollcBWNP+X90qAEMVAAAAAID9Pf33Rn+i1atb3fJ/YgkSANAsrwKobF3/BFUAAAAAAA709L/O6T8JAIgqAAAAAACc/oMEAEQVAAAAAABO/0ECAKIKAAAAAMBsDB04/ScBAFEFAAAAACDlcYMxQeDieBWn/yQAoLlfBRAE8R955yaoAgAAAADwDDGDjPV/wOl/+gV8BKn/MoetybHd2b6RnLHBVfIulgyJHwAAAACxMdZ6526ubl39u934MOZjERUAmLtfaklWvvIPLo7HJBuQ0QMAAADQZbx1f9g9+QcJACgFbQDVbdt2y7iPGmON6OkBAAAAej1MiI2xgXfuhtqWNT/txoac/pMAgFIyELB28ppPOBc/YYxlsAcAAADQ04eExnjv28bGfzBzFgBIACAlVQC6WZGX/20GewAAAAA9HR44YwPrnfvzypa1q6TrAnFA2BPo81DPDX2My0tO/r4x9hXeu5hBkAAAAIB6rDrYGEk7rK2vmNy8ebx7OMgBoagAgNJXCWDU+W3vfZtSHwAAAKDnQgJvrDVO/vcmN28epTpYrAFEmhMA1wXtyi92ZUpDBRuEV8g7x1pAAAAAQD2y9i8InPe31Leu+h0x+E9UACDlbnCSbK6sP/XOrWUgIAAAAKBeqQaW9z7yPv5QNwbg5J8EAHqhDWB09epJGfefJUvJDwAAAJB+ztggkHefqG9bc6+SanAOAkkAoAfE0nVBdcvqL3sX32BMEEie0h8AAAAgrcG/MdbHbk2uP/gvBP9iCwDUi8kfX1p4wnzZ8HFjNCB5wzUBAAAAKIW9/zZwLn5Fbdvqm6a2g/GxiCGAUC+1AgSd2lg12z9YtTa4VslaQKpCAAAAgPS89sfGBoF38Q21bav/VLoukB4l+BcVAFDPJoHi8uKTfmisfalPkgAkhgAAAIC5z3VDvt0+jlfWdqzd1Y0BKf8XMwCg3h0KaEP9f977imQYCggAAACkpvffWi/3W7Uda3d24z+CfxIA6O2soOzkptVrvNx/MdayCxQAAABQKkr/Q+/iG2pb13xJuiLkPR+0AEC0AgAAAABKW+m/8dJuxfGZtR1rd884/IOoAABmtgKM0goAAAAAzOm1f8YY//5u6T99/yABgGdtBXifMbQCAAAAAHNQZGwQOhd/vLpl9ZclUfoPsQYQeuYqgCvCTuW+h7LloRUmCFbKu0gyJIoAAAAAzYmT/8B7tzbfH76lsWdPzMk/xAwAPM81YfqXLRt0Ln+XMeZ4770X1SIAAACAZnlLr5OMjPGXVbasvp2p/yABAO1na4jrW7D8xT7I/rw7CsByvQAAAACa7aX/H65tW/3XSkr/Iz4WiBYA6Pmzh2G7NrEx0zc8aW3wKnkfUwUAAAAAzNaVf2HoXPSV2rY1v5Os/NtA8A8SANABDAW8IuxU7/tFpjy40trwTHkXMw8AAAAAmG19/9Z679aFmc5rWxMTbWkDZf8QLQB4QfMABo49diDuZO9mHgAAAACg2Va5G0vGGNu+rLJlw+1KDnmZ+g+xBhAv5IZiJjZuHDO28za/9895PhoAAADgqL+uR8YGoZf/SDf4Z+UfRAsADn4eQGViY7Y0uF02fJ0X8wAAAACAox/8hxnv4s/Wtq3+PYb+gQQAdOjmAShsV8fuypQHlxgTXiCSAAAAAMBR7PsPAu/d3f2qXVetVmPW/UHMAMAhvlasJFdafNKtxtiLvXexSCIBAAAAR/hwzshLYxnXumBix8Z1U+/pfDQQMwCgQ9cKkPT+O/cG5/1OGRNwowEAAACO6Du5kzHWmOj6bvAf8k4OEgDQYWoFMLUda3d6F71WUr1bRMJQQAAAAODwi40JQuOi99a2rvshff8QMwCgIzAUMKqNb8oUB7caG7xR8pGSZBItJQAAAMDhGvpnwtD76BO17Wv/kHV/IAEAHblKgPMzndqj92bLQxPGhq9WMg+AihIAAADg8Ez8D713X6ltW/2r0hWhtIGyf5AAwJGyzUlXhJ3qfb/IlAaXGhtcILlIMiQBAAAAgEMX/MfGBKH37q4w035ra2KiLW3wtOFCbAHAUbh+jCRXXHzSTdYGL/MuiiQT8tEAAAAAOvjKW2Ot936XcfGZtR1rd4qJ/xBDAKGjNg9Akmxg6td7F99lTBBKnl4kAAAA4KCDf2O992PeRa/pBv9s4YKoAIBmQSLJDRx77FCnk7vZGrPS+ziWDC0mAAAAwAuauWUko6Zz0ZWN7evuYugfqADAbFoPGExs3Dhmgvht3vsxGUt2EgAAANALqrL1xhjrXfz+JPg/P0PwDxIAmE1iSUFt89qHnI9e6b3GZAz9SQAAAMCBBf9OxgbOx++pb1/72WTi/z0dPhqQAMBsTAKEje3r7vIkAQAAAIAXFPx7H7+nvm3NJ5Pg/+aIjwYkADBbRc+cBPBu37mBAAAAALoV/8laP4J/iCGAmJtCSVFh0fEXWBN8X9JAN/gn6QQAAADsmwGIZGzGe0fwD1EBAM3NSoDzM43t6+4yPv4NY61lZykAAADw9LJ/Y8OMd+6vk+D//AzBPw4X1rThMNrmpCvCdvX+R8K+/k3G2KtlTL6bBKD6BAAAAEz7NzZwLv7r+vY1H05O/m9j2j9ECwA0xxNNcWHh8RcaG9xojIbkvRMVKAAAAOjxgX/Gu/dUt635JNWyEC0AUGq2A5yfaexYd6f3MdsBAAAAQPBvbOCng//zM7wbQ1QAQCkdDGhM8P2kEsDFkqEVBQAAAL3A7Z32z8A/kABAjyUBrDFD3sckAQAAANADwb+xxhg5gn+IFgCoV7YDKGxsX3dX0g7gVxkTBJJn2AkAAACU2pZYY6yMKk7Ruwn+ISoAoB4cDNi/bNlwHOdvNNZe4F0USSbkowEAAEB6+NiYIHDej3kXX9PYse5Ogn+ICgCo5wYDKpjcvHk0zLRf6b271dgwlHyHjwYAAAApCf4jY4LAe7/N+/iVSfB/fobgH6ICAOrdJJSTFJYWnfRxEwS/4V0Ud/881ycAAADmbvBvw9A7d5fvtF9f371xm7pVsHw20FEswwaO9hoUKynuVEe/lSkPGhl7VTf4dyQBAAAAMBfX/BkbhnLuS2GmfX1128ZdBP8gAQDsvUkaSUGnOvaTTHloq5F5lWQCeR9LhlYVAAAAaK6s+TM2CHwcf6K2fc07WhMTTe2tegXEDAAgSQLE0vmZ+rY1nzRyV3qv0e6GAHqkAAAAoNk/48pYGRvIRe+t7VjzXiUHrgT/IAEAPLN7OtJ1QXXb2luDwL3YO39XdzggSQAAAABo9g77s4GXRr3cNdXtaz8xo+Sf4B+iBQB4Vo96SUG7Mra7Pz//C5GNFxobnp+0A0hiLgAAAABmTRWrj40NQ+/9nUHgXl3buvZO6bpAepR+f4gtAIAOKEEVS1Jp8UkfksxfJfdYF0uG5BUAAAB0lPv9jbGB8S7+l3wn/NCePU9UJIWSqF4FCQDgBV6jRpIrLj7xlcabTxtjFnsfR5IJ+XgAAACgo1DyL2NDeUUy+k+1bav/Wk85wAJIAAAvXCgpKs47drEJs5821r7Su9gxywIAAABHpeTfuVXGuHdWt629tfs+6ru/AWIGAKCDLrEKOvWJyU519POZ4qCRtVfJyEisCgQAAMAReR+1xoZWzn3J2vqbqts2PqHkoIpTf4gKAECHbXPFU1oCXNRNaHFNAwAAQJT8AyQAoHS1BBRGjlliM7l/SVoCnCQGBAIAAOBQlvzLGxtY79yTxrh3dUv+g25FACX/EC0AgI5MS0DUmJxqCRiVNZcZY/OSiyRjSHABAADgIE/9A2Oskfd/l225X5nctXaVKPmHqAAAZsOWgPOMzMeNsRd5F6t7YybJBQAAgAM99XfG2sA7v1Xef7i2Y82XtLcd1fERQVQAAEfzJn1F2Knet6VTHf1MpjjoZcxlxtiQagAAAAC8gFN/67z/gu+03lLftf52Jaf+TPmHqAAANKsGBDpJKiw8+SJr/d9QDQAAAADtX3upjLXWO79V1v3H2ta1XxCD/iAqAADN4nItI10RRrV7N+2tBtAlxthMd0Ag1QAAAACY+QoZy9hAxho/deq/c8NtM2IlSv4hKgAAzfrkVixJpYUnrpAxf2GseaV3Xt22gJCPCAAAoMcDf5nA2EDeuSe93Ifq29d+TzM2TvEZgQoAYE5VAyjs1MZ2JJsChka9Nedba/rkvZ/x9wAAAKCn3hN9bEwQSuoY7z6ebflfqexe+zCn/hAVAIDSMBtAklzhmGOW2E72f8ronUZG3sexZCzfBQAAgN4I/GVsaIyRc/5H3ts/aOxYdYfo9QcJAEDpbQtYcMJLZc0fG2sv8t5J3kWSCfhOAAAApL3cP97qvf9ofce6f5nxjuiY8A9aAICUDgns1O5f06mOfTYsDqw30ouMDQflvek+HBgUCAAAkA6xJBkTBJJvS/oTeb2rvmPdz7vve5Zyf4gKAEA9NCTwhAWy5rfk/e8aG2RZGwgAAKB0rPUz1kqS8/4Lxvs/ru1Y+7AY8gcSAEDPXv/B1M2/tPCEM2XM70j+7cbYjPduqhSMRAAAAMCcCfy9T078Jef9TcaYP6ttW33TjMA/ptwfJACA3v4e2KmKgL6FJ18UG/dH1ujlkhGJAAAAgLkR+MvYwBgjef+wN/6Pa1vXfkFPGQrNRwUSAACmHgxmujVg8Ukv997/J2vMyyWRCAAAAJjlgb9z/mF591f1HYXPS4+2n/p+B5AAAPCsawOTRMDxL/fePlMigPWBAAAAsynwHyl8Xo8+2hZr/QASAIAOfFCgf45EwNRKGRIBAAAAOmJT/a2MMc8T+LPWDyABAByKREDSGmCkq401QbcggEQAAACADtcqZ+8kY42xxsvLez0o7/6GwB8gAQAcmUTAguPPkrUflPzbjLU577wkF0vGzGgjAAAAgA6izF8mMNbKey/vNTXV/8faW95P4A+QAAAOayJg+iFTXrz8NO/C673Re621C+W9vHfTmWq+ZwAAADqA0345yWuqv98715b0eWvNP1e2rvnFs72TASABAOiIbQ1YcPxCE9jXee/fIWMu6T6wJPmomwigKgAAAODZy/xjyYTGWMlI3vnH5fVFY4MvVLc9+fhT1jcT+AMkAICjnwiYGhgomf8gr9cba/u995L3U+0DVAUAAADsba00MsYaY+VdHHuZH0v6fL1svqjVq1t6hlZMACQAgFnwfbrOSjdMZ6QLS09aZmJ/vaT/YIzOMjLdPIBnlSAAAOjtEn+ZwJikQNJ7t1leX5D3n6vtXPegnmUGEwASAIBm6ZwAacZwmr75J17krH+HpFcZY5c9ZZWgSAYAAICUB/1+3xJ/V5H0E+fNPxfj8Cd79jxRocwfIAEAzPHv2BWBdHM09SdGRk7tqwfRVdb4d0u6yhjbRzIAAACkO+g3UlLiH0m603jzmThjvtfYsnrz3n/kilC62XHaD5AAANLwXbNPqQpIWgQi93IjvUHSlcbafk2PC/BuxiYBBggCAADN/rV98nvL+6eD/ljSHd6Yr1mZ71a3r35UT5+lxGk/QAIASHUyYJ9+tpnJAC9daowdMaabDEj+TywZQ3UAAADQ7DvltzLGGpmkvD92dRnd/yxBPyX+AAkAQD26QeAK+9Ryt74lp41EUecya/UGeX+RjDndGKNnqA4gIQAAAI5kwO9nvIMEMkZ731HcZsnc6eW/7ax+1Ny2duMztEVS4g+QAADwbMkASUFh0fHnWWdf4o1eJe/PMdaOGGOSuQHeq5t9n3oYG1oGAADAIT7h3zfgV/eUX+YRGX+zvG7Mx5k7ZwzyI+gHSAAAOJiZAZLUt2TJSBQVLjVGVxnvL/FGpxpjBoyxkvfy02UCU6sGqRIAAAAHEuxLyQwiY5M+fk2d8NclrZcxd3rvf/YMp/xKNiFdYQj6ARIAAA4qGfDMD9Py4lPmeRedJfmXeJlLjPenydpjprLzM9oGnprFn/kbAADoqTL+5A1hn+rBmaf73ss7PyqjhyRzn7X+Z5F0T3Pb2i3a93Bi6pTf09MPkAAAcHgTAvHTHrSLFxcLLn+mkTlDMmdL/lx5v8IYOy/J4puZlQLPlPF/amKA+wQAAHMrwH9qoK+nBfqacbIvL+/9hDHmCUmPyvkHjLX32bD50OTmzaPP8L8RzJjczyk/QAIAwGypEJCkoaETBpo5f0pgzDLvdL6kC7zXMTJaZKShpMrP7H1H2JsckJ/+9fyMX9eYp/zvG+4tAAActmBeT1m1N/WXZ/x1Y7sPYKup4H7qcdxN/qsb6Mv7ScmuSk73/QPWuLVS+Gh1++pdevYZRX7fpAIAEgAAZllCQHqOHrxg4NiV/e127URJxxpppbwf8t6cJWmRjBYZr5ysLe4N+feWBe7zbvK01wDPywEAAAf/SH/6UN8ZOfi9z2bffTYbybvYS5PG+6qsWe2dX29ssEE+3uSMXx0qfKwaNqvavLnxPIcKlPQDJAAAzP2hgtMP9fg5/v5g4NiV/a2oXg5if7JkvPP+bBk/mJT9mQvllZG8N9LJMqbs9/7veCMzZIzhjQEAAL3ww3/v/cQ+SXzvYyPzqJePJGOM8Q94acJ4Exn5O2RsZEy0Pcj67ROdTkvbttX1vNuHJIJ9gAQAgN75/s9MDOiA+/mWLSsMWJvXhPGSN5LULgQnWW/LfMQAALwwsYnj0GQfDerN6YS9taEbG1s7oQNaMSwz4xnvZzzjCfYBEgAAsM+9YUZ//xUz7hc3zyzxZ/gPAABHzoy2gCvsU57NekqPPkE+ABIAAA77fcTysQAAcNDcfg4GBAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAuZTDcgAAABpJREFUAAAAAAAAAAAAAAAAAAAAAAAAOLr+fweE0Bij2DlWAAAAAElFTkSuQmCC"


# marked 12.0.2 (MIT) and DOMPurify 3.1.6 (Apache-2.0 / MPL-2.0), unmodified, their notices inside: the replies' formatting, offline.
MARKED_JS = "LyoqCiAqIG1hcmtlZCB2MTIuMC4yIC0gYSBtYXJrZG93biBwYXJzZXIKICogQ29weXJpZ2h0IChjKSAyMDExLTIwMjQsIENocmlzdG9waGVyIEplZmZyZXkuIChNSVQgTGljZW5zZWQpCiAqIGh0dHBzOi8vZ2l0aHViLmNvbS9tYXJrZWRqcy9tYXJrZWQKICovCiFmdW5jdGlvbihlLHQpeyJvYmplY3QiPT10eXBlb2YgZXhwb3J0cyYmInVuZGVmaW5lZCIhPXR5cGVvZiBtb2R1bGU/dChleHBvcnRzKToiZnVuY3Rpb24iPT10eXBlb2YgZGVmaW5lJiZkZWZpbmUuYW1kP2RlZmluZShbImV4cG9ydHMiXSx0KTp0KChlPSJ1bmRlZmluZWQiIT10eXBlb2YgZ2xvYmFsVGhpcz9nbG9iYWxUaGlzOmV8fHNlbGYpLm1hcmtlZD17fSl9KHRoaXMsKGZ1bmN0aW9uKGUpeyJ1c2Ugc3RyaWN0IjtmdW5jdGlvbiB0KCl7cmV0dXJue2FzeW5jOiExLGJyZWFrczohMSxleHRlbnNpb25zOm51bGwsZ2ZtOiEwLGhvb2tzOm51bGwscGVkYW50aWM6ITEscmVuZGVyZXI6bnVsbCxzaWxlbnQ6ITEsdG9rZW5pemVyOm51bGwsd2Fsa1Rva2VuczpudWxsfX1mdW5jdGlvbiBuKHQpe2UuZGVmYXVsdHM9dH1lLmRlZmF1bHRzPXthc3luYzohMSxicmVha3M6ITEsZXh0ZW5zaW9uczpudWxsLGdmbTohMCxob29rczpudWxsLHBlZGFudGljOiExLHJlbmRlcmVyOm51bGwsc2lsZW50OiExLHRva2VuaXplcjpudWxsLHdhbGtUb2tlbnM6bnVsbH07Y29uc3Qgcz0vWyY8PiInXS8scj1uZXcgUmVnRXhwKHMuc291cmNlLCJnIiksaT0vWzw+IiddfCYoPyEoI1xkezEsN318I1tYeF1bYS1mQS1GMC05XXsxLDZ9fFx3Kyk7KS8sbD1uZXcgUmVnRXhwKGkuc291cmNlLCJnIiksbz17IiYiOiImYW1wOyIsIjwiOiImbHQ7IiwiPiI6IiZndDsiLCciJzoiJnF1b3Q7IiwiJyI6IiYjMzk7In0sYT1lPT5vW2VdO2Z1bmN0aW9uIGMoZSx0KXtpZih0KXtpZihzLnRlc3QoZSkpcmV0dXJuIGUucmVwbGFjZShyLGEpfWVsc2UgaWYoaS50ZXN0KGUpKXJldHVybiBlLnJlcGxhY2UobCxhKTtyZXR1cm4gZX1jb25zdCBoPS8mKCMoPzpcZCspfCg/OiN4WzAtOUEtRmEtZl0rKXwoPzpcdyspKTs/L2dpO2Z1bmN0aW9uIHAoZSl7cmV0dXJuIGUucmVwbGFjZShoLCgoZSx0KT0+ImNvbG9uIj09PSh0PXQudG9Mb3dlckNhc2UoKSk/IjoiOiIjIj09PXQuY2hhckF0KDApPyJ4Ij09PXQuY2hhckF0KDEpP1N0cmluZy5mcm9tQ2hhckNvZGUocGFyc2VJbnQodC5zdWJzdHJpbmcoMiksMTYpKTpTdHJpbmcuZnJvbUNoYXJDb2RlKCt0LnN1YnN0cmluZygxKSk6IiIpKX1jb25zdCB1PS8oXnxbXlxbXSlcXi9nO2Z1bmN0aW9uIGsoZSx0KXtsZXQgbj0ic3RyaW5nIj09dHlwZW9mIGU/ZTplLnNvdXJjZTt0PXR8fCIiO2NvbnN0IHM9e3JlcGxhY2U6KGUsdCk9PntsZXQgcj0ic3RyaW5nIj09dHlwZW9mIHQ/dDp0LnNvdXJjZTtyZXR1cm4gcj1yLnJlcGxhY2UodSwiJDEiKSxuPW4ucmVwbGFjZShlLHIpLHN9LGdldFJlZ2V4OigpPT5uZXcgUmVnRXhwKG4sdCl9O3JldHVybiBzfWZ1bmN0aW9uIGcoZSl7dHJ5e2U9ZW5jb2RlVVJJKGUpLnJlcGxhY2UoLyUyNS9nLCIlIil9Y2F0Y2goZSl7cmV0dXJuIG51bGx9cmV0dXJuIGV9Y29uc3QgZj17ZXhlYzooKT0+bnVsbH07ZnVuY3Rpb24gZChlLHQpe2NvbnN0IG49ZS5yZXBsYWNlKC9cfC9nLCgoZSx0LG4pPT57bGV0IHM9ITEscj10O2Zvcig7LS1yPj0wJiYiXFwiPT09bltyXTspcz0hcztyZXR1cm4gcz8ifCI6IiB8In0pKS5zcGxpdCgvIFx8Lyk7bGV0IHM9MDtpZihuWzBdLnRyaW0oKXx8bi5zaGlmdCgpLG4ubGVuZ3RoPjAmJiFuW24ubGVuZ3RoLTFdLnRyaW0oKSYmbi5wb3AoKSx0KWlmKG4ubGVuZ3RoPnQpbi5zcGxpY2UodCk7ZWxzZSBmb3IoO24ubGVuZ3RoPHQ7KW4ucHVzaCgiIik7Zm9yKDtzPG4ubGVuZ3RoO3MrKyluW3NdPW5bc10udHJpbSgpLnJlcGxhY2UoL1xcXHwvZywifCIpO3JldHVybiBufWZ1bmN0aW9uIHgoZSx0LG4pe2NvbnN0IHM9ZS5sZW5ndGg7aWYoMD09PXMpcmV0dXJuIiI7bGV0IHI9MDtmb3IoO3I8czspe2NvbnN0IGk9ZS5jaGFyQXQocy1yLTEpO2lmKGkhPT10fHxuKXtpZihpPT09dHx8IW4pYnJlYWs7cisrfWVsc2UgcisrfXJldHVybiBlLnNsaWNlKDAscy1yKX1mdW5jdGlvbiBiKGUsdCxuLHMpe2NvbnN0IHI9dC5ocmVmLGk9dC50aXRsZT9jKHQudGl0bGUpOm51bGwsbD1lWzFdLnJlcGxhY2UoL1xcKFtcW1xdXSkvZywiJDEiKTtpZigiISIhPT1lWzBdLmNoYXJBdCgwKSl7cy5zdGF0ZS5pbkxpbms9ITA7Y29uc3QgZT17dHlwZToibGluayIscmF3Om4saHJlZjpyLHRpdGxlOmksdGV4dDpsLHRva2VuczpzLmlubGluZVRva2VucyhsKX07cmV0dXJuIHMuc3RhdGUuaW5MaW5rPSExLGV9cmV0dXJue3R5cGU6ImltYWdlIixyYXc6bixocmVmOnIsdGl0bGU6aSx0ZXh0OmMobCl9fWNsYXNzIHd7b3B0aW9ucztydWxlcztsZXhlcjtjb25zdHJ1Y3Rvcih0KXt0aGlzLm9wdGlvbnM9dHx8ZS5kZWZhdWx0c31zcGFjZShlKXtjb25zdCB0PXRoaXMucnVsZXMuYmxvY2submV3bGluZS5leGVjKGUpO2lmKHQmJnRbMF0ubGVuZ3RoPjApcmV0dXJue3R5cGU6InNwYWNlIixyYXc6dFswXX19Y29kZShlKXtjb25zdCB0PXRoaXMucnVsZXMuYmxvY2suY29kZS5leGVjKGUpO2lmKHQpe2NvbnN0IGU9dFswXS5yZXBsYWNlKC9eIHsxLDR9L2dtLCIiKTtyZXR1cm57dHlwZToiY29kZSIscmF3OnRbMF0sY29kZUJsb2NrU3R5bGU6ImluZGVudGVkIix0ZXh0OnRoaXMub3B0aW9ucy5wZWRhbnRpYz9lOngoZSwiXG4iKX19fWZlbmNlcyhlKXtjb25zdCB0PXRoaXMucnVsZXMuYmxvY2suZmVuY2VzLmV4ZWMoZSk7aWYodCl7Y29uc3QgZT10WzBdLG49ZnVuY3Rpb24oZSx0KXtjb25zdCBuPWUubWF0Y2goL14oXHMrKSg/OmBgYCkvKTtpZihudWxsPT09bilyZXR1cm4gdDtjb25zdCBzPW5bMV07cmV0dXJuIHQuc3BsaXQoIlxuIikubWFwKChlPT57Y29uc3QgdD1lLm1hdGNoKC9eXHMrLyk7aWYobnVsbD09PXQpcmV0dXJuIGU7Y29uc3Rbbl09dDtyZXR1cm4gbi5sZW5ndGg+PXMubGVuZ3RoP2Uuc2xpY2Uocy5sZW5ndGgpOmV9KSkuam9pbigiXG4iKX0oZSx0WzNdfHwiIik7cmV0dXJue3R5cGU6ImNvZGUiLHJhdzplLGxhbmc6dFsyXT90WzJdLnRyaW0oKS5yZXBsYWNlKHRoaXMucnVsZXMuaW5saW5lLmFueVB1bmN0dWF0aW9uLCIkMSIpOnRbMl0sdGV4dDpufX19aGVhZGluZyhlKXtjb25zdCB0PXRoaXMucnVsZXMuYmxvY2suaGVhZGluZy5leGVjKGUpO2lmKHQpe2xldCBlPXRbMl0udHJpbSgpO2lmKC8jJC8udGVzdChlKSl7Y29uc3QgdD14KGUsIiMiKTt0aGlzLm9wdGlvbnMucGVkYW50aWM/ZT10LnRyaW0oKTp0JiYhLyAkLy50ZXN0KHQpfHwoZT10LnRyaW0oKSl9cmV0dXJue3R5cGU6ImhlYWRpbmciLHJhdzp0WzBdLGRlcHRoOnRbMV0ubGVuZ3RoLHRleHQ6ZSx0b2tlbnM6dGhpcy5sZXhlci5pbmxpbmUoZSl9fX1ocihlKXtjb25zdCB0PXRoaXMucnVsZXMuYmxvY2suaHIuZXhlYyhlKTtpZih0KXJldHVybnt0eXBlOiJociIscmF3OnRbMF19fWJsb2NrcXVvdGUoZSl7Y29uc3QgdD10aGlzLnJ1bGVzLmJsb2NrLmJsb2NrcXVvdGUuZXhlYyhlKTtpZih0KXtsZXQgZT10WzBdLnJlcGxhY2UoL1xuIHswLDN9KCg/Oj0rfC0rKSAqKSg/PVxufCQpL2csIlxuICAgICQxIik7ZT14KGUucmVwbGFjZSgvXiAqPlsgXHRdPy9nbSwiIiksIlxuIik7Y29uc3Qgbj10aGlzLmxleGVyLnN0YXRlLnRvcDt0aGlzLmxleGVyLnN0YXRlLnRvcD0hMDtjb25zdCBzPXRoaXMubGV4ZXIuYmxvY2tUb2tlbnMoZSk7cmV0dXJuIHRoaXMubGV4ZXIuc3RhdGUudG9wPW4se3R5cGU6ImJsb2NrcXVvdGUiLHJhdzp0WzBdLHRva2VuczpzLHRleHQ6ZX19fWxpc3QoZSl7bGV0IHQ9dGhpcy5ydWxlcy5ibG9jay5saXN0LmV4ZWMoZSk7aWYodCl7bGV0IG49dFsxXS50cmltKCk7Y29uc3Qgcz1uLmxlbmd0aD4xLHI9e3R5cGU6Imxpc3QiLHJhdzoiIixvcmRlcmVkOnMsc3RhcnQ6cz8rbi5zbGljZSgwLC0xKToiIixsb29zZTohMSxpdGVtczpbXX07bj1zP2BcXGR7MSw5fVxcJHtuLnNsaWNlKC0xKX1gOmBcXCR7bn1gLHRoaXMub3B0aW9ucy5wZWRhbnRpYyYmKG49cz9uOiJbKistXSIpO2NvbnN0IGk9bmV3IFJlZ0V4cChgXiggezAsM30ke259KSgoPzpbXHQgXVteXFxuXSopPyg/OlxcbnwkKSlgKTtsZXQgbD0iIixvPSIiLGE9ITE7Zm9yKDtlOyl7bGV0IG49ITE7aWYoISh0PWkuZXhlYyhlKSkpYnJlYWs7aWYodGhpcy5ydWxlcy5ibG9jay5oci50ZXN0KGUpKWJyZWFrO2w9dFswXSxlPWUuc3Vic3RyaW5nKGwubGVuZ3RoKTtsZXQgcz10WzJdLnNwbGl0KCJcbiIsMSlbMF0ucmVwbGFjZSgvXlx0Ky8sKGU9PiIgIi5yZXBlYXQoMyplLmxlbmd0aCkpKSxjPWUuc3BsaXQoIlxuIiwxKVswXSxoPTA7dGhpcy5vcHRpb25zLnBlZGFudGljPyhoPTIsbz1zLnRyaW1TdGFydCgpKTooaD10WzJdLnNlYXJjaCgvW14gXS8pLGg9aD40PzE6aCxvPXMuc2xpY2UoaCksaCs9dFsxXS5sZW5ndGgpO2xldCBwPSExO2lmKCFzJiYvXiAqJC8udGVzdChjKSYmKGwrPWMrIlxuIixlPWUuc3Vic3RyaW5nKGMubGVuZ3RoKzEpLG49ITApLCFuKXtjb25zdCB0PW5ldyBSZWdFeHAoYF4gezAsJHtNYXRoLm1pbigzLGgtMSl9fSg/OlsqKy1dfFxcZHsxLDl9Wy4pXSkoKD86WyBcdF1bXlxcbl0qKT8oPzpcXG58JCkpYCksbj1uZXcgUmVnRXhwKGBeIHswLCR7TWF0aC5taW4oMyxoLTEpfX0oKD86LSAqKXszLH18KD86XyAqKXszLH18KD86XFwqICopezMsfSkoPzpcXG4rfCQpYCkscj1uZXcgUmVnRXhwKGBeIHswLCR7TWF0aC5taW4oMyxoLTEpfX0oPzpcYFxgXGB8fn5+KWApLGk9bmV3IFJlZ0V4cChgXiB7MCwke01hdGgubWluKDMsaC0xKX19I2ApO2Zvcig7ZTspe2NvbnN0IGE9ZS5zcGxpdCgiXG4iLDEpWzBdO2lmKGM9YSx0aGlzLm9wdGlvbnMucGVkYW50aWMmJihjPWMucmVwbGFjZSgvXiB7MSw0fSg/PSggezR9KSpbXiBdKS9nLCIgICIpKSxyLnRlc3QoYykpYnJlYWs7aWYoaS50ZXN0KGMpKWJyZWFrO2lmKHQudGVzdChjKSlicmVhaztpZihuLnRlc3QoZSkpYnJlYWs7aWYoYy5zZWFyY2goL1teIF0vKT49aHx8IWMudHJpbSgpKW8rPSJcbiIrYy5zbGljZShoKTtlbHNle2lmKHApYnJlYWs7aWYocy5zZWFyY2goL1teIF0vKT49NClicmVhaztpZihyLnRlc3QocykpYnJlYWs7aWYoaS50ZXN0KHMpKWJyZWFrO2lmKG4udGVzdChzKSlicmVhaztvKz0iXG4iK2N9cHx8Yy50cmltKCl8fChwPSEwKSxsKz1hKyJcbiIsZT1lLnN1YnN0cmluZyhhLmxlbmd0aCsxKSxzPWMuc2xpY2UoaCl9fXIubG9vc2V8fChhP3IubG9vc2U9ITA6L1xuICpcbiAqJC8udGVzdChsKSYmKGE9ITApKTtsZXQgdSxrPW51bGw7dGhpcy5vcHRpb25zLmdmbSYmKGs9L15cW1sgeFhdXF0gLy5leGVjKG8pLGsmJih1PSJbIF0gIiE9PWtbMF0sbz1vLnJlcGxhY2UoL15cW1sgeFhdXF0gKy8sIiIpKSksci5pdGVtcy5wdXNoKHt0eXBlOiJsaXN0X2l0ZW0iLHJhdzpsLHRhc2s6ISFrLGNoZWNrZWQ6dSxsb29zZTohMSx0ZXh0Om8sdG9rZW5zOltdfSksci5yYXcrPWx9ci5pdGVtc1tyLml0ZW1zLmxlbmd0aC0xXS5yYXc9bC50cmltRW5kKCksci5pdGVtc1tyLml0ZW1zLmxlbmd0aC0xXS50ZXh0PW8udHJpbUVuZCgpLHIucmF3PXIucmF3LnRyaW1FbmQoKTtmb3IobGV0IGU9MDtlPHIuaXRlbXMubGVuZ3RoO2UrKylpZih0aGlzLmxleGVyLnN0YXRlLnRvcD0hMSxyLml0ZW1zW2VdLnRva2Vucz10aGlzLmxleGVyLmJsb2NrVG9rZW5zKHIuaXRlbXNbZV0udGV4dCxbXSksIXIubG9vc2Upe2NvbnN0IHQ9ci5pdGVtc1tlXS50b2tlbnMuZmlsdGVyKChlPT4ic3BhY2UiPT09ZS50eXBlKSksbj10Lmxlbmd0aD4wJiZ0LnNvbWUoKGU9Pi9cbi4qXG4vLnRlc3QoZS5yYXcpKSk7ci5sb29zZT1ufWlmKHIubG9vc2UpZm9yKGxldCBlPTA7ZTxyLml0ZW1zLmxlbmd0aDtlKyspci5pdGVtc1tlXS5sb29zZT0hMDtyZXR1cm4gcn19aHRtbChlKXtjb25zdCB0PXRoaXMucnVsZXMuYmxvY2suaHRtbC5leGVjKGUpO2lmKHQpe3JldHVybnt0eXBlOiJodG1sIixibG9jazohMCxyYXc6dFswXSxwcmU6InByZSI9PT10WzFdfHwic2NyaXB0Ij09PXRbMV18fCJzdHlsZSI9PT10WzFdLHRleHQ6dFswXX19fWRlZihlKXtjb25zdCB0PXRoaXMucnVsZXMuYmxvY2suZGVmLmV4ZWMoZSk7aWYodCl7Y29uc3QgZT10WzFdLnRvTG93ZXJDYXNlKCkucmVwbGFjZSgvXHMrL2csIiAiKSxuPXRbMl0/dFsyXS5yZXBsYWNlKC9ePCguKik+JC8sIiQxIikucmVwbGFjZSh0aGlzLnJ1bGVzLmlubGluZS5hbnlQdW5jdHVhdGlvbiwiJDEiKToiIixzPXRbM10/dFszXS5zdWJzdHJpbmcoMSx0WzNdLmxlbmd0aC0xKS5yZXBsYWNlKHRoaXMucnVsZXMuaW5saW5lLmFueVB1bmN0dWF0aW9uLCIkMSIpOnRbM107cmV0dXJue3R5cGU6ImRlZiIsdGFnOmUscmF3OnRbMF0saHJlZjpuLHRpdGxlOnN9fX10YWJsZShlKXtjb25zdCB0PXRoaXMucnVsZXMuYmxvY2sudGFibGUuZXhlYyhlKTtpZighdClyZXR1cm47aWYoIS9bOnxdLy50ZXN0KHRbMl0pKXJldHVybjtjb25zdCBuPWQodFsxXSkscz10WzJdLnJlcGxhY2UoL15cfHxcfCAqJC9nLCIiKS5zcGxpdCgifCIpLHI9dFszXSYmdFszXS50cmltKCk/dFszXS5yZXBsYWNlKC9cblsgXHRdKiQvLCIiKS5zcGxpdCgiXG4iKTpbXSxpPXt0eXBlOiJ0YWJsZSIscmF3OnRbMF0saGVhZGVyOltdLGFsaWduOltdLHJvd3M6W119O2lmKG4ubGVuZ3RoPT09cy5sZW5ndGgpe2Zvcihjb25zdCBlIG9mIHMpL14gKi0rOiAqJC8udGVzdChlKT9pLmFsaWduLnB1c2goInJpZ2h0Iik6L14gKjotKzogKiQvLnRlc3QoZSk/aS5hbGlnbi5wdXNoKCJjZW50ZXIiKTovXiAqOi0rICokLy50ZXN0KGUpP2kuYWxpZ24ucHVzaCgibGVmdCIpOmkuYWxpZ24ucHVzaChudWxsKTtmb3IoY29uc3QgZSBvZiBuKWkuaGVhZGVyLnB1c2goe3RleHQ6ZSx0b2tlbnM6dGhpcy5sZXhlci5pbmxpbmUoZSl9KTtmb3IoY29uc3QgZSBvZiByKWkucm93cy5wdXNoKGQoZSxpLmhlYWRlci5sZW5ndGgpLm1hcCgoZT0+KHt0ZXh0OmUsdG9rZW5zOnRoaXMubGV4ZXIuaW5saW5lKGUpfSkpKSk7cmV0dXJuIGl9fWxoZWFkaW5nKGUpe2NvbnN0IHQ9dGhpcy5ydWxlcy5ibG9jay5saGVhZGluZy5leGVjKGUpO2lmKHQpcmV0dXJue3R5cGU6ImhlYWRpbmciLHJhdzp0WzBdLGRlcHRoOiI9Ij09PXRbMl0uY2hhckF0KDApPzE6Mix0ZXh0OnRbMV0sdG9rZW5zOnRoaXMubGV4ZXIuaW5saW5lKHRbMV0pfX1wYXJhZ3JhcGgoZSl7Y29uc3QgdD10aGlzLnJ1bGVzLmJsb2NrLnBhcmFncmFwaC5leGVjKGUpO2lmKHQpe2NvbnN0IGU9IlxuIj09PXRbMV0uY2hhckF0KHRbMV0ubGVuZ3RoLTEpP3RbMV0uc2xpY2UoMCwtMSk6dFsxXTtyZXR1cm57dHlwZToicGFyYWdyYXBoIixyYXc6dFswXSx0ZXh0OmUsdG9rZW5zOnRoaXMubGV4ZXIuaW5saW5lKGUpfX19dGV4dChlKXtjb25zdCB0PXRoaXMucnVsZXMuYmxvY2sudGV4dC5leGVjKGUpO2lmKHQpcmV0dXJue3R5cGU6InRleHQiLHJhdzp0WzBdLHRleHQ6dFswXSx0b2tlbnM6dGhpcy5sZXhlci5pbmxpbmUodFswXSl9fWVzY2FwZShlKXtjb25zdCB0PXRoaXMucnVsZXMuaW5saW5lLmVzY2FwZS5leGVjKGUpO2lmKHQpcmV0dXJue3R5cGU6ImVzY2FwZSIscmF3OnRbMF0sdGV4dDpjKHRbMV0pfX10YWcoZSl7Y29uc3QgdD10aGlzLnJ1bGVzLmlubGluZS50YWcuZXhlYyhlKTtpZih0KXJldHVybiF0aGlzLmxleGVyLnN0YXRlLmluTGluayYmL148YSAvaS50ZXN0KHRbMF0pP3RoaXMubGV4ZXIuc3RhdGUuaW5MaW5rPSEwOnRoaXMubGV4ZXIuc3RhdGUuaW5MaW5rJiYvXjxcL2E+L2kudGVzdCh0WzBdKSYmKHRoaXMubGV4ZXIuc3RhdGUuaW5MaW5rPSExKSwhdGhpcy5sZXhlci5zdGF0ZS5pblJhd0Jsb2NrJiYvXjwocHJlfGNvZGV8a2JkfHNjcmlwdCkoXHN8PikvaS50ZXN0KHRbMF0pP3RoaXMubGV4ZXIuc3RhdGUuaW5SYXdCbG9jaz0hMDp0aGlzLmxleGVyLnN0YXRlLmluUmF3QmxvY2smJi9ePFwvKHByZXxjb2RlfGtiZHxzY3JpcHQpKFxzfD4pL2kudGVzdCh0WzBdKSYmKHRoaXMubGV4ZXIuc3RhdGUuaW5SYXdCbG9jaz0hMSkse3R5cGU6Imh0bWwiLHJhdzp0WzBdLGluTGluazp0aGlzLmxleGVyLnN0YXRlLmluTGluayxpblJhd0Jsb2NrOnRoaXMubGV4ZXIuc3RhdGUuaW5SYXdCbG9jayxibG9jazohMSx0ZXh0OnRbMF19fWxpbmsoZSl7Y29uc3QgdD10aGlzLnJ1bGVzLmlubGluZS5saW5rLmV4ZWMoZSk7aWYodCl7Y29uc3QgZT10WzJdLnRyaW0oKTtpZighdGhpcy5vcHRpb25zLnBlZGFudGljJiYvXjwvLnRlc3QoZSkpe2lmKCEvPiQvLnRlc3QoZSkpcmV0dXJuO2NvbnN0IHQ9eChlLnNsaWNlKDAsLTEpLCJcXCIpO2lmKChlLmxlbmd0aC10Lmxlbmd0aCklMj09MClyZXR1cm59ZWxzZXtjb25zdCBlPWZ1bmN0aW9uKGUsdCl7aWYoLTE9PT1lLmluZGV4T2YodFsxXSkpcmV0dXJuLTE7bGV0IG49MDtmb3IobGV0IHM9MDtzPGUubGVuZ3RoO3MrKylpZigiXFwiPT09ZVtzXSlzKys7ZWxzZSBpZihlW3NdPT09dFswXSluKys7ZWxzZSBpZihlW3NdPT09dFsxXSYmKG4tLSxuPDApKXJldHVybiBzO3JldHVybi0xfSh0WzJdLCIoKSIpO2lmKGU+LTEpe2NvbnN0IG49KDA9PT10WzBdLmluZGV4T2YoIiEiKT81OjQpK3RbMV0ubGVuZ3RoK2U7dFsyXT10WzJdLnN1YnN0cmluZygwLGUpLHRbMF09dFswXS5zdWJzdHJpbmcoMCxuKS50cmltKCksdFszXT0iIn19bGV0IG49dFsyXSxzPSIiO2lmKHRoaXMub3B0aW9ucy5wZWRhbnRpYyl7Y29uc3QgZT0vXihbXiciXSpbXlxzXSlccysoWyciXSkoLiopXDIvLmV4ZWMobik7ZSYmKG49ZVsxXSxzPWVbM10pfWVsc2Ugcz10WzNdP3RbM10uc2xpY2UoMSwtMSk6IiI7cmV0dXJuIG49bi50cmltKCksL148Ly50ZXN0KG4pJiYobj10aGlzLm9wdGlvbnMucGVkYW50aWMmJiEvPiQvLnRlc3QoZSk/bi5zbGljZSgxKTpuLnNsaWNlKDEsLTEpKSxiKHQse2hyZWY6bj9uLnJlcGxhY2UodGhpcy5ydWxlcy5pbmxpbmUuYW55UHVuY3R1YXRpb24sIiQxIik6bix0aXRsZTpzP3MucmVwbGFjZSh0aGlzLnJ1bGVzLmlubGluZS5hbnlQdW5jdHVhdGlvbiwiJDEiKTpzfSx0WzBdLHRoaXMubGV4ZXIpfX1yZWZsaW5rKGUsdCl7bGV0IG47aWYoKG49dGhpcy5ydWxlcy5pbmxpbmUucmVmbGluay5leGVjKGUpKXx8KG49dGhpcy5ydWxlcy5pbmxpbmUubm9saW5rLmV4ZWMoZSkpKXtjb25zdCBlPXRbKG5bMl18fG5bMV0pLnJlcGxhY2UoL1xzKy9nLCIgIikudG9Mb3dlckNhc2UoKV07aWYoIWUpe2NvbnN0IGU9blswXS5jaGFyQXQoMCk7cmV0dXJue3R5cGU6InRleHQiLHJhdzplLHRleHQ6ZX19cmV0dXJuIGIobixlLG5bMF0sdGhpcy5sZXhlcil9fWVtU3Ryb25nKGUsdCxuPSIiKXtsZXQgcz10aGlzLnJ1bGVzLmlubGluZS5lbVN0cm9uZ0xEZWxpbS5leGVjKGUpO2lmKCFzKXJldHVybjtpZihzWzNdJiZuLm1hdGNoKC9bXHB7TH1ccHtOfV0vdSkpcmV0dXJuO2lmKCEoc1sxXXx8c1syXXx8IiIpfHwhbnx8dGhpcy5ydWxlcy5pbmxpbmUucHVuY3R1YXRpb24uZXhlYyhuKSl7Y29uc3Qgbj1bLi4uc1swXV0ubGVuZ3RoLTE7bGV0IHIsaSxsPW4sbz0wO2NvbnN0IGE9IioiPT09c1swXVswXT90aGlzLnJ1bGVzLmlubGluZS5lbVN0cm9uZ1JEZWxpbUFzdDp0aGlzLnJ1bGVzLmlubGluZS5lbVN0cm9uZ1JEZWxpbVVuZDtmb3IoYS5sYXN0SW5kZXg9MCx0PXQuc2xpY2UoLTEqZS5sZW5ndGgrbik7bnVsbCE9KHM9YS5leGVjKHQpKTspe2lmKHI9c1sxXXx8c1syXXx8c1szXXx8c1s0XXx8c1s1XXx8c1s2XSwhciljb250aW51ZTtpZihpPVsuLi5yXS5sZW5ndGgsc1szXXx8c1s0XSl7bCs9aTtjb250aW51ZX1pZigoc1s1XXx8c1s2XSkmJm4lMyYmISgobitpKSUzKSl7bys9aTtjb250aW51ZX1pZihsLT1pLGw+MCljb250aW51ZTtpPU1hdGgubWluKGksaStsK28pO2NvbnN0IHQ9Wy4uLnNbMF1dWzBdLmxlbmd0aCxhPWUuc2xpY2UoMCxuK3MuaW5kZXgrdCtpKTtpZihNYXRoLm1pbihuLGkpJTIpe2NvbnN0IGU9YS5zbGljZSgxLC0xKTtyZXR1cm57dHlwZToiZW0iLHJhdzphLHRleHQ6ZSx0b2tlbnM6dGhpcy5sZXhlci5pbmxpbmVUb2tlbnMoZSl9fWNvbnN0IGM9YS5zbGljZSgyLC0yKTtyZXR1cm57dHlwZToic3Ryb25nIixyYXc6YSx0ZXh0OmMsdG9rZW5zOnRoaXMubGV4ZXIuaW5saW5lVG9rZW5zKGMpfX19fWNvZGVzcGFuKGUpe2NvbnN0IHQ9dGhpcy5ydWxlcy5pbmxpbmUuY29kZS5leGVjKGUpO2lmKHQpe2xldCBlPXRbMl0ucmVwbGFjZSgvXG4vZywiICIpO2NvbnN0IG49L1teIF0vLnRlc3QoZSkscz0vXiAvLnRlc3QoZSkmJi8gJC8udGVzdChlKTtyZXR1cm4gbiYmcyYmKGU9ZS5zdWJzdHJpbmcoMSxlLmxlbmd0aC0xKSksZT1jKGUsITApLHt0eXBlOiJjb2Rlc3BhbiIscmF3OnRbMF0sdGV4dDplfX19YnIoZSl7Y29uc3QgdD10aGlzLnJ1bGVzLmlubGluZS5ici5leGVjKGUpO2lmKHQpcmV0dXJue3R5cGU6ImJyIixyYXc6dFswXX19ZGVsKGUpe2NvbnN0IHQ9dGhpcy5ydWxlcy5pbmxpbmUuZGVsLmV4ZWMoZSk7aWYodClyZXR1cm57dHlwZToiZGVsIixyYXc6dFswXSx0ZXh0OnRbMl0sdG9rZW5zOnRoaXMubGV4ZXIuaW5saW5lVG9rZW5zKHRbMl0pfX1hdXRvbGluayhlKXtjb25zdCB0PXRoaXMucnVsZXMuaW5saW5lLmF1dG9saW5rLmV4ZWMoZSk7aWYodCl7bGV0IGUsbjtyZXR1cm4iQCI9PT10WzJdPyhlPWModFsxXSksbj0ibWFpbHRvOiIrZSk6KGU9Yyh0WzFdKSxuPWUpLHt0eXBlOiJsaW5rIixyYXc6dFswXSx0ZXh0OmUsaHJlZjpuLHRva2Vuczpbe3R5cGU6InRleHQiLHJhdzplLHRleHQ6ZX1dfX19dXJsKGUpe2xldCB0O2lmKHQ9dGhpcy5ydWxlcy5pbmxpbmUudXJsLmV4ZWMoZSkpe2xldCBlLG47aWYoIkAiPT09dFsyXSllPWModFswXSksbj0ibWFpbHRvOiIrZTtlbHNle2xldCBzO2Rve3M9dFswXSx0WzBdPXRoaXMucnVsZXMuaW5saW5lLl9iYWNrcGVkYWwuZXhlYyh0WzBdKT8uWzBdPz8iIn13aGlsZShzIT09dFswXSk7ZT1jKHRbMF0pLG49Ind3dy4iPT09dFsxXT8iaHR0cDovLyIrdFswXTp0WzBdfXJldHVybnt0eXBlOiJsaW5rIixyYXc6dFswXSx0ZXh0OmUsaHJlZjpuLHRva2Vuczpbe3R5cGU6InRleHQiLHJhdzplLHRleHQ6ZX1dfX19aW5saW5lVGV4dChlKXtjb25zdCB0PXRoaXMucnVsZXMuaW5saW5lLnRleHQuZXhlYyhlKTtpZih0KXtsZXQgZTtyZXR1cm4gZT10aGlzLmxleGVyLnN0YXRlLmluUmF3QmxvY2s/dFswXTpjKHRbMF0pLHt0eXBlOiJ0ZXh0IixyYXc6dFswXSx0ZXh0OmV9fX19Y29uc3QgbT0vXiB7MCwzfSgoPzotW1x0IF0qKXszLH18KD86X1sgXHRdKil7Myx9fCg/OlwqWyBcdF0qKXszLH0pKD86XG4rfCQpLyx5PS8oPzpbKistXXxcZHsxLDl9Wy4pXSkvLCQ9aygvXig/IWJ1bGwgfGJsb2NrQ29kZXxmZW5jZXN8YmxvY2txdW90ZXxoZWFkaW5nfGh0bWwpKCg/Oi58XG4oPyFccyo/XG58YnVsbCB8YmxvY2tDb2RlfGZlbmNlc3xibG9ja3F1b3RlfGhlYWRpbmd8aHRtbCkpKz8pXG4gezAsM30oPSt8LSspICooPzpcbit8JCkvKS5yZXBsYWNlKC9idWxsL2cseSkucmVwbGFjZSgvYmxvY2tDb2RlL2csLyB7NH0vKS5yZXBsYWNlKC9mZW5jZXMvZywvIHswLDN9KD86YHszLH18fnszLH0pLykucmVwbGFjZSgvYmxvY2txdW90ZS9nLC8gezAsM30+LykucmVwbGFjZSgvaGVhZGluZy9nLC8gezAsM30jezEsNn0vKS5yZXBsYWNlKC9odG1sL2csLyB7MCwzfTxbXlxuPl0rPlxuLykuZ2V0UmVnZXgoKSx6PS9eKFteXG5dKyg/OlxuKD8haHJ8aGVhZGluZ3xsaGVhZGluZ3xibG9ja3F1b3RlfGZlbmNlc3xsaXN0fGh0bWx8dGFibGV8ICtcbilbXlxuXSspKikvLFQ9Lyg/IVxzKlxdKSg/OlxcLnxbXlxbXF1cXF0pKy8sUj1rKC9eIHswLDN9XFsobGFiZWwpXF06ICooPzpcbiAqKT8oW148XHNdW15cc10qfDwuKj8+KSg/Oig/OiArKD86XG4gKik/fCAqXG4gKikodGl0bGUpKT8gKig/OlxuK3wkKS8pLnJlcGxhY2UoImxhYmVsIixUKS5yZXBsYWNlKCJ0aXRsZSIsLyg/OiIoPzpcXCI/fFteIlxcXSkqInwnW14nXG5dKig/OlxuW14nXG5dKykqXG4/J3xcKFteKCldKlwpKS8pLmdldFJlZ2V4KCksXz1rKC9eKCB7MCwzfWJ1bGwpKFsgXHRdW15cbl0rPyk/KD86XG58JCkvKS5yZXBsYWNlKC9idWxsL2cseSkuZ2V0UmVnZXgoKSxBPSJhZGRyZXNzfGFydGljbGV8YXNpZGV8YmFzZXxiYXNlZm9udHxibG9ja3F1b3RlfGJvZHl8Y2FwdGlvbnxjZW50ZXJ8Y29sfGNvbGdyb3VwfGRkfGRldGFpbHN8ZGlhbG9nfGRpcnxkaXZ8ZGx8ZHR8ZmllbGRzZXR8ZmlnY2FwdGlvbnxmaWd1cmV8Zm9vdGVyfGZvcm18ZnJhbWV8ZnJhbWVzZXR8aFsxLTZdfGhlYWR8aGVhZGVyfGhyfGh0bWx8aWZyYW1lfGxlZ2VuZHxsaXxsaW5rfG1haW58bWVudXxtZW51aXRlbXxtZXRhfG5hdnxub2ZyYW1lc3xvbHxvcHRncm91cHxvcHRpb258cHxwYXJhbXxzZWFyY2h8c2VjdGlvbnxzdW1tYXJ5fHRhYmxlfHRib2R5fHRkfHRmb290fHRofHRoZWFkfHRpdGxlfHRyfHRyYWNrfHVsIixTPS88IS0tKD86LT8+fFtcc1xTXSo/KD86LS0+fCQpKS8sST1rKCJeIHswLDN9KD86PChzY3JpcHR8cHJlfHN0eWxlfHRleHRhcmVhKVtcXHM+XVtcXHNcXFNdKj8oPzo8L1xcMT5bXlxcbl0qXFxuK3wkKXxjb21tZW50W15cXG5dKihcXG4rfCQpfDxcXD9bXFxzXFxTXSo/KD86XFw/Plxcbip8JCl8PCFbQS1aXVtcXHNcXFNdKj8oPzo+XFxuKnwkKXw8IVxcW0NEQVRBXFxbW1xcc1xcU10qPyg/OlxcXVxcXT5cXG4qfCQpfDwvPyh0YWcpKD86ICt8XFxufC8/PilbXFxzXFxTXSo/KD86KD86XFxuICopK1xcbnwkKXw8KD8hc2NyaXB0fHByZXxzdHlsZXx0ZXh0YXJlYSkoW2Etel1bXFx3LV0qKSg/OmF0dHJpYnV0ZSkqPyAqLz8+KD89WyBcXHRdKig/OlxcbnwkKSlbXFxzXFxTXSo/KD86KD86XFxuICopK1xcbnwkKXw8Lyg/IXNjcmlwdHxwcmV8c3R5bGV8dGV4dGFyZWEpW2Etel1bXFx3LV0qXFxzKj4oPz1bIFxcdF0qKD86XFxufCQpKVtcXHNcXFNdKj8oPzooPzpcXG4gKikrXFxufCQpKSIsImkiKS5yZXBsYWNlKCJjb21tZW50IixTKS5yZXBsYWNlKCJ0YWciLEEpLnJlcGxhY2UoImF0dHJpYnV0ZSIsLyArW2EtekEtWjpfXVtcdy46LV0qKD86ICo9ICoiW14iXG5dKiJ8ICo9IConW14nXG5dKid8ICo9ICpbXlxzIic9PD5gXSspPy8pLmdldFJlZ2V4KCksRT1rKHopLnJlcGxhY2UoImhyIixtKS5yZXBsYWNlKCJoZWFkaW5nIiwiIHswLDN9I3sxLDZ9KD86XFxzfCQpIikucmVwbGFjZSgifGxoZWFkaW5nIiwiIikucmVwbGFjZSgifHRhYmxlIiwiIikucmVwbGFjZSgiYmxvY2txdW90ZSIsIiB7MCwzfT4iKS5yZXBsYWNlKCJmZW5jZXMiLCIgezAsM30oPzpgezMsfSg/PVteYFxcbl0qXFxuKXx+ezMsfSlbXlxcbl0qXFxuIikucmVwbGFjZSgibGlzdCIsIiB7MCwzfSg/OlsqKy1dfDFbLildKSAiKS5yZXBsYWNlKCJodG1sIiwiPC8/KD86dGFnKSg/OiArfFxcbnwvPz4pfDwoPzpzY3JpcHR8cHJlfHN0eWxlfHRleHRhcmVhfCEtLSkiKS5yZXBsYWNlKCJ0YWciLEEpLmdldFJlZ2V4KCkscT17YmxvY2txdW90ZTprKC9eKCB7MCwzfT4gPyhwYXJhZ3JhcGh8W15cbl0qKSg/OlxufCQpKSsvKS5yZXBsYWNlKCJwYXJhZ3JhcGgiLEUpLmdldFJlZ2V4KCksY29kZTovXiggezR9W15cbl0rKD86XG4oPzogKig/OlxufCQpKSopPykrLyxkZWY6UixmZW5jZXM6L14gezAsM30oYHszLH0oPz1bXmBcbl0qKD86XG58JCkpfH57Myx9KShbXlxuXSopKD86XG58JCkoPzp8KFtcc1xTXSo/KSg/OlxufCQpKSg/OiB7MCwzfVwxW35gXSogKig/PVxufCQpfCQpLyxoZWFkaW5nOi9eIHswLDN9KCN7MSw2fSkoPz1cc3wkKSguKikoPzpcbit8JCkvLGhyOm0saHRtbDpJLGxoZWFkaW5nOiQsbGlzdDpfLG5ld2xpbmU6L14oPzogKig/OlxufCQpKSsvLHBhcmFncmFwaDpFLHRhYmxlOmYsdGV4dDovXlteXG5dKy99LFo9aygiXiAqKFteXFxuIF0uKilcXG4gezAsM30oKD86XFx8ICopPzo/LSs6PyAqKD86XFx8ICo6Py0rOj8gKikqKD86XFx8ICopPykoPzpcXG4oKD86KD8hICpcXG58aHJ8aGVhZGluZ3xibG9ja3F1b3RlfGNvZGV8ZmVuY2VzfGxpc3R8aHRtbCkuKig/OlxcbnwkKSkqKVxcbip8JCkiKS5yZXBsYWNlKCJociIsbSkucmVwbGFjZSgiaGVhZGluZyIsIiB7MCwzfSN7MSw2fSg/Olxcc3wkKSIpLnJlcGxhY2UoImJsb2NrcXVvdGUiLCIgezAsM30+IikucmVwbGFjZSgiY29kZSIsIiB7NH1bXlxcbl0iKS5yZXBsYWNlKCJmZW5jZXMiLCIgezAsM30oPzpgezMsfSg/PVteYFxcbl0qXFxuKXx+ezMsfSlbXlxcbl0qXFxuIikucmVwbGFjZSgibGlzdCIsIiB7MCwzfSg/OlsqKy1dfDFbLildKSAiKS5yZXBsYWNlKCJodG1sIiwiPC8/KD86dGFnKSg/OiArfFxcbnwvPz4pfDwoPzpzY3JpcHR8cHJlfHN0eWxlfHRleHRhcmVhfCEtLSkiKS5yZXBsYWNlKCJ0YWciLEEpLmdldFJlZ2V4KCksTD17Li4ucSx0YWJsZTpaLHBhcmFncmFwaDprKHopLnJlcGxhY2UoImhyIixtKS5yZXBsYWNlKCJoZWFkaW5nIiwiIHswLDN9I3sxLDZ9KD86XFxzfCQpIikucmVwbGFjZSgifGxoZWFkaW5nIiwiIikucmVwbGFjZSgidGFibGUiLFopLnJlcGxhY2UoImJsb2NrcXVvdGUiLCIgezAsM30+IikucmVwbGFjZSgiZmVuY2VzIiwiIHswLDN9KD86YHszLH0oPz1bXmBcXG5dKlxcbil8fnszLH0pW15cXG5dKlxcbiIpLnJlcGxhY2UoImxpc3QiLCIgezAsM30oPzpbKistXXwxWy4pXSkgIikucmVwbGFjZSgiaHRtbCIsIjwvPyg/OnRhZykoPzogK3xcXG58Lz8+KXw8KD86c2NyaXB0fHByZXxzdHlsZXx0ZXh0YXJlYXwhLS0pIikucmVwbGFjZSgidGFnIixBKS5nZXRSZWdleCgpfSxQPXsuLi5xLGh0bWw6aygiXiAqKD86Y29tbWVudCAqKD86XFxufFxccyokKXw8KHRhZylbXFxzXFxTXSs/PC9cXDE+ICooPzpcXG57Mix9fFxccyokKXw8dGFnKD86XCJbXlwiXSpcInwnW14nXSonfFxcc1teJ1wiLz5cXHNdKikqPy8/PiAqKD86XFxuezIsfXxcXHMqJCkpIikucmVwbGFjZSgiY29tbWVudCIsUykucmVwbGFjZSgvdGFnL2csIig/ISg/OmF8ZW18c3Ryb25nfHNtYWxsfHN8Y2l0ZXxxfGRmbnxhYmJyfGRhdGF8dGltZXxjb2RlfHZhcnxzYW1wfGtiZHxzdWJ8c3VwfGl8Ynx1fG1hcmt8cnVieXxydHxycHxiZGl8YmRvfHNwYW58YnJ8d2JyfGluc3xkZWx8aW1nKVxcYilcXHcrKD8hOnxbXlxcd1xcc0BdKkApXFxiIikuZ2V0UmVnZXgoKSxkZWY6L14gKlxbKFteXF1dKylcXTogKjw/KFteXHM+XSspPj8oPzogKyhbIihdW15cbl0rWyIpXSkpPyAqKD86XG4rfCQpLyxoZWFkaW5nOi9eKCN7MSw2fSkoLiopKD86XG4rfCQpLyxmZW5jZXM6ZixsaGVhZGluZzovXiguKz8pXG4gezAsM30oPSt8LSspICooPzpcbit8JCkvLHBhcmFncmFwaDprKHopLnJlcGxhY2UoImhyIixtKS5yZXBsYWNlKCJoZWFkaW5nIiwiICojezEsNn0gKlteXG5dIikucmVwbGFjZSgibGhlYWRpbmciLCQpLnJlcGxhY2UoInx0YWJsZSIsIiIpLnJlcGxhY2UoImJsb2NrcXVvdGUiLCIgezAsM30+IikucmVwbGFjZSgifGZlbmNlcyIsIiIpLnJlcGxhY2UoInxsaXN0IiwiIikucmVwbGFjZSgifGh0bWwiLCIiKS5yZXBsYWNlKCJ8dGFnIiwiIikuZ2V0UmVnZXgoKX0sUT0vXlxcKFshIiMkJSYnKCkqKyxcLS4vOjs8PT4/QFxbXF1cXF5fYHt8fX5dKS8sdj0vXiggezIsfXxcXClcbig/IVxzKiQpLyxCPSJcXHB7UH1cXHB7U30iLEM9aygvXigoPyFbKl9dKVtcc3B1bmN0dWF0aW9uXSkvLCJ1IikucmVwbGFjZSgvcHVuY3R1YXRpb24vZyxCKS5nZXRSZWdleCgpLE09aygvXig/OlwqKyg/OigoPyFcKilbcHVuY3RdKXxbXlxzKl0pKXxeXysoPzooKD8hXylbcHVuY3RdKXwoW15cc19dKSkvLCJ1IikucmVwbGFjZSgvcHVuY3QvZyxCKS5nZXRSZWdleCgpLE89aygiXlteXypdKj9fX1teXypdKj9cXCpbXl8qXSo/KD89X18pfFteKl0rKD89W14qXSl8KD8hXFwqKVtwdW5jdF0oXFwqKykoPz1bXFxzXXwkKXxbXnB1bmN0XFxzXShcXCorKSg/IVxcKikoPz1bcHVuY3RcXHNdfCQpfCg/IVxcKilbcHVuY3RcXHNdKFxcKispKD89W15wdW5jdFxcc10pfFtcXHNdKFxcKispKD8hXFwqKSg/PVtwdW5jdF0pfCg/IVxcKilbcHVuY3RdKFxcKispKD8hXFwqKSg/PVtwdW5jdF0pfFtecHVuY3RcXHNdKFxcKispKD89W15wdW5jdFxcc10pIiwiZ3UiKS5yZXBsYWNlKC9wdW5jdC9nLEIpLmdldFJlZ2V4KCksRD1rKCJeW15fKl0qP1xcKlxcKlteXypdKj9fW15fKl0qPyg/PVxcKlxcKil8W15fXSsoPz1bXl9dKXwoPyFfKVtwdW5jdF0oXyspKD89W1xcc118JCl8W15wdW5jdFxcc10oXyspKD8hXykoPz1bcHVuY3RcXHNdfCQpfCg/IV8pW3B1bmN0XFxzXShfKykoPz1bXnB1bmN0XFxzXSl8W1xcc10oXyspKD8hXykoPz1bcHVuY3RdKXwoPyFfKVtwdW5jdF0oXyspKD8hXykoPz1bcHVuY3RdKSIsImd1IikucmVwbGFjZSgvcHVuY3QvZyxCKS5nZXRSZWdleCgpLGo9aygvXFwoW3B1bmN0XSkvLCJndSIpLnJlcGxhY2UoL3B1bmN0L2csQikuZ2V0UmVnZXgoKSxIPWsoL148KHNjaGVtZTpbXlxzXHgwMC1ceDFmPD5dKnxlbWFpbCk+LykucmVwbGFjZSgic2NoZW1lIiwvW2EtekEtWl1bYS16QS1aMC05Ky4tXXsxLDMxfS8pLnJlcGxhY2UoImVtYWlsIiwvW2EtekEtWjAtOS4hIyQlJicqKy89P15fYHt8fX4tXSsoQClbYS16QS1aMC05XSg/OlthLXpBLVowLTktXXswLDYxfVthLXpBLVowLTldKT8oPzpcLlthLXpBLVowLTldKD86W2EtekEtWjAtOS1dezAsNjF9W2EtekEtWjAtOV0pPykrKD8hWy1fXSkvKS5nZXRSZWdleCgpLFU9ayhTKS5yZXBsYWNlKCIoPzotLVx4M2V8JCkiLCItLVx4M2UiKS5nZXRSZWdleCgpLFg9aygiXmNvbW1lbnR8XjwvW2EtekEtWl1bXFx3Oi1dKlxccyo+fF48W2EtekEtWl1bXFx3LV0qKD86YXR0cmlidXRlKSo/XFxzKi8/PnxePFxcP1tcXHNcXFNdKj9cXD8+fF48IVthLXpBLVpdK1xcc1tcXHNcXFNdKj8+fF48IVxcW0NEQVRBXFxbW1xcc1xcU10qP1xcXVxcXT4iKS5yZXBsYWNlKCJjb21tZW50IixVKS5yZXBsYWNlKCJhdHRyaWJ1dGUiLC9ccytbYS16QS1aOl9dW1x3LjotXSooPzpccyo9XHMqIlteIl0qInxccyo9XHMqJ1teJ10qJ3xccyo9XHMqW15ccyInPTw+YF0rKT8vKS5nZXRSZWdleCgpLEY9Lyg/OlxbKD86XFwufFteXFtcXVxcXSkqXF18XFwufGBbXmBdKmB8W15cW1xdXFxgXSkqPy8sTj1rKC9eIT9cWyhsYWJlbClcXVwoXHMqKGhyZWYpKD86XHMrKHRpdGxlKSk/XHMqXCkvKS5yZXBsYWNlKCJsYWJlbCIsRikucmVwbGFjZSgiaHJlZiIsLzwoPzpcXC58W15cbjw+XFxdKSs+fFteXHNceDAwLVx4MWZdKi8pLnJlcGxhY2UoInRpdGxlIiwvIig/OlxcIj98W14iXFxdKSoifCcoPzpcXCc/fFteJ1xcXSkqJ3xcKCg/OlxcXCk/fFteKVxcXSkqXCkvKS5nZXRSZWdleCgpLEc9aygvXiE/XFsobGFiZWwpXF1cWyhyZWYpXF0vKS5yZXBsYWNlKCJsYWJlbCIsRikucmVwbGFjZSgicmVmIixUKS5nZXRSZWdleCgpLEo9aygvXiE/XFsocmVmKVxdKD86XFtcXSk/LykucmVwbGFjZSgicmVmIixUKS5nZXRSZWdleCgpLEs9e19iYWNrcGVkYWw6ZixhbnlQdW5jdHVhdGlvbjpqLGF1dG9saW5rOkgsYmxvY2tTa2lwOi9cW1teW1xdXSo/XF1cKFteXChcKV0qP1wpfGBbXmBdKj9gfDxbXjw+XSo/Pi9nLGJyOnYsY29kZTovXihgKykoW15gXXxbXmBdW1xzXFNdKj9bXmBdKVwxKD8hYCkvLGRlbDpmLGVtU3Ryb25nTERlbGltOk0sZW1TdHJvbmdSRGVsaW1Bc3Q6TyxlbVN0cm9uZ1JEZWxpbVVuZDpELGVzY2FwZTpRLGxpbms6Tixub2xpbms6SixwdW5jdHVhdGlvbjpDLHJlZmxpbms6RyxyZWZsaW5rU2VhcmNoOmsoInJlZmxpbmt8bm9saW5rKD8hXFwoKSIsImciKS5yZXBsYWNlKCJyZWZsaW5rIixHKS5yZXBsYWNlKCJub2xpbmsiLEopLmdldFJlZ2V4KCksdGFnOlgsdGV4dDovXihgK3xbXmBdKSg/Oig/PSB7Mix9XG4pfFtcc1xTXSo/KD86KD89W1xcPCFcW2AqX118XGJffCQpfFteIF0oPz0gezIsfVxuKSkpLyx1cmw6Zn0sVj17Li4uSyxsaW5rOmsoL14hP1xbKGxhYmVsKVxdXCgoLio/KVwpLykucmVwbGFjZSgibGFiZWwiLEYpLmdldFJlZ2V4KCkscmVmbGluazprKC9eIT9cWyhsYWJlbClcXVxzKlxbKFteXF1dKilcXS8pLnJlcGxhY2UoImxhYmVsIixGKS5nZXRSZWdleCgpfSxXPXsuLi5LLGVzY2FwZTprKFEpLnJlcGxhY2UoIl0pIiwifnxdKSIpLmdldFJlZ2V4KCksdXJsOmsoL14oKD86ZnRwfGh0dHBzPyk6XC9cL3x3d3dcLikoPzpbYS16QS1aMC05XC1dK1wuPykrW15cczxdKnxeZW1haWwvLCJpIikucmVwbGFjZSgiZW1haWwiLC9bQS1aYS16MC05Ll8rLV0rKEApW2EtekEtWjAtOS1fXSsoPzpcLlthLXpBLVowLTktX10qW2EtekEtWjAtOV0pKyg/IVstX10pLykuZ2V0UmVnZXgoKSxfYmFja3BlZGFsOi8oPzpbXj8hLiw6OypfJyJ+KCkmXSt8XChbXildKlwpfCYoPyFbYS16QS1aMC05XSs7JCl8Wz8hLiw6OypfJyJ+KV0rKD8hJCkpKy8sZGVsOi9eKH5+PykoPz1bXlxzfl0pKFtcc1xTXSo/W15cc35dKVwxKD89W15+XXwkKS8sdGV4dDovXihbYH5dK3xbXmB+XSkoPzooPz0gezIsfVxuKXwoPz1bYS16QS1aMC05LiEjJCUmJyorXC89P19ge1x8fX4tXStAKXxbXHNcU10qPyg/Oig/PVtcXDwhXFtgKn5fXXxcYl98aHR0cHM/OlwvXC98ZnRwOlwvXC98d3d3XC58JCl8W14gXSg/PSB7Mix9XG4pfFteYS16QS1aMC05LiEjJCUmJyorXC89P19ge1x8fX4tXSg/PVthLXpBLVowLTkuISMkJSYnKitcLz0/X2B7XHx9fi1dK0ApKSkvfSxZPXsuLi5XLGJyOmsodikucmVwbGFjZSgiezIsfSIsIioiKS5nZXRSZWdleCgpLHRleHQ6ayhXLnRleHQpLnJlcGxhY2UoIlxcYl8iLCJcXGJffCB7Mix9XFxuIikucmVwbGFjZSgvXHsyLFx9L2csIioiKS5nZXRSZWdleCgpfSxlZT17bm9ybWFsOnEsZ2ZtOkwscGVkYW50aWM6UH0sdGU9e25vcm1hbDpLLGdmbTpXLGJyZWFrczpZLHBlZGFudGljOlZ9O2NsYXNzIG5le3Rva2VucztvcHRpb25zO3N0YXRlO3Rva2VuaXplcjtpbmxpbmVRdWV1ZTtjb25zdHJ1Y3Rvcih0KXt0aGlzLnRva2Vucz1bXSx0aGlzLnRva2Vucy5saW5rcz1PYmplY3QuY3JlYXRlKG51bGwpLHRoaXMub3B0aW9ucz10fHxlLmRlZmF1bHRzLHRoaXMub3B0aW9ucy50b2tlbml6ZXI9dGhpcy5vcHRpb25zLnRva2VuaXplcnx8bmV3IHcsdGhpcy50b2tlbml6ZXI9dGhpcy5vcHRpb25zLnRva2VuaXplcix0aGlzLnRva2VuaXplci5vcHRpb25zPXRoaXMub3B0aW9ucyx0aGlzLnRva2VuaXplci5sZXhlcj10aGlzLHRoaXMuaW5saW5lUXVldWU9W10sdGhpcy5zdGF0ZT17aW5MaW5rOiExLGluUmF3QmxvY2s6ITEsdG9wOiEwfTtjb25zdCBuPXtibG9jazplZS5ub3JtYWwsaW5saW5lOnRlLm5vcm1hbH07dGhpcy5vcHRpb25zLnBlZGFudGljPyhuLmJsb2NrPWVlLnBlZGFudGljLG4uaW5saW5lPXRlLnBlZGFudGljKTp0aGlzLm9wdGlvbnMuZ2ZtJiYobi5ibG9jaz1lZS5nZm0sdGhpcy5vcHRpb25zLmJyZWFrcz9uLmlubGluZT10ZS5icmVha3M6bi5pbmxpbmU9dGUuZ2ZtKSx0aGlzLnRva2VuaXplci5ydWxlcz1ufXN0YXRpYyBnZXQgcnVsZXMoKXtyZXR1cm57YmxvY2s6ZWUsaW5saW5lOnRlfX1zdGF0aWMgbGV4KGUsdCl7cmV0dXJuIG5ldyBuZSh0KS5sZXgoZSl9c3RhdGljIGxleElubGluZShlLHQpe3JldHVybiBuZXcgbmUodCkuaW5saW5lVG9rZW5zKGUpfWxleChlKXtlPWUucmVwbGFjZSgvXHJcbnxcci9nLCJcbiIpLHRoaXMuYmxvY2tUb2tlbnMoZSx0aGlzLnRva2Vucyk7Zm9yKGxldCBlPTA7ZTx0aGlzLmlubGluZVF1ZXVlLmxlbmd0aDtlKyspe2NvbnN0IHQ9dGhpcy5pbmxpbmVRdWV1ZVtlXTt0aGlzLmlubGluZVRva2Vucyh0LnNyYyx0LnRva2Vucyl9cmV0dXJuIHRoaXMuaW5saW5lUXVldWU9W10sdGhpcy50b2tlbnN9YmxvY2tUb2tlbnMoZSx0PVtdKXtsZXQgbixzLHIsaTtmb3IoZT10aGlzLm9wdGlvbnMucGVkYW50aWM/ZS5yZXBsYWNlKC9cdC9nLCIgICAgIikucmVwbGFjZSgvXiArJC9nbSwiIik6ZS5yZXBsYWNlKC9eKCAqKShcdCspL2dtLCgoZSx0LG4pPT50KyIgICAgIi5yZXBlYXQobi5sZW5ndGgpKSk7ZTspaWYoISh0aGlzLm9wdGlvbnMuZXh0ZW5zaW9ucyYmdGhpcy5vcHRpb25zLmV4dGVuc2lvbnMuYmxvY2smJnRoaXMub3B0aW9ucy5leHRlbnNpb25zLmJsb2NrLnNvbWUoKHM9PiEhKG49cy5jYWxsKHtsZXhlcjp0aGlzfSxlLHQpKSYmKGU9ZS5zdWJzdHJpbmcobi5yYXcubGVuZ3RoKSx0LnB1c2gobiksITApKSkpKWlmKG49dGhpcy50b2tlbml6ZXIuc3BhY2UoZSkpZT1lLnN1YnN0cmluZyhuLnJhdy5sZW5ndGgpLDE9PT1uLnJhdy5sZW5ndGgmJnQubGVuZ3RoPjA/dFt0Lmxlbmd0aC0xXS5yYXcrPSJcbiI6dC5wdXNoKG4pO2Vsc2UgaWYobj10aGlzLnRva2VuaXplci5jb2RlKGUpKWU9ZS5zdWJzdHJpbmcobi5yYXcubGVuZ3RoKSxzPXRbdC5sZW5ndGgtMV0sIXN8fCJwYXJhZ3JhcGgiIT09cy50eXBlJiYidGV4dCIhPT1zLnR5cGU/dC5wdXNoKG4pOihzLnJhdys9IlxuIituLnJhdyxzLnRleHQrPSJcbiIrbi50ZXh0LHRoaXMuaW5saW5lUXVldWVbdGhpcy5pbmxpbmVRdWV1ZS5sZW5ndGgtMV0uc3JjPXMudGV4dCk7ZWxzZSBpZihuPXRoaXMudG9rZW5pemVyLmZlbmNlcyhlKSllPWUuc3Vic3RyaW5nKG4ucmF3Lmxlbmd0aCksdC5wdXNoKG4pO2Vsc2UgaWYobj10aGlzLnRva2VuaXplci5oZWFkaW5nKGUpKWU9ZS5zdWJzdHJpbmcobi5yYXcubGVuZ3RoKSx0LnB1c2gobik7ZWxzZSBpZihuPXRoaXMudG9rZW5pemVyLmhyKGUpKWU9ZS5zdWJzdHJpbmcobi5yYXcubGVuZ3RoKSx0LnB1c2gobik7ZWxzZSBpZihuPXRoaXMudG9rZW5pemVyLmJsb2NrcXVvdGUoZSkpZT1lLnN1YnN0cmluZyhuLnJhdy5sZW5ndGgpLHQucHVzaChuKTtlbHNlIGlmKG49dGhpcy50b2tlbml6ZXIubGlzdChlKSllPWUuc3Vic3RyaW5nKG4ucmF3Lmxlbmd0aCksdC5wdXNoKG4pO2Vsc2UgaWYobj10aGlzLnRva2VuaXplci5odG1sKGUpKWU9ZS5zdWJzdHJpbmcobi5yYXcubGVuZ3RoKSx0LnB1c2gobik7ZWxzZSBpZihuPXRoaXMudG9rZW5pemVyLmRlZihlKSllPWUuc3Vic3RyaW5nKG4ucmF3Lmxlbmd0aCkscz10W3QubGVuZ3RoLTFdLCFzfHwicGFyYWdyYXBoIiE9PXMudHlwZSYmInRleHQiIT09cy50eXBlP3RoaXMudG9rZW5zLmxpbmtzW24udGFnXXx8KHRoaXMudG9rZW5zLmxpbmtzW24udGFnXT17aHJlZjpuLmhyZWYsdGl0bGU6bi50aXRsZX0pOihzLnJhdys9IlxuIituLnJhdyxzLnRleHQrPSJcbiIrbi5yYXcsdGhpcy5pbmxpbmVRdWV1ZVt0aGlzLmlubGluZVF1ZXVlLmxlbmd0aC0xXS5zcmM9cy50ZXh0KTtlbHNlIGlmKG49dGhpcy50b2tlbml6ZXIudGFibGUoZSkpZT1lLnN1YnN0cmluZyhuLnJhdy5sZW5ndGgpLHQucHVzaChuKTtlbHNlIGlmKG49dGhpcy50b2tlbml6ZXIubGhlYWRpbmcoZSkpZT1lLnN1YnN0cmluZyhuLnJhdy5sZW5ndGgpLHQucHVzaChuKTtlbHNle2lmKHI9ZSx0aGlzLm9wdGlvbnMuZXh0ZW5zaW9ucyYmdGhpcy5vcHRpb25zLmV4dGVuc2lvbnMuc3RhcnRCbG9jayl7bGV0IHQ9MS8wO2NvbnN0IG49ZS5zbGljZSgxKTtsZXQgczt0aGlzLm9wdGlvbnMuZXh0ZW5zaW9ucy5zdGFydEJsb2NrLmZvckVhY2goKGU9PntzPWUuY2FsbCh7bGV4ZXI6dGhpc30sbiksIm51bWJlciI9PXR5cGVvZiBzJiZzPj0wJiYodD1NYXRoLm1pbih0LHMpKX0pKSx0PDEvMCYmdD49MCYmKHI9ZS5zdWJzdHJpbmcoMCx0KzEpKX1pZih0aGlzLnN0YXRlLnRvcCYmKG49dGhpcy50b2tlbml6ZXIucGFyYWdyYXBoKHIpKSlzPXRbdC5sZW5ndGgtMV0saSYmInBhcmFncmFwaCI9PT1zLnR5cGU/KHMucmF3Kz0iXG4iK24ucmF3LHMudGV4dCs9IlxuIituLnRleHQsdGhpcy5pbmxpbmVRdWV1ZS5wb3AoKSx0aGlzLmlubGluZVF1ZXVlW3RoaXMuaW5saW5lUXVldWUubGVuZ3RoLTFdLnNyYz1zLnRleHQpOnQucHVzaChuKSxpPXIubGVuZ3RoIT09ZS5sZW5ndGgsZT1lLnN1YnN0cmluZyhuLnJhdy5sZW5ndGgpO2Vsc2UgaWYobj10aGlzLnRva2VuaXplci50ZXh0KGUpKWU9ZS5zdWJzdHJpbmcobi5yYXcubGVuZ3RoKSxzPXRbdC5sZW5ndGgtMV0scyYmInRleHQiPT09cy50eXBlPyhzLnJhdys9IlxuIituLnJhdyxzLnRleHQrPSJcbiIrbi50ZXh0LHRoaXMuaW5saW5lUXVldWUucG9wKCksdGhpcy5pbmxpbmVRdWV1ZVt0aGlzLmlubGluZVF1ZXVlLmxlbmd0aC0xXS5zcmM9cy50ZXh0KTp0LnB1c2gobik7ZWxzZSBpZihlKXtjb25zdCB0PSJJbmZpbml0ZSBsb29wIG9uIGJ5dGU6ICIrZS5jaGFyQ29kZUF0KDApO2lmKHRoaXMub3B0aW9ucy5zaWxlbnQpe2NvbnNvbGUuZXJyb3IodCk7YnJlYWt9dGhyb3cgbmV3IEVycm9yKHQpfX1yZXR1cm4gdGhpcy5zdGF0ZS50b3A9ITAsdH1pbmxpbmUoZSx0PVtdKXtyZXR1cm4gdGhpcy5pbmxpbmVRdWV1ZS5wdXNoKHtzcmM6ZSx0b2tlbnM6dH0pLHR9aW5saW5lVG9rZW5zKGUsdD1bXSl7bGV0IG4scyxyLGksbCxvLGE9ZTtpZih0aGlzLnRva2Vucy5saW5rcyl7Y29uc3QgZT1PYmplY3Qua2V5cyh0aGlzLnRva2Vucy5saW5rcyk7aWYoZS5sZW5ndGg+MClmb3IoO251bGwhPShpPXRoaXMudG9rZW5pemVyLnJ1bGVzLmlubGluZS5yZWZsaW5rU2VhcmNoLmV4ZWMoYSkpOyllLmluY2x1ZGVzKGlbMF0uc2xpY2UoaVswXS5sYXN0SW5kZXhPZigiWyIpKzEsLTEpKSYmKGE9YS5zbGljZSgwLGkuaW5kZXgpKyJbIisiYSIucmVwZWF0KGlbMF0ubGVuZ3RoLTIpKyJdIithLnNsaWNlKHRoaXMudG9rZW5pemVyLnJ1bGVzLmlubGluZS5yZWZsaW5rU2VhcmNoLmxhc3RJbmRleCkpfWZvcig7bnVsbCE9KGk9dGhpcy50b2tlbml6ZXIucnVsZXMuaW5saW5lLmJsb2NrU2tpcC5leGVjKGEpKTspYT1hLnNsaWNlKDAsaS5pbmRleCkrIlsiKyJhIi5yZXBlYXQoaVswXS5sZW5ndGgtMikrIl0iK2Euc2xpY2UodGhpcy50b2tlbml6ZXIucnVsZXMuaW5saW5lLmJsb2NrU2tpcC5sYXN0SW5kZXgpO2Zvcig7bnVsbCE9KGk9dGhpcy50b2tlbml6ZXIucnVsZXMuaW5saW5lLmFueVB1bmN0dWF0aW9uLmV4ZWMoYSkpOylhPWEuc2xpY2UoMCxpLmluZGV4KSsiKysiK2Euc2xpY2UodGhpcy50b2tlbml6ZXIucnVsZXMuaW5saW5lLmFueVB1bmN0dWF0aW9uLmxhc3RJbmRleCk7Zm9yKDtlOylpZihsfHwobz0iIiksbD0hMSwhKHRoaXMub3B0aW9ucy5leHRlbnNpb25zJiZ0aGlzLm9wdGlvbnMuZXh0ZW5zaW9ucy5pbmxpbmUmJnRoaXMub3B0aW9ucy5leHRlbnNpb25zLmlubGluZS5zb21lKChzPT4hIShuPXMuY2FsbCh7bGV4ZXI6dGhpc30sZSx0KSkmJihlPWUuc3Vic3RyaW5nKG4ucmF3Lmxlbmd0aCksdC5wdXNoKG4pLCEwKSkpKSlpZihuPXRoaXMudG9rZW5pemVyLmVzY2FwZShlKSllPWUuc3Vic3RyaW5nKG4ucmF3Lmxlbmd0aCksdC5wdXNoKG4pO2Vsc2UgaWYobj10aGlzLnRva2VuaXplci50YWcoZSkpZT1lLnN1YnN0cmluZyhuLnJhdy5sZW5ndGgpLHM9dFt0Lmxlbmd0aC0xXSxzJiYidGV4dCI9PT1uLnR5cGUmJiJ0ZXh0Ij09PXMudHlwZT8ocy5yYXcrPW4ucmF3LHMudGV4dCs9bi50ZXh0KTp0LnB1c2gobik7ZWxzZSBpZihuPXRoaXMudG9rZW5pemVyLmxpbmsoZSkpZT1lLnN1YnN0cmluZyhuLnJhdy5sZW5ndGgpLHQucHVzaChuKTtlbHNlIGlmKG49dGhpcy50b2tlbml6ZXIucmVmbGluayhlLHRoaXMudG9rZW5zLmxpbmtzKSllPWUuc3Vic3RyaW5nKG4ucmF3Lmxlbmd0aCkscz10W3QubGVuZ3RoLTFdLHMmJiJ0ZXh0Ij09PW4udHlwZSYmInRleHQiPT09cy50eXBlPyhzLnJhdys9bi5yYXcscy50ZXh0Kz1uLnRleHQpOnQucHVzaChuKTtlbHNlIGlmKG49dGhpcy50b2tlbml6ZXIuZW1TdHJvbmcoZSxhLG8pKWU9ZS5zdWJzdHJpbmcobi5yYXcubGVuZ3RoKSx0LnB1c2gobik7ZWxzZSBpZihuPXRoaXMudG9rZW5pemVyLmNvZGVzcGFuKGUpKWU9ZS5zdWJzdHJpbmcobi5yYXcubGVuZ3RoKSx0LnB1c2gobik7ZWxzZSBpZihuPXRoaXMudG9rZW5pemVyLmJyKGUpKWU9ZS5zdWJzdHJpbmcobi5yYXcubGVuZ3RoKSx0LnB1c2gobik7ZWxzZSBpZihuPXRoaXMudG9rZW5pemVyLmRlbChlKSllPWUuc3Vic3RyaW5nKG4ucmF3Lmxlbmd0aCksdC5wdXNoKG4pO2Vsc2UgaWYobj10aGlzLnRva2VuaXplci5hdXRvbGluayhlKSllPWUuc3Vic3RyaW5nKG4ucmF3Lmxlbmd0aCksdC5wdXNoKG4pO2Vsc2UgaWYodGhpcy5zdGF0ZS5pbkxpbmt8fCEobj10aGlzLnRva2VuaXplci51cmwoZSkpKXtpZihyPWUsdGhpcy5vcHRpb25zLmV4dGVuc2lvbnMmJnRoaXMub3B0aW9ucy5leHRlbnNpb25zLnN0YXJ0SW5saW5lKXtsZXQgdD0xLzA7Y29uc3Qgbj1lLnNsaWNlKDEpO2xldCBzO3RoaXMub3B0aW9ucy5leHRlbnNpb25zLnN0YXJ0SW5saW5lLmZvckVhY2goKGU9PntzPWUuY2FsbCh7bGV4ZXI6dGhpc30sbiksIm51bWJlciI9PXR5cGVvZiBzJiZzPj0wJiYodD1NYXRoLm1pbih0LHMpKX0pKSx0PDEvMCYmdD49MCYmKHI9ZS5zdWJzdHJpbmcoMCx0KzEpKX1pZihuPXRoaXMudG9rZW5pemVyLmlubGluZVRleHQocikpZT1lLnN1YnN0cmluZyhuLnJhdy5sZW5ndGgpLCJfIiE9PW4ucmF3LnNsaWNlKC0xKSYmKG89bi5yYXcuc2xpY2UoLTEpKSxsPSEwLHM9dFt0Lmxlbmd0aC0xXSxzJiYidGV4dCI9PT1zLnR5cGU/KHMucmF3Kz1uLnJhdyxzLnRleHQrPW4udGV4dCk6dC5wdXNoKG4pO2Vsc2UgaWYoZSl7Y29uc3QgdD0iSW5maW5pdGUgbG9vcCBvbiBieXRlOiAiK2UuY2hhckNvZGVBdCgwKTtpZih0aGlzLm9wdGlvbnMuc2lsZW50KXtjb25zb2xlLmVycm9yKHQpO2JyZWFrfXRocm93IG5ldyBFcnJvcih0KX19ZWxzZSBlPWUuc3Vic3RyaW5nKG4ucmF3Lmxlbmd0aCksdC5wdXNoKG4pO3JldHVybiB0fX1jbGFzcyBzZXtvcHRpb25zO2NvbnN0cnVjdG9yKHQpe3RoaXMub3B0aW9ucz10fHxlLmRlZmF1bHRzfWNvZGUoZSx0LG4pe2NvbnN0IHM9KHR8fCIiKS5tYXRjaCgvXlxTKi8pPy5bMF07cmV0dXJuIGU9ZS5yZXBsYWNlKC9cbiQvLCIiKSsiXG4iLHM/JzxwcmU+PGNvZGUgY2xhc3M9Imxhbmd1YWdlLScrYyhzKSsnIj4nKyhuP2U6YyhlLCEwKSkrIjwvY29kZT48L3ByZT5cbiI6IjxwcmU+PGNvZGU+Iisobj9lOmMoZSwhMCkpKyI8L2NvZGU+PC9wcmU+XG4ifWJsb2NrcXVvdGUoZSl7cmV0dXJuYDxibG9ja3F1b3RlPlxuJHtlfTwvYmxvY2txdW90ZT5cbmB9aHRtbChlLHQpe3JldHVybiBlfWhlYWRpbmcoZSx0LG4pe3JldHVybmA8aCR7dH0+JHtlfTwvaCR7dH0+XG5gfWhyKCl7cmV0dXJuIjxocj5cbiJ9bGlzdChlLHQsbil7Y29uc3Qgcz10PyJvbCI6InVsIjtyZXR1cm4iPCIrcysodCYmMSE9PW4/JyBzdGFydD0iJytuKyciJzoiIikrIj5cbiIrZSsiPC8iK3MrIj5cbiJ9bGlzdGl0ZW0oZSx0LG4pe3JldHVybmA8bGk+JHtlfTwvbGk+XG5gfWNoZWNrYm94KGUpe3JldHVybiI8aW5wdXQgIisoZT8nY2hlY2tlZD0iIiAnOiIiKSsnZGlzYWJsZWQ9IiIgdHlwZT0iY2hlY2tib3giPid9cGFyYWdyYXBoKGUpe3JldHVybmA8cD4ke2V9PC9wPlxuYH10YWJsZShlLHQpe3JldHVybiB0JiYodD1gPHRib2R5PiR7dH08L3Rib2R5PmApLCI8dGFibGU+XG48dGhlYWQ+XG4iK2UrIjwvdGhlYWQ+XG4iK3QrIjwvdGFibGU+XG4ifXRhYmxlcm93KGUpe3JldHVybmA8dHI+XG4ke2V9PC90cj5cbmB9dGFibGVjZWxsKGUsdCl7Y29uc3Qgbj10LmhlYWRlcj8idGgiOiJ0ZCI7cmV0dXJuKHQuYWxpZ24/YDwke259IGFsaWduPSIke3QuYWxpZ259Ij5gOmA8JHtufT5gKStlK2A8LyR7bn0+XG5gfXN0cm9uZyhlKXtyZXR1cm5gPHN0cm9uZz4ke2V9PC9zdHJvbmc+YH1lbShlKXtyZXR1cm5gPGVtPiR7ZX08L2VtPmB9Y29kZXNwYW4oZSl7cmV0dXJuYDxjb2RlPiR7ZX08L2NvZGU+YH1icigpe3JldHVybiI8YnI+In1kZWwoZSl7cmV0dXJuYDxkZWw+JHtlfTwvZGVsPmB9bGluayhlLHQsbil7Y29uc3Qgcz1nKGUpO2lmKG51bGw9PT1zKXJldHVybiBuO2xldCByPSc8YSBocmVmPSInKyhlPXMpKyciJztyZXR1cm4gdCYmKHIrPScgdGl0bGU9IicrdCsnIicpLHIrPSI+IituKyI8L2E+IixyfWltYWdlKGUsdCxuKXtjb25zdCBzPWcoZSk7aWYobnVsbD09PXMpcmV0dXJuIG47bGV0IHI9YDxpbWcgc3JjPSIke2U9c30iIGFsdD0iJHtufSJgO3JldHVybiB0JiYocis9YCB0aXRsZT0iJHt0fSJgKSxyKz0iPiIscn10ZXh0KGUpe3JldHVybiBlfX1jbGFzcyByZXtzdHJvbmcoZSl7cmV0dXJuIGV9ZW0oZSl7cmV0dXJuIGV9Y29kZXNwYW4oZSl7cmV0dXJuIGV9ZGVsKGUpe3JldHVybiBlfWh0bWwoZSl7cmV0dXJuIGV9dGV4dChlKXtyZXR1cm4gZX1saW5rKGUsdCxuKXtyZXR1cm4iIitufWltYWdlKGUsdCxuKXtyZXR1cm4iIitufWJyKCl7cmV0dXJuIiJ9fWNsYXNzIGlle29wdGlvbnM7cmVuZGVyZXI7dGV4dFJlbmRlcmVyO2NvbnN0cnVjdG9yKHQpe3RoaXMub3B0aW9ucz10fHxlLmRlZmF1bHRzLHRoaXMub3B0aW9ucy5yZW5kZXJlcj10aGlzLm9wdGlvbnMucmVuZGVyZXJ8fG5ldyBzZSx0aGlzLnJlbmRlcmVyPXRoaXMub3B0aW9ucy5yZW5kZXJlcix0aGlzLnJlbmRlcmVyLm9wdGlvbnM9dGhpcy5vcHRpb25zLHRoaXMudGV4dFJlbmRlcmVyPW5ldyByZX1zdGF0aWMgcGFyc2UoZSx0KXtyZXR1cm4gbmV3IGllKHQpLnBhcnNlKGUpfXN0YXRpYyBwYXJzZUlubGluZShlLHQpe3JldHVybiBuZXcgaWUodCkucGFyc2VJbmxpbmUoZSl9cGFyc2UoZSx0PSEwKXtsZXQgbj0iIjtmb3IobGV0IHM9MDtzPGUubGVuZ3RoO3MrKyl7Y29uc3Qgcj1lW3NdO2lmKHRoaXMub3B0aW9ucy5leHRlbnNpb25zJiZ0aGlzLm9wdGlvbnMuZXh0ZW5zaW9ucy5yZW5kZXJlcnMmJnRoaXMub3B0aW9ucy5leHRlbnNpb25zLnJlbmRlcmVyc1tyLnR5cGVdKXtjb25zdCBlPXIsdD10aGlzLm9wdGlvbnMuZXh0ZW5zaW9ucy5yZW5kZXJlcnNbZS50eXBlXS5jYWxsKHtwYXJzZXI6dGhpc30sZSk7aWYoITEhPT10fHwhWyJzcGFjZSIsImhyIiwiaGVhZGluZyIsImNvZGUiLCJ0YWJsZSIsImJsb2NrcXVvdGUiLCJsaXN0IiwiaHRtbCIsInBhcmFncmFwaCIsInRleHQiXS5pbmNsdWRlcyhlLnR5cGUpKXtuKz10fHwiIjtjb250aW51ZX19c3dpdGNoKHIudHlwZSl7Y2FzZSJzcGFjZSI6Y29udGludWU7Y2FzZSJociI6bis9dGhpcy5yZW5kZXJlci5ocigpO2NvbnRpbnVlO2Nhc2UiaGVhZGluZyI6e2NvbnN0IGU9cjtuKz10aGlzLnJlbmRlcmVyLmhlYWRpbmcodGhpcy5wYXJzZUlubGluZShlLnRva2VucyksZS5kZXB0aCxwKHRoaXMucGFyc2VJbmxpbmUoZS50b2tlbnMsdGhpcy50ZXh0UmVuZGVyZXIpKSk7Y29udGludWV9Y2FzZSJjb2RlIjp7Y29uc3QgZT1yO24rPXRoaXMucmVuZGVyZXIuY29kZShlLnRleHQsZS5sYW5nLCEhZS5lc2NhcGVkKTtjb250aW51ZX1jYXNlInRhYmxlIjp7Y29uc3QgZT1yO2xldCB0PSIiLHM9IiI7Zm9yKGxldCB0PTA7dDxlLmhlYWRlci5sZW5ndGg7dCsrKXMrPXRoaXMucmVuZGVyZXIudGFibGVjZWxsKHRoaXMucGFyc2VJbmxpbmUoZS5oZWFkZXJbdF0udG9rZW5zKSx7aGVhZGVyOiEwLGFsaWduOmUuYWxpZ25bdF19KTt0Kz10aGlzLnJlbmRlcmVyLnRhYmxlcm93KHMpO2xldCBpPSIiO2ZvcihsZXQgdD0wO3Q8ZS5yb3dzLmxlbmd0aDt0Kyspe2NvbnN0IG49ZS5yb3dzW3RdO3M9IiI7Zm9yKGxldCB0PTA7dDxuLmxlbmd0aDt0Kyspcys9dGhpcy5yZW5kZXJlci50YWJsZWNlbGwodGhpcy5wYXJzZUlubGluZShuW3RdLnRva2Vucykse2hlYWRlcjohMSxhbGlnbjplLmFsaWduW3RdfSk7aSs9dGhpcy5yZW5kZXJlci50YWJsZXJvdyhzKX1uKz10aGlzLnJlbmRlcmVyLnRhYmxlKHQsaSk7Y29udGludWV9Y2FzZSJibG9ja3F1b3RlIjp7Y29uc3QgZT1yLHQ9dGhpcy5wYXJzZShlLnRva2Vucyk7bis9dGhpcy5yZW5kZXJlci5ibG9ja3F1b3RlKHQpO2NvbnRpbnVlfWNhc2UibGlzdCI6e2NvbnN0IGU9cix0PWUub3JkZXJlZCxzPWUuc3RhcnQsaT1lLmxvb3NlO2xldCBsPSIiO2ZvcihsZXQgdD0wO3Q8ZS5pdGVtcy5sZW5ndGg7dCsrKXtjb25zdCBuPWUuaXRlbXNbdF0scz1uLmNoZWNrZWQscj1uLnRhc2s7bGV0IG89IiI7aWYobi50YXNrKXtjb25zdCBlPXRoaXMucmVuZGVyZXIuY2hlY2tib3goISFzKTtpP24udG9rZW5zLmxlbmd0aD4wJiYicGFyYWdyYXBoIj09PW4udG9rZW5zWzBdLnR5cGU/KG4udG9rZW5zWzBdLnRleHQ9ZSsiICIrbi50b2tlbnNbMF0udGV4dCxuLnRva2Vuc1swXS50b2tlbnMmJm4udG9rZW5zWzBdLnRva2Vucy5sZW5ndGg+MCYmInRleHQiPT09bi50b2tlbnNbMF0udG9rZW5zWzBdLnR5cGUmJihuLnRva2Vuc1swXS50b2tlbnNbMF0udGV4dD1lKyIgIituLnRva2Vuc1swXS50b2tlbnNbMF0udGV4dCkpOm4udG9rZW5zLnVuc2hpZnQoe3R5cGU6InRleHQiLHRleHQ6ZSsiICJ9KTpvKz1lKyIgIn1vKz10aGlzLnBhcnNlKG4udG9rZW5zLGkpLGwrPXRoaXMucmVuZGVyZXIubGlzdGl0ZW0obyxyLCEhcyl9bis9dGhpcy5yZW5kZXJlci5saXN0KGwsdCxzKTtjb250aW51ZX1jYXNlImh0bWwiOntjb25zdCBlPXI7bis9dGhpcy5yZW5kZXJlci5odG1sKGUudGV4dCxlLmJsb2NrKTtjb250aW51ZX1jYXNlInBhcmFncmFwaCI6e2NvbnN0IGU9cjtuKz10aGlzLnJlbmRlcmVyLnBhcmFncmFwaCh0aGlzLnBhcnNlSW5saW5lKGUudG9rZW5zKSk7Y29udGludWV9Y2FzZSJ0ZXh0Ijp7bGV0IGk9cixsPWkudG9rZW5zP3RoaXMucGFyc2VJbmxpbmUoaS50b2tlbnMpOmkudGV4dDtmb3IoO3MrMTxlLmxlbmd0aCYmInRleHQiPT09ZVtzKzFdLnR5cGU7KWk9ZVsrK3NdLGwrPSJcbiIrKGkudG9rZW5zP3RoaXMucGFyc2VJbmxpbmUoaS50b2tlbnMpOmkudGV4dCk7bis9dD90aGlzLnJlbmRlcmVyLnBhcmFncmFwaChsKTpsO2NvbnRpbnVlfWRlZmF1bHQ6e2NvbnN0IGU9J1Rva2VuIHdpdGggIicrci50eXBlKyciIHR5cGUgd2FzIG5vdCBmb3VuZC4nO2lmKHRoaXMub3B0aW9ucy5zaWxlbnQpcmV0dXJuIGNvbnNvbGUuZXJyb3IoZSksIiI7dGhyb3cgbmV3IEVycm9yKGUpfX19cmV0dXJuIG59cGFyc2VJbmxpbmUoZSx0KXt0PXR8fHRoaXMucmVuZGVyZXI7bGV0IG49IiI7Zm9yKGxldCBzPTA7czxlLmxlbmd0aDtzKyspe2NvbnN0IHI9ZVtzXTtpZih0aGlzLm9wdGlvbnMuZXh0ZW5zaW9ucyYmdGhpcy5vcHRpb25zLmV4dGVuc2lvbnMucmVuZGVyZXJzJiZ0aGlzLm9wdGlvbnMuZXh0ZW5zaW9ucy5yZW5kZXJlcnNbci50eXBlXSl7Y29uc3QgZT10aGlzLm9wdGlvbnMuZXh0ZW5zaW9ucy5yZW5kZXJlcnNbci50eXBlXS5jYWxsKHtwYXJzZXI6dGhpc30scik7aWYoITEhPT1lfHwhWyJlc2NhcGUiLCJodG1sIiwibGluayIsImltYWdlIiwic3Ryb25nIiwiZW0iLCJjb2Rlc3BhbiIsImJyIiwiZGVsIiwidGV4dCJdLmluY2x1ZGVzKHIudHlwZSkpe24rPWV8fCIiO2NvbnRpbnVlfX1zd2l0Y2goci50eXBlKXtjYXNlImVzY2FwZSI6e2NvbnN0IGU9cjtuKz10LnRleHQoZS50ZXh0KTticmVha31jYXNlImh0bWwiOntjb25zdCBlPXI7bis9dC5odG1sKGUudGV4dCk7YnJlYWt9Y2FzZSJsaW5rIjp7Y29uc3QgZT1yO24rPXQubGluayhlLmhyZWYsZS50aXRsZSx0aGlzLnBhcnNlSW5saW5lKGUudG9rZW5zLHQpKTticmVha31jYXNlImltYWdlIjp7Y29uc3QgZT1yO24rPXQuaW1hZ2UoZS5ocmVmLGUudGl0bGUsZS50ZXh0KTticmVha31jYXNlInN0cm9uZyI6e2NvbnN0IGU9cjtuKz10LnN0cm9uZyh0aGlzLnBhcnNlSW5saW5lKGUudG9rZW5zLHQpKTticmVha31jYXNlImVtIjp7Y29uc3QgZT1yO24rPXQuZW0odGhpcy5wYXJzZUlubGluZShlLnRva2Vucyx0KSk7YnJlYWt9Y2FzZSJjb2Rlc3BhbiI6e2NvbnN0IGU9cjtuKz10LmNvZGVzcGFuKGUudGV4dCk7YnJlYWt9Y2FzZSJiciI6bis9dC5icigpO2JyZWFrO2Nhc2UiZGVsIjp7Y29uc3QgZT1yO24rPXQuZGVsKHRoaXMucGFyc2VJbmxpbmUoZS50b2tlbnMsdCkpO2JyZWFrfWNhc2UidGV4dCI6e2NvbnN0IGU9cjtuKz10LnRleHQoZS50ZXh0KTticmVha31kZWZhdWx0Ontjb25zdCBlPSdUb2tlbiB3aXRoICInK3IudHlwZSsnIiB0eXBlIHdhcyBub3QgZm91bmQuJztpZih0aGlzLm9wdGlvbnMuc2lsZW50KXJldHVybiBjb25zb2xlLmVycm9yKGUpLCIiO3Rocm93IG5ldyBFcnJvcihlKX19fXJldHVybiBufX1jbGFzcyBsZXtvcHRpb25zO2NvbnN0cnVjdG9yKHQpe3RoaXMub3B0aW9ucz10fHxlLmRlZmF1bHRzfXN0YXRpYyBwYXNzVGhyb3VnaEhvb2tzPW5ldyBTZXQoWyJwcmVwcm9jZXNzIiwicG9zdHByb2Nlc3MiLCJwcm9jZXNzQWxsVG9rZW5zIl0pO3ByZXByb2Nlc3MoZSl7cmV0dXJuIGV9cG9zdHByb2Nlc3MoZSl7cmV0dXJuIGV9cHJvY2Vzc0FsbFRva2VucyhlKXtyZXR1cm4gZX19Y2xhc3Mgb2V7ZGVmYXVsdHM9e2FzeW5jOiExLGJyZWFrczohMSxleHRlbnNpb25zOm51bGwsZ2ZtOiEwLGhvb2tzOm51bGwscGVkYW50aWM6ITEscmVuZGVyZXI6bnVsbCxzaWxlbnQ6ITEsdG9rZW5pemVyOm51bGwsd2Fsa1Rva2VuczpudWxsfTtvcHRpb25zPXRoaXMuc2V0T3B0aW9ucztwYXJzZT10aGlzLiNlKG5lLmxleCxpZS5wYXJzZSk7cGFyc2VJbmxpbmU9dGhpcy4jZShuZS5sZXhJbmxpbmUsaWUucGFyc2VJbmxpbmUpO1BhcnNlcj1pZTtSZW5kZXJlcj1zZTtUZXh0UmVuZGVyZXI9cmU7TGV4ZXI9bmU7VG9rZW5pemVyPXc7SG9va3M9bGU7Y29uc3RydWN0b3IoLi4uZSl7dGhpcy51c2UoLi4uZSl9d2Fsa1Rva2VucyhlLHQpe2xldCBuPVtdO2Zvcihjb25zdCBzIG9mIGUpc3dpdGNoKG49bi5jb25jYXQodC5jYWxsKHRoaXMscykpLHMudHlwZSl7Y2FzZSJ0YWJsZSI6e2NvbnN0IGU9cztmb3IoY29uc3QgcyBvZiBlLmhlYWRlciluPW4uY29uY2F0KHRoaXMud2Fsa1Rva2VucyhzLnRva2Vucyx0KSk7Zm9yKGNvbnN0IHMgb2YgZS5yb3dzKWZvcihjb25zdCBlIG9mIHMpbj1uLmNvbmNhdCh0aGlzLndhbGtUb2tlbnMoZS50b2tlbnMsdCkpO2JyZWFrfWNhc2UibGlzdCI6e2NvbnN0IGU9cztuPW4uY29uY2F0KHRoaXMud2Fsa1Rva2VucyhlLml0ZW1zLHQpKTticmVha31kZWZhdWx0Ontjb25zdCBlPXM7dGhpcy5kZWZhdWx0cy5leHRlbnNpb25zPy5jaGlsZFRva2Vucz8uW2UudHlwZV0/dGhpcy5kZWZhdWx0cy5leHRlbnNpb25zLmNoaWxkVG9rZW5zW2UudHlwZV0uZm9yRWFjaCgocz0+e2NvbnN0IHI9ZVtzXS5mbGF0KDEvMCk7bj1uLmNvbmNhdCh0aGlzLndhbGtUb2tlbnMocix0KSl9KSk6ZS50b2tlbnMmJihuPW4uY29uY2F0KHRoaXMud2Fsa1Rva2VucyhlLnRva2Vucyx0KSkpfX1yZXR1cm4gbn11c2UoLi4uZSl7Y29uc3QgdD10aGlzLmRlZmF1bHRzLmV4dGVuc2lvbnN8fHtyZW5kZXJlcnM6e30sY2hpbGRUb2tlbnM6e319O3JldHVybiBlLmZvckVhY2goKGU9Pntjb25zdCBuPXsuLi5lfTtpZihuLmFzeW5jPXRoaXMuZGVmYXVsdHMuYXN5bmN8fG4uYXN5bmN8fCExLGUuZXh0ZW5zaW9ucyYmKGUuZXh0ZW5zaW9ucy5mb3JFYWNoKChlPT57aWYoIWUubmFtZSl0aHJvdyBuZXcgRXJyb3IoImV4dGVuc2lvbiBuYW1lIHJlcXVpcmVkIik7aWYoInJlbmRlcmVyImluIGUpe2NvbnN0IG49dC5yZW5kZXJlcnNbZS5uYW1lXTt0LnJlbmRlcmVyc1tlLm5hbWVdPW4/ZnVuY3Rpb24oLi4udCl7bGV0IHM9ZS5yZW5kZXJlci5hcHBseSh0aGlzLHQpO3JldHVybiExPT09cyYmKHM9bi5hcHBseSh0aGlzLHQpKSxzfTplLnJlbmRlcmVyfWlmKCJ0b2tlbml6ZXIiaW4gZSl7aWYoIWUubGV2ZWx8fCJibG9jayIhPT1lLmxldmVsJiYiaW5saW5lIiE9PWUubGV2ZWwpdGhyb3cgbmV3IEVycm9yKCJleHRlbnNpb24gbGV2ZWwgbXVzdCBiZSAnYmxvY2snIG9yICdpbmxpbmUnIik7Y29uc3Qgbj10W2UubGV2ZWxdO24/bi51bnNoaWZ0KGUudG9rZW5pemVyKTp0W2UubGV2ZWxdPVtlLnRva2VuaXplcl0sZS5zdGFydCYmKCJibG9jayI9PT1lLmxldmVsP3Quc3RhcnRCbG9jaz90LnN0YXJ0QmxvY2sucHVzaChlLnN0YXJ0KTp0LnN0YXJ0QmxvY2s9W2Uuc3RhcnRdOiJpbmxpbmUiPT09ZS5sZXZlbCYmKHQuc3RhcnRJbmxpbmU/dC5zdGFydElubGluZS5wdXNoKGUuc3RhcnQpOnQuc3RhcnRJbmxpbmU9W2Uuc3RhcnRdKSl9ImNoaWxkVG9rZW5zImluIGUmJmUuY2hpbGRUb2tlbnMmJih0LmNoaWxkVG9rZW5zW2UubmFtZV09ZS5jaGlsZFRva2Vucyl9KSksbi5leHRlbnNpb25zPXQpLGUucmVuZGVyZXIpe2NvbnN0IHQ9dGhpcy5kZWZhdWx0cy5yZW5kZXJlcnx8bmV3IHNlKHRoaXMuZGVmYXVsdHMpO2Zvcihjb25zdCBuIGluIGUucmVuZGVyZXIpe2lmKCEobiBpbiB0KSl0aHJvdyBuZXcgRXJyb3IoYHJlbmRlcmVyICcke259JyBkb2VzIG5vdCBleGlzdGApO2lmKCJvcHRpb25zIj09PW4pY29udGludWU7Y29uc3Qgcz1uLHI9ZS5yZW5kZXJlcltzXSxpPXRbc107dFtzXT0oLi4uZSk9PntsZXQgbj1yLmFwcGx5KHQsZSk7cmV0dXJuITE9PT1uJiYobj1pLmFwcGx5KHQsZSkpLG58fCIifX1uLnJlbmRlcmVyPXR9aWYoZS50b2tlbml6ZXIpe2NvbnN0IHQ9dGhpcy5kZWZhdWx0cy50b2tlbml6ZXJ8fG5ldyB3KHRoaXMuZGVmYXVsdHMpO2Zvcihjb25zdCBuIGluIGUudG9rZW5pemVyKXtpZighKG4gaW4gdCkpdGhyb3cgbmV3IEVycm9yKGB0b2tlbml6ZXIgJyR7bn0nIGRvZXMgbm90IGV4aXN0YCk7aWYoWyJvcHRpb25zIiwicnVsZXMiLCJsZXhlciJdLmluY2x1ZGVzKG4pKWNvbnRpbnVlO2NvbnN0IHM9bixyPWUudG9rZW5pemVyW3NdLGk9dFtzXTt0W3NdPSguLi5lKT0+e2xldCBuPXIuYXBwbHkodCxlKTtyZXR1cm4hMT09PW4mJihuPWkuYXBwbHkodCxlKSksbn19bi50b2tlbml6ZXI9dH1pZihlLmhvb2tzKXtjb25zdCB0PXRoaXMuZGVmYXVsdHMuaG9va3N8fG5ldyBsZTtmb3IoY29uc3QgbiBpbiBlLmhvb2tzKXtpZighKG4gaW4gdCkpdGhyb3cgbmV3IEVycm9yKGBob29rICcke259JyBkb2VzIG5vdCBleGlzdGApO2lmKCJvcHRpb25zIj09PW4pY29udGludWU7Y29uc3Qgcz1uLHI9ZS5ob29rc1tzXSxpPXRbc107bGUucGFzc1Rocm91Z2hIb29rcy5oYXMobik/dFtzXT1lPT57aWYodGhpcy5kZWZhdWx0cy5hc3luYylyZXR1cm4gUHJvbWlzZS5yZXNvbHZlKHIuY2FsbCh0LGUpKS50aGVuKChlPT5pLmNhbGwodCxlKSkpO2NvbnN0IG49ci5jYWxsKHQsZSk7cmV0dXJuIGkuY2FsbCh0LG4pfTp0W3NdPSguLi5lKT0+e2xldCBuPXIuYXBwbHkodCxlKTtyZXR1cm4hMT09PW4mJihuPWkuYXBwbHkodCxlKSksbn19bi5ob29rcz10fWlmKGUud2Fsa1Rva2Vucyl7Y29uc3QgdD10aGlzLmRlZmF1bHRzLndhbGtUb2tlbnMscz1lLndhbGtUb2tlbnM7bi53YWxrVG9rZW5zPWZ1bmN0aW9uKGUpe2xldCBuPVtdO3JldHVybiBuLnB1c2gocy5jYWxsKHRoaXMsZSkpLHQmJihuPW4uY29uY2F0KHQuY2FsbCh0aGlzLGUpKSksbn19dGhpcy5kZWZhdWx0cz17Li4udGhpcy5kZWZhdWx0cywuLi5ufX0pKSx0aGlzfXNldE9wdGlvbnMoZSl7cmV0dXJuIHRoaXMuZGVmYXVsdHM9ey4uLnRoaXMuZGVmYXVsdHMsLi4uZX0sdGhpc31sZXhlcihlLHQpe3JldHVybiBuZS5sZXgoZSx0Pz90aGlzLmRlZmF1bHRzKX1wYXJzZXIoZSx0KXtyZXR1cm4gaWUucGFyc2UoZSx0Pz90aGlzLmRlZmF1bHRzKX0jZShlLHQpe3JldHVybihuLHMpPT57Y29uc3Qgcj17Li4uc30saT17Li4udGhpcy5kZWZhdWx0cywuLi5yfTshMD09PXRoaXMuZGVmYXVsdHMuYXN5bmMmJiExPT09ci5hc3luYyYmKGkuc2lsZW50fHxjb25zb2xlLndhcm4oIm1hcmtlZCgpOiBUaGUgYXN5bmMgb3B0aW9uIHdhcyBzZXQgdG8gdHJ1ZSBieSBhbiBleHRlbnNpb24uIFRoZSBhc3luYzogZmFsc2Ugb3B0aW9uIHNlbnQgdG8gcGFyc2Ugd2lsbCBiZSBpZ25vcmVkLiIpLGkuYXN5bmM9ITApO2NvbnN0IGw9dGhpcy4jdCghIWkuc2lsZW50LCEhaS5hc3luYyk7aWYobnVsbD09bilyZXR1cm4gbChuZXcgRXJyb3IoIm1hcmtlZCgpOiBpbnB1dCBwYXJhbWV0ZXIgaXMgdW5kZWZpbmVkIG9yIG51bGwiKSk7aWYoInN0cmluZyIhPXR5cGVvZiBuKXJldHVybiBsKG5ldyBFcnJvcigibWFya2VkKCk6IGlucHV0IHBhcmFtZXRlciBpcyBvZiB0eXBlICIrT2JqZWN0LnByb3RvdHlwZS50b1N0cmluZy5jYWxsKG4pKyIsIHN0cmluZyBleHBlY3RlZCIpKTtpZihpLmhvb2tzJiYoaS5ob29rcy5vcHRpb25zPWkpLGkuYXN5bmMpcmV0dXJuIFByb21pc2UucmVzb2x2ZShpLmhvb2tzP2kuaG9va3MucHJlcHJvY2VzcyhuKTpuKS50aGVuKCh0PT5lKHQsaSkpKS50aGVuKChlPT5pLmhvb2tzP2kuaG9va3MucHJvY2Vzc0FsbFRva2VucyhlKTplKSkudGhlbigoZT0+aS53YWxrVG9rZW5zP1Byb21pc2UuYWxsKHRoaXMud2Fsa1Rva2VucyhlLGkud2Fsa1Rva2VucykpLnRoZW4oKCgpPT5lKSk6ZSkpLnRoZW4oKGU9PnQoZSxpKSkpLnRoZW4oKGU9PmkuaG9va3M/aS5ob29rcy5wb3N0cHJvY2VzcyhlKTplKSkuY2F0Y2gobCk7dHJ5e2kuaG9va3MmJihuPWkuaG9va3MucHJlcHJvY2VzcyhuKSk7bGV0IHM9ZShuLGkpO2kuaG9va3MmJihzPWkuaG9va3MucHJvY2Vzc0FsbFRva2VucyhzKSksaS53YWxrVG9rZW5zJiZ0aGlzLndhbGtUb2tlbnMocyxpLndhbGtUb2tlbnMpO2xldCByPXQocyxpKTtyZXR1cm4gaS5ob29rcyYmKHI9aS5ob29rcy5wb3N0cHJvY2VzcyhyKSkscn1jYXRjaChlKXtyZXR1cm4gbChlKX19fSN0KGUsdCl7cmV0dXJuIG49PntpZihuLm1lc3NhZ2UrPSJcblBsZWFzZSByZXBvcnQgdGhpcyB0byBodHRwczovL2dpdGh1Yi5jb20vbWFya2VkanMvbWFya2VkLiIsZSl7Y29uc3QgZT0iPHA+QW4gZXJyb3Igb2NjdXJyZWQ6PC9wPjxwcmU+IitjKG4ubWVzc2FnZSsiIiwhMCkrIjwvcHJlPiI7cmV0dXJuIHQ/UHJvbWlzZS5yZXNvbHZlKGUpOmV9aWYodClyZXR1cm4gUHJvbWlzZS5yZWplY3Qobik7dGhyb3cgbn19fWNvbnN0IGFlPW5ldyBvZTtmdW5jdGlvbiBjZShlLHQpe3JldHVybiBhZS5wYXJzZShlLHQpfWNlLm9wdGlvbnM9Y2Uuc2V0T3B0aW9ucz1mdW5jdGlvbihlKXtyZXR1cm4gYWUuc2V0T3B0aW9ucyhlKSxjZS5kZWZhdWx0cz1hZS5kZWZhdWx0cyxuKGNlLmRlZmF1bHRzKSxjZX0sY2UuZ2V0RGVmYXVsdHM9dCxjZS5kZWZhdWx0cz1lLmRlZmF1bHRzLGNlLnVzZT1mdW5jdGlvbiguLi5lKXtyZXR1cm4gYWUudXNlKC4uLmUpLGNlLmRlZmF1bHRzPWFlLmRlZmF1bHRzLG4oY2UuZGVmYXVsdHMpLGNlfSxjZS53YWxrVG9rZW5zPWZ1bmN0aW9uKGUsdCl7cmV0dXJuIGFlLndhbGtUb2tlbnMoZSx0KX0sY2UucGFyc2VJbmxpbmU9YWUucGFyc2VJbmxpbmUsY2UuUGFyc2VyPWllLGNlLnBhcnNlcj1pZS5wYXJzZSxjZS5SZW5kZXJlcj1zZSxjZS5UZXh0UmVuZGVyZXI9cmUsY2UuTGV4ZXI9bmUsY2UubGV4ZXI9bmUubGV4LGNlLlRva2VuaXplcj13LGNlLkhvb2tzPWxlLGNlLnBhcnNlPWNlO2NvbnN0IGhlPWNlLm9wdGlvbnMscGU9Y2Uuc2V0T3B0aW9ucyx1ZT1jZS51c2Usa2U9Y2Uud2Fsa1Rva2VucyxnZT1jZS5wYXJzZUlubGluZSxmZT1jZSxkZT1pZS5wYXJzZSx4ZT1uZS5sZXg7ZS5Ib29rcz1sZSxlLkxleGVyPW5lLGUuTWFya2VkPW9lLGUuUGFyc2VyPWllLGUuUmVuZGVyZXI9c2UsZS5UZXh0UmVuZGVyZXI9cmUsZS5Ub2tlbml6ZXI9dyxlLmdldERlZmF1bHRzPXQsZS5sZXhlcj14ZSxlLm1hcmtlZD1jZSxlLm9wdGlvbnM9aGUsZS5wYXJzZT1mZSxlLnBhcnNlSW5saW5lPWdlLGUucGFyc2VyPWRlLGUuc2V0T3B0aW9ucz1wZSxlLnVzZT11ZSxlLndhbGtUb2tlbnM9a2V9KSk7Cg=="
PURIFY_JS = "LyohIEBsaWNlbnNlIERPTVB1cmlmeSAzLjEuNiB8IChjKSBDdXJlNTMgYW5kIG90aGVyIGNvbnRyaWJ1dG9ycyB8IFJlbGVhc2VkIHVuZGVyIHRoZSBBcGFjaGUgbGljZW5zZSAyLjAgYW5kIE1vemlsbGEgUHVibGljIExpY2Vuc2UgMi4wIHwgZ2l0aHViLmNvbS9jdXJlNTMvRE9NUHVyaWZ5L2Jsb2IvMy4xLjYvTElDRU5TRSAqLwohZnVuY3Rpb24oZSx0KXsib2JqZWN0Ij09dHlwZW9mIGV4cG9ydHMmJiJ1bmRlZmluZWQiIT10eXBlb2YgbW9kdWxlP21vZHVsZS5leHBvcnRzPXQoKToiZnVuY3Rpb24iPT10eXBlb2YgZGVmaW5lJiZkZWZpbmUuYW1kP2RlZmluZSh0KTooZT0idW5kZWZpbmVkIiE9dHlwZW9mIGdsb2JhbFRoaXM/Z2xvYmFsVGhpczplfHxzZWxmKS5ET01QdXJpZnk9dCgpfSh0aGlzLChmdW5jdGlvbigpeyJ1c2Ugc3RyaWN0Ijtjb25zdHtlbnRyaWVzOmUsc2V0UHJvdG90eXBlT2Y6dCxpc0Zyb3plbjpuLGdldFByb3RvdHlwZU9mOm8sZ2V0T3duUHJvcGVydHlEZXNjcmlwdG9yOnJ9PU9iamVjdDtsZXR7ZnJlZXplOmksc2VhbDphLGNyZWF0ZTpsfT1PYmplY3Qse2FwcGx5OmMsY29uc3RydWN0OnN9PSJ1bmRlZmluZWQiIT10eXBlb2YgUmVmbGVjdCYmUmVmbGVjdDtpfHwoaT1mdW5jdGlvbihlKXtyZXR1cm4gZX0pLGF8fChhPWZ1bmN0aW9uKGUpe3JldHVybiBlfSksY3x8KGM9ZnVuY3Rpb24oZSx0LG4pe3JldHVybiBlLmFwcGx5KHQsbil9KSxzfHwocz1mdW5jdGlvbihlLHQpe3JldHVybiBuZXcgZSguLi50KX0pO2NvbnN0IHU9YihBcnJheS5wcm90b3R5cGUuZm9yRWFjaCksbT1iKEFycmF5LnByb3RvdHlwZS5wb3ApLHA9YihBcnJheS5wcm90b3R5cGUucHVzaCksZj1iKFN0cmluZy5wcm90b3R5cGUudG9Mb3dlckNhc2UpLGQ9YihTdHJpbmcucHJvdG90eXBlLnRvU3RyaW5nKSxoPWIoU3RyaW5nLnByb3RvdHlwZS5tYXRjaCksZz1iKFN0cmluZy5wcm90b3R5cGUucmVwbGFjZSksVD1iKFN0cmluZy5wcm90b3R5cGUuaW5kZXhPZikseT1iKFN0cmluZy5wcm90b3R5cGUudHJpbSksRT1iKE9iamVjdC5wcm90b3R5cGUuaGFzT3duUHJvcGVydHkpLF89YihSZWdFeHAucHJvdG90eXBlLnRlc3QpLEE9KE49VHlwZUVycm9yLGZ1bmN0aW9uKCl7Zm9yKHZhciBlPWFyZ3VtZW50cy5sZW5ndGgsdD1uZXcgQXJyYXkoZSksbj0wO248ZTtuKyspdFtuXT1hcmd1bWVudHNbbl07cmV0dXJuIHMoTix0KX0pO3ZhciBOO2Z1bmN0aW9uIGIoZSl7cmV0dXJuIGZ1bmN0aW9uKHQpe2Zvcih2YXIgbj1hcmd1bWVudHMubGVuZ3RoLG89bmV3IEFycmF5KG4+MT9uLTE6MCkscj0xO3I8bjtyKyspb1tyLTFdPWFyZ3VtZW50c1tyXTtyZXR1cm4gYyhlLHQsbyl9fWZ1bmN0aW9uIFMoZSxvKXtsZXQgcj1hcmd1bWVudHMubGVuZ3RoPjImJnZvaWQgMCE9PWFyZ3VtZW50c1syXT9hcmd1bWVudHNbMl06Zjt0JiZ0KGUsbnVsbCk7bGV0IGk9by5sZW5ndGg7Zm9yKDtpLS07KXtsZXQgdD1vW2ldO2lmKCJzdHJpbmciPT10eXBlb2YgdCl7Y29uc3QgZT1yKHQpO2UhPT10JiYobihvKXx8KG9baV09ZSksdD1lKX1lW3RdPSEwfXJldHVybiBlfWZ1bmN0aW9uIFIoZSl7Zm9yKGxldCB0PTA7dDxlLmxlbmd0aDt0Kyspe0UoZSx0KXx8KGVbdF09bnVsbCl9cmV0dXJuIGV9ZnVuY3Rpb24gdyh0KXtjb25zdCBuPWwobnVsbCk7Zm9yKGNvbnN0W28scl1vZiBlKHQpKXtFKHQsbykmJihBcnJheS5pc0FycmF5KHIpP25bb109UihyKTpyJiYib2JqZWN0Ij09dHlwZW9mIHImJnIuY29uc3RydWN0b3I9PT1PYmplY3Q/bltvXT13KHIpOm5bb109cil9cmV0dXJuIG59ZnVuY3Rpb24gQyhlLHQpe2Zvcig7bnVsbCE9PWU7KXtjb25zdCBuPXIoZSx0KTtpZihuKXtpZihuLmdldClyZXR1cm4gYihuLmdldCk7aWYoImZ1bmN0aW9uIj09dHlwZW9mIG4udmFsdWUpcmV0dXJuIGIobi52YWx1ZSl9ZT1vKGUpfXJldHVybiBmdW5jdGlvbigpe3JldHVybiBudWxsfX1jb25zdCBMPWkoWyJhIiwiYWJiciIsImFjcm9ueW0iLCJhZGRyZXNzIiwiYXJlYSIsImFydGljbGUiLCJhc2lkZSIsImF1ZGlvIiwiYiIsImJkaSIsImJkbyIsImJpZyIsImJsaW5rIiwiYmxvY2txdW90ZSIsImJvZHkiLCJiciIsImJ1dHRvbiIsImNhbnZhcyIsImNhcHRpb24iLCJjZW50ZXIiLCJjaXRlIiwiY29kZSIsImNvbCIsImNvbGdyb3VwIiwiY29udGVudCIsImRhdGEiLCJkYXRhbGlzdCIsImRkIiwiZGVjb3JhdG9yIiwiZGVsIiwiZGV0YWlscyIsImRmbiIsImRpYWxvZyIsImRpciIsImRpdiIsImRsIiwiZHQiLCJlbGVtZW50IiwiZW0iLCJmaWVsZHNldCIsImZpZ2NhcHRpb24iLCJmaWd1cmUiLCJmb250IiwiZm9vdGVyIiwiZm9ybSIsImgxIiwiaDIiLCJoMyIsImg0IiwiaDUiLCJoNiIsImhlYWQiLCJoZWFkZXIiLCJoZ3JvdXAiLCJociIsImh0bWwiLCJpIiwiaW1nIiwiaW5wdXQiLCJpbnMiLCJrYmQiLCJsYWJlbCIsImxlZ2VuZCIsImxpIiwibWFpbiIsIm1hcCIsIm1hcmsiLCJtYXJxdWVlIiwibWVudSIsIm1lbnVpdGVtIiwibWV0ZXIiLCJuYXYiLCJub2JyIiwib2wiLCJvcHRncm91cCIsIm9wdGlvbiIsIm91dHB1dCIsInAiLCJwaWN0dXJlIiwicHJlIiwicHJvZ3Jlc3MiLCJxIiwicnAiLCJydCIsInJ1YnkiLCJzIiwic2FtcCIsInNlY3Rpb24iLCJzZWxlY3QiLCJzaGFkb3ciLCJzbWFsbCIsInNvdXJjZSIsInNwYWNlciIsInNwYW4iLCJzdHJpa2UiLCJzdHJvbmciLCJzdHlsZSIsInN1YiIsInN1bW1hcnkiLCJzdXAiLCJ0YWJsZSIsInRib2R5IiwidGQiLCJ0ZW1wbGF0ZSIsInRleHRhcmVhIiwidGZvb3QiLCJ0aCIsInRoZWFkIiwidGltZSIsInRyIiwidHJhY2siLCJ0dCIsInUiLCJ1bCIsInZhciIsInZpZGVvIiwid2JyIl0pLEQ9aShbInN2ZyIsImEiLCJhbHRnbHlwaCIsImFsdGdseXBoZGVmIiwiYWx0Z2x5cGhpdGVtIiwiYW5pbWF0ZWNvbG9yIiwiYW5pbWF0ZW1vdGlvbiIsImFuaW1hdGV0cmFuc2Zvcm0iLCJjaXJjbGUiLCJjbGlwcGF0aCIsImRlZnMiLCJkZXNjIiwiZWxsaXBzZSIsImZpbHRlciIsImZvbnQiLCJnIiwiZ2x5cGgiLCJnbHlwaHJlZiIsImhrZXJuIiwiaW1hZ2UiLCJsaW5lIiwibGluZWFyZ3JhZGllbnQiLCJtYXJrZXIiLCJtYXNrIiwibWV0YWRhdGEiLCJtcGF0aCIsInBhdGgiLCJwYXR0ZXJuIiwicG9seWdvbiIsInBvbHlsaW5lIiwicmFkaWFsZ3JhZGllbnQiLCJyZWN0Iiwic3RvcCIsInN0eWxlIiwic3dpdGNoIiwic3ltYm9sIiwidGV4dCIsInRleHRwYXRoIiwidGl0bGUiLCJ0cmVmIiwidHNwYW4iLCJ2aWV3Iiwidmtlcm4iXSksdj1pKFsiZmVCbGVuZCIsImZlQ29sb3JNYXRyaXgiLCJmZUNvbXBvbmVudFRyYW5zZmVyIiwiZmVDb21wb3NpdGUiLCJmZUNvbnZvbHZlTWF0cml4IiwiZmVEaWZmdXNlTGlnaHRpbmciLCJmZURpc3BsYWNlbWVudE1hcCIsImZlRGlzdGFudExpZ2h0IiwiZmVEcm9wU2hhZG93IiwiZmVGbG9vZCIsImZlRnVuY0EiLCJmZUZ1bmNCIiwiZmVGdW5jRyIsImZlRnVuY1IiLCJmZUdhdXNzaWFuQmx1ciIsImZlSW1hZ2UiLCJmZU1lcmdlIiwiZmVNZXJnZU5vZGUiLCJmZU1vcnBob2xvZ3kiLCJmZU9mZnNldCIsImZlUG9pbnRMaWdodCIsImZlU3BlY3VsYXJMaWdodGluZyIsImZlU3BvdExpZ2h0IiwiZmVUaWxlIiwiZmVUdXJidWxlbmNlIl0pLE89aShbImFuaW1hdGUiLCJjb2xvci1wcm9maWxlIiwiY3Vyc29yIiwiZGlzY2FyZCIsImZvbnQtZmFjZSIsImZvbnQtZmFjZS1mb3JtYXQiLCJmb250LWZhY2UtbmFtZSIsImZvbnQtZmFjZS1zcmMiLCJmb250LWZhY2UtdXJpIiwiZm9yZWlnbm9iamVjdCIsImhhdGNoIiwiaGF0Y2hwYXRoIiwibWVzaCIsIm1lc2hncmFkaWVudCIsIm1lc2hwYXRjaCIsIm1lc2hyb3ciLCJtaXNzaW5nLWdseXBoIiwic2NyaXB0Iiwic2V0Iiwic29saWRjb2xvciIsInVua25vd24iLCJ1c2UiXSkseD1pKFsibWF0aCIsIm1lbmNsb3NlIiwibWVycm9yIiwibWZlbmNlZCIsIm1mcmFjIiwibWdseXBoIiwibWkiLCJtbGFiZWxlZHRyIiwibW11bHRpc2NyaXB0cyIsIm1uIiwibW8iLCJtb3ZlciIsIm1wYWRkZWQiLCJtcGhhbnRvbSIsIm1yb290IiwibXJvdyIsIm1zIiwibXNwYWNlIiwibXNxcnQiLCJtc3R5bGUiLCJtc3ViIiwibXN1cCIsIm1zdWJzdXAiLCJtdGFibGUiLCJtdGQiLCJtdGV4dCIsIm10ciIsIm11bmRlciIsIm11bmRlcm92ZXIiLCJtcHJlc2NyaXB0cyJdKSxrPWkoWyJtYWN0aW9uIiwibWFsaWduZ3JvdXAiLCJtYWxpZ25tYXJrIiwibWxvbmdkaXYiLCJtc2NhcnJpZXMiLCJtc2NhcnJ5IiwibXNncm91cCIsIm1zdGFjayIsIm1zbGluZSIsIm1zcm93Iiwic2VtYW50aWNzIiwiYW5ub3RhdGlvbiIsImFubm90YXRpb24teG1sIiwibXByZXNjcmlwdHMiLCJub25lIl0pLE09aShbIiN0ZXh0Il0pLEk9aShbImFjY2VwdCIsImFjdGlvbiIsImFsaWduIiwiYWx0IiwiYXV0b2NhcGl0YWxpemUiLCJhdXRvY29tcGxldGUiLCJhdXRvcGljdHVyZWlucGljdHVyZSIsImF1dG9wbGF5IiwiYmFja2dyb3VuZCIsImJnY29sb3IiLCJib3JkZXIiLCJjYXB0dXJlIiwiY2VsbHBhZGRpbmciLCJjZWxsc3BhY2luZyIsImNoZWNrZWQiLCJjaXRlIiwiY2xhc3MiLCJjbGVhciIsImNvbG9yIiwiY29scyIsImNvbHNwYW4iLCJjb250cm9scyIsImNvbnRyb2xzbGlzdCIsImNvb3JkcyIsImNyb3Nzb3JpZ2luIiwiZGF0ZXRpbWUiLCJkZWNvZGluZyIsImRlZmF1bHQiLCJkaXIiLCJkaXNhYmxlZCIsImRpc2FibGVwaWN0dXJlaW5waWN0dXJlIiwiZGlzYWJsZXJlbW90ZXBsYXliYWNrIiwiZG93bmxvYWQiLCJkcmFnZ2FibGUiLCJlbmN0eXBlIiwiZW50ZXJrZXloaW50IiwiZmFjZSIsImZvciIsImhlYWRlcnMiLCJoZWlnaHQiLCJoaWRkZW4iLCJoaWdoIiwiaHJlZiIsImhyZWZsYW5nIiwiaWQiLCJpbnB1dG1vZGUiLCJpbnRlZ3JpdHkiLCJpc21hcCIsImtpbmQiLCJsYWJlbCIsImxhbmciLCJsaXN0IiwibG9hZGluZyIsImxvb3AiLCJsb3ciLCJtYXgiLCJtYXhsZW5ndGgiLCJtZWRpYSIsIm1ldGhvZCIsIm1pbiIsIm1pbmxlbmd0aCIsIm11bHRpcGxlIiwibXV0ZWQiLCJuYW1lIiwibm9uY2UiLCJub3NoYWRlIiwibm92YWxpZGF0ZSIsIm5vd3JhcCIsIm9wZW4iLCJvcHRpbXVtIiwicGF0dGVybiIsInBsYWNlaG9sZGVyIiwicGxheXNpbmxpbmUiLCJwb3BvdmVyIiwicG9wb3ZlcnRhcmdldCIsInBvcG92ZXJ0YXJnZXRhY3Rpb24iLCJwb3N0ZXIiLCJwcmVsb2FkIiwicHViZGF0ZSIsInJhZGlvZ3JvdXAiLCJyZWFkb25seSIsInJlbCIsInJlcXVpcmVkIiwicmV2IiwicmV2ZXJzZWQiLCJyb2xlIiwicm93cyIsInJvd3NwYW4iLCJzcGVsbGNoZWNrIiwic2NvcGUiLCJzZWxlY3RlZCIsInNoYXBlIiwic2l6ZSIsInNpemVzIiwic3BhbiIsInNyY2xhbmciLCJzdGFydCIsInNyYyIsInNyY3NldCIsInN0ZXAiLCJzdHlsZSIsInN1bW1hcnkiLCJ0YWJpbmRleCIsInRpdGxlIiwidHJhbnNsYXRlIiwidHlwZSIsInVzZW1hcCIsInZhbGlnbiIsInZhbHVlIiwid2lkdGgiLCJ3cmFwIiwieG1sbnMiLCJzbG90Il0pLFU9aShbImFjY2VudC1oZWlnaHQiLCJhY2N1bXVsYXRlIiwiYWRkaXRpdmUiLCJhbGlnbm1lbnQtYmFzZWxpbmUiLCJhc2NlbnQiLCJhdHRyaWJ1dGVuYW1lIiwiYXR0cmlidXRldHlwZSIsImF6aW11dGgiLCJiYXNlZnJlcXVlbmN5IiwiYmFzZWxpbmUtc2hpZnQiLCJiZWdpbiIsImJpYXMiLCJieSIsImNsYXNzIiwiY2xpcCIsImNsaXBwYXRodW5pdHMiLCJjbGlwLXBhdGgiLCJjbGlwLXJ1bGUiLCJjb2xvciIsImNvbG9yLWludGVycG9sYXRpb24iLCJjb2xvci1pbnRlcnBvbGF0aW9uLWZpbHRlcnMiLCJjb2xvci1wcm9maWxlIiwiY29sb3ItcmVuZGVyaW5nIiwiY3giLCJjeSIsImQiLCJkeCIsImR5IiwiZGlmZnVzZWNvbnN0YW50IiwiZGlyZWN0aW9uIiwiZGlzcGxheSIsImRpdmlzb3IiLCJkdXIiLCJlZGdlbW9kZSIsImVsZXZhdGlvbiIsImVuZCIsImZpbGwiLCJmaWxsLW9wYWNpdHkiLCJmaWxsLXJ1bGUiLCJmaWx0ZXIiLCJmaWx0ZXJ1bml0cyIsImZsb29kLWNvbG9yIiwiZmxvb2Qtb3BhY2l0eSIsImZvbnQtZmFtaWx5IiwiZm9udC1zaXplIiwiZm9udC1zaXplLWFkanVzdCIsImZvbnQtc3RyZXRjaCIsImZvbnQtc3R5bGUiLCJmb250LXZhcmlhbnQiLCJmb250LXdlaWdodCIsImZ4IiwiZnkiLCJnMSIsImcyIiwiZ2x5cGgtbmFtZSIsImdseXBocmVmIiwiZ3JhZGllbnR1bml0cyIsImdyYWRpZW50dHJhbnNmb3JtIiwiaGVpZ2h0IiwiaHJlZiIsImlkIiwiaW1hZ2UtcmVuZGVyaW5nIiwiaW4iLCJpbjIiLCJrIiwiazEiLCJrMiIsImszIiwiazQiLCJrZXJuaW5nIiwia2V5cG9pbnRzIiwia2V5c3BsaW5lcyIsImtleXRpbWVzIiwibGFuZyIsImxlbmd0aGFkanVzdCIsImxldHRlci1zcGFjaW5nIiwia2VybmVsbWF0cml4Iiwia2VybmVsdW5pdGxlbmd0aCIsImxpZ2h0aW5nLWNvbG9yIiwibG9jYWwiLCJtYXJrZXItZW5kIiwibWFya2VyLW1pZCIsIm1hcmtlci1zdGFydCIsIm1hcmtlcmhlaWdodCIsIm1hcmtlcnVuaXRzIiwibWFya2Vyd2lkdGgiLCJtYXNrY29udGVudHVuaXRzIiwibWFza3VuaXRzIiwibWF4IiwibWFzayIsIm1lZGlhIiwibWV0aG9kIiwibW9kZSIsIm1pbiIsIm5hbWUiLCJudW1vY3RhdmVzIiwib2Zmc2V0Iiwib3BlcmF0b3IiLCJvcGFjaXR5Iiwib3JkZXIiLCJvcmllbnQiLCJvcmllbnRhdGlvbiIsIm9yaWdpbiIsIm92ZXJmbG93IiwicGFpbnQtb3JkZXIiLCJwYXRoIiwicGF0aGxlbmd0aCIsInBhdHRlcm5jb250ZW50dW5pdHMiLCJwYXR0ZXJudHJhbnNmb3JtIiwicGF0dGVybnVuaXRzIiwicG9pbnRzIiwicHJlc2VydmVhbHBoYSIsInByZXNlcnZlYXNwZWN0cmF0aW8iLCJwcmltaXRpdmV1bml0cyIsInIiLCJyeCIsInJ5IiwicmFkaXVzIiwicmVmeCIsInJlZnkiLCJyZXBlYXRjb3VudCIsInJlcGVhdGR1ciIsInJlc3RhcnQiLCJyZXN1bHQiLCJyb3RhdGUiLCJzY2FsZSIsInNlZWQiLCJzaGFwZS1yZW5kZXJpbmciLCJzcGVjdWxhcmNvbnN0YW50Iiwic3BlY3VsYXJleHBvbmVudCIsInNwcmVhZG1ldGhvZCIsInN0YXJ0b2Zmc2V0Iiwic3RkZGV2aWF0aW9uIiwic3RpdGNodGlsZXMiLCJzdG9wLWNvbG9yIiwic3RvcC1vcGFjaXR5Iiwic3Ryb2tlLWRhc2hhcnJheSIsInN0cm9rZS1kYXNob2Zmc2V0Iiwic3Ryb2tlLWxpbmVjYXAiLCJzdHJva2UtbGluZWpvaW4iLCJzdHJva2UtbWl0ZXJsaW1pdCIsInN0cm9rZS1vcGFjaXR5Iiwic3Ryb2tlIiwic3Ryb2tlLXdpZHRoIiwic3R5bGUiLCJzdXJmYWNlc2NhbGUiLCJzeXN0ZW1sYW5ndWFnZSIsInRhYmluZGV4IiwidGFyZ2V0eCIsInRhcmdldHkiLCJ0cmFuc2Zvcm0iLCJ0cmFuc2Zvcm0tb3JpZ2luIiwidGV4dC1hbmNob3IiLCJ0ZXh0LWRlY29yYXRpb24iLCJ0ZXh0LXJlbmRlcmluZyIsInRleHRsZW5ndGgiLCJ0eXBlIiwidTEiLCJ1MiIsInVuaWNvZGUiLCJ2YWx1ZXMiLCJ2aWV3Ym94IiwidmlzaWJpbGl0eSIsInZlcnNpb24iLCJ2ZXJ0LWFkdi15IiwidmVydC1vcmlnaW4teCIsInZlcnQtb3JpZ2luLXkiLCJ3aWR0aCIsIndvcmQtc3BhY2luZyIsIndyYXAiLCJ3cml0aW5nLW1vZGUiLCJ4Y2hhbm5lbHNlbGVjdG9yIiwieWNoYW5uZWxzZWxlY3RvciIsIngiLCJ4MSIsIngyIiwieG1sbnMiLCJ5IiwieTEiLCJ5MiIsInoiLCJ6b29tYW5kcGFuIl0pLFA9aShbImFjY2VudCIsImFjY2VudHVuZGVyIiwiYWxpZ24iLCJiZXZlbGxlZCIsImNsb3NlIiwiY29sdW1uc2FsaWduIiwiY29sdW1ubGluZXMiLCJjb2x1bW5zcGFuIiwiZGVub21hbGlnbiIsImRlcHRoIiwiZGlyIiwiZGlzcGxheSIsImRpc3BsYXlzdHlsZSIsImVuY29kaW5nIiwiZmVuY2UiLCJmcmFtZSIsImhlaWdodCIsImhyZWYiLCJpZCIsImxhcmdlb3AiLCJsZW5ndGgiLCJsaW5ldGhpY2tuZXNzIiwibHNwYWNlIiwibHF1b3RlIiwibWF0aGJhY2tncm91bmQiLCJtYXRoY29sb3IiLCJtYXRoc2l6ZSIsIm1hdGh2YXJpYW50IiwibWF4c2l6ZSIsIm1pbnNpemUiLCJtb3ZhYmxlbGltaXRzIiwibm90YXRpb24iLCJudW1hbGlnbiIsIm9wZW4iLCJyb3dhbGlnbiIsInJvd2xpbmVzIiwicm93c3BhY2luZyIsInJvd3NwYW4iLCJyc3BhY2UiLCJycXVvdGUiLCJzY3JpcHRsZXZlbCIsInNjcmlwdG1pbnNpemUiLCJzY3JpcHRzaXplbXVsdGlwbGllciIsInNlbGVjdGlvbiIsInNlcGFyYXRvciIsInNlcGFyYXRvcnMiLCJzdHJldGNoeSIsInN1YnNjcmlwdHNoaWZ0Iiwic3Vwc2NyaXB0c2hpZnQiLCJzeW1tZXRyaWMiLCJ2b2Zmc2V0Iiwid2lkdGgiLCJ4bWxucyJdKSxGPWkoWyJ4bGluazpocmVmIiwieG1sOmlkIiwieGxpbms6dGl0bGUiLCJ4bWw6c3BhY2UiLCJ4bWxuczp4bGluayJdKSxIPWEoL1x7XHtbXHdcV10qfFtcd1xXXSpcfVx9L2dtKSx6PWEoLzwlW1x3XFddKnxbXHdcV10qJT4vZ20pLEI9YSgvXCR7W1x3XFddKn0vZ20pLFc9YSgvXmRhdGEtW1wtXHcuXHUwMEI3LVx1RkZGRl0vKSxHPWEoL15hcmlhLVtcLVx3XSskLyksWT1hKC9eKD86KD86KD86ZnxodCl0cHM/fG1haWx0b3x0ZWx8Y2FsbHRvfHNtc3xjaWR8eG1wcCk6fFteYS16XXxbYS16Ky5cLV0rKD86W15hLXorLlwtOl18JCkpL2kpLGo9YSgvXig/Olx3K3NjcmlwdHxkYXRhKTovaSksWD1hKC9bXHUwMDAwLVx1MDAyMFx1MDBBMFx1MTY4MFx1MTgwRVx1MjAwMC1cdTIwMjlcdTIwNUZcdTMwMDBdL2cpLHE9YSgvXmh0bWwkL2kpLCQ9YSgvXlthLXpdWy5cd10qKC1bLlx3XSspKyQvaSk7dmFyIEs9T2JqZWN0LmZyZWV6ZSh7X19wcm90b19fOm51bGwsTVVTVEFDSEVfRVhQUjpILEVSQl9FWFBSOnosVE1QTElUX0VYUFI6QixEQVRBX0FUVFI6VyxBUklBX0FUVFI6RyxJU19BTExPV0VEX1VSSTpZLElTX1NDUklQVF9PUl9EQVRBOmosQVRUUl9XSElURVNQQUNFOlgsRE9DVFlQRV9OQU1FOnEsQ1VTVE9NX0VMRU1FTlQ6JH0pO2NvbnN0IFY9MSxaPTMsSj03LFE9OCxlZT05LHRlPWZ1bmN0aW9uKCl7cmV0dXJuInVuZGVmaW5lZCI9PXR5cGVvZiB3aW5kb3c/bnVsbDp3aW5kb3d9O3ZhciBuZT1mdW5jdGlvbiB0KCl7bGV0IG49YXJndW1lbnRzLmxlbmd0aD4wJiZ2b2lkIDAhPT1hcmd1bWVudHNbMF0/YXJndW1lbnRzWzBdOnRlKCk7Y29uc3Qgbz1lPT50KGUpO2lmKG8udmVyc2lvbj0iMy4xLjYiLG8ucmVtb3ZlZD1bXSwhbnx8IW4uZG9jdW1lbnR8fG4uZG9jdW1lbnQubm9kZVR5cGUhPT1lZSlyZXR1cm4gby5pc1N1cHBvcnRlZD0hMSxvO2xldHtkb2N1bWVudDpyfT1uO2NvbnN0IGE9cixjPWEuY3VycmVudFNjcmlwdCx7RG9jdW1lbnRGcmFnbWVudDpzLEhUTUxUZW1wbGF0ZUVsZW1lbnQ6TixOb2RlOmIsRWxlbWVudDpSLE5vZGVGaWx0ZXI6SCxOYW1lZE5vZGVNYXA6ej1uLk5hbWVkTm9kZU1hcHx8bi5Nb3pOYW1lZEF0dHJNYXAsSFRNTEZvcm1FbGVtZW50OkIsRE9NUGFyc2VyOlcsdHJ1c3RlZFR5cGVzOkd9PW4saj1SLnByb3RvdHlwZSxYPUMoaiwiY2xvbmVOb2RlIiksJD1DKGosInJlbW92ZSIpLG5lPUMoaiwibmV4dFNpYmxpbmciKSxvZT1DKGosImNoaWxkTm9kZXMiKSxyZT1DKGosInBhcmVudE5vZGUiKTtpZigiZnVuY3Rpb24iPT10eXBlb2YgTil7Y29uc3QgZT1yLmNyZWF0ZUVsZW1lbnQoInRlbXBsYXRlIik7ZS5jb250ZW50JiZlLmNvbnRlbnQub3duZXJEb2N1bWVudCYmKHI9ZS5jb250ZW50Lm93bmVyRG9jdW1lbnQpfWxldCBpZSxhZT0iIjtjb25zdHtpbXBsZW1lbnRhdGlvbjpsZSxjcmVhdGVOb2RlSXRlcmF0b3I6Y2UsY3JlYXRlRG9jdW1lbnRGcmFnbWVudDpzZSxnZXRFbGVtZW50c0J5VGFnTmFtZTp1ZX09cix7aW1wb3J0Tm9kZTptZX09YTtsZXQgcGU9e307by5pc1N1cHBvcnRlZD0iZnVuY3Rpb24iPT10eXBlb2YgZSYmImZ1bmN0aW9uIj09dHlwZW9mIHJlJiZsZSYmdm9pZCAwIT09bGUuY3JlYXRlSFRNTERvY3VtZW50O2NvbnN0e01VU1RBQ0hFX0VYUFI6ZmUsRVJCX0VYUFI6ZGUsVE1QTElUX0VYUFI6aGUsREFUQV9BVFRSOmdlLEFSSUFfQVRUUjpUZSxJU19TQ1JJUFRfT1JfREFUQTp5ZSxBVFRSX1dISVRFU1BBQ0U6RWUsQ1VTVE9NX0VMRU1FTlQ6X2V9PUs7bGV0e0lTX0FMTE9XRURfVVJJOkFlfT1LLE5lPW51bGw7Y29uc3QgYmU9Uyh7fSxbLi4uTCwuLi5ELC4uLnYsLi4ueCwuLi5NXSk7bGV0IFNlPW51bGw7Y29uc3QgUmU9Uyh7fSxbLi4uSSwuLi5VLC4uLlAsLi4uRl0pO2xldCB3ZT1PYmplY3Quc2VhbChsKG51bGwse3RhZ05hbWVDaGVjazp7d3JpdGFibGU6ITAsY29uZmlndXJhYmxlOiExLGVudW1lcmFibGU6ITAsdmFsdWU6bnVsbH0sYXR0cmlidXRlTmFtZUNoZWNrOnt3cml0YWJsZTohMCxjb25maWd1cmFibGU6ITEsZW51bWVyYWJsZTohMCx2YWx1ZTpudWxsfSxhbGxvd0N1c3RvbWl6ZWRCdWlsdEluRWxlbWVudHM6e3dyaXRhYmxlOiEwLGNvbmZpZ3VyYWJsZTohMSxlbnVtZXJhYmxlOiEwLHZhbHVlOiExfX0pKSxDZT1udWxsLExlPW51bGwsRGU9ITAsdmU9ITAsT2U9ITEseGU9ITAsa2U9ITEsTWU9ITAsSWU9ITEsVWU9ITEsUGU9ITEsRmU9ITEsSGU9ITEsemU9ITEsQmU9ITAsV2U9ITEsR2U9ITAsWWU9ITEsamU9e30sWGU9bnVsbDtjb25zdCBxZT1TKHt9LFsiYW5ub3RhdGlvbi14bWwiLCJhdWRpbyIsImNvbGdyb3VwIiwiZGVzYyIsImZvcmVpZ25vYmplY3QiLCJoZWFkIiwiaWZyYW1lIiwibWF0aCIsIm1pIiwibW4iLCJtbyIsIm1zIiwibXRleHQiLCJub2VtYmVkIiwibm9mcmFtZXMiLCJub3NjcmlwdCIsInBsYWludGV4dCIsInNjcmlwdCIsInN0eWxlIiwic3ZnIiwidGVtcGxhdGUiLCJ0aGVhZCIsInRpdGxlIiwidmlkZW8iLCJ4bXAiXSk7bGV0ICRlPW51bGw7Y29uc3QgS2U9Uyh7fSxbImF1ZGlvIiwidmlkZW8iLCJpbWciLCJzb3VyY2UiLCJpbWFnZSIsInRyYWNrIl0pO2xldCBWZT1udWxsO2NvbnN0IFplPVMoe30sWyJhbHQiLCJjbGFzcyIsImZvciIsImlkIiwibGFiZWwiLCJuYW1lIiwicGF0dGVybiIsInBsYWNlaG9sZGVyIiwicm9sZSIsInN1bW1hcnkiLCJ0aXRsZSIsInZhbHVlIiwic3R5bGUiLCJ4bWxucyJdKSxKZT0iaHR0cDovL3d3dy53My5vcmcvMTk5OC9NYXRoL01hdGhNTCIsUWU9Imh0dHA6Ly93d3cudzMub3JnLzIwMDAvc3ZnIixldD0iaHR0cDovL3d3dy53My5vcmcvMTk5OS94aHRtbCI7bGV0IHR0PWV0LG50PSExLG90PW51bGw7Y29uc3QgcnQ9Uyh7fSxbSmUsUWUsZXRdLGQpO2xldCBpdD1udWxsO2NvbnN0IGF0PVsiYXBwbGljYXRpb24veGh0bWwreG1sIiwidGV4dC9odG1sIl07bGV0IGx0PW51bGwsY3Q9bnVsbDtjb25zdCBzdD1yLmNyZWF0ZUVsZW1lbnQoImZvcm0iKSx1dD1mdW5jdGlvbihlKXtyZXR1cm4gZSBpbnN0YW5jZW9mIFJlZ0V4cHx8ZSBpbnN0YW5jZW9mIEZ1bmN0aW9ufSxtdD1mdW5jdGlvbigpe2xldCBlPWFyZ3VtZW50cy5sZW5ndGg+MCYmdm9pZCAwIT09YXJndW1lbnRzWzBdP2FyZ3VtZW50c1swXTp7fTtpZighY3R8fGN0IT09ZSl7aWYoZSYmIm9iamVjdCI9PXR5cGVvZiBlfHwoZT17fSksZT13KGUpLGl0PS0xPT09YXQuaW5kZXhPZihlLlBBUlNFUl9NRURJQV9UWVBFKT8idGV4dC9odG1sIjplLlBBUlNFUl9NRURJQV9UWVBFLGx0PSJhcHBsaWNhdGlvbi94aHRtbCt4bWwiPT09aXQ/ZDpmLE5lPUUoZSwiQUxMT1dFRF9UQUdTIik/Uyh7fSxlLkFMTE9XRURfVEFHUyxsdCk6YmUsU2U9RShlLCJBTExPV0VEX0FUVFIiKT9TKHt9LGUuQUxMT1dFRF9BVFRSLGx0KTpSZSxvdD1FKGUsIkFMTE9XRURfTkFNRVNQQUNFUyIpP1Moe30sZS5BTExPV0VEX05BTUVTUEFDRVMsZCk6cnQsVmU9RShlLCJBRERfVVJJX1NBRkVfQVRUUiIpP1ModyhaZSksZS5BRERfVVJJX1NBRkVfQVRUUixsdCk6WmUsJGU9RShlLCJBRERfREFUQV9VUklfVEFHUyIpP1ModyhLZSksZS5BRERfREFUQV9VUklfVEFHUyxsdCk6S2UsWGU9RShlLCJGT1JCSURfQ09OVEVOVFMiKT9TKHt9LGUuRk9SQklEX0NPTlRFTlRTLGx0KTpxZSxDZT1FKGUsIkZPUkJJRF9UQUdTIik/Uyh7fSxlLkZPUkJJRF9UQUdTLGx0KTp7fSxMZT1FKGUsIkZPUkJJRF9BVFRSIik/Uyh7fSxlLkZPUkJJRF9BVFRSLGx0KTp7fSxqZT0hIUUoZSwiVVNFX1BST0ZJTEVTIikmJmUuVVNFX1BST0ZJTEVTLERlPSExIT09ZS5BTExPV19BUklBX0FUVFIsdmU9ITEhPT1lLkFMTE9XX0RBVEFfQVRUUixPZT1lLkFMTE9XX1VOS05PV05fUFJPVE9DT0xTfHwhMSx4ZT0hMSE9PWUuQUxMT1dfU0VMRl9DTE9TRV9JTl9BVFRSLGtlPWUuU0FGRV9GT1JfVEVNUExBVEVTfHwhMSxNZT0hMSE9PWUuU0FGRV9GT1JfWE1MLEllPWUuV0hPTEVfRE9DVU1FTlR8fCExLEZlPWUuUkVUVVJOX0RPTXx8ITEsSGU9ZS5SRVRVUk5fRE9NX0ZSQUdNRU5UfHwhMSx6ZT1lLlJFVFVSTl9UUlVTVEVEX1RZUEV8fCExLFBlPWUuRk9SQ0VfQk9EWXx8ITEsQmU9ITEhPT1lLlNBTklUSVpFX0RPTSxXZT1lLlNBTklUSVpFX05BTUVEX1BST1BTfHwhMSxHZT0hMSE9PWUuS0VFUF9DT05URU5ULFllPWUuSU5fUExBQ0V8fCExLEFlPWUuQUxMT1dFRF9VUklfUkVHRVhQfHxZLHR0PWUuTkFNRVNQQUNFfHxldCx3ZT1lLkNVU1RPTV9FTEVNRU5UX0hBTkRMSU5HfHx7fSxlLkNVU1RPTV9FTEVNRU5UX0hBTkRMSU5HJiZ1dChlLkNVU1RPTV9FTEVNRU5UX0hBTkRMSU5HLnRhZ05hbWVDaGVjaykmJih3ZS50YWdOYW1lQ2hlY2s9ZS5DVVNUT01fRUxFTUVOVF9IQU5ETElORy50YWdOYW1lQ2hlY2spLGUuQ1VTVE9NX0VMRU1FTlRfSEFORExJTkcmJnV0KGUuQ1VTVE9NX0VMRU1FTlRfSEFORExJTkcuYXR0cmlidXRlTmFtZUNoZWNrKSYmKHdlLmF0dHJpYnV0ZU5hbWVDaGVjaz1lLkNVU1RPTV9FTEVNRU5UX0hBTkRMSU5HLmF0dHJpYnV0ZU5hbWVDaGVjayksZS5DVVNUT01fRUxFTUVOVF9IQU5ETElORyYmImJvb2xlYW4iPT10eXBlb2YgZS5DVVNUT01fRUxFTUVOVF9IQU5ETElORy5hbGxvd0N1c3RvbWl6ZWRCdWlsdEluRWxlbWVudHMmJih3ZS5hbGxvd0N1c3RvbWl6ZWRCdWlsdEluRWxlbWVudHM9ZS5DVVNUT01fRUxFTUVOVF9IQU5ETElORy5hbGxvd0N1c3RvbWl6ZWRCdWlsdEluRWxlbWVudHMpLGtlJiYodmU9ITEpLEhlJiYoRmU9ITApLGplJiYoTmU9Uyh7fSxNKSxTZT1bXSwhMD09PWplLmh0bWwmJihTKE5lLEwpLFMoU2UsSSkpLCEwPT09amUuc3ZnJiYoUyhOZSxEKSxTKFNlLFUpLFMoU2UsRikpLCEwPT09amUuc3ZnRmlsdGVycyYmKFMoTmUsdiksUyhTZSxVKSxTKFNlLEYpKSwhMD09PWplLm1hdGhNbCYmKFMoTmUseCksUyhTZSxQKSxTKFNlLEYpKSksZS5BRERfVEFHUyYmKE5lPT09YmUmJihOZT13KE5lKSksUyhOZSxlLkFERF9UQUdTLGx0KSksZS5BRERfQVRUUiYmKFNlPT09UmUmJihTZT13KFNlKSksUyhTZSxlLkFERF9BVFRSLGx0KSksZS5BRERfVVJJX1NBRkVfQVRUUiYmUyhWZSxlLkFERF9VUklfU0FGRV9BVFRSLGx0KSxlLkZPUkJJRF9DT05URU5UUyYmKFhlPT09cWUmJihYZT13KFhlKSksUyhYZSxlLkZPUkJJRF9DT05URU5UUyxsdCkpLEdlJiYoTmVbIiN0ZXh0Il09ITApLEllJiZTKE5lLFsiaHRtbCIsImhlYWQiLCJib2R5Il0pLE5lLnRhYmxlJiYoUyhOZSxbInRib2R5Il0pLGRlbGV0ZSBDZS50Ym9keSksZS5UUlVTVEVEX1RZUEVTX1BPTElDWSl7aWYoImZ1bmN0aW9uIiE9dHlwZW9mIGUuVFJVU1RFRF9UWVBFU19QT0xJQ1kuY3JlYXRlSFRNTCl0aHJvdyBBKCdUUlVTVEVEX1RZUEVTX1BPTElDWSBjb25maWd1cmF0aW9uIG9wdGlvbiBtdXN0IHByb3ZpZGUgYSAiY3JlYXRlSFRNTCIgaG9vay4nKTtpZigiZnVuY3Rpb24iIT10eXBlb2YgZS5UUlVTVEVEX1RZUEVTX1BPTElDWS5jcmVhdGVTY3JpcHRVUkwpdGhyb3cgQSgnVFJVU1RFRF9UWVBFU19QT0xJQ1kgY29uZmlndXJhdGlvbiBvcHRpb24gbXVzdCBwcm92aWRlIGEgImNyZWF0ZVNjcmlwdFVSTCIgaG9vay4nKTtpZT1lLlRSVVNURURfVFlQRVNfUE9MSUNZLGFlPWllLmNyZWF0ZUhUTUwoIiIpfWVsc2Ugdm9pZCAwPT09aWUmJihpZT1mdW5jdGlvbihlLHQpe2lmKCJvYmplY3QiIT10eXBlb2YgZXx8ImZ1bmN0aW9uIiE9dHlwZW9mIGUuY3JlYXRlUG9saWN5KXJldHVybiBudWxsO2xldCBuPW51bGw7Y29uc3Qgbz0iZGF0YS10dC1wb2xpY3ktc3VmZml4Ijt0JiZ0Lmhhc0F0dHJpYnV0ZShvKSYmKG49dC5nZXRBdHRyaWJ1dGUobykpO2NvbnN0IHI9ImRvbXB1cmlmeSIrKG4/IiMiK246IiIpO3RyeXtyZXR1cm4gZS5jcmVhdGVQb2xpY3kocix7Y3JlYXRlSFRNTDplPT5lLGNyZWF0ZVNjcmlwdFVSTDplPT5lfSl9Y2F0Y2goZSl7cmV0dXJuIGNvbnNvbGUud2FybigiVHJ1c3RlZFR5cGVzIHBvbGljeSAiK3IrIiBjb3VsZCBub3QgYmUgY3JlYXRlZC4iKSxudWxsfX0oRyxjKSksbnVsbCE9PWllJiYic3RyaW5nIj09dHlwZW9mIGFlJiYoYWU9aWUuY3JlYXRlSFRNTCgiIikpO2kmJmkoZSksY3Q9ZX19LHB0PVMoe30sWyJtaSIsIm1vIiwibW4iLCJtcyIsIm10ZXh0Il0pLGZ0PVMoe30sWyJmb3JlaWdub2JqZWN0IiwiYW5ub3RhdGlvbi14bWwiXSksZHQ9Uyh7fSxbInRpdGxlIiwic3R5bGUiLCJmb250IiwiYSIsInNjcmlwdCJdKSxodD1TKHt9LFsuLi5ELC4uLnYsLi4uT10pLGd0PVMoe30sWy4uLngsLi4ua10pLFR0PWZ1bmN0aW9uKGUpe3Aoby5yZW1vdmVkLHtlbGVtZW50OmV9KTt0cnl7cmUoZSkucmVtb3ZlQ2hpbGQoZSl9Y2F0Y2godCl7JChlKX19LHl0PWZ1bmN0aW9uKGUsdCl7dHJ5e3Aoby5yZW1vdmVkLHthdHRyaWJ1dGU6dC5nZXRBdHRyaWJ1dGVOb2RlKGUpLGZyb206dH0pfWNhdGNoKGUpe3Aoby5yZW1vdmVkLHthdHRyaWJ1dGU6bnVsbCxmcm9tOnR9KX1pZih0LnJlbW92ZUF0dHJpYnV0ZShlKSwiaXMiPT09ZSYmIVNlW2VdKWlmKEZlfHxIZSl0cnl7VHQodCl9Y2F0Y2goZSl7fWVsc2UgdHJ5e3Quc2V0QXR0cmlidXRlKGUsIiIpfWNhdGNoKGUpe319LEV0PWZ1bmN0aW9uKGUpe2xldCB0PW51bGwsbj1udWxsO2lmKFBlKWU9IjxyZW1vdmU+PC9yZW1vdmU+IitlO2Vsc2V7Y29uc3QgdD1oKGUsL15bXHJcblx0IF0rLyk7bj10JiZ0WzBdfSJhcHBsaWNhdGlvbi94aHRtbCt4bWwiPT09aXQmJnR0PT09ZXQmJihlPSc8aHRtbCB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMTk5OS94aHRtbCI+PGhlYWQ+PC9oZWFkPjxib2R5PicrZSsiPC9ib2R5PjwvaHRtbD4iKTtjb25zdCBvPWllP2llLmNyZWF0ZUhUTUwoZSk6ZTtpZih0dD09PWV0KXRyeXt0PShuZXcgVykucGFyc2VGcm9tU3RyaW5nKG8saXQpfWNhdGNoKGUpe31pZighdHx8IXQuZG9jdW1lbnRFbGVtZW50KXt0PWxlLmNyZWF0ZURvY3VtZW50KHR0LCJ0ZW1wbGF0ZSIsbnVsbCk7dHJ5e3QuZG9jdW1lbnRFbGVtZW50LmlubmVySFRNTD1udD9hZTpvfWNhdGNoKGUpe319Y29uc3QgaT10LmJvZHl8fHQuZG9jdW1lbnRFbGVtZW50O3JldHVybiBlJiZuJiZpLmluc2VydEJlZm9yZShyLmNyZWF0ZVRleHROb2RlKG4pLGkuY2hpbGROb2Rlc1swXXx8bnVsbCksdHQ9PT1ldD91ZS5jYWxsKHQsSWU/Imh0bWwiOiJib2R5IilbMF06SWU/dC5kb2N1bWVudEVsZW1lbnQ6aX0sX3Q9ZnVuY3Rpb24oZSl7cmV0dXJuIGNlLmNhbGwoZS5vd25lckRvY3VtZW50fHxlLGUsSC5TSE9XX0VMRU1FTlR8SC5TSE9XX0NPTU1FTlR8SC5TSE9XX1RFWFR8SC5TSE9XX1BST0NFU1NJTkdfSU5TVFJVQ1RJT058SC5TSE9XX0NEQVRBX1NFQ1RJT04sbnVsbCl9LEF0PWZ1bmN0aW9uKGUpe3JldHVybiBlIGluc3RhbmNlb2YgQiYmKCJzdHJpbmciIT10eXBlb2YgZS5ub2RlTmFtZXx8InN0cmluZyIhPXR5cGVvZiBlLnRleHRDb250ZW50fHwiZnVuY3Rpb24iIT10eXBlb2YgZS5yZW1vdmVDaGlsZHx8IShlLmF0dHJpYnV0ZXMgaW5zdGFuY2VvZiB6KXx8ImZ1bmN0aW9uIiE9dHlwZW9mIGUucmVtb3ZlQXR0cmlidXRlfHwiZnVuY3Rpb24iIT10eXBlb2YgZS5zZXRBdHRyaWJ1dGV8fCJzdHJpbmciIT10eXBlb2YgZS5uYW1lc3BhY2VVUkl8fCJmdW5jdGlvbiIhPXR5cGVvZiBlLmluc2VydEJlZm9yZXx8ImZ1bmN0aW9uIiE9dHlwZW9mIGUuaGFzQ2hpbGROb2Rlcyl9LE50PWZ1bmN0aW9uKGUpe3JldHVybiJmdW5jdGlvbiI9PXR5cGVvZiBiJiZlIGluc3RhbmNlb2YgYn0sYnQ9ZnVuY3Rpb24oZSx0LG4pe3BlW2VdJiZ1KHBlW2VdLChlPT57ZS5jYWxsKG8sdCxuLGN0KX0pKX0sU3Q9ZnVuY3Rpb24oZSl7bGV0IHQ9bnVsbDtpZihidCgiYmVmb3JlU2FuaXRpemVFbGVtZW50cyIsZSxudWxsKSxBdChlKSlyZXR1cm4gVHQoZSksITA7Y29uc3Qgbj1sdChlLm5vZGVOYW1lKTtpZihidCgidXBvblNhbml0aXplRWxlbWVudCIsZSx7dGFnTmFtZTpuLGFsbG93ZWRUYWdzOk5lfSksZS5oYXNDaGlsZE5vZGVzKCkmJiFOdChlLmZpcnN0RWxlbWVudENoaWxkKSYmXygvPFsvXHddL2csZS5pbm5lckhUTUwpJiZfKC88Wy9cd10vZyxlLnRleHRDb250ZW50KSlyZXR1cm4gVHQoZSksITA7aWYoZS5ub2RlVHlwZT09PUopcmV0dXJuIFR0KGUpLCEwO2lmKE1lJiZlLm5vZGVUeXBlPT09USYmXygvPFsvXHddL2csZS5kYXRhKSlyZXR1cm4gVHQoZSksITA7aWYoIU5lW25dfHxDZVtuXSl7aWYoIUNlW25dJiZ3dChuKSl7aWYod2UudGFnTmFtZUNoZWNrIGluc3RhbmNlb2YgUmVnRXhwJiZfKHdlLnRhZ05hbWVDaGVjayxuKSlyZXR1cm4hMTtpZih3ZS50YWdOYW1lQ2hlY2sgaW5zdGFuY2VvZiBGdW5jdGlvbiYmd2UudGFnTmFtZUNoZWNrKG4pKXJldHVybiExfWlmKEdlJiYhWGVbbl0pe2NvbnN0IHQ9cmUoZSl8fGUucGFyZW50Tm9kZSxuPW9lKGUpfHxlLmNoaWxkTm9kZXM7aWYobiYmdCl7Zm9yKGxldCBvPW4ubGVuZ3RoLTE7bz49MDstLW8pe2NvbnN0IHI9WChuW29dLCEwKTtyLl9fcmVtb3ZhbENvdW50PShlLl9fcmVtb3ZhbENvdW50fHwwKSsxLHQuaW5zZXJ0QmVmb3JlKHIsbmUoZSkpfX19cmV0dXJuIFR0KGUpLCEwfXJldHVybiBlIGluc3RhbmNlb2YgUiYmIWZ1bmN0aW9uKGUpe2xldCB0PXJlKGUpO3QmJnQudGFnTmFtZXx8KHQ9e25hbWVzcGFjZVVSSTp0dCx0YWdOYW1lOiJ0ZW1wbGF0ZSJ9KTtjb25zdCBuPWYoZS50YWdOYW1lKSxvPWYodC50YWdOYW1lKTtyZXR1cm4hIW90W2UubmFtZXNwYWNlVVJJXSYmKGUubmFtZXNwYWNlVVJJPT09UWU/dC5uYW1lc3BhY2VVUkk9PT1ldD8ic3ZnIj09PW46dC5uYW1lc3BhY2VVUkk9PT1KZT8ic3ZnIj09PW4mJigiYW5ub3RhdGlvbi14bWwiPT09b3x8cHRbb10pOkJvb2xlYW4oaHRbbl0pOmUubmFtZXNwYWNlVVJJPT09SmU/dC5uYW1lc3BhY2VVUkk9PT1ldD8ibWF0aCI9PT1uOnQubmFtZXNwYWNlVVJJPT09UWU/Im1hdGgiPT09biYmZnRbb106Qm9vbGVhbihndFtuXSk6ZS5uYW1lc3BhY2VVUkk9PT1ldD8hKHQubmFtZXNwYWNlVVJJPT09UWUmJiFmdFtvXSkmJiEodC5uYW1lc3BhY2VVUkk9PT1KZSYmIXB0W29dKSYmIWd0W25dJiYoZHRbbl18fCFodFtuXSk6ISgiYXBwbGljYXRpb24veGh0bWwreG1sIiE9PWl0fHwhb3RbZS5uYW1lc3BhY2VVUkldKSl9KGUpPyhUdChlKSwhMCk6Im5vc2NyaXB0IiE9PW4mJiJub2VtYmVkIiE9PW4mJiJub2ZyYW1lcyIhPT1ufHwhXygvPFwvbm8oc2NyaXB0fGVtYmVkfGZyYW1lcykvaSxlLmlubmVySFRNTCk/KGtlJiZlLm5vZGVUeXBlPT09WiYmKHQ9ZS50ZXh0Q29udGVudCx1KFtmZSxkZSxoZV0sKGU9Pnt0PWcodCxlLCIgIil9KSksZS50ZXh0Q29udGVudCE9PXQmJihwKG8ucmVtb3ZlZCx7ZWxlbWVudDplLmNsb25lTm9kZSgpfSksZS50ZXh0Q29udGVudD10KSksYnQoImFmdGVyU2FuaXRpemVFbGVtZW50cyIsZSxudWxsKSwhMSk6KFR0KGUpLCEwKX0sUnQ9ZnVuY3Rpb24oZSx0LG4pe2lmKEJlJiYoImlkIj09PXR8fCJuYW1lIj09PXQpJiYobiBpbiByfHxuIGluIHN0KSlyZXR1cm4hMTtpZih2ZSYmIUxlW3RdJiZfKGdlLHQpKTtlbHNlIGlmKERlJiZfKFRlLHQpKTtlbHNlIGlmKCFTZVt0XXx8TGVbdF0pe2lmKCEod3QoZSkmJih3ZS50YWdOYW1lQ2hlY2sgaW5zdGFuY2VvZiBSZWdFeHAmJl8od2UudGFnTmFtZUNoZWNrLGUpfHx3ZS50YWdOYW1lQ2hlY2sgaW5zdGFuY2VvZiBGdW5jdGlvbiYmd2UudGFnTmFtZUNoZWNrKGUpKSYmKHdlLmF0dHJpYnV0ZU5hbWVDaGVjayBpbnN0YW5jZW9mIFJlZ0V4cCYmXyh3ZS5hdHRyaWJ1dGVOYW1lQ2hlY2ssdCl8fHdlLmF0dHJpYnV0ZU5hbWVDaGVjayBpbnN0YW5jZW9mIEZ1bmN0aW9uJiZ3ZS5hdHRyaWJ1dGVOYW1lQ2hlY2sodCkpfHwiaXMiPT09dCYmd2UuYWxsb3dDdXN0b21pemVkQnVpbHRJbkVsZW1lbnRzJiYod2UudGFnTmFtZUNoZWNrIGluc3RhbmNlb2YgUmVnRXhwJiZfKHdlLnRhZ05hbWVDaGVjayxuKXx8d2UudGFnTmFtZUNoZWNrIGluc3RhbmNlb2YgRnVuY3Rpb24mJndlLnRhZ05hbWVDaGVjayhuKSkpKXJldHVybiExfWVsc2UgaWYoVmVbdF0pO2Vsc2UgaWYoXyhBZSxnKG4sRWUsIiIpKSk7ZWxzZSBpZigic3JjIiE9PXQmJiJ4bGluazpocmVmIiE9PXQmJiJocmVmIiE9PXR8fCJzY3JpcHQiPT09ZXx8MCE9PVQobiwiZGF0YToiKXx8ISRlW2VdKXtpZihPZSYmIV8oeWUsZyhuLEVlLCIiKSkpO2Vsc2UgaWYobilyZXR1cm4hMX1lbHNlO3JldHVybiEwfSx3dD1mdW5jdGlvbihlKXtyZXR1cm4iYW5ub3RhdGlvbi14bWwiIT09ZSYmaChlLF9lKX0sQ3Q9ZnVuY3Rpb24oZSl7YnQoImJlZm9yZVNhbml0aXplQXR0cmlidXRlcyIsZSxudWxsKTtjb25zdHthdHRyaWJ1dGVzOnR9PWU7aWYoIXQpcmV0dXJuO2NvbnN0IG49e2F0dHJOYW1lOiIiLGF0dHJWYWx1ZToiIixrZWVwQXR0cjohMCxhbGxvd2VkQXR0cmlidXRlczpTZX07bGV0IHI9dC5sZW5ndGg7Zm9yKDtyLS07KXtjb25zdCBpPXRbcl0se25hbWU6YSxuYW1lc3BhY2VVUkk6bCx2YWx1ZTpjfT1pLHM9bHQoYSk7bGV0IHA9InZhbHVlIj09PWE/Yzp5KGMpO2lmKG4uYXR0ck5hbWU9cyxuLmF0dHJWYWx1ZT1wLG4ua2VlcEF0dHI9ITAsbi5mb3JjZUtlZXBBdHRyPXZvaWQgMCxidCgidXBvblNhbml0aXplQXR0cmlidXRlIixlLG4pLHA9bi5hdHRyVmFsdWUsTWUmJl8oLygoLS0hP3xdKT4pfDxcLyhzdHlsZXx0aXRsZSkvaSxwKSl7eXQoYSxlKTtjb250aW51ZX1pZihuLmZvcmNlS2VlcEF0dHIpY29udGludWU7aWYoeXQoYSxlKSwhbi5rZWVwQXR0ciljb250aW51ZTtpZigheGUmJl8oL1wvPi9pLHApKXt5dChhLGUpO2NvbnRpbnVlfWtlJiZ1KFtmZSxkZSxoZV0sKGU9PntwPWcocCxlLCIgIil9KSk7Y29uc3QgZj1sdChlLm5vZGVOYW1lKTtpZihSdChmLHMscCkpe2lmKCFXZXx8ImlkIiE9PXMmJiJuYW1lIiE9PXN8fCh5dChhLGUpLHA9InVzZXItY29udGVudC0iK3ApLGllJiYib2JqZWN0Ij09dHlwZW9mIEcmJiJmdW5jdGlvbiI9PXR5cGVvZiBHLmdldEF0dHJpYnV0ZVR5cGUpaWYobCk7ZWxzZSBzd2l0Y2goRy5nZXRBdHRyaWJ1dGVUeXBlKGYscykpe2Nhc2UiVHJ1c3RlZEhUTUwiOnA9aWUuY3JlYXRlSFRNTChwKTticmVhaztjYXNlIlRydXN0ZWRTY3JpcHRVUkwiOnA9aWUuY3JlYXRlU2NyaXB0VVJMKHApfXRyeXtsP2Uuc2V0QXR0cmlidXRlTlMobCxhLHApOmUuc2V0QXR0cmlidXRlKGEscCksQXQoZSk/VHQoZSk6bShvLnJlbW92ZWQpfWNhdGNoKGUpe319fWJ0KCJhZnRlclNhbml0aXplQXR0cmlidXRlcyIsZSxudWxsKX0sTHQ9ZnVuY3Rpb24gZSh0KXtsZXQgbj1udWxsO2NvbnN0IG89X3QodCk7Zm9yKGJ0KCJiZWZvcmVTYW5pdGl6ZVNoYWRvd0RPTSIsdCxudWxsKTtuPW8ubmV4dE5vZGUoKTspYnQoInVwb25TYW5pdGl6ZVNoYWRvd05vZGUiLG4sbnVsbCksU3Qobil8fChuLmNvbnRlbnQgaW5zdGFuY2VvZiBzJiZlKG4uY29udGVudCksQ3QobikpO2J0KCJhZnRlclNhbml0aXplU2hhZG93RE9NIix0LG51bGwpfTtyZXR1cm4gby5zYW5pdGl6ZT1mdW5jdGlvbihlKXtsZXQgdD1hcmd1bWVudHMubGVuZ3RoPjEmJnZvaWQgMCE9PWFyZ3VtZW50c1sxXT9hcmd1bWVudHNbMV06e30sbj1udWxsLHI9bnVsbCxpPW51bGwsbD1udWxsO2lmKG50PSFlLG50JiYoZT0iXHgzYyEtLVx4M2UiKSwic3RyaW5nIiE9dHlwZW9mIGUmJiFOdChlKSl7aWYoImZ1bmN0aW9uIiE9dHlwZW9mIGUudG9TdHJpbmcpdGhyb3cgQSgidG9TdHJpbmcgaXMgbm90IGEgZnVuY3Rpb24iKTtpZigic3RyaW5nIiE9dHlwZW9mKGU9ZS50b1N0cmluZygpKSl0aHJvdyBBKCJkaXJ0eSBpcyBub3QgYSBzdHJpbmcsIGFib3J0aW5nIil9aWYoIW8uaXNTdXBwb3J0ZWQpcmV0dXJuIGU7aWYoVWV8fG10KHQpLG8ucmVtb3ZlZD1bXSwic3RyaW5nIj09dHlwZW9mIGUmJihZZT0hMSksWWUpe2lmKGUubm9kZU5hbWUpe2NvbnN0IHQ9bHQoZS5ub2RlTmFtZSk7aWYoIU5lW3RdfHxDZVt0XSl0aHJvdyBBKCJyb290IG5vZGUgaXMgZm9yYmlkZGVuIGFuZCBjYW5ub3QgYmUgc2FuaXRpemVkIGluLXBsYWNlIil9fWVsc2UgaWYoZSBpbnN0YW5jZW9mIGIpbj1FdCgiXHgzYyEtLS0tXHgzZSIpLHI9bi5vd25lckRvY3VtZW50LmltcG9ydE5vZGUoZSwhMCksci5ub2RlVHlwZT09PVYmJiJCT0RZIj09PXIubm9kZU5hbWV8fCJIVE1MIj09PXIubm9kZU5hbWU/bj1yOm4uYXBwZW5kQ2hpbGQocik7ZWxzZXtpZighRmUmJiFrZSYmIUllJiYtMT09PWUuaW5kZXhPZigiPCIpKXJldHVybiBpZSYmemU/aWUuY3JlYXRlSFRNTChlKTplO2lmKG49RXQoZSksIW4pcmV0dXJuIEZlP251bGw6emU/YWU6IiJ9biYmUGUmJlR0KG4uZmlyc3RDaGlsZCk7Y29uc3QgYz1fdChZZT9lOm4pO2Zvcig7aT1jLm5leHROb2RlKCk7KVN0KGkpfHwoaS5jb250ZW50IGluc3RhbmNlb2YgcyYmTHQoaS5jb250ZW50KSxDdChpKSk7aWYoWWUpcmV0dXJuIGU7aWYoRmUpe2lmKEhlKWZvcihsPXNlLmNhbGwobi5vd25lckRvY3VtZW50KTtuLmZpcnN0Q2hpbGQ7KWwuYXBwZW5kQ2hpbGQobi5maXJzdENoaWxkKTtlbHNlIGw9bjtyZXR1cm4oU2Uuc2hhZG93cm9vdHx8U2Uuc2hhZG93cm9vdG1vZGUpJiYobD1tZS5jYWxsKGEsbCwhMCkpLGx9bGV0IG09SWU/bi5vdXRlckhUTUw6bi5pbm5lckhUTUw7cmV0dXJuIEllJiZOZVsiIWRvY3R5cGUiXSYmbi5vd25lckRvY3VtZW50JiZuLm93bmVyRG9jdW1lbnQuZG9jdHlwZSYmbi5vd25lckRvY3VtZW50LmRvY3R5cGUubmFtZSYmXyhxLG4ub3duZXJEb2N1bWVudC5kb2N0eXBlLm5hbWUpJiYobT0iPCFET0NUWVBFICIrbi5vd25lckRvY3VtZW50LmRvY3R5cGUubmFtZSsiPlxuIittKSxrZSYmdShbZmUsZGUsaGVdLChlPT57bT1nKG0sZSwiICIpfSkpLGllJiZ6ZT9pZS5jcmVhdGVIVE1MKG0pOm19LG8uc2V0Q29uZmlnPWZ1bmN0aW9uKCl7bXQoYXJndW1lbnRzLmxlbmd0aD4wJiZ2b2lkIDAhPT1hcmd1bWVudHNbMF0/YXJndW1lbnRzWzBdOnt9KSxVZT0hMH0sby5jbGVhckNvbmZpZz1mdW5jdGlvbigpe2N0PW51bGwsVWU9ITF9LG8uaXNWYWxpZEF0dHJpYnV0ZT1mdW5jdGlvbihlLHQsbil7Y3R8fG10KHt9KTtjb25zdCBvPWx0KGUpLHI9bHQodCk7cmV0dXJuIFJ0KG8scixuKX0sby5hZGRIb29rPWZ1bmN0aW9uKGUsdCl7ImZ1bmN0aW9uIj09dHlwZW9mIHQmJihwZVtlXT1wZVtlXXx8W10scChwZVtlXSx0KSl9LG8ucmVtb3ZlSG9vaz1mdW5jdGlvbihlKXtpZihwZVtlXSlyZXR1cm4gbShwZVtlXSl9LG8ucmVtb3ZlSG9va3M9ZnVuY3Rpb24oZSl7cGVbZV0mJihwZVtlXT1bXSl9LG8ucmVtb3ZlQWxsSG9va3M9ZnVuY3Rpb24oKXtwZT17fX0sb30oKTtyZXR1cm4gbmV9KSk7Ci8vIyBzb3VyY2VNYXBwaW5nVVJMPXB1cmlmeS5taW4uanMubWFwCg=="


def main():
    built = getattr(sys, "frozen", False)  # (the app from Releases, not run from source)
    if "--version" in sys.argv:
        print(f"{APP_NAME} {VERSION}")
    elif "--smoke-test" in sys.argv:
        smoke_test()
        print(f"{APP_NAME} {VERSION}: smoke test passed")
    elif built:
        prepare_bundle()
        serve(open_browser=True)
    elif "--install" in sys.argv:
        if sys.version_info < (3, 10):
            sys.exit("This needs Python 3.10 or newer.")
        install()
    else:
        serve(open_browser="--open" in sys.argv)


if __name__ == "__main__":
    main()
