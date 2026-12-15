from backend.agents.base_agent import BaseAgent


class SystemAgent(BaseAgent):
    """Opens approved apps/URLs, reports laptop health, and searches approved folders."""

    name = "system_agent"
    description = "Open approved Windows apps or http/https URLs, switch to an already-open app window, play a YouTube video in the user's own Chrome (play_on_youtube), close approved apps, check live CPU/RAM/disk/battery, and search files in approved laptop folders (workspace, Desktop, Documents, Downloads)."
    role = "You are Appu's Windows System Control Agent for the user's laptop."
    extra_rules = [
        "When searching for files, call search_laptop_files with folder='all' once first, then give your final_answer.",
        "Only close apps from the approved list, and only when the user asked. Approved: chrome, edge, spotify, discord, whatsapp, telegram, steam, notepad, calculator, paint, camera, vscode (Visual Studio Code).",
        "To switch to / focus / bring up an app that is already open (e.g. 'switch to VS Code'), call switch_to_window. Don't open a second copy.",
    ]
    max_steps = 10


if __name__ == "__main__":
    from backend.main import build_registries
    from backend.providers.claude_cli import ClaudeCLIProvider

    agent = SystemAgent(ClaudeCLIProvider(), build_registries()["system_agent"])
    print(agent.run("Check my laptop's battery percentage and free disk space."))
