# PyInstaller's recipe for "Credit Code.app". Run through scripts/build.py.
import os
import sys

from PyInstaller.utils.hooks import collect_submodules, copy_metadata

ROOT = os.path.dirname(SPECPATH)
sys.path.insert(0, ROOT)
from credit_code import APP_NAME, VERSION  # noqa: E402

a = Analysis(
    [os.path.join(ROOT, "credit_code.py")],
    pathex=[ROOT],
    datas=copy_metadata("claude-agent-sdk") + copy_metadata("mcp"),
    hiddenimports=collect_submodules("claude_agent_sdk")
    + collect_submodules("mcp", filter=lambda name: not name.startswith("mcp.cli")),
)


def ours_to_ship(entry):
    # The SDK's package carries a copy of Claude Code. It isn't ours to redistribute: the built app uses the one
    # installed on the Mac.
    return "claude_agent_sdk/_bundled" not in entry[0].replace(os.sep, "/")


a.binaries = [e for e in a.binaries if ours_to_ship(e)]
a.datas = [e for e in a.datas if ours_to_ship(e)]

pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=APP_NAME, console=False, upx=False)
files = COLLECT(exe, a.binaries, a.datas, name=APP_NAME, upx=False)
app = BUNDLE(
    files,
    name=f"{APP_NAME}.app",
    icon=os.path.join(ROOT, "build", "AppIcon.icns"),
    bundle_identifier="app.creditcode.local",
    version=VERSION,
    info_plist={
        "CFBundleDisplayName": APP_NAME,
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "NSHighResolutionCapable": True,
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    },
)
