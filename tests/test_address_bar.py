"""Typing an address into the user's own browser address bar (no real key presses)."""
import pytest

from backend.agents import fast_router as fr
from backend.tools import tab_tools


@pytest.fixture
def typed(monkeypatch):
    log = []
    monkeypatch.setattr(tab_tools, "type_in_address_bar",
                        lambda address, new_tab=False: log.append((address, new_tab)) or
                        {"status": "success", "message": f"Going to {address}."})
    monkeypatch.setattr(fr, "open_url", lambda url: log.append(("open_url", url)) or {"status": "success"})
    return log


@pytest.mark.parametrize("said, expected", [
    ("type github.com in the address bar", ("github.com", False)),
    ("Please enter https://example.com/Path?x=1 into the URL bar", ("https://example.com/Path?x=1", False)),
    ("type youtube in the address bar", ("https://www.youtube.com", False)),
    ("put wikipedia.org in the search bar in a new tab", ("wikipedia.org", True)),
    ("type the address news.ycombinator.com", ("news.ycombinator.com", False)),
    ("type the url: Example.COM/AbC", ("Example.COM/AbC", False)),
    ("go to github.com in this tab", ("github.com", False)),
    ("open gmail in the current tab", ("https://mail.google.com", False)),
    ("navigate to stackoverflow.com", ("stackoverflow.com", False)),
])
def test_address_phrases(typed, said, expected):
    reply = fr.FastRouter().try_handle(said)
    assert reply and typed[0] == expected


def test_open_new_tab_still_uses_open_url(typed):
    assert fr.FastRouter().try_handle("open youtube in a new tab")
    assert typed[0][0] == "open_url"


@pytest.mark.parametrize("address", ["javascript:alert(1)", " JavaScript :x", "data:text/html,hi", "file:///C:/x",
                                     "vbscript:x", "", "   ", "a" * 501])
def test_blocked_addresses(address, monkeypatch):
    monkeypatch.setattr(tab_tools, "_browser_front", lambda: pytest.fail("must not touch the browser"))
    result = tab_tools.type_in_address_bar(address)
    assert result["status"] == "error"


def test_blocked_reply_is_spoken(monkeypatch):
    monkeypatch.setattr(tab_tools, "_browser_front", lambda: pytest.fail("must not touch the browser"))
    reply = fr.FastRouter().try_handle("type javascript:alert(1) in the address bar")
    assert reply and "can't be typed" in reply


def test_types_into_current_tab(monkeypatch):
    keys, texts = [], []
    titles = iter(["Old - Google Chrome", "GitHub - Google Chrome"])
    monkeypatch.setattr(tab_tools, "_browser_front", lambda: 123)
    monkeypatch.setattr(tab_tools, "_title", lambda hwnd: next(titles, "GitHub - Google Chrome"))
    monkeypatch.setattr(tab_tools, "press", keys.append)
    monkeypatch.setattr(tab_tools, "remote_input", lambda action, text="": texts.append((action, text)))
    monkeypatch.setattr(tab_tools.time, "sleep", lambda s: None)
    result = tab_tools.type_in_address_bar("  github.com\n")
    assert result["status"] == "success" and result["current"] == "GitHub"
    assert keys == ["ctrl+l", "ctrl+a", "enter"] and texts == [("type", "github.com")]


def test_new_tab_and_no_browser(monkeypatch):
    keys = []
    monkeypatch.setattr(tab_tools, "_browser_front", lambda: 1)
    monkeypatch.setattr(tab_tools, "_title", lambda hwnd: "x")
    monkeypatch.setattr(tab_tools, "_wait_title_change", lambda *a, **k: "x")
    monkeypatch.setattr(tab_tools, "press", keys.append)
    monkeypatch.setattr(tab_tools, "remote_input", lambda *a, **k: None)
    monkeypatch.setattr(tab_tools.time, "sleep", lambda s: None)
    assert tab_tools.type_in_address_bar("example.com", new_tab=True)["status"] == "success"
    assert keys == ["ctrl+t", "enter"]
    monkeypatch.setattr(tab_tools, "_browser_front", lambda: None)
    assert "No Chrome" in tab_tools.type_in_address_bar("example.com")["message"]
