import imaplib
import threading

import pytest

from backend.core import startup_routine
from backend.tools import chrome_bridge, email_tools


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


GREETING_LINE = "Hello sir. I'm checking your Gmail."


@pytest.fixture(autouse=True)
def app_password_env(monkeypatch):
    monkeypatch.setenv("GMAIL_ADDRESS", "someone@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd efgh ijkl mnop")


def test_greeting_then_briefing_in_order():
    spoken = []
    events = []

    def brief():
        events.append(("brief", list(spoken)))
        return _ok_brief()

    assert startup_routine.run_startup_routine(spoken.append, brief) is True

    assert spoken[0] == GREETING_LINE  # One utterance, so Appu is deaf to commands for as short a time as possible
    assert events == [("brief", [GREETING_LINE])]  # Gmail checked only after the greeting
    assert len(spoken) == 2
    assert "2 unread emails" in spoken[1]
    assert "From Bob: Lunch?" in spoken[1]
    assert "From alerts@bank.com: Bill due" in spoken[1]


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
    assert spoken.count(GREETING_LINE) == 1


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
    assert spoken.count(GREETING_LINE) == 1


def test_gmail_exception_speaks_unreachable_without_crashing():
    spoken = []

    def broken():
        raise OSError("no internet")

    assert startup_routine.run_startup_routine(spoken.append, broken) is True
    assert spoken == [GREETING_LINE, startup_routine.UNREACHABLE]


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
    assert spoken == [GREETING_LINE, startup_routine.UNREACHABLE]


def test_speaker_failure_does_not_stop_routine():
    spoken = []

    def flaky(text):
        if text == GREETING_LINE:
            raise RuntimeError("audio device busy")
        spoken.append(text)

    startup_routine.run_startup_routine(flaky, _ok_brief)
    assert len(spoken) == 1 and "2 unread emails" in spoken[0]


FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed version="0.3" xmlns="http://purl.org/atom/ns#">
<title>Gmail - Inbox for 24z226@psgitech.ac.in</title>
<fullcount>7</fullcount>
<entry><title>Exam timetable</title><summary>The revised   timetable is attached</summary>
<link rel="alternate" href="https://mail.google.com/mail?account_id=x&amp;message_id=abc" type="text/html"/>
<issued>2026-12-16T03:00:00Z</issued><id>tag:gmail.google.com,2004:1851</id>
<author><name>COE Office</name><email>coe@psgitech.ac.in</email></author></entry>
<entry><title></title><summary></summary><issued>2026-12-15T03:00:00Z</issued><id>tag:gmail.google.com,2004:1850</id>
<author><email>noreply@example.com</email></author></entry>
</feed>"""


class FakeBridge:
    """Chrome signed in to a personal account in slot 0 and the college account in slot 1."""

    def __init__(self, connected=True):
        self.calls = []
        self._connected = connected

    def connected(self):
        return self._connected

    def call(self, action, timeout=30, **params):
        self.calls.append((action, params))
        slot = params["account_index"]
        if slot == 0:
            return {"status": "success", "xml": FEED.replace("24z226@psgitech.ac.in", "me@gmail.com")}
        if slot == 1:
            return {"status": "success", "xml": FEED}
        return {"status": "error", "message": "Not signed in to Gmail in Chrome (for that account)."}


def test_parse_gmail_feed():
    feed = email_tools.parse_gmail_feed(FEED)
    assert feed["account"] == "24z226@psgitech.ac.in"
    assert feed["total_unread"] == 7
    assert feed["emails"][0]["from"] == "COE Office <coe@psgitech.ac.in>"
    assert feed["emails"][0]["subject"] == "Exam timetable"
    assert feed["emails"][0]["snippet"] == "The revised timetable is attached"
    assert feed["emails"][1]["subject"] == "(no subject)"


def test_parse_gmail_feed_rejects_entities():
    with pytest.raises(RuntimeError):
        email_tools.parse_gmail_feed('<!DOCTYPE x [<!ENTITY a "aaaa">]><feed>&a;</feed>')


@pytest.fixture
def school_account(monkeypatch):
    """App Passwords turned off: only the normal password is saved."""
    monkeypatch.setenv("GMAIL_ADDRESS", "24z226@psgitech.ac.in")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "MyPass@123")

    class MustNotConnect:
        def __enter__(self):
            raise AssertionError("tried an IMAP login with a password Gmail will reject")

    monkeypatch.setattr(email_tools, "GmailClient", MustNotConnect)


def test_no_app_password_reads_gmail_through_chrome(monkeypatch, school_account):
    bridge = FakeBridge()
    monkeypatch.setattr(chrome_bridge, "shared", lambda: bridge)
    result = email_tools.brief_unread_emails(max_results=10)
    assert result["status"] == "success" and result["source"] == "chrome"
    assert result["account"] == "24z226@psgitech.ac.in"  # Skipped the personal account in slot 0
    assert [params["account_index"] for _, params in bridge.calls] == [0, 1]
    spoken = []
    startup_routine.run_startup_routine(spoken.append)
    assert "7 unread emails" in spoken[-1] and "From COE Office: Exam timetable." in spoken[-1]


def test_chrome_not_signed_in_to_that_account(monkeypatch, school_account):
    monkeypatch.setenv("GMAIL_ADDRESS", "other@psgitech.ac.in")
    monkeypatch.setattr(chrome_bridge, "shared", lambda: FakeBridge())
    result = email_tools.list_unread_emails()
    assert result["status"] == "error" and "other@psgitech.ac.in" in result["message"]


def test_chrome_not_connected_speaks_unreachable(monkeypatch, school_account):
    monkeypatch.setattr(chrome_bridge, "shared", lambda: FakeBridge(connected=False))
    monkeypatch.setattr(startup_routine, "CHROME_WAIT_SECONDS", 0)
    spoken = []
    startup_routine.run_startup_routine(spoken.append)
    assert spoken == [GREETING_LINE, startup_routine.UNREACHABLE]
