import ctypes
import io
import threading
import time
from ctypes import wintypes

import psutil

BROWSER_PROCESSES = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe"}
_capture_lock = threading.Lock()

try:  # Capture/raise windows at real resolution on high-DPI laptops
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass


# ---------------------------------------------------------------- screen capture

def capture_jpeg(max_width: int = 1280, quality: int = 60, show_cursor: bool = True) -> bytes:
    """Grab the whole laptop screen as a compressed JPEG (~15-60 KB)."""
    import mss
    from PIL import Image

    with _capture_lock:
        factory = getattr(mss, "MSS", None) or mss.mss
        with factory() as grabber:
            shot = grabber.grab(grabber.monitors[0])
    image = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    if show_cursor:  # Screen grabs don't include the mouse pointer; draw it so remote control is usable
        from PIL import ImageDraw

        cx, cy = cursor_position()
        px, py = cx * image.width, cy * image.height
        draw = ImageDraw.Draw(image)
        r = max(8, image.width // 160)
        draw.polygon([(px, py), (px, py + 3 * r), (px + 0.8 * r, py + 2.2 * r), (px + 2.1 * r, py + 2.2 * r)],
                     fill=(255, 255, 255), outline=(0, 0, 0))
        draw.ellipse([px - 2 * r, py - 2 * r, px + 2 * r, py + 2 * r], outline=(62, 224, 255), width=2)
    width = max(320, min(int(max_width), 2560))
    if image.width > width:
        image = image.resize((width, round(image.height * width / image.width)), Image.BILINEAR)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=max(20, min(int(quality), 90)), optimize=False)
    return buffer.getvalue()


# ---------------------------------------------------------------- foreground windows

user32 = ctypes.windll.user32
SW_RESTORE, SW_SHOW = 9, 5
VK_MENU, KEYEVENTF_KEYUP = 0x12, 0x0002


def _window_pid(hwnd) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _top_window_for(process_names: set[str]):
    """First (top-most in z-order) visible, titled window owned by one of these processes."""
    names: dict[int, str] = {}
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or not user32.GetWindowTextLengthW(hwnd):
            return True
        pid = _window_pid(hwnd)
        if pid not in names:
            try:
                names[pid] = psutil.Process(pid).name().lower()
            except psutil.Error:
                names[pid] = ""
        if names[pid] in process_names:
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(visit, 0)
    return found[0] if found else None


def force_foreground(hwnd) -> bool:
    """Bring a window to the front even from a background process (Alt-key trick + thread attach)."""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    else:
        user32.ShowWindow(hwnd, SW_SHOW)
    # Windows only lets the process that received the last input change focus; a synthetic Alt press counts.
    user32.keybd_event(VK_MENU, 0, 0, 0)
    user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
    foreground = user32.GetForegroundWindow()
    current_thread = ctypes.windll.kernel32.GetCurrentThreadId()
    fg_thread = user32.GetWindowThreadProcessId(foreground, None)
    attached = fg_thread and fg_thread != current_thread and user32.AttachThreadInput(current_thread, fg_thread, True)
    try:
        user32.BringWindowToTop(hwnd)
        ok = bool(user32.SetForegroundWindow(hwnd))
    finally:
        if attached:
            user32.AttachThreadInput(current_thread, fg_thread, False)
    return ok


def bring_browser_to_front(wait_seconds: float = 4.0) -> bool:
    """After opening a URL, wait for the browser to show it and pull that window in front of everything."""
    deadline = time.time() + wait_seconds
    time.sleep(0.4)  # Give the browser a moment to activate the new tab
    while time.time() < deadline:
        hwnd = _top_window_for(BROWSER_PROCESSES)
        if hwnd:
            return force_foreground(hwnd)
        time.sleep(0.25)
    return False


# ---------------------------------------------------------------- remote control

class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSE_FLAGS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
MOUSEEVENTF_WHEEL = 0x0800
KEYEVENTF_UNICODE = 0x0004
KEYS = {
    "enter": 0x0D, "backspace": 0x08, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20, "delete": 0x2E,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "win": 0x5B, "ctrl": 0x11, "alt": 0x12, "shift": 0x10, "f5": 0x74, "f11": 0x7A,
    **{chr(c): c - 32 for c in range(ord("a"), ord("z") + 1)}, **{str(d): 0x30 + d for d in range(10)},
}


def _send(*inputs: _INPUT) -> None:
    array = (_INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), array, ctypes.sizeof(_INPUT))


def _mouse(flags: int, data: int = 0) -> _INPUT:
    return _INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=_MOUSEINPUT(0, 0, data, flags, 0, 0)))


def _key(vk: int = 0, up: bool = False, unit: int | None = None) -> _INPUT:
    if unit is not None:  # One UTF-16 code unit typed as Unicode (works for any language/emoji)
        flags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0)
        return _INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=_KEYBDINPUT(0, unit, flags, 0, 0)))
    return _INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=_KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP if up else 0, 0, 0)))


def _screen_rect() -> tuple[int, int, int, int]:
    SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79
    metric = user32.GetSystemMetrics
    return metric(SM_XVIRTUALSCREEN), metric(SM_YVIRTUALSCREEN), metric(SM_CXVIRTUALSCREEN), metric(SM_CYVIRTUALSCREEN)


def cursor_position() -> tuple[float, float]:
    """Cursor position as fractions (0-1) of the whole virtual screen."""
    point = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    left, top, width, height = _screen_rect()
    return (point.x - left) / max(width, 1), (point.y - top) / max(height, 1)


def remote_input(action: str, x: float | None = None, y: float | None = None, button: str = "left",
                 text: str = "", key: str = "", amount: int = 0) -> dict:
    """Perform one remote-control action. x/y are fractions (0-1) of the screen as seen on the phone."""
    if x is not None and y is not None:
        left, top, width, height = _screen_rect()
        px = left + round(max(0.0, min(float(x), 1.0)) * (width - 1))
        py = top + round(max(0.0, min(float(y), 1.0)) * (height - 1))
        user32.SetCursorPos(px, py)

    if action in {"click", "double", "move"}:
        if action != "move":
            down, up = MOUSE_FLAGS.get(button, MOUSE_FLAGS["left"])
            for _ in range(2 if action == "double" else 1):
                _send(_mouse(down), _mouse(up))
                time.sleep(0.05)
    elif action == "scroll":
        _send(_mouse(MOUSEEVENTF_WHEEL, ctypes.c_uint32(int(amount) * 120).value))
    elif action == "type":
        if not text or len(text) > 2000:
            return {"status": "error", "message": "Text must be 1-2000 characters."}
        for char in text:
            if char == "\n":
                _send(_key(KEYS["enter"]), _key(KEYS["enter"], up=True))
                continue
            encoded = char.encode("utf-16-le")
            units = [int.from_bytes(encoded[i:i + 2], "little") for i in range(0, len(encoded), 2)]
            _send(*[_key(unit=u) for u in units], *[_key(unit=u, up=True) for u in units])
    elif action == "key":
        parts = [p.strip().lower() for p in (key or "").split("+") if p.strip()]
        codes = [KEYS.get(p) for p in parts]
        if not codes or None in codes:
            return {"status": "error", "message": f"Unknown key combo '{key}'."}
        _send(*[_key(c) for c in codes])
        _send(*[_key(c, up=True) for c in reversed(codes)])
    else:
        return {"status": "error", "message": f"Unknown action '{action}'."}
    return {"status": "success"}
