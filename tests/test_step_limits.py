"""Step limits leave room for multi-step browser tasks (e.g. find a WhatsApp chat and send a message)."""
from backend.agents.base_agent import BaseAgent
from backend.agents.specialist_agents import BrowserAgent
from backend.tools.registry import ToolRegistry


def test_default_step_limit_raised():
    assert BaseAgent.max_steps == 20
    assert BaseAgent(brain=None, registry=ToolRegistry()).max_steps == 20


def test_browser_agent_step_limit_raised():
    assert BrowserAgent.max_steps == 16
    assert BrowserAgent(brain=None, registry=ToolRegistry()).max_steps == 16


def test_explicit_override_still_wins():
    assert BrowserAgent(brain=None, registry=ToolRegistry(), max_steps=4).max_steps == 4
