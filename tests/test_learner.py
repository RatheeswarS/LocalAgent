"""Local learning: what Claude works out once is replayed instantly afterwards, with no Claude call."""
import json

import pytest

from backend.agents import fast_router as fr
from backend.agents.base_agent import BaseAgent
from backend.agents.manager_agent import ManagerAgent
from backend.core.command_history import CommandHistory, CountingBrain
from backend.core.learner import Learner, is_noise, normalize
from backend.core.preferences import Preferences, proper_names
from backend.tools.registry import ToolRegistry


def make_registries(calls):
    browser = ToolRegistry()
    browser.register("list_chrome_tabs", lambda: calls.append(("list",)) or {"status": "success", "tabs": []}, "list")
    browser.register("youtube_search", lambda query: calls.append(("search", query)) or {"status": "success"}, "search")
    browser.register("youtube_play", lambda video: calls.append(("play", video)) or {"status": "success"}, "play")
    browser.register("close_chrome_tab", lambda title_query="", close_all_matches=False:
                     calls.append(("close", title_query)) or {"status": "success"}, "close")
    browser.register("close_other_chrome_tabs", lambda: {"status": "success"}, "close others", risky=True)
    system = ToolRegistry()
    system.register("switch_to_window", lambda name: calls.append(("switch", name)) or {"status": "success"}, "switch")
    system.register("open_app", lambda app_name: calls.append(("open", app_name)) or {"status": "success"}, "open")
    return {"browser_agent": browser, "system_agent": system}


def trace(agent, *calls):
    return (agent, [{"tool": t, "arguments": a, "status": "success"} for t, a in calls])


@pytest.fixture
def learner(tmp_path):
    return Learner(tmp_path / "learned.json", preferences=Preferences(tmp_path / "prefs.json"))


def test_exact_recipe_replays_without_observation_steps(learner):
    calls = []
    regs = make_registries(calls)
    learned = learner.learn("Close the YouTube tab and go to VS Code window", [
        trace("browser_agent", ("list_chrome_tabs", {}), ("close_chrome_tab", {"title_query": "YouTube"})),
        trace("system_agent", ("switch_to_window", {"name": "vs code"})),
    ], regs)
    assert learned
    assert learner.replay("close the youtube tab and go to vs code window please", regs) == "Done."
    assert calls == [("close", "YouTube"), ("switch", "vs code")]  # No tab listing on replay


def test_slots_generalise_to_new_values(learner):
    calls = []
    regs = make_registries(calls)
    learner.learn("play believer on youtube", [trace("browser_agent", ("youtube_search", {"query": "believer"}),
                                                     ("youtube_play", {"video": "believer"}))], regs)
    assert learner.replay("play shape of you on youtube", regs) == "Done."
    assert calls == [("play", "shape of you")]


def test_too_broad_template_stays_exact(learner):
    calls = []
    regs = make_registries(calls)
    learner.learn("open notion", [trace("system_agent", ("open_app", {"app_name": "notion"}))], regs)
    assert learner.replay("open spotify", regs) is None
    assert learner.replay("open notion", regs) == "Done."


@pytest.mark.parametrize("request_text, calls", [
    ("close it", [("close_chrome_tab", {"title_query": "YouTube"})]),  # depends on context
    ("close the current tab now", [("close_chrome_tab", {"title_query": ""})]),  # depends on the active tab
    ("close all the other tabs", [("close_other_chrome_tabs", {})]),  # risky
    ("send mail to bob", [("send_email", {"to": "bob"})]),  # not a replayable tool
])
def test_not_learned(learner, request_text, calls):
    assert learner.learn(request_text, [trace("browser_agent", *calls)], make_registries([])) is None
    assert learner.recipes == []


