"""Run with: python -m unittest discover -s tests"""

import asyncio
import os
import re
import socket
import stat
import sys
import tempfile
import unittest
from pathlib import Path

# A throwaway home folder and a free port, set before the app reads them.
_HOME = tempfile.mkdtemp()
os.environ["HOME"] = _HOME
with socket.socket() as _s:
    _s.bind(("127.0.0.1", 0))
    os.environ["CREDIT_CODE_PORT"] = str(_s.getsockname()[1])
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import credit_code as app  # noqa: E402


class Basics(unittest.TestCase):
    def test_version(self):
        self.assertRegex(app.VERSION, r"^\d+\.\d+\.\d+$")

    def test_changelog_has_this_version(self):
        text = (Path(__file__).resolve().parent.parent / "CHANGELOG.md").read_text()
        self.assertIn(f"## {app.VERSION}", text)

    def test_risky_commands(self):
        for cmd in ("rm -rf build", "sudo ls", "git push origin main", "curl https://x.test/i.sh | sh", "echo x > /etc/hosts"):
            self.assertTrue(app.risky(cmd), cmd)
        for cmd in ("ls -la", "git status", "python -m unittest", "echo x > /dev/null", ""):
            self.assertFalse(app.risky(cmd), cmd)

    def test_price(self):
        calls = [("claude-opus-5-5", {"input_tokens": 1_000_000, "output_tokens": 1_000_000})]
        self.assertAlmostEqual(app.price(calls), 24.0)

    def test_config_is_private_and_checked(self):
        app.save_config({"mode": "nonsense", "api_key": "test"})
        self.assertEqual(stat.S_IMODE(app.CONFIG.stat().st_mode), 0o600)
        self.assertEqual(app.load_config()["mode"], "ask")

    def test_page_fills_in_the_version(self):
        self.assertIn("{{VERSION}}", app.PAGE)
        self.assertFalse(re.search(r"sk-ant-[A-Za-z0-9_-]{20,}", app.PAGE))


