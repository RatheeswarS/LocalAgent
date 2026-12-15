"""Instant commands never wait behind Claude; every request records its tokens, cost, models and stage timings."""
import json
import threading
import time

from backend.agents.manager_agent import ManagerAgent
from backend.core import telemetry
from backend.core.command_history import CommandHistory, CountingBrain
from backend.providers.claude_cli import usage_of


class Router:
    started_claude_code = False
    last_quiet = True

    def try_handle(self, text):
        return "Paused." if text == "pause the music" else None


class SlowBrain:
    """Blocks inside the planner call until released, like a long browser task."""

    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()

    def ask(self, prompt, system_prompt=None, **_):
        self.entered.set()
        self.release.wait(5)
        return {"status": "success", "usage": {"input_tokens": 1200, "output_tokens": 80}, "cost_usd": 0.012,
                "models": ["claude-sonnet-5-5"],
                "reply": '{"goal": "chat", "subtasks": [{"id": 1, "agent": "direct", "instruction": "hi"}], "reply": "Hello."}'}


def test_instant_command_runs_while_claude_is_busy(tmp_path):
    brain = SlowBrain()
    m = ManagerAgent(brain=CountingBrain(brain), agents={}, fast_router=Router(),
                     history=CommandHistory(tmp_path / "h.json"))
    slow = threading.Thread(target=m.handle_request, args=("research the history of tea",))
    slow.start()
    assert brain.entered.wait(5)
    started = time.time()
    report = m.handle_request("pause the music")
    assert report["final_answer"] == "Paused." and time.time() - started < 1
    brain.release.set()
    slow.join(5)
    items = {i["command"]: i for i in m.history.recent()}
    # The instant command is not blamed for the Claude call that was running beside it
    assert items["pause the music"]["brain_calls"] == 0 and not items["pause the music"]["used_claude"]
    assert items["research the history of tea"]["brain_calls"] == 1


def test_usage_cost_and_model_are_recorded_and_totalled(tmp_path):
    brain = SlowBrain()
    brain.release.set()
    history = CommandHistory(tmp_path / "h.json")
    m = ManagerAgent(brain=CountingBrain(brain), agents={}, history=history)
    report = m.handle_request("tell me a joke")
    item = history.recent()[0]
    assert report["request_id"] == item["id"]
    assert item["usage"]["input_tokens"] == 1200 and item["usage"]["cost_usd"] == 0.012
    assert item["models"] == ["claude-sonnet-5-5"]
    assert "plan" in item["timings"] and "total" in item["timings"]
    today = history.daily_usage(7)[0]
    assert today["calls"] == 1 and today["input_tokens"] == 1200 and today["cost_usd"] == 0.012
    assert today["models"]["claude-sonnet-5-5"] == {"requests": 1, "failed": 0}
    # Daily totals survive a restart (and outlive the 60-command history)
    assert CommandHistory(tmp_path / "h.json").daily_usage(1)[0]["cost_usd"] == 0.012


def test_voice_timings_and_speaking_time_are_saved(tmp_path):
    history = CommandHistory(tmp_path / "h.json")
    m = ManagerAgent(brain=CountingBrain(SlowBrain()), agents={}, fast_router=Router(), history=history)
    report = m.handle_request("pause the music", source="voice", timings={"stt": 1.4})
    history.annotate(report["request_id"], speak=0.8)
    timings = history.recent()[0]["timings"]
    assert timings["stt"] == 1.4 and timings["speak"] == 0.8 and "instant" in timings
    assert timings["total"] >= 1.4


def test_cli_usage_is_parsed():
    data = json.loads('{"result": "hi", "total_cost_usd": 0.0042, "usage": {"input_tokens": 10, "output_tokens": 5, '
                      '"cache_read_input_tokens": 900, "cache_creation_input_tokens": 0}, '
                      '"modelUsage": {"claude-haiku-5-5": {}}}')
    parsed = usage_of(data)
    assert parsed["cost_usd"] == 0.0042 and parsed["models"] == ["claude-haiku-5-5"]
    assert parsed["usage"]["cache_read_input_tokens"] == 900
    assert usage_of({})["usage"]["input_tokens"] == 0


def test_stage_timer_adds_repeats():
    stats = telemetry.begin()
    telemetry.record_stage("think:web_agent", 1.0)
    telemetry.record_stage("think:web_agent", 2.5)
    assert stats.timings() == {"think:web_agent": 3.5}
