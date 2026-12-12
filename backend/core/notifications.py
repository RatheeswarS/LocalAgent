import itertools
import os
import subprocess
import threading
from collections import deque
from datetime import datetime

# Shows a native Windows toast. Title/body arrive via environment variables, never by
# string concatenation, so notification text can't inject PowerShell code.
_TOAST_SCRIPT = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml('<toast><visual><binding template="ToastGeneric"><text></text><text></text></binding></visual></toast>')
$texts = $xml.GetElementsByTagName('text')
$texts.Item(0).AppendChild($xml.CreateTextNode($env:APPU_TOAST_TITLE)) | Out-Null
$texts.Item(1).AppendChild($xml.CreateTextNode($env:APPU_TOAST_BODY)) | Out-Null
$appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""


def show_windows_toast(title: str, body: str) -> bool:
    """Fire-and-forget Windows desktop notification. Returns False if it couldn't launch."""
    if os.name != "nt":
        return False
    env = dict(os.environ, APPU_TOAST_TITLE=title[:120], APPU_TOAST_BODY=body[:400])
    try:
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _TOAST_SCRIPT],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return True
    except OSError:
        return False


class NotificationHub:
    """Thread-safe feed of proactive alerts that the phone/laptop UI polls for."""

    def __init__(self, max_items: int = 100, desktop_toasts: bool = True):
        self._items: deque[dict] = deque(maxlen=max_items)
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self.desktop_toasts = desktop_toasts
        self._subscribers: list = []

    def subscribe(self, callback) -> None:
        """Call `callback(item)` for every new notification (e.g. to speak it aloud)."""
        self._subscribers.append(callback)

    def push(self, title: str, message: str, level: str = "info", speak: bool = True, action: str | None = None) -> dict:
        """Record an alert, show a desktop toast, and make it available to the UI."""
        with self._lock:
            item = {
                "id": next(self._ids),
                "title": title,
                "message": message,
                "level": level,  # info | warning | reminder
                "speak": speak,
                "action": action,  # e.g. "open_screen" tells the phone UI to switch views
                "time": datetime.now().strftime("%H:%M"),
            }
            self._items.append(item)
        if self.desktop_toasts:
            show_windows_toast(title, message)
        print(f"[Notify:{level}] {title} - {message}")
        for callback in list(self._subscribers):
            try:
                callback(item)
            except Exception as error:
                print(f"[Notify] subscriber failed: {error}")
        return item

    def since(self, after_id: int = 0) -> list[dict]:
        with self._lock:
            return [item for item in self._items if item["id"] > after_id]

    def latest_id(self) -> int:
        with self._lock:
            return self._items[-1]["id"] if self._items else 0


if __name__ == "__main__":
    hub = NotificationHub()
    hub.push("Appu test", "If you can see this toast, notifications work.")
