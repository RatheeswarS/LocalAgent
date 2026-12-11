import json
from typing import Callable
from backend.tools.file_tools import list_files, read_file, write_file


class ToolRegistry:
    """Stores all approved tools and runs them safely by name."""

    def __init__(self):
        # Stores each tool's function and description under its string name
        self._tools: dict[str, dict] = {}

    def register(self, name: str, func: Callable, description: str) -> None:
        """Add a tool to the registry."""
        self._tools[name] = {
            "func": func,
            "description": description,
        }

    def list_tools(self) -> list[dict]:
        """Return a summary of all available tools (safe to show an AI model)."""
        return [
            {"name": name, "description": info["description"]}
            for name, info in self._tools.items()
        ]

    def execute(self, name: str, arguments: dict | None = None) -> dict:
        """Look up a tool by name and run it with the given arguments."""
        if name not in self._tools:
            return {
                "status": "error",
                "message": f"Unknown tool: '{name}'. Execution blocked.",
            }

        tool_func = self._tools[name]["func"]
        args = arguments or {}

        try:
            return tool_func(**args)
        except TypeError as error:
            return {
                "status": "error",
                "message": f"Invalid arguments for '{name}': {error}",
            }


# Self-test: simulate how an AI agent will call tools through the registry
if __name__ == "__main__":
    registry = ToolRegistry()

    registry.register("write_file", write_file, "Create a new text file in the workspace.")
    registry.register("read_file", read_file, "Read the contents of a file in the workspace.")
    registry.register("list_files", list_files, "List files and folders in the workspace.")

    print("--- TEST 1: Available tools ---")
    print(json.dumps(registry.list_tools(), indent=2))

    print("\n--- TEST 2: Execute 'read_file' by name ---")
    print(json.dumps(registry.execute("read_file", {"file_path": "hello.txt"}), indent=2))

    print("\n--- TEST 3: Block an unregistered tool ---")
    print(json.dumps(registry.execute("delete_windows", {}), indent=2))

    print("\n--- TEST 4: Catch invalid tool arguments ---")
    print(json.dumps(registry.execute("read_file", {"wrong_param": "hello.txt"}), indent=2))