def test_near_identical_speech_matches_but_opposites_do_not(learner):
    regs = make_registries([])
    learner.learn("switch to the youtube music window", [trace("system_agent", ("switch_to_window", {"name": "YT Music"}))], regs)
    learner.learn("go to tab number three", [trace("system_agent", ("switch_to_window", {"name": "x"}))], regs)
    assert learner.match("switched to the youtube music window")
    assert learner.match("switch to the youtube musik window")
    assert not learner.match("go to tab number four")
    assert not learner.match("close to the youtube music window")


def test_failing_recipe_is_dropped(learner):
    regs = make_registries([])
    learner.learn("bring up the notion app", [trace("system_agent", ("switch_to_window", {"name": "Notion"}))], regs)
    regs["system_agent"].register("switch_to_window", lambda name: {"status": "error", "message": "no window"}, "x")
    assert learner.replay("bring up the notion app", regs) is None
    assert learner.recipes
    assert learner.replay("bring up the notion app", regs) is None
    assert not learner.recipes


def test_recipes_survive_restart(tmp_path):
    first = Learner(tmp_path / "l.json", preferences=Preferences(tmp_path / "p.json"))
    first.learn("open notion please now", [trace("system_agent", ("open_app", {"app_name": "notion"}))], make_registries([]))
    again = Learner(tmp_path / "l.json", preferences=Preferences(tmp_path / "p.json"))
    assert again.match("open notion")


def test_teach_shortcut_and_forget(learner):
    reply, _ = learner.handle_meta("When I say good night, do lock the screen and mute")
    assert "good night" in reply
    assert learner.resolve_alias("Good night") == "lock the screen and mute"
    reply, _ = learner.handle_meta("forget that")
    assert "Forgotten" in reply and learner.resolve_alias("good night") is None


def test_list_learned(learner):
    assert "Nothing yet" in learner.handle_meta("what have you learned")[0]
    learner.learn("open notion please", [trace("system_agent", ("open_app", {"app_name": "notion"}))], make_registries([]))
    assert "1 command" in learner.handle_meta("what have you learned so far")[0]


def test_voice_preferences(learner):
    prefs = learner.preferences
    learner.handle_meta("speak slower")
    assert prefs.tts_rate() == "-6%"
    learner.handle_meta("talk faster")
    learner.handle_meta("talk faster")
    assert prefs.tts_rate() == "+14%"
    learner.handle_meta("talk at normal speed")
    assert prefs.tts_rate() == "+4%"
    learner.handle_meta("use a female voice")
    assert prefs.tts_voice("en-GB-RyanNeural") == "en-GB-SoniaNeural"
    learner.handle_meta("reset your voice")
    assert prefs.tts_voice("en-GB-RyanNeural") == "en-GB-RyanNeural"
    learner.handle_meta("keep your answers short")
    assert prefs.load()["brief"] is True


def test_vocabulary(learner):
    assert "Madan Gowri" in learner.handle_meta("Learn the name Madan Gowri")[0]
    assert learner.handle_meta("remember the name of my dog is rex") is None  # That's a memory, not a word
    learner.learn_vocabulary([trace("browser_agent", ("youtube_search", {"query": "Kolukkumalai sunrise trek"}))])
    assert learner.preferences.vocabulary()[:2] == ["Kolukkumalai", "Madan Gowri"]
    assert "Kolukkumalai" in learner.preferences.stt_prompt("Hey Appu.")
    assert proper_names("Madan Gowri latest video") == ["Madan Gowri"]


@pytest.mark.parametrize("said, expected", [("goes in it", True), ("yeah right central", True), ("hmm", True),
                                            ("open chrome", False), ("what can you do", False),
                                            ("since to chrome", False), ("tell me a joke about cats", False)])
def test_noise(said, expected):
    assert is_noise(said) is expected


def test_normalize():
    assert normalize("Hey Appu, opened YouTube music please!") == "open youtube music"


# ---------------------------------------------------------------- end to end through the Manager

class BrowserAgent(BaseAgent):
    name = "browser_agent"
    description = "browser"


