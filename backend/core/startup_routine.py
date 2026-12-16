"""Greeting + unread-Gmail briefing spoken once each time Appu starts.

Steps, in order: say "Hello sir. I'm checking your Gmail" (one utterance, so Appu is talking for as short a time
as possible), then brief the unread inbox (via the email agent's brief_unread_emails tool) or say why Gmail could
not be reached. Without a usable Google App Password (school/work accounts often can't make one), the unread
inbox is read through the user's signed-in Chrome instead.
A process-level flag under a lock makes repeated triggers in the same process a no-op.
"""
import threading
from typing import Callable

GREETING = "Hello sir"
CHECKING = "I'm checking your Gmail"
UNREACHABLE = "Sorry sir, I couldn't reach your Gmail right now."
MAX_SPOKEN_EMAILS = 3
CHROME_WAIT_SECONDS = 75  # At boot Chrome opens after Appu, and the extension retries every 30 s

_lock = threading.Lock()
_has_run = False


def _default_brief() -> dict:
    from backend.tools.email_tools import app_password_looks_wrong, brief_unread_emails, unread_via_chrome
    if app_password_looks_wrong():  # No usable App Password (e.g. a school account): read Gmail through Chrome
        return unread_via_chrome(max_results=10, wait_seconds=CHROME_WAIT_SECONDS)
    return brief_unread_emails(max_results=10)


def summarize_brief(result: dict) -> str:
    """Turn a brief_unread_emails result into one short spoken sentence or two."""
    if not isinstance(result, dict) or result.get("status") != "success":
        return UNREACHABLE
    total = int(result.get("total_unread") or 0)
    if total == 0:
        return "You have no unread emails."
    lines = [f"You have {total} unread email{'s' if total != 1 else ''}."]
    for item in (result.get("emails") or [])[:MAX_SPOKEN_EMAILS]:
        sender = str(item.get("from") or "someone").split("<")[0].strip().strip('"') or "someone"
        subject = str(item.get("subject") or "no subject").strip()
        lines.append(f"From {sender}: {subject}.")
    return " ".join(lines)


def run_startup_routine(speak: Callable[[str], None], brief: Callable[[], dict] = _default_brief) -> bool:
    """Run the routine once per process. Returns False (doing nothing) if it already ran."""
    global _has_run
    with _lock:
        if _has_run:
            return False
        _has_run = True
    _safe_speak(speak, f"{GREETING}. {CHECKING}.")
    try:
        message = summarize_brief(brief())
    except Exception as error:  # No internet, bad App Password, anything: never crash startup
        print(f"[Startup] Gmail check failed: {error}")
        message = UNREACHABLE
    _safe_speak(speak, message)
    return True


def start_in_background(speak: Callable[[str], None], brief: Callable[[], dict] = _default_brief) -> threading.Thread:
    """Run the routine off the startup path so a slow Gmail login never delays the server."""
    thread = threading.Thread(target=run_startup_routine, args=(speak, brief), name="appu-startup-routine", daemon=True)
    thread.start()
    return thread


def _safe_speak(speak: Callable[[str], None], text: str) -> None:
    try:
        speak(text)
    except Exception as error:
        print(f"[Startup] could not speak {text!r}: {error}")


def _reset_for_tests() -> None:
    global _has_run
    with _lock:
        _has_run = False
