"""Step limits: one setting for every agent, always finite, and a resumable report when one is reached."""
import json

import pytest

from backend.agents.base_agent import BaseAgent
from backend.agents.manager_agent import ManagerAgent
from backend.agents.specialist_agents import BrowserAgent, OperatorAgent
from backend.core.step_limits import AGENT_STEPS, HARD_MAX_STEPS, step_limit
from backend.tools.registry import ToolRegistry

STEP = {"action": "use_tool", "tool": "echo", "arguments": {"text": "ping"}}
PROGRESS = {"completed": "Opened the chat.", "remaining": "Send the message."}


class Brain:
    """Scripted replies in order; records prompts."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    def ask(self, prompt, system_prompt=None):
        self.prompts.append(prompt)
        reply = self.replies.pop(0)
        return {"status": "success", "reply": reply if isinstance(reply, str) else json.dumps(reply)}


class EchoAgent(BaseAgent):
    name = "echo_agent"
    description = "Echo things."


def echo_registry():
    registry = ToolRegistry()
    registry.register("echo", lambda text: {"status": "success", "echo": text}, "Echo text.")
    registry.register("wipe", lambda: {"status": "success", "message": "Wiped."}, "Dangerous.", risky=True)
    return registry


def plan(*instructions):
    return {"goal": "g", "skill": None, "reply": None, "subtasks": [
        {"id": i, "agent": "echo_agent", "instruction": text} for i, text in enumerate(instructions, start=1)]}


def make_manager(*replies, max_steps=2, **kwargs):
    brain = Brain(*replies)
    return ManagerAgent(brain, {"echo_agent": EchoAgent(brain, echo_registry(), max_steps=max_steps)}, **kwargs), brain


# ---------------- the setting ----------------

@pytest.mark.parametrize("agent, limit", [(BaseAgent, 60), (BrowserAgent, 48), (OperatorAgent, 9)])
def test_default_limits_are_three_times_the_old_ones(agent, limit):
    assert agent(brain=None, registry=ToolRegistry()).max_steps == limit


def test_one_setting_scales_every_agent(monkeypatch):
    monkeypatch.setenv("APPU_MAX_STEPS", "120")
    assert step_limit("anything_else") == 120
    assert all(step_limit(name) == 2 * steps for name, steps in AGENT_STEPS.items())


@pytest.mark.parametrize("value, limit", [("", 60), ("lots", 60), ("inf", 60), ("0", 1), ("-5", 1), ("999999", HARD_MAX_STEPS)])
def test_setting_always_gives_a_finite_limit(monkeypatch, value, limit):
    monkeypatch.setenv("APPU_MAX_STEPS", value)
    assert step_limit("agent") == limit
    assert all(1 <= step_limit(name) <= HARD_MAX_STEPS for name in AGENT_STEPS)


def test_explicit_override_still_wins():
    assert BrowserAgent(brain=None, registry=ToolRegistry(), max_steps=4).max_steps == 4


def test_every_registered_agent_name_is_real():
    from backend.main import build_registries
    assert set(AGENT_STEPS) <= set(build_registries())


# ---------------- the report ----------------

def test_runaway_loop_stops_and_reports_progress():
    brain = Brain(STEP, STEP, PROGRESS)
    agent = EchoAgent(brain, echo_registry(), max_steps=2)
    answer = agent.run("message Sam")
    assert "maximum step limit (2 steps)" in answer
    assert "Completed: Opened the chat." in answer and "Remaining: Send the message." in answer
    assert len(brain.prompts) == 3  # Two steps and one progress report, then it stops
    assert "Step 2: Called echo" in agent.unfinished_progress


def test_report_falls_back_to_facts_when_the_brain_cannot_summarize():
    answer = EchoAgent(Brain(STEP, "not json"), echo_registry(), max_steps=1).run("x")
    assert "These actions worked: echo." in answer and "Remaining: " in answer
    answer = EchoAgent(Brain("junk", "not json"), echo_registry(), max_steps=1).run("x")
    assert "No action succeeded." in answer


def test_finished_run_clears_old_progress():
    agent = EchoAgent(Brain(STEP, PROGRESS, {"action": "final_answer", "message": "ok"}), echo_registry(), max_steps=1)
    agent.run("x")
    assert agent.unfinished_progress
    assert agent.run("x") == "ok" and agent.unfinished_progress is None


# ---------------- resuming ----------------

class MusicRouter:
    """Like the real router: 'continue' means the music."""
    last_quiet = False

    def try_handle(self, text):
        return "Resuming." if text in {"continue", "pause"} else None


@pytest.mark.parametrize("phrase", ["continue", "Continue the task.", "please carry on with the rest"])
def test_continue_resumes_from_the_progress(phrase):
    manager, brain = make_manager(plan("message Sam"), STEP, STEP, PROGRESS,
                                  plan("send it"), {"action": "final_answer", "message": "Sent."}, fast_router=MusicRouter())
    report = manager.handle_request("message Sam")
    assert report["subtasks"][0]["status"] == "incomplete" and not report["quiet"]
    assert manager.handle_request(phrase)["final_answer"] == "Sent."
    for prompt in brain.prompts[4:6]:  # Both the planner and the agent see where it stopped
        assert "Original request: message Sam" in prompt
        assert "Remaining: Send the message." in prompt and "Step 2: Called echo" in prompt
    assert manager.unfinished is None


def test_bare_continue_means_music_once_the_conversation_moved_on():
    manager, _ = make_manager(plan("message Sam"), STEP, STEP, PROGRESS, fast_router=MusicRouter())
    assert manager.handle_request("continue")["final_answer"] == "Resuming."  # Nothing unfinished yet
    manager.handle_request("message Sam")
    manager.handle_request("pause")
    assert manager.handle_request("continue")["final_answer"] == "Resuming."
    assert manager._wants_resume("continue the task")
    manager.unfinished["created"] -= 3600
    assert not manager._wants_resume("continue the task")


def test_resuming_twice_keeps_the_original_request_and_earlier_progress():
    second = {"completed": "Typed the message.", "remaining": "Press send."}
    manager, _ = make_manager(plan("a"), STEP, STEP, PROGRESS, plan("b"), STEP, STEP, second)
    manager.handle_request("message Sam")
    manager.handle_request("continue the task")
    assert manager.unfinished["request"] == "message Sam"
    assert "Opened the chat." in manager.unfinished["progress"] and "Press send." in manager.unfinished["progress"]


def test_confirmation_while_resuming_keeps_the_progress():
    manager, _ = make_manager(plan("a"), STEP, STEP, PROGRESS,
                              plan("b"), {"action": "use_tool", "tool": "wipe", "arguments": {}})
    manager.handle_request("message Sam")
    assert manager.handle_request("continue the task")["status"] == "needs_confirmation"
    assert manager._wants_resume("continue the task")


def test_unfinished_work_is_never_summed_up_as_done():
    manager, _ = make_manager(plan("a", "b"), STEP, STEP, PROGRESS,
                              {"action": "final_answer", "message": "[done]"}, "[done]")
    report = manager.handle_request("two things")
    assert "Remaining: Send the message." in report["final_answer"] and not report["quiet"]


def test_steps_that_finish_an_earlier_task_are_not_learned(monkeypatch):
    manager, _ = make_manager(plan("a"), STEP, STEP, PROGRESS, plan("b"), {**STEP, "finish": True})
    manager.handle_request("message Sam")
    learned = []
    manager.learner = object()
    monkeypatch.setattr(manager, "_learn", lambda request, ran, traces, replayable: learned.append(replayable))
    assert manager.handle_request("continue the task")["final_answer"] == "Done."
    assert learned == [False]