class ScriptedBrain:
    """Planner sends everything to the browser agent; the agent plays the video and finishes in one turn."""

    def __init__(self):
        self.prompts = []

    def ask(self, prompt, system_prompt=None):
        self.prompts.append(prompt)
        if "Manager" in (system_prompt or ""):
            plan = {"goal": "play", "reply": None, "subtasks": [{"id": 1, "agent": "browser_agent", "instruction": prompt}]}
            return {"status": "success", "reply": json.dumps(plan)}
        return {"status": "success", "reply": json.dumps({"action": "use_tool", "tool": "youtube_play",
                                                          "arguments": {"video": "believer"}, "finish": True})}


def test_manager_learns_then_replays_without_claude(tmp_path):
    calls = []
    regs = make_registries(calls)
    brain = CountingBrain(ScriptedBrain())
    manager = ManagerAgent(brain=brain, agents={"browser_agent": BrowserAgent(brain, regs["browser_agent"])},
                           history=CommandHistory(tmp_path / "h.json"),
                           learner=Learner(tmp_path / "l.json", preferences=Preferences(tmp_path / "p.json")))
    first = manager.handle_request("play believer on youtube")
    assert first["quiet"] and brain.calls == 2  # Planner + one agent turn ("finish" skips the [done] turn)
    second = manager.handle_request("play believer on youtube", source="voice")
    assert brain.calls == 2  # Replayed locally
    assert not second["quiet"] and second["final_answer"] == "Done."  # New recipe: "Done." said aloud at first
    assert manager.history.recent()[0]["route"] == "learned"
    manager.handle_request("play thunder on youtube")
    assert brain.calls == 2 and calls[-1] == ("play", "thunder")


def test_voice_noise_skips_claude(tmp_path):
    brain = CountingBrain(ScriptedBrain())
    manager = ManagerAgent(brain=brain, agents={}, learner=Learner(tmp_path / "l.json", preferences=Preferences(tmp_path / "p.json")))
    assert "didn't catch" in manager.handle_request("goes in it", source="voice")["final_answer"]
    assert brain.calls == 0


# ---------------------------------------------------------------- instant router gaps seen in real use

def test_wake_word_alone_is_answered_locally():
    router = fr.FastRouter()
    assert router.try_handle("Hey Appu, hey Appu.") == "Yes, sir?"
    assert router.try_handle("please") is None


def test_open_site_tab_switches_or_opens(monkeypatch):
    opened = []
    monkeypatch.setattr(fr, "open_url", lambda url: opened.append(url) or {"status": "success"})
    monkeypatch.setattr(fr.tab_tools, "switch_to_tab", lambda name: {"status": "error", "message": "none"})
    router = fr.FastRouter()
    assert router.try_handle("Open YouTube tab.") == "Opening YouTube."
    assert router.try_handle("open a new youtube tab") == "Opening YouTube."
    monkeypatch.setattr(fr.tab_tools, "switch_to_tab", lambda name: {"status": "success", "message": "Switched to YouTube."})
    assert router.try_handle("opened youtube tab") == "Switched to YouTube."
    assert len(opened) == 2


# ---------------------------------------------------------------- "no, I meant X"

def test_correction_maps_misheard_sentence_to_what_was_meant(tmp_path):
    calls = []
    regs = make_registries(calls)
    learner = Learner(tmp_path / "l.json", preferences=Preferences(tmp_path / "p.json"))
    learner.learn("open on note", [("system_agent", [{"tool": "open_app", "arguments": {"app_name": "notepad"}, "status": "success"}])], regs)
    learner.note_request("open on note")
    assert learner.correction("no, I meant open OneNote") == "open OneNote"
    assert learner.resolve_alias("open on note") == "open OneNote"
    assert learner.replay("open on note", regs) is None  # The wrong recipe is gone


