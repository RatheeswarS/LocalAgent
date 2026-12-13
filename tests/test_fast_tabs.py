"""Tab/window/productivity phrases are handled instantly (tools stubbed: no real key presses)."""
import pytest

from backend.agents import fast_router as fr
from backend.tools import tab_tools


@pytest.fixture
def calls(monkeypatch):
    log = []
    ok = lambda name: (lambda *a, **k: log.append((name, *a)) or {"status": "success", "message": f"{name} ok"})
    for name in ["browser_shortcut", "close_tab_named", "switch_to_tab", "go_to_tab_number", "list_tabs",
                 "current_tab", "window_action", "open_folder"]:
        monkeypatch.setattr(tab_tools, name, ok(name))
    monkeypatch.setattr(fr, "open_url", ok("open_url"))
    monkeypatch.setattr(fr.chrome_tabs, "close_chrome_tab",
                        lambda name, close_all_matches=False: log.append(("close_tab_named", name)) or {"status": "success", "message": "Closed."})
    monkeypatch.setattr(fr.chrome_tabs, "close_other_chrome_tabs", lambda: log.append(("close_others",)) or {"status": "success", "message": "Closed 2 tabs."})
    monkeypatch.setattr(fr, "open_app", ok("open_app"))
    monkeypatch.setattr(fr.media_tools, "lock_screen", ok("lock_screen"))
    monkeypatch.setattr(fr.media_tools, "media_control", ok("media_control"))
    monkeypatch.setattr(fr, "save_quick_note", ok("save_quick_note"))
    return log


@pytest.fixture
def router():
    class Todos:
        def add_todo(self, task):
            return {"status": "success"}

        def list_todos(self):
            return {"todos": [{"task": "buy milk"}]}
    return fr.FastRouter(todos=Todos())


@pytest.mark.parametrize("said, expected", [
    ("open a new tab", ("browser_shortcut", "new_tab")),
    ("Appu new tab please", ("browser_shortcut", "new_tab")),  # typed chat often starts with the name
    ("new tab", ("browser_shortcut", "new_tab")),
    ("close this tab", ("browser_shortcut", "close_tab")),
    ("close the tab", ("browser_shortcut", "close_tab")),
    ("close tab", ("browser_shortcut", "close_tab")),
    ("close the YouTube tab", ("close_tab_named", "YouTube")),
    ("close youtube tab", ("close_tab_named", "YouTube")),
    ("close youtube", ("close_tab_named", "YouTube")),
    ("close all the whatsapp tabs", ("close_tab_named", "WhatsApp")),
    ("close all other tabs", ("close_others",)),
    ("close all tabs except this one", ("close_others",)),
    ("reopen the last closed tab", ("browser_shortcut", "reopen_tab")),
    ("bring back the tab", ("browser_shortcut", "reopen_tab")),
    ("next tab", ("browser_shortcut", "next_tab")),
    ("go to the next tab", ("browser_shortcut", "next_tab")),
    ("previous tab", ("browser_shortcut", "previous_tab")),
    ("go to the third tab", ("go_to_tab_number", 3)),
    ("switch to tab 2", ("go_to_tab_number", 2)),
    ("last tab", ("go_to_tab_number", 9)),
    ("switch to the whatsapp tab", ("switch_to_tab", "WhatsApp")),
    ("go to youtube tab", ("switch_to_tab", "YouTube")),
    ("take me back to the gmail tab", ("switch_to_tab", "Gmail")),
    ("switch to youtube", ("switch_to_tab", "YouTube")),
    ("what tabs are open", ("list_tabs",)),
    ("how many tabs do i have open", ("list_tabs",)),
    ("what tab am i on", ("current_tab",)),
    ("refresh the page", ("browser_shortcut", "reload")),
    ("reload", ("browser_shortcut", "reload")),
    ("go back", ("browser_shortcut", "back")),
    ("go forward", ("browser_shortcut", "forward")),
    ("scroll down", ("browser_shortcut", "scroll_down")),
    ("scroll up a bit", ("browser_shortcut", "scroll_up")),
    ("scroll to the top", ("browser_shortcut", "top")),
    ("go to the bottom of the page", ("browser_shortcut", "bottom")),
    ("zoom in", ("browser_shortcut", "zoom_in")),
    ("make the text bigger", ("browser_shortcut", "zoom_in")),
    ("reset zoom", ("browser_shortcut", "zoom_reset")),
    ("open incognito", ("browser_shortcut", "incognito")),
    ("open a new window", ("browser_shortcut", "new_window")),
    ("show my history", ("browser_shortcut", "history")),
    ("bookmark this page", ("browser_shortcut", "bookmark")),
    ("full screen", ("browser_shortcut", "fullscreen")),
    ("show desktop", ("window_action", "show_desktop")),
    ("minimize all windows", ("window_action", "show_desktop")),
    ("switch window", ("window_action", "switch_window")),
    ("minimize this window", ("window_action", "minimize")),
    ("maximize chrome", ("window_action", "maximize")),
    ("snap it left", ("window_action", "snap_left")),
    ("open my downloads folder", ("open_folder", "downloads")),
    ("open documents", ("open_folder", "documents")),
    ("lock my laptop", ("lock_screen",)),
    ("open youtube in a new tab", ("open_url", "https://www.youtube.com")),
    ("search youtube for lofi music", ("open_url", "https://www.youtube.com/results?search_query=lofi+music")),
    ("take a note buy batteries", ("save_quick_note", "buy batteries")),
    ("next song", ("media_control", "next")),
])
def test_routes(router, calls, said, expected):
    reply = router.try_handle(said)
    if expected is None:
        assert reply is None
        return
    assert reply, f"not handled: {said}"
    assert calls[0] == expected


