"""Notices when the laptop is opened again after sleep, and regularly checks LeetCode for solved problems.

While the laptop sleeps nothing runs, so a long gap between two ticks of a 5-second loop means it slept. Windows
also wakes briefly by itself with the lid shut, so `on_wake` waits until someone is really there: the session is
unlocked and the keyboard, mouse or touchpad was just used.
"""
import ctypes
import socket
import threading
import time
from typing import Callable

TICK_SECONDS = 5
SLEPT_SECONDS = 60  # A gap this long between ticks means the laptop was asleep
SYNC_SECONDS = 180
PRESENT_IDLE_SECONDS = 15
SESSION_INFO_EX = 25  # WTSSessionInfoEx
CURRENT_SESSION = 0xFFFFFFFF


def _clock() -> float:
    """Seconds since boot, including time asleep; unlike the wall clock it never jumps when the time is corrected."""
    try:
        ticks = ctypes.windll.kernel32.GetTickCount64
    except AttributeError:  # Not Windows
        return time.monotonic()
    ticks.restype = ctypes.c_uint64
    return ticks() / 1000


class _LastInput(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint), ("time", ctypes.c_uint)]


def idle_seconds() -> float:
    """Seconds since the last keyboard, mouse or touchpad input."""
    info = _LastInput(ctypes.sizeof(_LastInput), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    ticks = ctypes.windll.kernel32.GetTickCount
    ticks.restype = ctypes.c_uint
    return ((ticks() - info.time) & 0xFFFFFFFF) / 1000


def session_unlocked() -> bool:
    """False while the Windows lock screen is up."""
    wts = ctypes.WinDLL("wtsapi32")
    buffer, size = ctypes.c_void_p(), ctypes.c_uint()
    query = wts.WTSQuerySessionInformationW
    query.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int,
                      ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint)]
    if not query(None, CURRENT_SESSION, SESSION_INFO_EX, ctypes.byref(buffer), ctypes.byref(size)):
        return True
    try:  # WTSINFOEXW: Level (padded to 8 bytes), SessionId, SessionState, SessionFlags (0 = locked, 1 = unlocked)
        return ctypes.c_int.from_address(buffer.value + 16).value != 0
    finally:
        wts.WTSFreeMemory.argtypes = [ctypes.c_void_p]
        wts.WTSFreeMemory(buffer)


def user_present() -> bool:
    try:
        return session_unlocked() and idle_seconds() < PRESENT_IDLE_SECONDS
    except (AttributeError, OSError):  # Not Windows
        return True


def wait_for_network(host: str = "leetcode.com", seconds: float = 30) -> bool:
    """Wi-Fi needs a few seconds after waking up."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            socket.create_connection((host, 443), timeout=3).close()
            return True
        except OSError:
            time.sleep(1)
    return False


class PracticeWatch:
    """Calls on_wake() when the user opens the laptop after sleep, and sync() every few minutes otherwise."""

    def __init__(self, on_wake: Callable[[], None], sync: Callable[[], None],
                 clock: Callable[[], float] = _clock, present: Callable[[], bool] = user_present):
        self.on_wake, self.sync = on_wake, sync
        self._clock, self._present = clock, present
        self._stop = threading.Event()
        self._last_tick = self._last_sync = clock()
        self._woke = False

    def start(self) -> None:
        self._last_tick = self._last_sync = self._clock()
        threading.Thread(target=self._loop, name="appu-practice-watch", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def expect_user(self) -> None:
        """Run on_wake the next time someone is at the laptop (e.g. after a restart made while they were away)."""
        self._woke = True

    def _loop(self) -> None:
        while not self._stop.wait(TICK_SECONDS):
            try:
                self.tick()
            except Exception as error:  # The watcher must never die silently
                print(f"[DSA] watcher error: {error}", flush=True)

    def tick(self) -> None:
        now = self._clock()
        if now - self._last_tick > SLEPT_SECONDS:
            print(f"[DSA] the laptop slept for {int(now - self._last_tick)} s", flush=True)
            self._woke = True
        self._last_tick = now
        if self._woke:
            if self._present():
                self._woke = False
                self._last_sync = now  # on_wake checks LeetCode itself
                self.on_wake()
        elif now - self._last_sync >= SYNC_SECONDS:
            self._last_sync = now
            try:
                self.sync()
            finally:  # A slow check must not look like sleep. If the laptop slept meanwhile, that still counts
                spent = self._clock() - now
                if spent <= 2 * SLEPT_SECONDS:
                    self._last_tick = now + spent