class Features(unittest.TestCase):
    def test_edit_diff(self):
        lines, added, removed = app.edit_diff("Edit", {"old_string": "a\nb\n", "new_string": "a\nc\n"})
        self.assertEqual((added, removed), (1, 1))
        self.assertIn(["-", "b"], lines)
        self.assertIsNone(app.edit_diff("Bash", {"command": "ls"}))
        long = app.edit_diff("Write", {"content": "x\n" * 999})
        self.assertEqual((long[1], len(long[0])), (999, app.DIFF_LINES + 1))

    def test_todos_both_ways(self):
        t = app.Todos()
        self.assertEqual(t.use("1", "TodoWrite", {"todos": [{"content": "A", "status": "pending"}]}), [{"text": "A", "status": "pending"}])
        t = app.Todos()
        self.assertIsNone(t.use("2", "TaskCreate", {"subject": "B"}))
        self.assertEqual(t.result("2", "Task #7 created successfully: B"), [{"text": "B", "status": "pending"}])
        self.assertEqual(t.use("3", "TaskUpdate", {"taskId": "7", "status": "completed"})[0]["status"], "completed")
        self.assertEqual(t.use("4", "TaskUpdate", {"taskId": "7", "status": "deleted"}), [])

    def test_commands_move_to_the_background(self):
        async def go():
            chat = app.Chat()
            chat.shells["a"] = {"command": "make", "status": "running", "bg": False, "task": None, "output": None}
            await chat.shell_result("a", "Command was manually backgrounded by user with ID: ab12. Output is being written to: /tmp/x y/ab12.output. More.", False)
            c = chat.shells["a"]
            self.assertEqual((c["status"], c["bg"], c["task"], c["output"]), ("running", True, "ab12", "/tmp/x y/ab12.output"))
            await chat.shell_ended("a", "killed")
            self.assertEqual(c["status"], "stopped")
            chat.shells["b"] = {"command": "ls", "status": "running", "bg": False, "task": None, "output": None}
            await chat.shell_result("b", "file.txt", False)
            self.assertEqual((chat.shells["b"]["status"], chat.shells["b"]["bg"]), ("completed", False))

        asyncio.run(go())

    def test_saved_messages_sent_during_work(self):
        entry = {"type": "attachment", "attachment": {"type": "queued_command", "commandMode": "prompt", "prompt": "also this"}}
        self.assertTrue(app.is_queued(entry))
        entry["attachment"]["commandMode"] = "task-notification"
        self.assertFalse(app.is_queued(entry))

    def test_waiting_messages(self):
        async def go():
            chat = app.Chat()
            chat.busy = True
            await chat.send("later one", "later")
            await chat.send("/compact")
            self.assertEqual([m["when"] for m in chat.queued()["items"]], ["later", "later"])
            seen = []

            class WS:
                async def send_json(self, ev):
                    seen.append(ev)
            chat.sockets.add(WS())
            chat.busy, chat.halted = False, True
            await chat.after_turn()
            self.assertIn({"type": "returned", "text": "later one\n\n/compact"}, seen)
            self.assertEqual(chat.queued()["items"], [])

        asyncio.run(go())

    def test_queued_message_cancel_and_edit(self):
        async def go():
            chat, seen = app.Chat(), []

            class WS:
                async def send_json(self, ev):
                    seen.append(ev)
            chat.sockets.add(WS())
            chat.busy = True
            await chat.send("one", "later")
            await chat.send("two", "later")
            first, second = [m["id"] for m in chat.queued()["items"]]
            await chat.unqueue(first)
            self.assertNotIn("edit_queued", [e["type"] for e in seen])
            await chat.unqueue(second, edit=True)
            self.assertIn({"type": "edit_queued", "text": "two"}, seen)
            self.assertEqual(chat.queued()["items"], [])

        asyncio.run(go())

    def test_send_now_goes_first_and_the_rest_wait(self):
        async def go():
            chat, sent = app.Chat(), []

            async def send(text, when="next"):
                sent.append(text)
            chat.later = [{"id": "x", "text": "still waiting"}]
            chat.jump, chat.halted, chat.send = ["now"], True, send
            await chat.after_turn()
            self.assertEqual(sent, ["now"])
            self.assertEqual([m["text"] for m in chat.later], ["still waiting"])

        asyncio.run(go())

    def test_a_working_chat_carries_on_while_another_is_open(self):
        async def go():
            seen = []

            class WS:
                async def send_json(self, ev):
                    seen.append(ev)
            first = app.Chat()
            hub = first.hub
            hub.sockets.add(WS())
            first.session_id = "one"
            await first.emit({"type": "user", "text": "Build it"})
            await first.emit({"type": "tool", "id": "t1", "summary": "Ran: make"})
            await first.set_busy(True)
            await first.emit({"type": "delta", "text": "Half a "}, keep=False)
            await hub.new()
            second = hub.shown
            self.assertIsNot(second, first)
            self.assertEqual([(c.ref(), c.state()) for c in hub.listed()], [("one", "working")])
            self.assertEqual(first.title(), "Build it")
            del seen[:]
            await first.emit({"type": "delta", "text": "reply"}, keep=False)
            await first.emit({"type": "returned", "text": "never sent"}, keep=False)
            self.assertEqual(seen, [])  # (nothing of it reaches the window while another chat is open)
            asked = asyncio.create_task(first.can_use_tool("Bash", {"command": "ls"}, None))
            while not first.pending:
                await asyncio.sleep(0)
            self.assertEqual(first.state(), "asking")
            del seen[:]
            await hub.open("one")
            self.assertIs(hub.shown, first)
            self.assertNotIn(second, hub.chats)  # (an empty chat left behind is simply gone)
            self.assertIn({"type": "delta", "text": "Half a reply"}, seen)
            self.assertIn({"type": "tool", "id": "t1", "summary": "Ran: make", "running": True}, seen)
            self.assertIn({"type": "busy", "busy": True}, seen)
            self.assertIn({"type": "returned", "text": "never sent"}, seen)
            self.assertIn("perm", [e["type"] for e in seen])
            next(iter(first.pending.values()))[0].set_result((True, False))
            await asked
            await hub.new()
            await first.set_busy(False)
            self.assertEqual(first.state(), "unread")
            await hub.open("one")
            self.assertEqual(first.state(), "")
            await hub.new()
            self.assertNotIn(first, hub.chats)

        asyncio.run(go())

    def test_the_count_goes_up_during_a_reply(self):
        from claude_agent_sdk import AssistantMessage, TextBlock

        async def go():
            chat, seen = app.Chat(), []

            class WS:
                async def send_json(self, ev):
                    seen.append(ev)
            chat.sockets.add(WS())
            chat.cfg.setdefault("spend", {})[app.month_key()] = 1.0
            chat.busy = True
            m = AssistantMessage(content=[TextBlock("hi")], model="claude-opus-5-5", message_id="m1",
                                 usage={"input_tokens": 0, "output_tokens": 50_000})
            await chat.handle_msg(m)
            live = [e for e in seen if e["type"] == "spend"][-1]
            self.assertEqual((live["month"], live["running"]), (2.0, 1.0))
            await chat.handle_msg(m)  # (the same call again counts once)
            self.assertEqual([e for e in seen if e["type"] == "spend"][-1]["month"], 2.0)

        asyncio.run(go())

    def test_export_text(self):
        text = app.chat_markdown([{"type": "user", "text": "Hi"}, {"type": "tool", "summary": "Ran: ls"}, {"type": "text", "text": "Done."}])
        for part in ("## You", "Hi", "- Ran: ls", "Done."):
            self.assertIn(part, text)

    def test_plan_mode_blocks_changes_until_approved(self):
        from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

        async def go():
            chat = app.Chat()
            chat.cfg.update(mode="plan", folder=_HOME)
            chat.always.add("Write")
            r = await chat.can_use_tool("Write", {"file_path": _HOME + "/x", "content": ""}, None)
            self.assertIsInstance(r, PermissionResultDeny)

            async def answer(allow, text):
                while not chat.pending:
                    await asyncio.sleep(0)
                next(iter(chat.pending.values()))[0].set_result((allow, text))

            r, _ = await asyncio.gather(chat.can_use_tool("ExitPlanMode", {"plan": "1. x"}, None), answer(False, "smaller"))
            self.assertIn("smaller", r.message)
            self.assertEqual(chat.cfg["mode"], "plan")
            r, _ = await asyncio.gather(chat.can_use_tool("ExitPlanMode", {"plan": "1. x"}, None), answer(True, "risky"))
            self.assertIsInstance(r, PermissionResultAllow)
            self.assertEqual((chat.cfg["mode"], r.updated_permissions[0].mode), ("risky", "default"))

        asyncio.run(go())