def test_todos(router, calls):
    assert router.try_handle("add milk to my todo list") == "Added to your list: milk."
    assert "buy milk" in router.try_handle("what's on my todo list")


def test_compound_runs_all_steps(router, calls, monkeypatch):
    monkeypatch.setattr(fr.time, "sleep", lambda s: None)
    reply = router.try_handle("close this tab and open gmail")
    assert reply and calls[0] == ("browser_shortcut", "close_tab") and calls[1][0] == "open_url"


def test_compound_with_unknown_step_goes_to_manager(router, calls):
    assert router.try_handle("close this tab and summarise the news") is None
    assert calls == []


@pytest.mark.parametrize("said", ["close spotify", "close chrome", "close the window", "what is quantum physics",
                                  "write me a poem about tabs"])
def test_left_to_manager(router, calls, said):
    assert router.try_handle(said) is None
    assert calls == []


@pytest.mark.parametrize("said", ["open camera", "open the camera", "launch the camera app", "open webcam"])
def test_camera_opens_instantly(router, calls, said):
    assert router.try_handle(said)
    assert calls[0] == ("open_app", said.split()[-1] if said.split()[-1] != "app" else "camera")


def test_camera_is_approved_and_closable():
    from backend.tools.system_tools import APPROVED_APPS, CLOSABLE_APPS
    assert APPROVED_APPS["camera"] == "microsoft.windows.camera:"
    assert CLOSABLE_APPS["camera"] == ["windowscamera.exe"]


# ---------------- silent on success, speak on problems / answers

def test_actions_are_quiet(router, calls):
    assert router.try_handle("close this tab") and router.last_quiet is True
    assert router.try_handle("next tab") and router.last_quiet is True


def test_answers_are_spoken(router, calls, monkeypatch):
    assert router.try_handle("what time is it") and router.last_quiet is False
    assert router.try_handle("what tabs are open") and router.last_quiet is False


def test_problems_are_spoken(router, calls, monkeypatch):
    monkeypatch.setattr(fr.chrome_tabs, "close_chrome_tab",
                        lambda name, close_all_matches=False: {"status": "error", "result": "no_match", "message": "x"})
    reply = router.try_handle("close the netflix tab")
    assert reply == "There's no netflix tab open." and router.last_quiet is False


# ---------------- windows

@pytest.fixture
def windows(monkeypatch):
    switched = []
    open_windows = {"vs code", "bs code", "ps code", "whatsapp"}
    monkeypatch.setattr(tab_tools, "find_window", lambda name: (1, name) if any(w in name for w in open_windows) else None)
    monkeypatch.setattr(tab_tools, "switch_to_window",
                        lambda name: switched.append(name) or {"status": "success", "message": f"Switched to {name}."})
    return switched


@pytest.mark.parametrize("said", ["switch to vs code", "switch to the vs code window", "switch to existing bs code window",
                                  "open the existing ps code window", "focus vs code", "bring up whatsapp", "go to the vs code window"])
def test_switch_window_needs_no_confirmation(router, calls, windows, said):
    assert router.try_handle(said)
    assert windows and router.last_quiet is True


def test_open_running_app_switches_instead_of_launching(router, calls, windows):
    assert router.try_handle("open vs code")
    assert windows == ["vs code"] and not any(c[0] == "open_app" for c in calls)


def test_missing_window_is_reported(router, calls, monkeypatch):
    monkeypatch.setattr(tab_tools, "switch_to_window", lambda name: {"status": "error", "message": "I don't see a spotify window open."})
    assert router.try_handle("switch to the spotify window") == "I don't see a spotify window open."
    assert router.last_quiet is False


# ---------------- several tabs at once

def test_close_several_named_tabs(router, calls, monkeypatch):
    closed = []
    open_tabs = {"Gmail", "leetcode", "GitHub"}
    def close(name, close_all_matches=False):
        if name in open_tabs:
            closed.append(name)
            return {"status": "success", "message": f"Closed {name}."}
        return {"status": "error", "result": "no_match", "message": "none"}
    monkeypatch.setattr(fr.chrome_tabs, "close_chrome_tab", close)
    assert router.try_handle("close the gmail, leetcode and github tabs")
    assert sorted(closed) == ["GitHub", "Gmail", "leetcode"] and router.last_quiet is True
