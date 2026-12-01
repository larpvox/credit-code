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
