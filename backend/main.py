import truststore
from dotenv import load_dotenv

from backend.agents.file_agent import FileAgent
from backend.agents.fast_router import FastRouter, youtube_top_result
from backend.agents.manager_agent import ManagerAgent
from backend.agents.specialist_agents import (
    BrowserAgent,
    DeveloperAgent,
    EmailAgent,
    LeetCodeAgent,
    MediaAgent,
    OperatorAgent,
    ProductivityAgent,
    SchedulerAgent,
)
from backend.agents.system_agent import SystemAgent
from backend.agents.web_agent import WebAgent
from backend.core.persona import assistant_name, user_title
from backend.memory.memory_store import MemoryStore
from backend.providers.claude_cli import ClaudeCLIProvider
from backend.skills.skill_loader import SkillLoader
from backend.tools import email_tools, media_tools
from backend.tools.browser_tools import BrowserController, get_active_chrome_tab
from backend.tools.chrome_tabs import close_chrome_tab, close_other_chrome_tabs, list_chrome_tabs, switch_chrome_tab
from backend.tools.tab_tools import browser_shortcut, switch_to_window, type_in_address_bar
from backend.tools.dev_tools import SelfUpgrader, git_commit, git_push, git_status, run_laptop_task
from backend.tools.file_tools import list_files, read_file, write_file
from backend.core.command_history import CommandHistory, CountingBrain
from backend.core.learner import Learner
from backend.tools.user_files import edit_user_file, find_user_files, list_user_folder, read_user_file, write_user_file
from backend.tools.practice_tools import PracticeSheet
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

truststore.inject_into_ssl()  # Trust Windows certificates (antivirus/corporate HTTPS scanning)
from backend.core.netfix import prefer_ipv4  # noqa: E402
prefer_ipv4()
load_dotenv()


def play_on_youtube(query: str) -> dict:
    """Find the top YouTube video for `query` and play it in the user's default browser."""
    found = youtube_top_result(query)
    if not found:
        return {"status": "error", "message": f"No YouTube video found for '{query}'."}
    url, title = found
    from backend.tools import chrome_bridge
    if chrome_bridge.shared().connected():  # Play in the current Chrome window (reuses a YouTube tab in front)
        played = chrome_bridge.shared().call("youtube_play", video=url)
        if played.get("status") == "success":
            return {**played, "title": title, "url": url}
    opened = open_url(url)
    return {**opened, "title": title, "url": url}


