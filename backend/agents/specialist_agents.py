from backend.agents.base_agent import BaseAgent


class SchedulerAgent(BaseAgent):
    """Creates, lists, and cancels reminders, timers, and recurring tasks."""

    name = "scheduler_agent"
    description = "Set reminders and countdown timers (one-time or recurring hourly/daily/weekly), list upcoming reminders, cancel reminders."
    role = "You are Appu's Scheduler Agent. You manage reminders, timers, and recurring tasks."
    extra_rules = [
        "Convert relative times ('in 20 minutes', 'tomorrow at 9am') using the Current time above.",
        "Use add_reminder with in_minutes for relative times, or at='YYYY-MM-DD HH:MM' for clock times.",
        "Use repeat='daily', 'weekly', or 'hourly' only when the user asks for a recurring reminder.",
        "To cancel, call list_reminders first if you don't know the reminder id.",
    ]
    max_steps = 6


class MediaAgent(BaseAgent):
    """Controls volume, media playback, brightness, screenshots, and screen lock."""

    name = "media_agent"
    description = "Change system volume, mute, play/pause/next/previous media, read or set screen brightness, take a screenshot, lock the laptop."
    role = "You are Appu's Media & Display Control Agent for the user's Windows laptop."
    extra_rules = [
        "Each volume step is roughly 2%. 'A bit' means about 5 steps; 'a lot' about 15.",
        "Only lock the screen when the user explicitly asks.",
    ]
    max_steps = 6


class ProductivityAgent(BaseAgent):
    """Manages the clipboard, todo list, quick notes, and focus sessions."""

    name = "productivity_agent"
    description = "Manage the todo list (add/list/complete/remove), save or read quick notes, read or copy text to the clipboard, start focus sessions (optionally closing distracting apps)."
    role = "You are Appu's Productivity Agent. You manage the user's todo list, quick notes, clipboard, and focus sessions."
    extra_rules = [
        "To complete or remove a todo by name, call list_todos first to find its id.",
        "Only close apps when the user asked for focus mode or explicitly requested it.",
    ]
    max_steps = 8
