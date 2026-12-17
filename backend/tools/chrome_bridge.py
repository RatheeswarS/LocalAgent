"""Bridge to the user's own Chrome through Appu's Chrome extension (chrome_extension/).

Chrome no longer allows remote debugging of the everyday profile, so a small extension does the work
inside the user's real Chrome (with all their logins): it reads and clicks in the current tab, types,
controls videos and opens pages in the current window. It connects to Appu over a local WebSocket
(/extension/ws) and proves itself with a secret key written into the extension's config.js.

Tools call ChromeBridge.call(action, **params) from any thread; the reply comes back as a dict.
"""
import asyncio
import itertools
import json
import os
import secrets
import shutil
import subprocess
import threading
import time
from concurrent.futures import Future, TimeoutError as FutureTimeout
from pathlib import Path

from backend.core import json_store

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
EXTENSION_DIR = PROJECT_ROOT / "chrome_extension"

NOT_CONNECTED = ("Appu's Chrome extension isn't connected, so I can't work inside your Chrome. "
                 "Load the folder chrome_extension in chrome://extensions (Developer mode > Load unpacked), "
                 "with Appu running.")


def bridge_key() -> str:
    """The shared secret, created once and kept in database/ (git-ignored)."""
    path = json_store.DATA_DIR / "chrome_bridge_key.txt"
    try:
        key = path.read_text(encoding="utf-8").strip()
        if len(key) >= 32:
            return key
    except OSError:
        pass
    key = secrets.token_urlsafe(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(key, encoding="utf-8")
    return key


def write_extension_config(port: int = 8000) -> None:
    """Give the extension the key and the server address (chrome_extension/config.js is git-ignored)."""
    config = EXTENSION_DIR / "config.js"
    text = (f"// Written by Appu at start-up. Do not share: the key lets the extension talk to Appu.\n"
            f"self.APPU_CONFIG = {json.dumps({'url': f'ws://127.0.0.1:{port}/extension/ws', 'key': bridge_key()})};\n")
    try:
        if not config.exists() or config.read_text(encoding="utf-8") != text:
            config.write_text(text, encoding="utf-8")
    except OSError as error:
        print(f"[Chrome] could not write extension config: {error}")


def _version(text) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in str(text).split("."))
    except ValueError:
        return ()


def disk_version() -> str:
    try:
        return str(json.loads((EXTENSION_DIR / "manifest.json").read_text(encoding="utf-8")).get("version", ""))
    except (OSError, ValueError):
        return ""


_reload_sent: set[str] = set()


def needs_reload(running_version) -> bool:
    """True (once per outdated version) when the extension Chrome runs is older than the files on disk."""
    on_disk = disk_version()
    running = str(running_version or "")
    if not on_disk or not running or _version(running) >= _version(on_disk) or running in _reload_sent:
        return False
    _reload_sent.add(running)
    print(f"[Chrome] extension {running} is older than {on_disk} on disk: asking Chrome to reload it", flush=True)
    return True


def find_chrome() -> str | None:
    candidates = [shutil.which("chrome")] + [
        os.path.join(os.environ.get(root, ""), "Google", "Chrome", "Application", "chrome.exe")
        for root in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    return next((path for path in candidates if path and os.path.isfile(path)), None)


def ensure_connected(wait_seconds: float = 25) -> bool:
    """Make sure the extension is connected, starting Chrome in the background (no window) if it isn't running.
    The extension then connects by itself; Gmail can be read without any Chrome window on screen."""
    bridge = shared()
    if bridge.connected():
        return True
    import psutil
    running = any((proc.info.get("name") or "").lower() == "chrome.exe" for proc in psutil.process_iter(["name"]))
    if not running:
        chrome = find_chrome()
        if chrome:
            print("[Chrome] starting Chrome in the background for Appu", flush=True)
            subprocess.Popen([chrome, "--no-startup-window"], close_fds=True,
                             creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    deadline = time.time() + wait_seconds
    while not bridge.connected() and time.time() < deadline:
        time.sleep(0.5)
    return bridge.connected()


KEY_REJECTED = ("Appu's Chrome extension is running with an old key. Open chrome://extensions and click the "
                "reload button on Appu Bridge.")
_rejected = False


def note_rejected() -> None:
    """The extension connected with the wrong key (e.g. after the key was rotated): log it once, remember it."""
    global _rejected
    if not _rejected:
        print(f"[Chrome] extension turned away: {KEY_REJECTED}", flush=True)
    _rejected = True


def not_connected_reason() -> str:
    return KEY_REJECTED if _rejected else NOT_CONNECTED


class ChromeBridge:
    def __init__(self):
        self._socket = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pending: dict[int, Future] = {}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self.version = None

    # ----- called by the server's WebSocket endpoint (event loop thread) -----
    def attach(self, socket, loop, version: str | None = None) -> None:
        with self._lock:
            self._socket, self._loop, self.version = socket, loop, version
        global _rejected
        _rejected = False
        print(f"[Chrome] extension connected (version {version})")

    def detach(self, socket) -> None:
        with self._lock:
            if self._socket is not socket:
                return
            self._socket = None
            pending, self._pending = self._pending, {}
        for future in pending.values():
            if not future.done():
                future.set_result({"status": "error", "message": "Chrome extension disconnected."})
        print("[Chrome] extension disconnected")

    def deliver(self, message: dict) -> None:
        with self._lock:
            future = self._pending.pop(message.get("id"), None)
        if future and not future.done():
            result = message.get("result")
            future.set_result(result if isinstance(result, dict) else {"status": "error", "message": "Bad reply from the extension."})

    # ----- called by tools (any thread) -----
    def connected(self) -> bool:
        return self._socket is not None

    def call(self, action: str, timeout: float = 30, **params) -> dict:
        with self._lock:
            socket, loop = self._socket, self._loop
            if socket is None or loop is None:
                return {"status": "error", "message": not_connected_reason()}
            request_id = next(self._ids)
            future: Future = Future()
            self._pending[request_id] = future
        payload = json.dumps({"id": request_id, "action": action, "params": params})
        try:
            asyncio.run_coroutine_threadsafe(socket.send_text(payload), loop).result(timeout=5)
            return future.result(timeout=timeout)
        except (FutureTimeout, TimeoutError):
            return {"status": "error", "message": f"Chrome didn't answer '{action}' in time."}
        except Exception as error:
            return {"status": "error", "message": f"Chrome bridge error: {error}"}
        finally:
            with self._lock:
                self._pending.pop(request_id, None)


_bridge = ChromeBridge()


def shared() -> ChromeBridge:
    return _bridge