def build_registries(reminders: ReminderStore | None = None, todos: TodoStore | None = None,
                     upgrader: SelfUpgrader | None = None, browser: BrowserController | None = None,
                     practice: PracticeSheet | None = None) -> dict[str, ToolRegistry]:
    """Each agent gets its own isolated registry, so it can only touch its own tools."""
    reminders = reminders or ReminderStore()
    todos = todos or TodoStore()
    upgrader = upgrader or SelfUpgrader()
    browser = browser or BrowserController()
    practice = practice or PracticeSheet()

    files = ToolRegistry()
    files.register("list_files", list_files, "List files and folders inside the workspace.")
    files.register("read_file", read_file, "Read a text file inside the workspace.")
    files.register("write_file", write_file, "Create a text file inside the workspace (overwrite=true replaces an existing file).",
                   risky=lambda args: bool(args.get("overwrite")))
    files.register("read_user_file", read_user_file, "Read a text file anywhere in the user's folder: 'appu/...' (Appu's code), 'desktop/...', 'documents/...', 'downloads/...', or a full path. Long files: use start_line.")
    files.register("list_user_folder", list_user_folder, "List a folder in the user's folder ('' = home, 'appu/backend', 'documents').")
    files.register("find_user_files", find_user_files, "Find files by part of their name in the user's folder (optionally inside folder_path).")
    files.register("edit_user_file", edit_user_file, "Replace exact text in a file in the user's folder (original backed up).", pin=True)
    files.register("write_user_file", write_user_file, "Create a file in the user's folder, or replace one with overwrite=true (backed up).", pin=True)

    system = ToolRegistry()
    system.register("list_approved_apps", list_approved_apps, "List Windows apps Appu may open.")
    system.register("open_app", open_app, "Open an approved Windows app by friendly name.")
    system.register("switch_to_window", switch_to_window, "Bring an already-open app window to the front (e.g. 'vs code', 'whatsapp', 'file explorer', or part of its title). Never starts a new app.")
    system.register("close_app", close_app, "Close an approved app (chrome, edge, spotify, discord, whatsapp, telegram, steam, notepad, calculator, paint, camera, vscode).", risky=True)
    system.register("open_url", open_url, "Open an http/https URL in the laptop browser.")
    system.register("play_on_youtube", play_on_youtube, "Play the top YouTube video for a search in the user's own Chrome (fast).")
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
    scheduler.register("schedule_command", reminders.schedule_command,
                       "Run a command automatically later, exactly as if the user said it then: open an app, a website or "
                       "Chrome tab, a window, play something, etc. in_minutes OR at 'YYYY-MM-DD HH:MM'/'HH:MM'; "
                       "repeat: none|hourly|daily|weekly. The command must be self-contained, e.g. 'open YouTube in Chrome'.")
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

    web_browser = ToolRegistry()
    web_browser.register("get_active_chrome_tab", get_active_chrome_tab, "Tabs open in the user's own Chrome/Edge: active titles per window, plus chrome_tabs listing every Chrome tab (active marked, with URL for active tabs).")
    web_browser.register("switch_chrome_tab", switch_chrome_tab, "Switch to (focus) a tab in the user's own Chrome by title (case-insensitive partial match). Never opens/closes tabs; lists candidates if several match.")
    web_browser.register("list_chrome_tabs", list_chrome_tabs, "Every tab in the user's own Chrome windows (active marked, URL for active tabs).")
    web_browser.register("close_chrome_tab", close_chrome_tab, "Close a tab in the user's own Chrome: title_query='' closes the current tab; otherwise the tab whose title contains it. close_all_matches=true closes every match.")
    web_browser.register("close_other_chrome_tabs", close_other_chrome_tabs, "Close every tab in the front Chrome window except the current one.", risky=True)
    web_browser.register("chrome_shortcut", browser_shortcut, "Keyboard action in the user's own Chrome: new_tab, reopen_tab, next_tab, previous_tab, back, forward, reload, zoom_in, zoom_out, zoom_reset, fullscreen, scroll_down, scroll_up, top, bottom, new_window, incognito, history, downloads, bookmark.")
    web_browser.register("type_in_address_bar", type_in_address_bar, "Type a web address (or search words) into the address bar of the user's own Chrome/Edge and press Enter; current tab unless new_tab=true. javascript:/file:/data: refused.")
    web_browser.register("browser_open", browser.browser_open, "Open a website in a new tab of the user's current Chrome window.")
    web_browser.register("youtube_search", browser.youtube_search, "Search YouTube in the user's current Chrome window; returns top videos.")
    web_browser.register("youtube_play", browser.youtube_play, "Play a video by URL or by search words (top result) in the user's current Chrome window (reuses the YouTube tab if one is in front).")
    web_browser.register("youtube_related", browser.youtube_related, "Related videos for the YouTube video open in the user's Chrome.")
    web_browser.register("video_control", browser.video_control, "Control the video in the user's Chrome (current tab, or the tab playing sound): play, pause, toggle, mute, unmute, forward, back, next, fullscreen.")
    web_browser.register("read_page", browser.read_page, "Read the title, URL and text of the current tab in the user's own Chrome.")
    web_browser.register("click_text", browser.click_text, "Click a link, button, chat or list item by its visible text in the current tab of the user's own Chrome.")
    web_browser.register("type_text", browser.type_text, "Type into the focused (or first) text box of the current tab in the user's own Chrome, e.g. a search box or a chat message box (Enter by default).")
    web_browser.register("go_back", browser.go_back, "Go back in the current tab of the user's own Chrome.")
    web_browser.register("close_browser", browser.close_browser, "Close Appu's Chrome window.")

    mail = ToolRegistry()
    mail.register("list_unread_emails", email_tools.list_unread_emails, "Newest unread inbox emails.")
    mail.register("brief_unread_emails", email_tools.brief_unread_emails, "Read ALL unread emails (with text snippets) at once to brief the user on their inbox.")
    mail.register("search_emails", email_tools.search_emails, "Search mail with Gmail syntax (from:, subject:, newer_than:7d, has:attachment).")
    mail.register("read_email", email_tools.read_email, "Read one email's text by id.")
    mail.register("mark_all_unread_read", email_tools.mark_all_unread_read,
                  "Mark ALL unread inbox emails as read (works in the background; no Chrome window needed).")
    mail.register("send_email", email_tools.send_email, "Send an email from the user's Gmail.", risky=True)

    developer = ToolRegistry()
    developer.register("start_self_upgrade", upgrader.start_self_upgrade, "Build+test a change to Appu's own code in an isolated branch (runs in background).")
    developer.register("upgrade_status", upgrader.upgrade_status, "State of the current/last self-upgrade.")
    developer.register("apply_upgrade", upgrader.apply_upgrade, "Install the tested upgrade and restart Appu (auto-rollback on failure).", risky=True)
    developer.register("discard_upgrade", upgrader.discard_upgrade, "Throw away the pending upgrade.")
    developer.register("merge_pending_upgrades", upgrader.merge_pending_upgrades, "Merge every leftover Appu upgrade branch into main (re-tested), delete them, restart.", risky=True)
    developer.register("read_user_file", read_user_file, "Read a file, e.g. 'appu/backend/tools/tab_tools.py' (Appu's own code) or any text file in the user's folder.")
    developer.register("find_user_files", find_user_files, "Find files by part of their name (folder_path='appu' for Appu's code).")
    developer.register("git_status", git_status, "Branch, changed files, unpushed commits (repo='' means Appu).")
    developer.register("git_commit", git_commit, "Stage all changes and commit with a message.", risky=True)
    developer.register("git_push", git_push, "Push the current branch to origin.", risky=True)

    leetcode = ToolRegistry()
    leetcode.register("read_open_problem", practice.read_open_problem, "Read the problem open in the user's Chrome, the code in its editor, the language and the last run/submit result. help_type: hint | review | solution.")
    leetcode.register("open_problem", practice.open_problem, "Open a problem from the DSA sheet in the user's Chrome: number=0 opens the next unchecked one.")
    leetcode.register("check_solved", practice.check_solved, "Check the user's LeetCode account for accepted submissions and tick those problems.")
    leetcode.register("mark_done", practice.mark_done, "Tick a problem by hand: number=0 means the one opened last (verified on LeetCode when possible); a number ticks it without checking.")
    leetcode.register("mark_not_done", lambda number: practice.set_state(number, "open"), "Untick a problem by its number.")
    leetcode.register("skip_problem", practice.skip_problem, "Skip a problem for now (number=0: the one opened last) and open the next one.")
    leetcode.register("find_problems", practice.find_problems, "List sheet problems by words in the title and/or state (open, done, skipped).")
    leetcode.register("progress", practice.progress, "How many sheet problems are solved, and which is next.")
    leetcode.register("open_checklist", practice.open_checklist, "Open the checklist document (dsa_checklist.md) on the laptop.")

    operator = ToolRegistry()
    operator.register("run_laptop_task", run_laptop_task, "Run an open-ended laptop task with full tools.", risky=True)

    return {
        "browser_agent": web_browser,
        "email_agent": mail,
        "leetcode_agent": leetcode,
        "developer_agent": developer,
        "operator_agent": operator,
        "file_agent": files,
        "system_agent": system,
        "web_agent": web,
        "scheduler_agent": scheduler,
        "media_agent": media,
        "productivity_agent": productivity,
    }


