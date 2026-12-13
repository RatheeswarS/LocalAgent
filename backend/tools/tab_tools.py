"""Instant control of the user's OWN browser (Chrome/Edge) and windows using keyboard shortcuts.

No AI and no automation driver: bring the browser to the front, press the shortcut, read the window title.
Every function returns {"status": ..., "message": ...} so it works as a tool or from the FastRouter.
"""
import ctypes
import os
import re
import time
from pathlib import Path

from backend.tools.screen_tools import BROWSER_PROCESSES, KEYS, _key, _send, _top_window_for, force_foreground, remote_input

user32 = ctypes.windll.user32 if os.name == "nt" else None
VK_EXTRA = {"plus": 0xBB, "minus": 0xBD, "f4": 0x73, "pause": 0x13}
BROWSER_SUFFIXES = (" - Google Chrome", " - Microsoft​ Edge", " - Microsoft Edge", " - Brave", " - Mozilla Firefox", " - Opera")
MAX_TABS = 40


def _vk(name: str) -> int:
    return VK_EXTRA.get(name) or KEYS[name]


def press(combo: str) -> None:
    """Press a key combo like 'ctrl+shift+t' (keys held in order, released in reverse)."""
    codes = [_vk(part) for part in combo.lower().split("+")]
    _send(*[_key(c) for c in codes])
    _send(*[_key(c, up=True) for c in reversed(codes)])


def _title(hwnd) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def tab_title(raw: str) -> str:
    for suffix in BROWSER_SUFFIXES:
        if raw.endswith(suffix):
            return raw[: -len(suffix)]
    return raw


def _browser_front() -> int | None:
    """Bring the user's top browser window to the front; return its handle (None if no browser is open)."""
    if not user32:
        return None
    hwnd = _top_window_for(BROWSER_PROCESSES)
    if not hwnd:
        return None
    if user32.GetForegroundWindow() != hwnd:
        force_foreground(hwnd)
        deadline = time.time() + 0.8
        while user32.GetForegroundWindow() != hwnd and time.time() < deadline:
            time.sleep(0.03)
        time.sleep(0.15)  # Let the browser take keyboard focus before shortcuts arrive
    return hwnd


def _wait_title_change(hwnd, old: str, timeout: float = 0.6) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        current = _title(hwnd)
        if current != old:
            return current
        time.sleep(0.02)
    return _title(hwnd)


def _no_browser() -> dict:
    return {"status": "error", "message": "No Chrome or Edge window is open."}


def _ok(message: str, **extra) -> dict:
    return {"status": "success", "message": message, **extra}


# ---------------------------------------------------------------- tab actions

def browser_shortcut(action: str) -> dict:
    """Run one browser action on the user's own browser: new_tab, close_tab, reopen_tab, next_tab, previous_tab,
    first_tab, last_tab, back, forward, reload, hard_reload, new_window, incognito, zoom_in, zoom_out, zoom_reset,
    fullscreen, scroll_down, scroll_up, top, bottom, bookmark, history, downloads, find, address_bar, close_window."""
    combos = {
        "new_tab": "ctrl+t", "close_tab": "ctrl+w", "reopen_tab": "ctrl+shift+t", "next_tab": "ctrl+tab",
        "previous_tab": "ctrl+shift+tab", "first_tab": "ctrl+1", "last_tab": "ctrl+9", "back": "alt+left",
        "forward": "alt+right", "reload": "f5", "hard_reload": "ctrl+shift+r", "new_window": "ctrl+n",
        "incognito": "ctrl+shift+n", "zoom_in": "ctrl+plus", "zoom_out": "ctrl+minus", "zoom_reset": "ctrl+0",
        "fullscreen": "f11", "scroll_down": "pagedown", "scroll_up": "pageup", "top": "home", "bottom": "end",
        "bookmark": "ctrl+d", "history": "ctrl+h", "downloads": "ctrl+j", "find": "ctrl+f", "address_bar": "ctrl+l",
        "close_window": "ctrl+shift+w",
    }
    combo = combos.get(action)
    if not combo:
        return {"status": "error", "message": f"Unknown browser action '{action}'."}
    hwnd = _browser_front()
    if not hwnd:
        return _no_browser()
    before = _title(hwnd)
    press(combo)
    if action in {"close_tab", "next_tab", "previous_tab", "first_tab", "last_tab", "reopen_tab", "back", "forward"}:
        after = _wait_title_change(hwnd, before)
        return _ok(f"Done. Now on {tab_title(after)}." if after and after != before else "Done.",
                   closed=tab_title(before) if action == "close_tab" else None, current=tab_title(after))
    return _ok("Done.")


def go_to_tab_number(number: int) -> dict:
    """Jump to tab 1-8 (9 or more means the last tab)."""
    hwnd = _browser_front()
    if not hwnd:
        return _no_browser()
    before = _title(hwnd)
    press(f"ctrl+{min(max(int(number), 1), 9)}")
    return _ok(f"Now on {tab_title(_wait_title_change(hwnd, before))}.")


