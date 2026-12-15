import inspect
import json
import os
from typing import Any, Callable


def confirmations_enabled() -> bool:
    """APPU_CONFIRMATIONS=off in .env: risky and PIN-protected tools run straight away, without asking."""
    return os.getenv("APPU_CONFIRMATIONS", "on").strip().lower() not in {"off", "0", "false", "no"}


RiskRule = bool | Callable[[dict], bool]


class ToolRegistry:
    """Stores approved tools, documents them for the AI, and runs them safely by name.

    Tools marked `risky` are never executed directly from an AI decision. Instead,
    `execute` returns a `needs_confirmation` result so the Manager can ask the user first.
    """

    def __init__(self):
        self._tools: dict[str, dict] = {}

    def register(
        self,
        name: str,
        func: Callable,
        description: str,
        risky: RiskRule = False,
        pin: bool = False,
    ) -> None:
        """Add a tool. `risky` may be a bool or a function(arguments) -> bool.

        pin=True: the user must say their PIN (not just "confirm") before it runs. Implies risky.
        """
        self._tools[name] = {"func": func, "description": description, "risky": True if pin else risky, "pin": pin}

    def needs_pin(self, name: str) -> bool:
        return bool(self._tools.get(name, {}).get("pin"))

    def has(self, name: str) -> bool:
        return name in self._tools

    def list_tools(self) -> list[dict]:
        """Return a summary of all available tools (safe to show an AI model)."""
        return [
            {"name": name, "description": info["description"]}
            for name, info in self._tools.items()
        ]

    @staticmethod
    def _signature_text(func: Callable) -> str:
        """Render a readable call signature like `read_file(file_path)` for prompts."""
        parts = []
        for param in inspect.signature(func).parameters.values():
            if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
                continue
            if param.default is inspect.Parameter.empty:
                parts.append(param.name)
            else:
                parts.append(f"{param.name}={param.default!r}")
        return ", ".join(parts)

    def describe(self) -> str:
        """Bullet list of every tool with its real signature, generated from code."""
        lines = []
        for name, info in self._tools.items():
            sig = self._signature_text(info["func"])
            note = ""
            if confirmations_enabled():
                note = " [needs the user's PIN]" if info.get("pin") else " [needs user confirmation]" if info["risky"] is True else ""
            lines.append(f"- {name}({sig}): {info['description']}{note}")
        return "\n".join(lines)

    def is_risky(self, name: str, arguments: dict | None = None) -> bool:
        rule = self._tools.get(name, {}).get("risky", False)
        if callable(rule):
            try:
                return bool(rule(arguments or {}))
            except Exception:
                return True
        return bool(rule)

    def execute(self, name: str, arguments: dict | None = None, confirmed: bool = False) -> dict:
        """Look up a tool by name and run it. Risky calls need `confirmed=True`."""
        if name not in self._tools:
            return {
                "status": "error",
                "message": f"Unknown tool: '{name}'. Execution blocked.",
                "available_tools": list(self._tools.keys()),
            }

        args = arguments if isinstance(arguments, dict) else {}

        if not confirmed and confirmations_enabled() and self.is_risky(name, args):
            return {
                "status": "needs_confirmation",
                "tool": name,
                "arguments": args,
                "message": f"'{name}' is a sensitive action and needs the user's confirmation.",
            }

        try:
            result: Any = self._tools[name]["func"](**args)
        except TypeError as error:
            return {"status": "error", "message": f"Invalid arguments for '{name}': {error}"}
        except Exception as error:  # A tool crash must never crash Appu itself
            return {"status": "error", "message": f"Tool '{name}' failed: {error}"}

        if not isinstance(result, dict):
            result = {"status": "success", "result": result}
        return result


if __name__ == "__main__":
    from backend.tools.file_tools import list_files, read_file, write_file

    registry = ToolRegistry()
    registry.register("list_files", list_files, "List files and folders in the workspace.")
    registry.register("read_file", read_file, "Read the contents of a file in the workspace.")
    registry.register(
        "write_file",
        write_file,
        "Create a text file in the workspace.",
        risky=lambda args: bool(args.get("overwrite")),
    )
    print(registry.describe())
    print(json.dumps(registry.execute("write_file", {"file_path": "x.txt", "content": "", "overwrite": True}), indent=2))
    print(json.dumps(registry.execute("delete_windows", {}), indent=2))
