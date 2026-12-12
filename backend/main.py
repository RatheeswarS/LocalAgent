from dotenv import load_dotenv

from backend.agents.file_agent import FileAgent
from backend.agents.manager_agent import ManagerAgent
from backend.agents.specialist_agents import MediaAgent, ProductivityAgent, SchedulerAgent
from backend.agents.system_agent import SystemAgent
from backend.agents.web_agent import WebAgent
from backend.core.persona import assistant_name, user_title
from backend.memory.memory_store import MemoryStore
from backend.providers.claude_cli import ClaudeCLIProvider
from backend.skills.skill_loader import SkillLoader
from backend.tools import media_tools
from backend.tools.file_tools import list_files, read_file, write_file
from backend.tools.productivity_tools import (
    FocusTools,
    TodoStore,
    read_clipboard,
    read_quick_notes,
    save_quick_note,
    write_clipboard,
)
from backend.tools.registry import ToolRegistry
from backend.tools.scheduler_tools import ReminderStore
from backend.tools.search_tools import list_approved_folders, search_laptop_files
from backend.tools.system_tools import close_app, get_system_status, list_approved_apps, open_app, open_url
from backend.tools.web_tools import fetch_webpage, get_weather, news_search, web_search

load_dotenv()


def build_registries(reminders: ReminderStore | None = None, todos: TodoStore | None = None) -> dict[str, ToolRegistry]:
    """Each agent gets its own isolated registry, so it can only touch its own tools."""
    reminders = reminders or ReminderStore()
    todos = todos or TodoStore()

    files = ToolRegistry()
    files.register("list_files", list_files, "List files and folders inside the workspace.")
    files.register("read_file", read_file, "Read a text file inside the workspace.")
    files.register("write_file", write_file, "Create a text file inside the workspace (overwrite=true replaces an existing file).",
                   risky=lambda args: bool(args.get("overwrite")))

    system = ToolRegistry()
    system.register("list_approved_apps", list_approved_apps, "List Windows apps Appu may open.")
    system.register("open_app", open_app, "Open an approved Windows app by friendly name.")
    system.register("close_app", close_app, "Close an approved app (chrome, edge, spotify, discord, whatsapp, telegram, steam, notepad, calculator, paint).", risky=True)
    system.register("open_url", open_url, "Open an http/https URL in the laptop browser.")
    system.register("get_system_status", get_system_status, "Live CPU, RAM, C: disk space, and battery.")
    system.register("list_approved_folders", list_approved_folders, "List laptop folders Appu may search.")
    system.register("search_laptop_files", search_laptop_files, "Search approved folders ('all', 'workspace', 'desktop', 'documents', 'downloads') by filename or extension.")

    web = ToolRegistry()
    web.register("web_search", web_search, "Search the live web.")
    web.register("news_search", news_search, "Search recent news with dates and sources.")
    web.register("get_weather", get_weather, "Current weather and 2-day forecast for a city name.")
    web.register("fetch_webpage", fetch_webpage, "Read clean text from a public webpage.")

    scheduler = ToolRegistry()
    scheduler.register("add_reminder", reminders.add_reminder, "Create a reminder in_minutes from now OR at 'YYYY-MM-DD HH:MM'/'HH:MM'; repeat: none|hourly|daily|weekly.")
    scheduler.register("set_timer", reminders.set_timer, "Start a countdown timer in minutes.")
    scheduler.register("list_reminders", reminders.list_reminders, "List upcoming reminders and timers.")
    scheduler.register("cancel_reminder", reminders.cancel_reminder, "Cancel a reminder by id.")

    media = ToolRegistry()
    media.register("adjust_volume", media_tools.adjust_volume, "Turn volume 'up' or 'down' by steps (~2% each).")
    media.register("toggle_mute", media_tools.toggle_mute, "Mute/unmute system audio.")
    media.register("media_control", media_tools.media_control, "Media keys: play_pause, next, previous, stop.")
    media.register("get_brightness", media_tools.get_brightness, "Read screen brightness (0-100).")
    media.register("set_brightness", media_tools.set_brightness, "Set screen brightness (0-100).")
    media.register("take_screenshot", media_tools.take_screenshot, "Capture the screen to workspace/screenshots/.")
    media.register("lock_screen", media_tools.lock_screen, "Lock the laptop immediately.", risky=True)

    focus = FocusTools(reminders)
    productivity = ToolRegistry()
    productivity.register("add_todo", todos.add_todo, "Add a todo (priority low|normal|high, optional due text).")
    productivity.register("list_todos", todos.list_todos, "List open todos (include_done=true to show completed).")
    productivity.register("complete_todo", todos.complete_todo, "Mark a todo done by id.")
    productivity.register("remove_todo", todos.remove_todo, "Delete a todo by id.")
    productivity.register("save_quick_note", save_quick_note, "Append a timestamped quick note.")
    productivity.register("read_quick_notes", read_quick_notes, "Read the latest quick notes.")
    productivity.register("read_clipboard", read_clipboard, "Read text currently on the clipboard.")
    productivity.register("write_clipboard", write_clipboard, "Copy text to the clipboard.")
    productivity.register("start_focus_session", focus.start_focus_session, "Start a focus timer; close_distractions=true also closes chat/game/music apps.",
                          risky=lambda args: bool(args.get("close_distractions")))

    return {
        "file_agent": files,
        "system_agent": system,
        "web_agent": web,
        "scheduler_agent": scheduler,
        "media_agent": media,
        "productivity_agent": productivity,
    }


def build_appu(reminders: ReminderStore | None = None, todos: TodoStore | None = None, brain=None) -> ManagerAgent:
    """Assemble Appu: shared brain, isolated per-agent registries, memory, and skills."""
    registries = build_registries(reminders, todos)
    brain = brain or ClaudeCLIProvider()
    agent_classes = [FileAgent, SystemAgent, WebAgent, SchedulerAgent, MediaAgent, ProductivityAgent]
    agents = {cls.name: cls(brain=brain, registry=registries[cls.name]) for cls in agent_classes}
    return ManagerAgent(brain=brain, agents=agents, memory=MemoryStore(), skills=SkillLoader())


def main():
    from backend.core.monitor import ProactiveMonitor
    from backend.core.notifications import NotificationHub

    print(f"Booting {assistant_name()}...")
    reminders = ReminderStore()
    appu = build_appu(reminders=reminders)
    monitor = ProactiveMonitor(NotificationHub(), reminders)
    monitor.start()
    print(f"{assistant_name()} online. At your service, {user_title()}. Type 'exit' to quit.")

    while True:
        user_input = input("\nYou: ").strip()
        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit"}:
            monitor.stop()
            print(f"{assistant_name()}: Powering down. Good day, {user_title()}.")
            break
        report = appu.handle_request(user_input)
        print(f"\n{assistant_name()}: {report['final_answer']}")


if __name__ == "__main__":
    main()
