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
