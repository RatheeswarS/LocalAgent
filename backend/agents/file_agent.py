from backend.agents.base_agent import BaseAgent


class FileAgent(BaseAgent):
    """Reads any text file in the user's folder; changes files only after the user says their PIN."""

    name = "file_agent"
    description = ("Read, find and list text files anywhere in the user's folder (Desktop, Documents, Downloads, projects, "
                   "Appu's own code under 'appu/'), and change or create files there (the user must say their PIN). "
                   "Also creates notes in Appu's workspace.")
    role = "You are Appu's File Agent. You read the user's files and change them only with their PIN."
    extra_rules = [
        "Never guess file contents. Always read them with a tool first.",
        "If you don't know where a file is, use find_user_files, then read_user_file.",
        "To change a file: read it, then call edit_user_file with find_text copied exactly from the file (without the "
        "'N: ' line-number prefixes). The user will be asked for their PIN; you never ask for or handle the PIN yourself.",
        "Use write_user_file only for new files, or overwrite=true when the user clearly asked to replace a whole file.",
        "Only set overwrite=true when the user clearly asked to replace an existing file.",
        "Secrets (.env, keys, passwords) and app data are off limits; if a tool refuses, tell the user why.",
    ]
    max_steps = 12


if __name__ == "__main__":
    from backend.main import build_registries
    from backend.providers.claude_cli import ClaudeCLIProvider

    agent = FileAgent(ClaudeCLIProvider(), build_registries()["file_agent"])
    print(agent.run("List my workspace files and summarize hello.txt."))
