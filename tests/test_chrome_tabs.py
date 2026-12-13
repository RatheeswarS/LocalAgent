"""switch/list/close Chrome tabs with the UI Automation layer mocked out."""
import pytest

from backend.tools import browser_tools, chrome_tabs, tab_tools

WINDOWS = [(101, "Inbox - Gmail - Google Chrome"), (202, "Lofi beats - YouTube - Google Chrome")]
UIA_LIST = [
    {"hwnd": 101, "url": "mail.google.com/mail/u/0/#inbox", "tabs": [
        {"index": 0, "title": "Inbox - Gmail", "active": True},
        {"index": 1, "title": "GitHub", "active": False},
        {"index": 2, "title": "GitHub Pull Requests", "active": False},
    ]},
    {"hwnd": 202, "url": "https://www.youtube.com/watch?v=abc", "tabs": [
        {"index": 0, "title": "Python docs", "active": False},
        {"index": 1, "title": "Lofi beats - YouTube", "active": True},
        {"index": 2, "title": "Python tutorial", "active": False},
    ]},
]


class FakeChrome:
    def __init__(self, windows=WINDOWS, listing=UIA_LIST, select_result=None, list_error=None, select_error=None):
        self.windows, self.listing = windows, listing
        self.select_result = select_result or {"ok": True}
        self.list_error, self.select_error = list_error, select_error
        self.requests, self.focused = [], []

    def uia(self, request):
        self.requests.append(request)
        assert request["mode"] in {"list", "select", "close"}  # Never open/navigate
        if request["mode"] == "close":
            return {"ok": True, "closed": [t["title"] for t in request["targets"]], "failed": []}
        if request["mode"] == "list":
            if self.list_error:
                raise chrome_tabs.ChromeAutomationError(self.list_error)
            return self.listing
        if self.select_error:
            raise chrome_tabs.ChromeAutomationError(self.select_error)
        return self.select_result

    @property
    def selects(self):
        return [r for r in self.requests if r["mode"] == "select"]

    @property
    def closed(self):
        return [t["title"] for r in self.requests if r["mode"] == "close" for t in r["targets"]]


@pytest.fixture
def chrome(monkeypatch):
    fake = FakeChrome()
    install(monkeypatch, fake)
    return fake


def install(monkeypatch, fake):
    monkeypatch.setattr(chrome_tabs, "_chrome_windows", lambda: fake.windows)
    monkeypatch.setattr(chrome_tabs, "_uia", fake.uia)
    monkeypatch.setattr(chrome_tabs, "_focus_window", lambda hwnd: fake.focused.append(hwnd) or True)

    def forbidden(*args, **kwargs):
        raise AssertionError("keyboard / tab open-close helpers must never be used")

    for name in ("press", "browser_shortcut", "close_tab_named", "switch_to_tab", "_browser_front"):
        monkeypatch.setattr(tab_tools, name, forbidden)
    return fake


def test_single_match_switches_and_focuses_window(chrome):
    result = chrome_tabs.switch_chrome_tab("gmail")
    assert result["status"] == "success" and result["result"] == "switched"
    assert result["title"] == "Inbox - Gmail" and result["window"] == 1
    assert result["window_title"] == "Inbox - Gmail"
    assert chrome.selects == [{"mode": "select", "hwnd": 101, "index": 0, "title": "Inbox - Gmail"}]
    assert chrome.focused == [101]


def test_case_insensitive(chrome):
    result = chrome_tabs.switch_chrome_tab("LOFI BEATS")
    assert result["status"] == "success" and result["title"] == "Lofi beats - YouTube"
    assert chrome.selects[0]["hwnd"] == 202 and chrome.selects[0]["index"] == 1


def test_partial_match_in_middle_of_title(chrome):
    result = chrome_tabs.switch_chrome_tab("tutor")
    assert result["status"] == "success" and result["title"] == "Python tutorial"
    assert chrome.selects[0] == {"mode": "select", "hwnd": 202, "index": 2, "title": "Python tutorial"}


def test_exact_title_wins_over_partial_matches(chrome):
    result = chrome_tabs.switch_chrome_tab("github")  # Also partially matches "GitHub Pull Requests"
    assert result["status"] == "success" and result["title"] == "GitHub"
    assert chrome.selects[0]["index"] == 1


def test_multiple_matches_do_not_switch(chrome):
    result = chrome_tabs.switch_chrome_tab("python")
    assert result["status"] == "error" and result["result"] == "multiple_matches"
    assert [c["title"] for c in result["candidates"]] == ["Python docs", "Python tutorial"]
    assert chrome.selects == [] and chrome.focused == []


