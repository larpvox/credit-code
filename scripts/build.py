#!/usr/bin/env python3
"""Builds "Credit Code.app" on a Mac, checks it, and zips it into dist/ with its checksum.

    pip install -r requirements.txt -r requirements-build.txt
    python scripts/build.py
"""

import base64
import hashlib
import os
import platform
import plistlib
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from credit_code import APP_NAME, ICON_PNG, VERSION, make_icns  # noqa: E402

BUILD, DIST = ROOT / "build", ROOT / "dist"


def run(*cmd, **kw):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    if sys.platform != "darwin":
        sys.exit("The app is built on a Mac.")
    shutil.rmtree(BUILD, ignore_errors=True)
    shutil.rmtree(DIST, ignore_errors=True)
    BUILD.mkdir()
    png = BUILD / "icon.png"
    png.write_bytes(base64.b64decode(ICON_PNG))
    make_icns(png, BUILD / "AppIcon.icns")
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--distpath", DIST, "--workpath", BUILD,
        ROOT / "packaging" / "credit_code.spec")

    app = DIST / f"{APP_NAME}.app"
    info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    assert info["CFBundleShortVersionString"] == VERSION, info
    bundled = [p for p in app.rglob("_bundled") if p.parent.name == "claude_agent_sdk"]
    assert not bundled, f"Claude Code's binary got into the app: {bundled}"
    run("codesign", "--verify", "--deep", "--strict", app)

    # The built app itself, started with an empty home folder: no window, nothing sent anywhere.
    with tempfile.TemporaryDirectory() as home:
        env = dict(os.environ, HOME=home, CREDIT_CODE_PORT=str(free_port()))
        run(app / "Contents" / "MacOS" / APP_NAME, "--smoke-test", env=env, timeout=120)

    arch = platform.machine()
    zipped = DIST / f"Credit-Code-{VERSION}-macOS-{arch}.zip"
    run("ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", app, zipped)
    digest = hashlib.sha256(zipped.read_bytes()).hexdigest()
    zipped.with_name(zipped.name + ".sha256").write_text(f"{digest}  {zipped.name}\n")
    print(f"Built {zipped.name} ({zipped.stat().st_size / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
