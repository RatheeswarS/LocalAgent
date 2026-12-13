"""Every command is recorded with how it was handled: instantly, or with the Claude brain."""
import time

from backend.agents.manager_agent import ManagerAgent
from backend.core.command_history import CommandHistory, CountingBrain
from backend.tools.registry import ToolRegistry


class Brain:
    def ask(self, prompt, system_prompt=None):
        return {"status": "success", "reply": '{"goal": "chat", "subtasks": [{"id": 1, "agent": "direct", "instruction": "hi"}], "reply": "Hello there."}'}


class Router:
    started_claude_code = False

    def try_handle(self, text):
        return "Opening YouTube." if text == "open youtube" else None


def manager(tmp_path):
    return ManagerAgent(brain=CountingBrain(Brain()), agents={}, fast_router=Router(),
                        history=CommandHistory(tmp_path / "history.json"))


def test_instant_command_does_not_use_claude(tmp_path):
    m = manager(tmp_path)
    m.handle_request("open youtube", source="voice")
    item = m.history.recent()[0]
    assert item["route"] == "instant" and item["used_claude"] is False and item["brain_calls"] == 0
    assert item["source"] == "voice" and item["command"] == "open youtube"


def test_ai_question_is_marked_claude(tmp_path):
    m = manager(tmp_path)
    m.handle_request("tell me a fun fact about owls")
    item = m.history.recent()[0]
    assert item["route"] == "claude" and item["used_claude"] and item["brain_calls"] >= 1
    assert m.history.summary() == {"total": 1, "instant": 0, "claude": 1, "local": 0}


def test_confirmation_is_local_and_pin_is_hidden(tmp_path, monkeypatch):
    monkeypatch.setenv("APPU_PIN", "482915")
    m = manager(tmp_path)
    registry = ToolRegistry()
    registry.register("edit_user_file", lambda **a: {"status": "success", "message": "Updated."}, "edit", pin=True)
    m.pending = {"registry": registry, "tool": "edit_user_file", "arguments": {}, "agent": "file_agent",
                 "description": "change notes.txt", "created": time.time(), "needs_pin": True}
    m.handle_request("482915")
    item = m.history.recent()[0]
    assert item["route"] == "confirmation" and not item["used_claude"] and "482915" not in item["command"]


def test_confirmed_laptop_task_counts_as_claude(tmp_path):
    m = manager(tmp_path)
    registry = ToolRegistry()
    registry.register("run_laptop_task", lambda **a: {"status": "success", "message": "Done."}, "task", risky=True)
    m.pending = {"registry": registry, "tool": "run_laptop_task", "arguments": {"task": "x"}, "agent": "operator_agent",
                 "description": "x", "created": time.time(), "needs_pin": False}
    m.handle_request("confirm")
    item = m.history.recent()[0]
    assert item["route"] == "confirmation" and item["used_claude"] and item["claude_code"]


def test_history_survives_restart_and_is_newest_first(tmp_path):
    first = CommandHistory(tmp_path / "h.json")
    first.add({"command": "one", "route": "instant"})
    first.add({"command": "two", "route": "claude", "used_claude": True})
    again = CommandHistory(tmp_path / "h.json")
    assert [i["command"] for i in again.recent()] == ["two", "one"]
    assert again.summary() == {"total": 2, "instant": 1, "claude": 1, "local": 0}


class ActionBrain:
    """Planner sends work to an agent; the agent reports [done]."""

    def ask(self, prompt, system_prompt=None):
        if "Decide your next JSON action" in prompt:
            return {"status": "success", "reply": '{"action": "final_answer", "message": "[done]"}'}
        return {"status": "success", "reply": '{"goal": "act", "subtasks": [{"id": 1, "agent": "system_agent", "instruction": "switch to vs code"}], "reply": null}'}


def test_successful_action_through_claude_is_quiet(tmp_path):
    from backend.agents.system_agent import SystemAgent

    brain = CountingBrain(ActionBrain())
    agents = {"system_agent": SystemAgent(brain=brain, registry=ToolRegistry())}
    m = ManagerAgent(brain=brain, agents=agents, fast_router=Router(), history=CommandHistory(tmp_path / "h.json"))
    report = m.handle_request("please bring my editor forward")
    assert report["quiet"] is True and report["final_answer"] == "Done."


def test_instant_quiet_flag_passes_through(tmp_path):
    class QuietRouter(Router):
        last_quiet = True
    m = ManagerAgent(brain=CountingBrain(Brain()), agents={}, fast_router=QuietRouter(), history=CommandHistory(tmp_path / "h.json"))
    assert m.handle_request("open youtube")["quiet"] is True
