from backend.agents.file_agent import FileAgent
from backend.agents.manager_agent import ManagerAgent
from backend.providers.claude_cli import ClaudeCLIProvider
from backend.tools.file_tools import list_files, read_file, write_file
from backend.tools.registry import ToolRegistry


def build_appu() -> ManagerAgent:
    """Assemble Appu's tools, shared brain, file agent, and manager in one place."""
    registry = ToolRegistry()
    registry.register("list_files", list_files, "List files in workspace.")
    registry.register("read_file", read_file, "Read a file in workspace.")
    registry.register("write_file", write_file, "Create a file in workspace.")

    shared_brain = ClaudeCLIProvider()
    file_agent = FileAgent(brain=shared_brain, registry=registry)
    return ManagerAgent(brain=shared_brain, file_agent=file_agent)


def main():
    print("Booting Appu...")
    appu = build_appu()
    print("Appu is online! Type a command (or 'exit' to quit).")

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