def _cycle_tabs(hwnd, stop=None) -> list[str]:
    """Visit tabs with Ctrl+Tab until we're back at the start. stop(title) -> True ends early on that tab."""
    start = _title(hwnd)
    titles = [start]
    if stop and stop(start):
        return titles
    current = start
    for step in range(MAX_TABS):
        press("ctrl+tab")
        current = _wait_title_change(hwnd, current, timeout=0.5)
        if current == start and step == 0:  # Key may have arrived before focus: retry once
            force_foreground(hwnd)
            time.sleep(0.2)
            press("ctrl+tab")
            current = _wait_title_change(hwnd, current, timeout=0.5)
        if current == start:  # Full circle (or a single tab)
            break
        titles.append(current)
        if stop and stop(current):
            break
    return titles


def _matches(title: str, name: str) -> bool:
    wanted = name.lower().replace(" ", "")
    return wanted in tab_title(title).lower().replace(" ", "") or wanted in title.lower().replace(" ", "")


def switch_to_tab(name: str) -> dict:
    """Switch to the open tab whose title contains `name` (e.g. 'youtube', 'whatsapp')."""
    hwnd = _browser_front()
    if not hwnd:
        return _no_browser()
    titles = _cycle_tabs(hwnd, stop=lambda t: _matches(t, name))
    if _matches(titles[-1], name):
        return _ok(f"Switched to {tab_title(titles[-1])}.", found=True)
    return {"status": "error", "found": False, "message": f"No open tab matches '{name}'."}


def close_tab_named(name: str) -> dict:
    """Close the open tab(s) whose title contains `name`; other tabs stay open."""
    hwnd = _browser_front()
    if not hwnd:
        return _no_browser()
    closed = []
    for _ in range(10):  # Several matching tabs: close them one by one
        titles = _cycle_tabs(hwnd, stop=lambda t: _matches(t, name))
        if not _matches(titles[-1], name):
            break
        closed.append(tab_title(titles[-1]))
        before = _title(hwnd)
        press("ctrl+w")
        _wait_title_change(hwnd, before)
        if not _top_window_for(BROWSER_PROCESSES) == hwnd:  # That was the last tab: window closed
            break
    if not closed:
        return {"status": "error", "message": f"No open tab matches '{name}'."}
    label = closed[0] if len(closed) == 1 else f"{len(closed)} {name} tabs"
    return _ok(f"Closed {label}.", closed=closed)


BLOCKED_SCHEMES = re.compile(r"^\s*(?:javascript|data|vbscript|file|blob)\s*:", re.IGNORECASE)
MAX_ADDRESS = 500


def clean_address(address: str) -> str | None:
    """Text safe to type into the address bar: one line, short, no script/file schemes. None if not allowed."""
    text = re.sub(r"\s+", " ", (address or "")).strip().strip("\"'")
    if not text or len(text) > MAX_ADDRESS or BLOCKED_SCHEMES.match(text):
        return None
    return text


def type_in_address_bar(address: str, new_tab: bool = False) -> dict:
    """Type a web address (or search words) into the user's own browser address bar and press Enter.
    Uses the current tab unless new_tab=True. javascript:/data:/file: addresses are refused."""
    text = clean_address(address)
    if not text:
        return {"status": "error", "message": "That address can't be typed (empty, too long, or a blocked script/file link)."}
    hwnd = _browser_front()
    if not hwnd:
        return _no_browser()
    before = _title(hwnd)
    press("ctrl+t" if new_tab else "ctrl+l")
    time.sleep(0.15)  # Let the address bar take focus and select its text
    if not new_tab:
        press("ctrl+a")
    remote_input("type", text=text)
    press("enter")
    after = _wait_title_change(hwnd, before, timeout=1.5)
    return _ok(f"Going to {text}.", address=text, current=tab_title(after))


def list_tabs() -> dict:
    """Titles of every tab in the front browser window (visits each tab briefly)."""
    hwnd = _browser_front()
    if not hwnd:
        return _no_browser()
    titles = [tab_title(t) for t in _cycle_tabs(hwnd)]
    return _ok(f"{len(titles)} tab{'s' if len(titles) != 1 else ''} open: " + "; ".join(titles), tabs=titles)


def current_tab() -> dict:
    """Title of the tab showing in the front browser window."""
    if not user32:
        return _no_browser()
    hwnd = _top_window_for(BROWSER_PROCESSES)
    if not hwnd:
        return _no_browser()
    return _ok(f"You're on {tab_title(_title(hwnd))}.", tab=tab_title(_title(hwnd)))


# ---------------------------------------------------------------- windows & folders

def window_action(action: str) -> dict:
    """Window control: show_desktop, switch_window, minimize, maximize, restore, task_view, snap_left, snap_right."""
    combos = {"show_desktop": "win+d", "switch_window": "alt+tab", "task_view": "win+tab",
              "minimize": "win+down", "maximize": "win+up", "snap_left": "win+left", "snap_right": "win+right"}
    if not user32:
        return {"status": "error", "message": "Window control only works on Windows."}
    if action == "restore":
        action = "show_desktop"  # Win+D again brings everything back
    combo = combos.get(action)
    if not combo:
        return {"status": "error", "message": f"Unknown window action '{action}'."}
    press(combo)
    return _ok("Done.")