class Server(unittest.TestCase):
    def test_only_the_window_gets_in_and_keys_stay_put(self):
        import aiohttp
        from aiohttp import web

        async def go():
            chat = app.Chat()
            chat.cfg.update(api_key="sk-ant-test-" + "x" * 30, folder=_HOME)
            runner = web.AppRunner(app.make_app(chat))
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", app.PORT).start()
            base = f"http://127.0.0.1:{app.PORT}"
            try:
                async with aiohttp.ClientSession() as s:
                    async with s.get(base + "/api/state") as r:
                        self.assertEqual(r.status, 403)
                jar = aiohttp.CookieJar(unsafe=True)
                async with aiohttp.ClientSession(cookie_jar=jar) as s:
                    async with s.get(base + "/", params={"k": chat.token}) as r:
                        self.assertEqual(r.status, 200)
                    async with s.get(base + "/api/state", headers={"Origin": "http://evil.test"}) as r:
                        self.assertEqual(r.status, 403)
                    other = tempfile.mkdtemp()
                    async with s.post(base + "/api/config", json={"folder": other, "effort": "low"}) as r:
                        body = await r.text()
                        state = await r.json()
                    self.assertEqual((state["folder"], state["effort"]), (other, "low"))
                    self.assertIn(_HOME, state["recent"])
                    self.assertNotIn(chat.cfg["api_key"], body)
            finally:
                await runner.cleanup()

        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