def test_duplicate_exact_titles_are_ambiguous(monkeypatch):
    listing = [{"hwnd": 101, "url": "", "tabs": [{"index": 0, "title": "New Tab", "active": True},
                                                 {"index": 1, "title": "New Tab", "active": False}]}]
    fake = install(monkeypatch, FakeChrome(windows=[(101, "New Tab - Google Chrome")], listing=listing))
    result = chrome_tabs.switch_chrome_tab("new tab")
    assert result["result"] == "multiple_matches" and len(result["candidates"]) == 2
    assert fake.selects == []


def test_no_match_lists_available_titles(chrome):
    result = chrome_tabs.switch_chrome_tab("netflix")
    assert result["status"] == "error" and result["result"] == "no_match"
    assert result["available_tabs"] == ["Inbox - Gmail", "GitHub", "GitHub Pull Requests",
                                        "Python docs", "Lofi beats - YouTube", "Python tutorial"]
    assert chrome.selects == []


def test_empty_query_is_rejected(chrome):
    assert chrome_tabs.switch_chrome_tab("  ")["result"] == "invalid"
    assert chrome.requests == []


def test_chrome_not_running(monkeypatch):
    fake = install(monkeypatch, FakeChrome(windows=[]))
    result = chrome_tabs.switch_chrome_tab("gmail")
    assert result["status"] == "error" and result["result"] == "no_chrome"
    assert fake.requests == []


def test_windows_without_tabs_count_as_no_chrome(monkeypatch):
    install(monkeypatch, FakeChrome(listing=[{"hwnd": 101, "url": "", "tabs": []}]))
    assert chrome_tabs.switch_chrome_tab("gmail")["result"] == "no_chrome"


def test_automation_error_while_listing(monkeypatch):
    install(monkeypatch, FakeChrome(list_error="UIA crashed"))
    result = chrome_tabs.switch_chrome_tab("gmail")
    assert result["status"] == "error" and result["result"] == "automation_error"
    assert "UIA crashed" in result["message"]


def test_automation_error_while_selecting(monkeypatch):
    fake = install(monkeypatch, FakeChrome(select_error="timed out"))
    result = chrome_tabs.switch_chrome_tab("gmail")
    assert result["result"] == "automation_error" and "timed out" in result["message"]
    assert fake.focused == []


def test_select_reports_failure(monkeypatch):
    fake = install(monkeypatch, FakeChrome(select_result={"ok": False, "error": "Tab is no longer open."}))
    result = chrome_tabs.switch_chrome_tab("gmail")
    assert result["status"] == "error" and "no longer open" in result["message"]
    assert fake.focused == []


def test_list_chrome_tabs_marks_active_and_url(chrome):
    result = chrome_tabs.list_chrome_tabs()
    assert result["status"] == "success" and len(result["tabs"]) == 6
    active = [t for t in result["tabs"] if t["active"]]
    assert [(t["title"], t["url"], t["window"]) for t in active] == [
        ("Inbox - Gmail", "mail.google.com/mail/u/0/#inbox", 1),
        ("Lofi beats - YouTube", "https://www.youtube.com/watch?v=abc", 2),
    ]
    assert all("url" not in t for t in result["tabs"] if not t["active"])
    assert all("hwnd" not in t and "index" not in t for t in result["tabs"])


def test_list_chrome_tabs_errors(monkeypatch):
    install(monkeypatch, FakeChrome(windows=[]))
    assert chrome_tabs.list_chrome_tabs()["status"] == "error"
    install(monkeypatch, FakeChrome(list_error="boom"))
    assert "boom" in chrome_tabs.list_chrome_tabs()["message"]


def test_uia_failure_raises_automation_error(monkeypatch):
    class Done:
        returncode, stdout, stderr = 1, "", "Add-Type failed\n"

    monkeypatch.setattr(chrome_tabs.subprocess, "run", lambda *a, **k: Done())
    with pytest.raises(chrome_tabs.ChromeAutomationError, match="Add-Type failed"):
        chrome_tabs._uia({"mode": "list", "hwnds": []})


def test_uia_passes_request_and_parses_json(monkeypatch):
    seen = {}

    class Done:
        returncode, stdout, stderr = 0, '{"ok":true,"title":"GitHub"}\n', ""

    def fake_run(args, **kwargs):
        seen["args"], seen["env"] = args, kwargs["env"]
        return Done()

    monkeypatch.setattr(chrome_tabs.subprocess, "run", fake_run)
    assert chrome_tabs._uia({"mode": "select", "hwnd": 1, "index": 0, "title": "GitHub"}) == {"ok": True, "title": "GitHub"}
    assert "-EncodedCommand" in seen["args"]
    assert '"mode": "select"' in seen["env"]["APPU_UIA_REQUEST"]


