import imaplib
import threading

import pytest

from backend.core import startup_routine
from backend.tools import email_tools


@pytest.fixture(autouse=True)
def fresh_startup():
    startup_routine._reset_for_tests()
    yield
    startup_routine._reset_for_tests()


def _ok_brief():
    return {
        "status": "success",
        "total_unread": 2,
        "emails": [
            {"from": "Bob <bob@example.com>", "subject": "Lunch?"},
            {"from": "alerts@bank.com", "subject": "Bill due"},
        ],
    }


def test_three_steps_in_order():
    spoken = []
    events = []

    def brief():
        events.append(("brief", list(spoken)))
        return _ok_brief()

    assert startup_routine.run_startup_routine(spoken.append, brief) is True

    assert spoken[0] == "Hello sir"
    assert spoken[1] == "I'm checking your Gmail"
    assert events == [("brief", ["Hello sir", "I'm checking your Gmail"])]  # Gmail checked only after both phrases
    assert len(spoken) == 3
    assert "2 unread emails" in spoken[2]
    assert "From Bob: Lunch?" in spoken[2]
    assert "From alerts@bank.com: Bill due" in spoken[2]


def test_no_unread_emails():
    spoken = []
    startup_routine.run_startup_routine(spoken.append, lambda: {"status": "success", "total_unread": 0, "emails": []})
    assert spoken[-1] == "You have no unread emails."


def test_runs_only_once_per_startup():
    spoken = []
    calls = []

    def brief():
        calls.append(1)
        return _ok_brief()

    assert startup_routine.run_startup_routine(spoken.append, brief) is True
    assert startup_routine.run_startup_routine(spoken.append, brief) is False
    threads = [startup_routine.start_in_background(spoken.append, brief) for _ in range(5)]
    for thread in threads:
        thread.join(5)

    assert len(calls) == 1
    assert spoken.count("Hello sir") == 1


def test_concurrent_triggers_run_once():
    spoken = []
    gate = threading.Barrier(8)

    def trigger():
        gate.wait()
        startup_routine.run_startup_routine(spoken.append, _ok_brief)

    threads = [threading.Thread(target=trigger) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert spoken.count("Hello sir") == 1


def test_gmail_exception_speaks_unreachable_without_crashing():
    spoken = []

    def broken():
        raise OSError("no internet")

    assert startup_routine.run_startup_routine(spoken.append, broken) is True
    assert spoken == ["Hello sir", "I'm checking your Gmail", startup_routine.UNREACHABLE]


def test_gmail_error_result_speaks_short_unreachable():
    spoken = []
    startup_routine.run_startup_routine(spoken.append, lambda: {"status": "error", "message": "long App Password advice..."})
    assert spoken[-1] == startup_routine.UNREACHABLE
    assert "Gmail" in spoken[-1] and len(spoken[-1]) < 80


def test_real_email_tool_auth_failure_is_handled(monkeypatch):
    """Uses the email agent's real brief_unread_emails; a bad App Password must not crash startup."""
    class FailingClient:
        def __enter__(self):
            raise imaplib.IMAP4.error("[AUTHENTICATIONFAILED] Invalid credentials")

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(email_tools, "GmailClient", FailingClient)
    spoken = []
    startup_routine.run_startup_routine(spoken.append)
    assert spoken == ["Hello sir", "I'm checking your Gmail", startup_routine.UNREACHABLE]


def test_speaker_failure_does_not_stop_routine():
    spoken = []

    def flaky(text):
        if text == "Hello sir":
            raise RuntimeError("audio device busy")
        spoken.append(text)

    startup_routine.run_startup_routine(flaky, _ok_brief)
    assert spoken[0] == "I'm checking your Gmail"
    assert len(spoken) == 2
