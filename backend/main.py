from backend.agents.file_agent import FileAgent
from backend.agents.manager_agent import ManagerAgent
from backend.agents.system_agent import SystemAgent
from backend.agents.web_agent import WebAgent
from backend.memory.memory_store import MemoryStore
from backend.providers.claude_cli import ClaudeCLIProvider
from backend.skills.skill_loader import SkillLoader
from backend.tools.file_tools import list_files, read_file, write_file
from backend.tools.registry import ToolRegistry
from backend.tools.search_tools import list_approved_folders, search_laptop_files
from backend.tools.system_tools import (
    get_system_status,
    list_approved_apps,
    open_app,
    open_url,
)
from backend.tools.web_tools import fetch_webpage, news_search, web_search


def build_appu() -> ManagerAgent:
    """Assemble Appu's isolated tool registries, agents, memory, and skills."""
    file_registry = ToolRegistry()
    file_registry.register("list_files", list_files, "List files in workspace.")
    file_registry.register("read_file", read_file, "Read a file in workspace.")
    file_registry.register("write_file", write_file, "Create a file in workspace.")

    system_registry = ToolRegistry()
    system_registry.register("list_approved_apps", list_approved_apps, "List approved Windows apps.")
    system_registry.register("open_app", open_app, "Open an approved Windows app.")
    system_registry.register("open_url", open_url, "Open a safe http/https URL.")
    system_registry.register("get_system_status", get_system_status, "Get live CPU, RAM, disk, and battery.")
    system_registry.register("list_approved_folders", list_approved_folders, "List approved searchable laptop folders.")
    system_registry.register("search_laptop_files", search_laptop_files, "Search approved laptop folders by filename.")

    web_registry = ToolRegistry()
    web_registry.register("web_search", web_search, "Search the live web.")
    web_registry.register("news_search", news_search, "Search recent news articles.")
    web_registry.register("fetch_webpage", fetch_webpage, "Read text from a public webpage.")

    shared_brain = ClaudeCLIProvider()
    file_agent = FileAgent(brain=shared_brain, registry=file_registry)
    system_agent = SystemAgent(brain=shared_brain, registry=system_registry)
    web_agent = WebAgent(brain=shared_brain, registry=web_registry)
    memory = MemoryStore()
    skills = SkillLoader()

    return ManagerAgent(
        brain=shared_brain,
        file_agent=file_agent,
        system_agent=system_agent,
        web_agent=web_agent,
        memory=memory,
        skills=skills,
    )


def main():
    print("Booting Appu...")
    appu = build_appu()
    print("Appu is online with files, laptop control, web research, memory, and skills! Type 'exit' to quit.")

    while True:
        user_input = input("\nYou: ").strip()
        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit"}:
            print("Appu: Shutting down. See you next time!")
            break

        report = appu.handle_request(user_input)
        print(f"\nAppu: {report['final_answer']}")


if __name__ == "__main__":
    main()