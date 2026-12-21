"""How many think/act steps an agent may take on one request: the only place this is defined.

APPU_MAX_STEPS in .env sets the general limit (default 60). Agents listed in AGENT_STEPS have their own default
because their jobs are shorter; the setting scales them in proportion (APPU_MAX_STEPS=120 doubles every limit).
The limit is always finite, so a runaway loop still stops.
"""
import os

DEFAULT_MAX_STEPS = 60
HARD_MAX_STEPS = 200  # APPU_MAX_STEPS can never go above this

AGENT_STEPS = {
    "browser_agent": 48,  # Multi-step page tasks (find a WhatsApp chat, open it, type, send) need room
    "file_agent": 36,
    "system_agent": 30,
    "web_agent": 24,
    "email_agent": 24,
    "productivity_agent": 24,
    "scheduler_agent": 18,
    "media_agent": 18,
    "leetcode_agent": 18,
    "developer_agent": 18,
    "operator_agent": 9,  # Each step can be a whole laptop task of up to 10 minutes
}


def max_steps_setting() -> int:
    """APPU_MAX_STEPS, kept between 1 and HARD_MAX_STEPS. Anything that isn't a whole number means the default."""
    try:
        wanted = int(os.getenv("APPU_MAX_STEPS", "").strip())
    except ValueError:
        return DEFAULT_MAX_STEPS
    return min(max(wanted, 1), HARD_MAX_STEPS)


def step_limit(agent_name: str) -> int:
    """The step limit for one agent under the current setting."""
    base = AGENT_STEPS.get(agent_name, DEFAULT_MAX_STEPS)
    return max(1, round(base * max_steps_setting() / DEFAULT_MAX_STEPS))
