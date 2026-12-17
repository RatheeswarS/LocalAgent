import pytest

from backend.agents import fast_router as fr
from backend.agents.manager_agent import ManagerAgent
from tests.test_core import FakeBrain, plan


@pytest.fixture
def actions(monkeypatch, tmp_path):
    log = []
    monkeypatch.setattr(fr, "open_url", lambda url: log.append(("url", url)) or {"status": "success"})
    monkeypatch.setattr(fr, "open_app", lambda app: log.append(("app", app)) or {"status": "success"})
    monkeypatch.setattr(fr, "youtube_top_result", lambda q: ("https://www.youtube.com/watch?v=abcdefghijk", f"{q} (Official)"))
    monkeypatch.setattr(fr.media_tools, "media_control", lambda a: log.append(("media", a)))
    monkeypatch.setattr(fr.media_tools, "adjust_volume", lambda d, s=5: log.append(("vol", d, s)))
    monkeypatch.setattr(fr.media_tools, "toggle_mute", lambda: log.append(("mute",)))
    from backend.tools.scheduler_tools import ReminderStore
    return log, fr.FastRouter(reminders=ReminderStore(tmp_path / "r.json"))


@pytest.mark.parametrize("said, expected", [
    ("Open YouTube.", ("url", "https://www.youtube.com")),
    ("open youtube for me", ("url", "https://www.youtube.com")),
    ("Could you please open Gmail", ("url", "https://mail.google.com")),
    ("open notepad", ("app", "notepad")),
    ("go to github.com", ("url", "https://github.com")),
    ("Play Believer by Imagine Dragons", ("url", "https://www.youtube.com/watch?v=abcdefghijk")),
    ("open youtube and play lofi beats", ("url", "https://www.youtube.com/watch?v=abcdefghijk")),
    ("pause the music", ("media", "play_pause")),
    ("next song", ("media", "next")),
    ("volume up", ("vol", "up", 5)),
    ("turn the volume down by 20", ("vol", "down", 10)),
    ("mute", ("mute",)),
    ("search for best biryani in Chennai", ("url", "https://www.google.com/search?q=best+biryani+in+chennai")),
])
def test_instant_actions(actions, said, expected):
    log, router = actions
    assert router.try_handle(said)
    assert log[-1] == expected


def test_instant_answers_and_timers(actions):
    _, router = actions
    assert "It's" in router.try_handle("What time is it?")
    assert "Timer set for 5 minutes" in router.try_handle("set a timer for 5 minutes")
    assert "remind you to call mom" in router.try_handle("remind me to call mom in 10 minutes")
    assert router.reminders.list_reminders()["count"] == 2


@pytest.mark.parametrize("said", [
    "open youtube and find videos related to cooking then save them to a file",
    "what's the weather in Chennai",
    "open the project report I wrote yesterday",
    "who opened youtube",
    "check my unread emails",
    "explain how black holes form",
])
def test_complex_requests_fall_through(actions, said):
    log, router = actions
    assert router.try_handle(said) is None
    assert log == []


def test_manager_uses_router_before_any_ai_call(actions):
    _, router = actions
    brain = FakeBrain([])
    manager = ManagerAgent(brain, {}, fast_router=router)
    report = manager.handle_request("open youtube")
    assert report["final_answer"] == "Opening YouTube." and brain.calls == []


def test_planner_inline_reply_skips_second_call():
    brain = FakeBrain([{**plan(("direct", "explain")), "reply": "Black holes form when stars collapse, sir."}])
    report = ManagerAgent(brain, {}).handle_request("explain black holes")
    assert report["final_answer"].startswith("Black holes") and len(brain.calls) == 1


@pytest.mark.parametrize("said", ["show my screen on my phone", "Appu show me my laptop screen", "share screen", "mirror my laptop's screen to my phone"])
def test_share_screen_command(said):
    calls = []
    router = fr.FastRouter(show_screen=lambda: calls.append(1))
    from backend.voice.voice_daemon import match_wake
    woke, cmd = match_wake(said, "Appu")
    assert router.try_handle(cmd if woke else said)
    assert calls == [1]


def test_remote_input_rejects_bad_requests():
    from backend.tools.screen_tools import remote_input
    assert remote_input("explode")["status"] == "error"
    assert remote_input("key", key="ctrl+banana")["status"] == "error"
    assert remote_input("type", text="")["status"] == "error"


@pytest.mark.parametrize("said, visible", [("hide the orb", False), ("show the orb", True), ("bring back the arc reactor", True)])
def test_orb_commands(said, visible):
    seen = []
    router = fr.FastRouter()
    router.orb_control = lambda v: seen.append(v) or True
    assert router.try_handle(said) and seen == [visible]


def test_partial_multi_step_hands_rest_to_manager(actions):
    """'open github and open the local agent repository': open GitHub instantly, leave the repo to the Manager."""
    log, router = actions
    assert router.try_handle("open github and open the local agent repository") is None
    assert log[-1] == ("url", "https://github.com")
    assert router.handoff and router.handoff.endswith("Now: open the local agent repository")
    assert "GitHub" in router.handoff