def build_appu(reminders: ReminderStore | None = None, todos: TodoStore | None = None, brain=None,
               notify=None, show_screen=None, practice: PracticeSheet | None = None) -> ManagerAgent:
    """Assemble Appu: shared brain, isolated per-agent registries, memory, and skills.

    `notify(title, message)` receives background events such as "upgrade ready".
    """
    reminders = reminders or ReminderStore()
    upgrader = SelfUpgrader(notify=notify)
    practice = practice or PracticeSheet()
    registries = build_registries(reminders, todos, upgrader=upgrader, practice=practice)
    brain = CountingBrain(brain or ClaudeCLIProvider())
    agent_classes = [FileAgent, SystemAgent, WebAgent, BrowserAgent, EmailAgent, SchedulerAgent, MediaAgent,
                     ProductivityAgent, LeetCodeAgent, DeveloperAgent, OperatorAgent]
    agents = {cls.name: cls(brain=brain, registry=registries[cls.name]) for cls in agent_classes}
    return ManagerAgent(brain=brain, agents=agents, memory=MemoryStore(), skills=SkillLoader(),
                        fast_router=FastRouter(reminders=reminders, show_screen=show_screen, todos=todos, upgrader=upgrader,
                                               practice=practice),
                        history=CommandHistory(), learner=Learner())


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
