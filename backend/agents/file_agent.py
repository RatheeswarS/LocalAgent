from backend.agents.base_agent import BaseAgent


class FileAgent(BaseAgent):
    """Reads, lists, and writes text files inside Appu's workspace."""

    name = "file_agent"
    description = "List, read, and create text/markdown files inside Appu's workspace folder."
    role = "You are Appu's File Management Agent. You work ONLY inside Appu's workspace folder."
    extra_rules = [
        "Never guess file contents. Always read them with a tool first.",
        "Only set overwrite=true when the user clearly asked to replace an existing file.",
    ]
    max_steps = 12


if __name__ == "__main__":
    from backend.main import build_registries
    from backend.providers.claude_cli import ClaudeCLIProvider

    agent = FileAgent(ClaudeCLIProvider(), build_registries()["file_agent"])
    print(agent.run("List my workspace files and summarize hello.txt."))
