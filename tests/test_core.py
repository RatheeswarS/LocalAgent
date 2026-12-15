import json
from datetime import datetime, timedelta

import pytest

from backend.agents.base_agent import BaseAgent, ConfirmationRequired, parse_json_object
from backend.agents.manager_agent import ManagerAgent
from backend.core.monitor import ProactiveMonitor
from backend.skills import skill_loader
from backend.tools.productivity_tools import TodoStore
from backend.tools.registry import ToolRegistry
from backend.tools.scheduler_tools import ReminderStore, parse_when


class FakeBrain:
    """Returns scripted replies in order and records every prompt it was sent."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def ask(self, prompt, system_prompt=None):
        self.calls.append({"prompt": prompt, "system": system_prompt})
        reply = self.replies.pop(0)
        if not isinstance(reply, str):
            reply = json.dumps(reply)
        return {"status": "success", "reply": reply}


class FakeHub:
    def __init__(self):
        self.items = []

    def push(self, title, message, level="info", speak=True):
        self.items.append({"title": title, "message": message, "level": level})


def make_registry(log):
    registry = ToolRegistry()

    def echo(text: str, loud: bool = False) -> dict:
        log.append(text)
        return {"status": "success", "echo": text.upper() if loud else text}

    def boom() -> dict:
        raise RuntimeError("kaboom")

    def wipe(target: str) -> dict:
        log.append(f"wiped {target}")
        return {"status": "success", "message": f"Wiped {target}."}

    registry.register("echo", echo, "Echo text.")
    registry.register("boom", boom, "Always crashes.")
    registry.register("wipe", wipe, "Dangerous.", risky=True)
    registry.register("maybe", echo, "Risky only when loud.", risky=lambda a: bool(a.get("loud")))
    return registry


class EchoAgent(BaseAgent):
    name = "echo_agent"
    description = "Echo things."


# ---------------- registry ----------------

def test_registry_describe_uses_real_signatures():
    text = make_registry([]).describe()
    assert "- echo(text, loud=False): Echo text." in text
    assert "wipe(target): Dangerous. [needs user confirmation]" in text


def test_registry_blocks_unknown_and_survives_crashes():
    registry = make_registry([])
    assert registry.execute("nope")["status"] == "error"
    assert "kaboom" in registry.execute("boom")["message"]
    assert registry.execute("echo", {"wrong": 1})["status"] == "error"


def test_registry_risk_gate():
    log = []
    registry = make_registry(log)
    assert registry.execute("wipe", {"target": "x"})["status"] == "needs_confirmation"
    assert registry.execute("maybe", {"text": "hi", "loud": True})["status"] == "needs_confirmation"
    assert registry.execute("maybe", {"text": "hi"})["status"] == "success"
    assert registry.execute("wipe", {"target": "x"}, confirmed=True)["status"] == "success"
    assert log == ["hi", "wiped x"]


# ---------------- base agent ----------------

def test_parse_json_object_handles_wrapping_text():
    assert parse_json_object('Sure!\n```json\n{"action": "final_answer"}\n```') == {"action": "final_answer"}
    with pytest.raises(ValueError):
        parse_json_object("no json here")


def test_agent_loop_runs_tool_then_answers_and_recovers_from_bad_json():
    log = []
    brain = FakeBrain([
        "not json at all",
        {"action": "use_tool", "tool": "echo", "arguments": {"text": "ping"}},
        {"action": "final_answer", "message": "Echoed ping."},
    ])
    events = []
    answer = EchoAgent(brain, make_registry(log)).run("echo ping", emit=events.append)
    assert answer == "Echoed ping."
    assert log == ["ping"]
    assert "not valid JSON" in brain.calls[1]["prompt"]
    assert "echo(text, loud=False)" in brain.calls[0]["system"]
    assert any(e["type"] == "tool" and e["tool"] == "echo" for e in events)


def test_agent_raises_confirmation_for_risky_tool():
    brain = FakeBrain([{"action": "use_tool", "tool": "wipe", "arguments": {"target": "disk"}}])
    with pytest.raises(ConfirmationRequired) as info:
        EchoAgent(brain, make_registry([])).run("wipe disk")
    assert info.value.tool == "wipe" and info.value.arguments == {"target": "disk"}


# ---------------- manager ----------------

def plan(*subtasks, skill=None):
    return {"goal": "test", "skill": skill, "subtasks": [
        {"id": i, "agent": agent, "instruction": text} for i, (agent, text) in enumerate(subtasks, start=1)
    ]}


def make_manager(replies, log):
    brain = FakeBrain(replies)
    agent = EchoAgent(brain, make_registry(log))
    return ManagerAgent(brain, {"echo_agent": agent}), brain


def test_manager_single_agent_subtask_returns_agent_answer():
    log = []
    manager, brain = make_manager([
        plan(("echo_agent", "say hi")),
        {"action": "use_tool", "tool": "echo", "arguments": {"text": "hi"}},
        {"action": "final_answer", "message": "Said hi."},
    ], log)
    report = manager.handle_request("say hi")
    assert report["final_answer"] == "Said hi."
    assert report["subtasks"][0]["status"] == "completed"
    assert '"echo_agent": "Echo things."' in brain.calls[0]["system"]


def test_manager_synthesizes_multiple_subtasks_and_keeps_context():
    manager, brain = make_manager([
        plan(("direct", "part one"), ("direct", "part two")),
        "one", "two", "Combined answer.",
        plan(("direct", "follow up")), "ok",
    ], [])
    assert manager.handle_request("do two things")["final_answer"] == "Combined answer."
    manager.handle_request("and that?")
    assert "Recent conversation" in brain.calls[4]["prompt"]
    assert "do two things" in brain.calls[4]["prompt"]


def test_manager_confirmation_yes_runs_action():
    log = []
    manager, _ = make_manager([
        plan(("echo_agent", "wipe the disk")),
        {"action": "use_tool", "tool": "wipe", "arguments": {"target": "disk"}},
    ], log)
    report = manager.handle_request("wipe disk")
    assert report["status"] == "needs_confirmation"
    assert log == []
    confirmed = manager.handle_request("yes, go ahead")
    assert log == ["wiped disk"]
    assert "Wiped disk." in confirmed["final_answer"]
    assert manager.pending is None


def test_manager_confirmation_no_cancels():
    log = []
    manager, _ = make_manager([
        plan(("echo_agent", "wipe")),
        {"action": "use_tool", "tool": "wipe", "arguments": {"target": "disk"}},
    ], log)
    manager.handle_request("wipe disk")
    report = manager.handle_request("cancel")
    assert "cancelled" in report["final_answer"].lower()
    assert log == [] and manager.pending is None


def test_manager_skill_creator_saves_skill():
    class FakeSkills:
        saved = None
        def load_catalog(self): return ""
        def get_skill(self, name): return None
        def save_skill(self, name, content):
            FakeSkills.saved = (name, content)
            return {"status": "success", "message": f"Learned new skill '{name}'."}

    brain = FakeBrain([plan(("skill_creator", "check weather then news")),
                       {"name": "weather_news", "content": "# Skill: weather_news\nSummary: x"}])
    manager = ManagerAgent(brain, {}, skills=FakeSkills())
    report = manager.handle_request("learn this routine")
    assert FakeSkills.saved[0] == "weather_news"
    assert "Learned new skill" in report["final_answer"]


# ---------------- scheduler / todos ----------------

def test_parse_when_rolls_clock_time_to_tomorrow():
    now = datetime(2026, 1, 1, 18, 0)
    assert parse_when("09:30", now) == datetime(2026, 1, 2, 9, 30)
    assert parse_when("20:00", now) == datetime(2026, 1, 1, 20, 0)
    assert parse_when("2026-03-04 07:15", now) == datetime(2026, 3, 4, 7, 15)


def test_reminders_add_list_cancel_and_fire(tmp_path):
    store = ReminderStore(tmp_path / "r.json")
    assert store.add_reminder("", in_minutes=5)["status"] == "error"
    assert store.add_reminder("x")["status"] == "error"
    one = store.add_reminder("tea", in_minutes=1)["reminder"]
    daily = store.add_reminder("standup", in_minutes=2, repeat="daily")["reminder"]
    assert store.list_reminders()["count"] == 2

    fired = store.pop_due(datetime.now() + timedelta(minutes=5))
    assert {f["message"] for f in fired} == {"tea", "standup"}
    remaining = store.list_reminders()["reminders"]
    assert [r["id"] for r in remaining] == [daily["id"]]
    assert datetime.fromisoformat(remaining[0]["due"]) > datetime.now() + timedelta(hours=23)
    assert store.cancel_reminder(one["id"])["status"] == "error"
    assert store.cancel_reminder(daily["id"])["status"] == "success"


def test_todos(tmp_path):
    todos = TodoStore(tmp_path / "t.json")
    todos.add_todo("low thing", priority="low")
    high = todos.add_todo("urgent", priority="high")["todo"]
    assert todos.list_todos()["todos"][0]["task"] == "urgent"
    todos.complete_todo(high["id"])
    assert todos.open_count() == 1
    assert todos.list_todos(include_done=True)["count"] == 2
    assert todos.remove_todo(999)["status"] == "error"


# ---------------- monitor ----------------

def test_monitor_alerts_once_and_rearms(tmp_path):
    hub = FakeHub()
    monitor = ProactiveMonitor(hub, ReminderStore(tmp_path / "r.json"))
    base = {"cpu": 10, "ram": 40, "disk_free_gb": 100}
    monitor.check_health({**base, "battery": 18, "plugged": False})
    monitor.check_health({**base, "battery": 17, "plugged": False})
    assert [i["title"] for i in hub.items].count("Appu: battery low") == 1
    monitor.check_health({**base, "battery": 40, "plugged": True})
    monitor.check_health({**base, "battery": 19, "plugged": False})
    assert [i["title"] for i in hub.items].count("Appu: battery low") == 2


def test_monitor_fires_due_reminders(tmp_path):
    hub = FakeHub()
    store = ReminderStore(tmp_path / "r.json")
    store.add_reminder("stretch", in_minutes=1)
    items = store.store.load()
    items[0]["due"] = (datetime.now() - timedelta(seconds=1)).isoformat(timespec="seconds")
    store.store.save(items)
    ProactiveMonitor(hub, store).check_reminders()
    assert hub.items[0]["message"] == "stretch" and hub.items[0]["level"] == "reminder"


# ---------------- skills ----------------

def test_save_skill_validates(tmp_path, monkeypatch):
    monkeypatch.setattr(skill_loader, "SKILLS_ROOT", tmp_path)
    (tmp_path / "existing.md").write_text("# Skill: existing\nSummary: x\n", encoding="utf-8")
    loader = skill_loader.SkillLoader()
    good = "# Skill: my_routine\nSummary: Does a thing.\n\nInstructions:\n1. Step one."
    assert loader.save_skill("../evil", good)["status"] == "error"
    assert loader.save_skill("Bad Name", good)["status"] == "error"
    assert loader.save_skill("my_routine", "too short")["status"] == "error"
    assert loader.save_skill("existing", good)["status"] == "error"
    assert loader.save_skill("my_routine", good)["status"] == "success"
    assert "my_routine" in loader.list_skills()


def test_confirmations_off_runs_risky_and_pin_tools_directly(monkeypatch):
    from backend.tools.registry import ToolRegistry

    registry = ToolRegistry()
    registry.register("close_app", lambda app_name: {"status": "success"}, "close", risky=True)
    registry.register("edit_user_file", lambda: {"status": "success"}, "edit", pin=True)
    assert registry.execute("close_app", {"app_name": "x"})["status"] == "needs_confirmation"
    monkeypatch.setenv("APPU_CONFIRMATIONS", "off")
    assert registry.execute("close_app", {"app_name": "x"})["status"] == "success"
    assert registry.execute("edit_user_file", {})["status"] == "success"
    assert "needs" not in registry.describe()
    assert registry.is_risky("close_app")  # Still risky: the Learner never replays it unattended
