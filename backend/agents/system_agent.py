import json
from backend.providers.claude_cli import ClaudeCLIProvider
from backend.tools.registry import ToolRegistry
from backend.tools.system_tools import (
    get_system_status,
    list_approved_apps,
    open_app,
    open_url,
)

SYSTEM_PROMPT = """You are Appu's Windows System Control Agent.
You can ONLY interact with the user's laptop using the approved tools below:
- list_approved_apps(): List which Windows apps you are allowed to open. Use arguments: {}
- open_app(app_name): Open an approved Windows app (e.g., "calculator", "notepad", "chrome", "edge", "vscode", "explorer", "paint", "settings").
- open_url(url): Open a website in the laptop browser (must start with http:// or https://).
- get_system_status(): Check live laptop CPU, RAM, C: drive free space, and battery percentage. Use arguments: {}
- list_approved_folders(): List which laptop folders you are allowed to search. Use arguments: {}
- search_laptop_files(query, folder="all", max_results=15): Search approved laptop folders ("all", "workspace", "desktop", "documents", "downloads") by filename or extension (read-only).

RULES:
1. Reply with ONLY a single valid JSON object. No markdown, no extra text.
2. To run a tool, reply exactly like this:
   {"action": "use_tool", "tool": "tool_name", "arguments": {"param": "value"}}
   (If a tool takes no parameters, pass "arguments": {})
3. Once you have completed the task, reply exactly like this:
   {"action": "final_answer", "message": "Clear summary for the user."}
4. Never guess system stats or pretend an app opened. Always call the tool first and report the real result.
5. When searching for files, call search_laptop_files with folder="all" once first, and return your final_answer as soon as you have the results.
"""


def parse_json_decision(raw_text: str) -> dict:
    """Safely extract a JSON object from the AI's text reply."""
    text = raw_text.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"No JSON object found in reply: {text[:150]}")
    return json.loads(text[start : end + 1])


class SystemAgent:
    """Autonomous Windows System Agent powered by a Think -> Act -> Observe loop."""

    def __init__(self, brain: ClaudeCLIProvider, registry: ToolRegistry, max_steps: int = 10):
        self.brain = brain
        self.registry = registry
        self.max_steps = max_steps

    def run(self, user_request: str) -> str:
        """Execute a laptop/app control request step-by-step until finished."""
        history: list[str] = []

        for step in range(1, self.max_steps + 1):
            prompt = f"User request: {user_request}\n"
            if history:
                prompt += "\nWork completed so far:\n" + "\n".join(history)
            prompt += "\n\nDecide your next JSON action:"

            print(f"\n[SystemAgent Step {step}] Appu is thinking...")
            response = self.brain.ask(prompt, system_prompt=SYSTEM_PROMPT)

            if response["status"] != "success":
                return f"Brain error: {response['message']}"

            try:
                decision = parse_json_decision(response["reply"])
            except (ValueError, json.JSONDecodeError) as error:
                return f"Failed to understand AI decision: {error}"

            action = decision.get("action")

            if action == "final_answer":
                return decision.get("message", "Task completed.")

            if action == "use_tool":
                tool_name = decision.get("tool", "")
                arguments = decision.get("arguments", {})
                print(f"[SystemAgent Step {step}] Running tool: {tool_name}({arguments})")

                tool_result = self.registry.execute(tool_name, arguments)
                print(f"[SystemAgent Step {step}] Tool result: {json.dumps(tool_result)}")

                history.append(
                    f"Step {step}: Called {tool_name}({arguments}) -> Result: {json.dumps(tool_result)}"
                )
            else:
                return f"Unknown action from AI: {decision}"

        return "Stopped: reached maximum step limit without finishing."


# Independent self-test: check live laptop health through SystemAgent
if __name__ == "__main__":
    system_registry = ToolRegistry()
    system_registry.register("list_approved_apps", list_approved_apps, "List approved Windows apps.")
    system_registry.register("open_app", open_app, "Open an approved Windows app.")
    system_registry.register("open_url", open_url, "Open a safe http/https URL.")
    system_registry.register("get_system_status", get_system_status, "Get live CPU, RAM, disk, and battery.")

    brain = ClaudeCLIProvider()
    agent = SystemAgent(brain=brain, registry=system_registry)

    print(agent.run("Check my laptop's battery percentage and free disk space."))