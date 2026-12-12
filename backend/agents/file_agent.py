import json
from backend.providers.claude_cli import ClaudeCLIProvider
from backend.tools.file_tools import list_files, read_file, write_file
from backend.tools.registry import ToolRegistry

SYSTEM_PROMPT = """You are Appu's File Management Agent.
You can ONLY interact with files using the approved tools below:
- list_files(folder_path=""): List files and folders inside the workspace.
- read_file(file_path): Read a text file inside the workspace.
- write_file(file_path, content): Create a new text file inside the workspace.

RULES:
1. Reply with ONLY a single valid JSON object. No markdown, no extra text.
2. To run a tool, reply exactly like this:
   {"action": "use_tool", "tool": "tool_name", "arguments": {"param": "value"}}
3. Once you have completed the task, reply exactly like this:
   {"action": "final_answer", "message": "Clear summary for the user."}
4. Never guess file contents. Always read them using a tool first.
"""


def parse_json_decision(raw_text: str) -> dict:
    """Safely extract a JSON object from the AI's text reply."""
    text = raw_text.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"No JSON object found in reply: {text[:150]}")
    return json.loads(text[start : end + 1])


class FileAgent:
    """Autonomous File Management Agent powered by a Think -> Act -> Observe loop."""

    def __init__(self, brain: ClaudeCLIProvider, registry: ToolRegistry, max_steps: int = 12):
        self.brain = brain
        self.registry = registry
        self.max_steps = max_steps

    def run(self, user_request: str) -> str:
        """Execute a user request step-by-step until finished or max_steps is reached."""
        history: list[str] = []

        for step in range(1, self.max_steps + 1):
            prompt = f"User request: {user_request}\n"
            if history:
                prompt += "\nWork completed so far:\n" + "\n".join(history)
            prompt += "\n\nDecide your next JSON action:"

            print(f"\n[Step {step}] Appu is thinking...")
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
                print(f"[Step {step}] Running tool: {tool_name}({arguments})")

                tool_result = self.registry.execute(tool_name, arguments)
                print(f"[Step {step}] Tool result: {json.dumps(tool_result)}")

                history.append(
                    f"Step {step}: Called {tool_name}({arguments}) -> Result: {json.dumps(tool_result)}"
                )
            else:
                return f"Unknown action from AI: {decision}"

        return "Stopped: reached maximum step limit without finishing."


# Live test: give Appu a real multi-step task in plain English
if __name__ == "__main__":
    registry = ToolRegistry()
    registry.register("list_files", list_files, "List files in workspace.")
    registry.register("read_file", read_file, "Read a file in workspace.")
    registry.register("write_file", write_file, "Create a file in workspace.")

    brain = ClaudeCLIProvider()
    agent = FileAgent(brain=brain, registry=registry)

    task = (
        "Check what files are in my workspace, read hello.txt, "
        "and create a new file called summary.txt describing what you found."
    )
    print(f"TASK: {task}")
    final_output = agent.run(task)
    print(f"\nAPPU'S FINAL ANSWER:\n{final_output}")