def test_correction_needs_a_recent_standalone_request(tmp_path):
    learner = Learner(tmp_path / "l.json", preferences=Preferences(tmp_path / "p.json"))
    assert learner.correction("no I meant spotify") is None  # Nothing to correct
    learner.note_request("play it")
    assert learner.correction("no I meant play believer") == "play believer"
    assert learner.resolve_alias("play it") is None  # "it" depends on context: no shortcut saved
    learner.note_request("open the news")
    learner.last_request = (learner.last_request[0], learner.last_request[1] - 600)
    assert learner.correction("no I meant open the notes") is None  # Too long ago
    assert learner.correction("open youtube") is None


def test_manager_runs_the_corrected_request(tmp_path):
    class Router:
        started_claude_code = False
        last_quiet = True

        def try_handle(self, text):
            return {"open onenote": "Opening OneNote.", "open on note": "Opening Notepad."}.get(text.lower())

    learner = Learner(tmp_path / "l.json", preferences=Preferences(tmp_path / "p.json"))
    manager = ManagerAgent(brain=CountingBrain(ScriptedBrain()), agents={}, fast_router=Router(), learner=learner)
    assert manager.handle_request("open on note")["final_answer"] == "Opening Notepad."
    assert manager.handle_request("no, I meant open OneNote")["final_answer"] == "Opening OneNote."
    assert manager.handle_request("open on note")["final_answer"] == "Opening OneNote."  # Learned the correction


def test_new_recipe_says_done_for_three_replays_then_goes_quiet(tmp_path):
    regs = make_registries([])
    learner = Learner(tmp_path / "l.json", preferences=Preferences(tmp_path / "p.json"))
    learner.learn("open notion please", [trace("system_agent", ("open_app", {"app_name": "notion"}))], regs)
    quiet = []
    for _ in range(5):
        assert learner.replay("open notion please", regs) == "Done."
        quiet.append(learner.last_replay_quiet)
    assert quiet == [False, False, False, True, True]


# ---------------------------------------------------------------- Learned tab: list, rename, delete, top this week

def test_list_rename_and_delete(tmp_path):
    calls = []
    regs = make_registries(calls)
    learner = Learner(tmp_path / "l.json", preferences=Preferences(tmp_path / "p.json"))
    learner.learn("play believer on youtube", [trace("browser_agent", ("youtube_play", {"video": "believer"}))], regs)
    items = learner.list_recipes()
    assert items[0]["kind"] == "pattern" and items[0]["does"] == "youtube_play(video=<believer>)"
    # Renaming a pattern keeps it general when the slot value is still in the new sentence
    assert learner.rename("play believer on youtube", "put believer on youtube")["status"] == "success"
    assert learner.replay("put thunder on youtube", regs) == "Done." and calls[-1] == ("play", "thunder")
    assert learner.rename("missing", "x y")["status"] == "error"
    assert learner.delete("put believer on youtube") and learner.list_recipes() == []


def test_rename_without_slot_value_becomes_fixed(tmp_path):
    calls = []
    regs = make_registries(calls)
    learner = Learner(tmp_path / "l.json", preferences=Preferences(tmp_path / "p.json"))
    learner.learn("play believer on youtube", [trace("browser_agent", ("youtube_play", {"video": "believer"}))], regs)
    learner.rename("play believer on youtube", "my workout song")
    assert learner.replay("my workout song", regs) == "Done." and calls[-1] == ("play", "believer")


def test_top_this_week(tmp_path):
    regs = make_registries([])
    learner = Learner(tmp_path / "l.json", preferences=Preferences(tmp_path / "p.json"))
    learner.learn("open notion please", [trace("system_agent", ("open_app", {"app_name": "notion"}))], regs)
    learner.learn("open spotify please", [trace("system_agent", ("open_app", {"app_name": "spotify"}))], regs)
    for _ in range(4):
        learner.replay("open notion please", regs)
    learner.replay("open spotify please", regs)
    top = learner.top_this_week()
    assert [i["key"] for i in top] == ["open notion"] and top[0]["uses_week"] == 4
