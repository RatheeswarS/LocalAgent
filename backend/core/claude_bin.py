"""Finds the real Claude Code executable, and survives Claude Code updating itself.

`shutil.which("claude")` finds npm's `claude.cmd` shim, which runs node_modules/@anthropic-ai/claude-code/bin/claude.exe
through cmd.exe. While Claude Code updates itself that exe is briefly missing, and the shim fails with
"'...claude.exe' is not recognized as an internal or external command". So: prefer the exe itself, look it up again
on every call (an update can move it), and wait a little for an update to finish instead of failing at once.
"""
import os
import shutil
import time
from pathlib import Path

NPM_EXE = Path("node_modules") / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
MISSING_MARKERS = ("is not recognized as an internal or external command", "cannot find the path specified",
                   "the system cannot find the file")
UPDATE_WAIT_SECONDS = 30


def _candidates() -> list[Path]:
    found: list[Path] = []
    override = os.getenv("APPU_CLAUDE_PATH", "").strip().strip('"')
    if override:
        found.append(Path(override))
    shim = shutil.which("claude")
    if shim:
        shim_path = Path(shim)
        if shim_path.suffix.lower() in {".cmd", ".bat", ".ps1", ""}:
            found.append(shim_path.parent / NPM_EXE)  # The exe the npm shim would start, without cmd.exe
        found.append(shim_path)
    appdata = os.getenv("APPDATA")
    if appdata:
        found.append(Path(appdata) / "npm" / NPM_EXE)
    found.append(Path.home() / ".local" / "bin" / "claude.exe")  # Claude Code's native installer
    return found


def find_claude() -> str | None:
    """Path of the Claude Code CLI, the real .exe when possible; None if it isn't installed (or is mid-update)."""
    for path in _candidates():
        if path.is_file():
            return str(path)
    return None


def wait_for_claude(seconds: float = UPDATE_WAIT_SECONDS, sleep=time.sleep) -> str | None:
    """find_claude(), waiting up to `seconds` for a Claude Code update that removed the exe to finish."""
    deadline = time.monotonic() + seconds
    while True:
        path = find_claude()
        if path or time.monotonic() >= deadline:
            return path
        sleep(2)


def looks_missing(output: str) -> bool:
    """True if the CLI's output says Windows couldn't find the executable (typically: mid-update)."""
    text = (output or "").lower()
    return any(marker in text for marker in MISSING_MARKERS)
