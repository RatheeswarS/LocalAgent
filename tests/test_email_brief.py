from email.message import EmailMessage

import pytest

from backend.tools import email_tools


@pytest.fixture(autouse=True)
def app_password(monkeypatch):
    """A valid-looking App Password, so these tests use IMAP (not the Chrome fallback) whatever .env holds."""
    monkeypatch.setenv("GMAIL_ADDRESS", "me@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcdefghijklmnop")


def _message(sender: str, subject: str, body: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = sender
    msg["Subject"] = subject
    msg["Date"] = "Mon, 14 Dec 2026 09:30:00 +0000"
    msg.set_content(body)
    return msg


class FakeClient:
    messages = {}
    fetched = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def search(self, criteria, limit):
        assert criteria == ["UNSEEN"]
        return sorted(self.messages, reverse=True)[:limit]

    def fetch(self, uid, headers_only):
        FakeClient.fetched.append((uid, headers_only))
        return self.messages[uid]


def test_brief_unread_emails_reads_all_with_snippets(monkeypatch):
    FakeClient.messages = {
        b"1": _message("Bob <bob@example.com>", "Lunch?", "Are you free   tomorrow\n\nat noon?"),
        b"2": _message("Bank <alerts@bank.com>", "Bill due", "x" * 1000),
        b"3": _message("News <n@news.com>", "Weekly digest", "Top stories"),
    }
    FakeClient.fetched = []
    monkeypatch.setattr(email_tools, "GmailClient", FakeClient)
    monkeypatch.setenv("GMAIL_ADDRESS", "me@gmail.com")

    result = email_tools.brief_unread_emails(max_results=2)

    assert result["status"] == "success"
    assert result["account"] == "me@gmail.com"
    assert result["total_unread"] == 3
    assert result["count"] == 2
    assert result["more_not_shown"] == 1
    assert [e["id"] for e in result["emails"]] == ["3", "2"]
    assert result["emails"][1]["snippet"].endswith("...")
    assert len(result["emails"][1]["snippet"]) <= email_tools.BRIEF_SNIPPET_CHARS + 3
    assert all(not headers_only for _, headers_only in FakeClient.fetched)
    assert "untrusted" in result["note"]


def test_brief_unread_emails_collapses_whitespace(monkeypatch):
    FakeClient.messages = {b"7": _message("Bob <bob@example.com>", "Lunch?", "Are you free   tomorrow\n\nat noon?")}
    monkeypatch.setattr(email_tools, "GmailClient", FakeClient)

    result = email_tools.brief_unread_emails()

    assert result["emails"][0]["snippet"] == "Are you free tomorrow at noon?"
    assert result["emails"][0]["from"] == "Bob <bob@example.com>"


def test_brief_unread_emails_reports_missing_setup(monkeypatch):
    monkeypatch.setenv("GMAIL_ADDRESS", "")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "")

    result = email_tools.brief_unread_emails()

    assert result["status"] == "error"  # No App Password and no Chrome extension connected in tests
    assert "App Password" in result["message"] and "Chrome" in result["message"]


def test_brief_tool_registered_for_email_agent(tmp_path):
    from backend.main import build_registries
    from backend.tools.productivity_tools import TodoStore
    from backend.tools.scheduler_tools import ReminderStore

    mail = build_registries(ReminderStore(tmp_path / "r.json"), TodoStore(tmp_path / "t.json"))["email_agent"]
    assert mail.has("brief_unread_emails") and not mail.is_risky("brief_unread_emails", {})
    assert "brief_unread_emails(max_results" in mail.describe()


def test_print_view_html_becomes_readable_text():
    from backend.tools.email_tools import print_view_text
    html = ("<html><head><title>Gmail</title><style>p{}</style></head><body><script>var x=1</script>"
            "<table><tr><td><b>Workshop</b></td></tr></table><div>Hi&nbsp;sir,<br>Register by <b>Friday</b>.</div>"
            "<p>Thanks</p></body></html>")
    text = print_view_text(html)
    assert "var x" not in text and "p{}" not in text and "Gmail" not in text
    assert "Workshop" in text and "Hi sir," in text and "Register by Friday." in text and "Thanks" in text


def test_read_email_uses_chrome_without_app_password(monkeypatch):
    from backend.tools import chrome_bridge, email_tools

    class FakeBridge:
        def connected(self):
            return True

        def call(self, action, timeout=30, **params):
            assert action == "gmail_message" and params == {"account_index": 4, "message_id": "1884712290032743240"}
            return {"status": "success", "html": "<div>Hello from the workshop</div>"}

    monkeypatch.setenv("GMAIL_ADDRESS", "student@school.example")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "not-an-app-password")
    monkeypatch.setattr(chrome_bridge, "shared", lambda: FakeBridge())
    monkeypatch.setitem(email_tools._chrome_slot, "student@school.example", 4)
    result = email_tools.read_email("1884712290032743240")
    assert result["status"] == "success" and result["body"] == "Hello from the workshop"


def test_extension_reload_requested_once_when_disk_is_newer(monkeypatch):
    from backend.tools import chrome_bridge
    monkeypatch.setattr(chrome_bridge, "disk_version", lambda: "1.4.0")
    monkeypatch.setattr(chrome_bridge, "_reload_sent", set())
    assert chrome_bridge.needs_reload("1.2.0") is True
    assert chrome_bridge.needs_reload("1.2.0") is False  # No reload loop
    assert chrome_bridge.needs_reload("1.4.0") is False