def known_folder(name: str) -> Path | None:
    home = Path.home()
    folders = {"downloads": "Downloads", "documents": "Documents", "desktop": "Desktop", "pictures": "Pictures",
               "music": "Music", "videos": "Videos", "home": ""}
    key = name.lower().strip().removesuffix(" folder").strip()
    key = {"download": "downloads", "document": "documents", "photos": "pictures", "picture": "pictures",
           "video": "videos", "my files": "home"}.get(key, key)
    if key not in folders:
        return None
    for base in (home / "OneDrive", home):
        path = base / folders[key] if folders[key] else home
        if path.exists():
            return path
    return None


def open_folder(name: str) -> dict:
    """Open a standard folder (downloads, documents, desktop, pictures, music, videos) in File Explorer."""
    path = known_folder(name)
    if not path:
        return {"status": "error", "message": f"Unknown folder '{name}'."}
    os.startfile(str(path))
    return _ok(f"Opening {path.name or 'your home folder'}.")


# ---------------------------------------------------------------- switch to an app window

# Spoken name -> process names. Speech often mishears "VS Code" ("bs code", "ps code", "v s code").
WINDOW_ALIASES = {
    "vs code": ["code.exe"], "vscode": ["code.exe"], "visual studio code": ["code.exe"], "code": ["code.exe"],
    "bs code": ["code.exe"], "ps code": ["code.exe"], "vs court": ["code.exe"], "v s code": ["code.exe"],
    "chrome": ["chrome.exe"], "google chrome": ["chrome.exe"], "browser": ["chrome.exe", "msedge.exe"],
    "edge": ["msedge.exe"], "file explorer": ["explorer.exe"], "explorer": ["explorer.exe"], "files": ["explorer.exe"],
    "notepad": ["notepad.exe"], "spotify": ["spotify.exe"], "whatsapp": ["whatsapp.exe", "whatsapp.root.exe"],
    "telegram": ["telegram.exe"], "discord": ["discord.exe"], "terminal": ["windowsterminal.exe"],
    "powershell": ["powershell.exe", "windowsterminal.exe"], "command prompt": ["cmd.exe", "windowsterminal.exe"],
    "word": ["winword.exe"], "excel": ["excel.exe"], "powerpoint": ["powerpnt.exe"], "outlook": ["outlook.exe", "olk.exe"],
    "teams": ["ms-teams.exe", "teams.exe"], "zoom": ["zoom.exe"], "camera": ["windowscamera.exe", "applicationframehost.exe"],
    "calculator": ["calculatorapp.exe", "applicationframehost.exe"], "settings": ["systemsettings.exe", "applicationframehost.exe"],
    "paint": ["mspaint.exe"], "claude": ["claude.exe"], "steam": ["steam.exe"], "vlc": ["vlc.exe"],
}


def _visible_windows() -> list[tuple[int, str, str]]:
    """(hwnd, title, process name) for every visible, titled top-level window, front-most first."""
    import psutil
    from ctypes import wintypes

    from backend.tools.screen_tools import _window_pid

    names: dict[int, str] = {}
    found: list[tuple[int, str, str]] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd):
            pid = _window_pid(hwnd)
            if pid not in names:
                try:
                    names[pid] = psutil.Process(pid).name().lower()
                except psutil.Error:
                    names[pid] = ""
            title = _title(hwnd)
            if title not in {"Program Manager", "Windows Input Experience"} and names[pid] != "textinputhost.exe":
                found.append((int(hwnd), title, names[pid]))
        return True

    user32.EnumWindows(visit, 0)
    return found


def find_window(name: str) -> tuple[int, str] | None:
    """Best open window for a spoken app name or part of a window title."""
    wanted = re.sub(r"\s+", " ", (name or "").lower().strip())
    wanted = re.sub(r"^(?:(?:the|my|existing|already|open|opened|running|current)\s+)+", "", wanted)
    wanted = re.sub(r"(?:\s+(?:window|windows|app|application|editor|again))+$", "", wanted).strip()
    if not wanted:
        return None
    windows = _visible_windows()
    processes = WINDOW_ALIASES.get(wanted) or WINDOW_ALIASES.get(wanted.replace(" ", ""))
    if processes:
        for hwnd, title, process in windows:
            if process in processes and (process != "applicationframehost.exe" or wanted in title.lower()):
                return hwnd, title
    compact = wanted.replace(" ", "")
    for hwnd, title, process in windows:  # Part of the title, e.g. "appu.log" or "LocalAgent"
        if compact in title.lower().replace(" ", "") or compact == process.removesuffix(".exe"):
            return hwnd, title
    return None


def switch_to_window(name: str) -> dict:
    """Bring an already-open app window to the front (e.g. 'vs code', 'whatsapp', 'file explorer', or part of a
    window title). Never starts a new app."""
    if not user32:
        return {"status": "error", "message": "Window switching only works on Windows."}
    found = find_window(name)
    if not found:
        return {"status": "error", "result": "no_window", "message": f"I don't see a {name} window open."}
    hwnd, title = found
    force_foreground(hwnd)
    return _ok(f"Switched to {title}.", title=title)