def test_uia_script_has_no_tab_open_or_keystrokes():
    script = chrome_tabs._UIA_SCRIPT.lower()
    for forbidden in ("sendkeys", "keybd_event", "ctrl+w", "ctrl+t", "navigate", "setvalue"):
        assert forbidden not in script
    # Closing happens only in the explicit 'close' mode, by pressing a tab's own button
    select_part = script.split("$req.mode -eq 'select'")[1].split("$req.mode -eq 'close'")[0]
    assert "controltype]::button" not in select_part.replace("$ct::button", "controltype]::button")


def test_close_current_tab(chrome):
    result = chrome_tabs.close_chrome_tab()
    assert result["status"] == "success" and chrome.closed == ["Inbox - Gmail"]


def test_close_tab_by_name(chrome):
    assert chrome_tabs.close_chrome_tab("python docs")["message"] == "Closed Python docs."
    assert chrome.closed == ["Python docs"]


def test_close_ambiguous_asks(chrome):
    result = chrome_tabs.close_chrome_tab("python")
    assert result["result"] == "multiple_matches" and chrome.closed == []


def test_close_all_matches(chrome):
    result = chrome_tabs.close_chrome_tab("python", close_all_matches=True)
    assert result["status"] == "success" and chrome.closed == ["Python docs", "Python tutorial"]


def test_close_exact_title_wins(chrome):
    chrome_tabs.close_chrome_tab("GitHub")
    assert chrome.closed == ["GitHub"]


def test_close_no_match_closes_nothing(chrome):
    assert chrome_tabs.close_chrome_tab("netflix")["result"] == "no_match" and chrome.closed == []


def test_close_other_tabs_keeps_current_window_active_tab(chrome):
    chrome_tabs.close_other_chrome_tabs()
    assert chrome.closed == ["GitHub", "GitHub Pull Requests"]


class FakeUser32:
    """Just enough of user32 for get_active_chrome_tab's EnumWindows title scan."""

    def __init__(self, titles):
        self.titles = titles

    def EnumWindows(self, callback, _):
        for hwnd in self.titles:
            callback(hwnd, 0)

    def IsWindowVisible(self, hwnd):
        return True

    def GetWindowTextLengthW(self, hwnd):
        return len(self.titles[hwnd])

    def GetWindowTextW(self, hwnd, buffer, size):
        buffer.value = self.titles[hwnd]


def test_get_active_chrome_tab_adds_all_tabs_with_active_and_url(monkeypatch, chrome):
    monkeypatch.setattr(browser_tools.ctypes.windll, "user32", FakeUser32(dict(WINDOWS)))
    result = browser_tools.get_active_chrome_tab()
    assert result["status"] == "success"
    assert result["active_tabs"] == ["Inbox - Gmail", "Lofi beats - YouTube"]  # Old behaviour kept
    assert result["youtube"] == ["Lofi beats"]
    assert len(result["chrome_tabs"]) == 6
    assert {"title": "Lofi beats - YouTube", "active": True, "url": "https://www.youtube.com/watch?v=abc",
            "window": 2, "window_title": "Lofi beats - YouTube"} in result["chrome_tabs"]


def test_get_active_chrome_tab_still_works_when_automation_fails(monkeypatch):
    install(monkeypatch, FakeChrome(list_error="UIA unavailable"))
    monkeypatch.setattr(browser_tools.ctypes.windll, "user32", FakeUser32(dict(WINDOWS)))
    result = browser_tools.get_active_chrome_tab()
    assert result["status"] == "success" and result["active_tabs"] == ["Inbox - Gmail", "Lofi beats - YouTube"]
    assert "chrome_tabs" not in result and "UIA unavailable" in result["chrome_tabs_note"]


def test_switch_chrome_tab_registered_for_browser_agent(tmp_path):
    from backend.main import build_registries
    from backend.tools.productivity_tools import TodoStore
    from backend.tools.scheduler_tools import ReminderStore

    registry = build_registries(ReminderStore(tmp_path / "r.json"), TodoStore(tmp_path / "t.json"))["browser_agent"]
    assert registry.has("switch_chrome_tab") and not registry.is_risky("switch_chrome_tab", {"title_query": "x"})
    assert "switch_chrome_tab(title_query)" in registry.describe()
