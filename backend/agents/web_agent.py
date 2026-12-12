import json
from backend.providers.claude_cli import ClaudeCLIProvider
from backend.tools.registry import ToolRegistry
from backend.tools.web_tools import fetch_webpage, news_search, web_search

SYSTEM_PROMPT = """You are Appu's Live Web Research Agent.
You can ONLY access the internet using the approved tools below:
- web_search(query, max_results=5): Search the live web for facts, docs, or links.
- news_search(query, max_results=5): Search recent news headlines with dates and sources.
- fetch_webpage(url, max_chars=4000): Read clean plain text from a public http/https webpage.

RULES:
1. Reply with ONLY a single valid JSON object. No markdown, no extra text.
2. To run a tool, reply exactly like this:
   {"action": "use_tool", "tool": "tool_name", "arguments": {"param": "value"}}
3. Once you have enough information, reply exactly like this:
   {"action": "final_answer", "message": "Clear, concise answer with source URLs."}
4. Run 1 focused search first. Only call fetch_webpage on 1 or 2 high-value URLs if snippets are not enough.
5. Never invent facts, dates, or URLs. Report only what your tools actually returned.
"""


def parse_json_decision(raw_text: str) -> dict:
    """Safely extract a JSON object from the AI's text reply."""
    text = raw_text.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"No JSON object found in reply: {text[:150]}")
    return json.loads(text[start : end + 1])


class WebAgent:
    """Autonomous Web Research Agent powered by a Think -> Act -> Observe loop."""

    def __init__(self, brain: ClaudeCLIProvider, registry: ToolRegistry, max_steps: int = 8):
        self.brain = brain
        self.registry = registry
        self.max_steps = max_steps

    def run(self, user_request: str) -> str:
        """Execute a live web research task step-by-step until finished."""
        history: list[str] = []

        for step in range(1, self.max_steps + 1):
            prompt = f"User request: {user_request}\n"
            if history:
                prompt += "\nResearch completed so far:\n" + "\n".join(history)
            prompt += "\n\nDecide your next JSON action:"

            print(f"\n[WebAgent Step {step}] Appu is researching...")
            response = self.brain.ask(prompt, system_prompt=SYSTEM_PROMPT)

            if response["status"] != "success":
                return f"Brain error: {response['message']}"

            try:
                decision = parse_json_decision(response["reply"])
            except (ValueError, json.JSONDecodeError) as error:
                return f"Failed to understand AI decision: {error}"

            action = decision.get("action")

            if action == "final_answer":
                return decision.get("message", "Research completed.")

            if action == "use_tool":
                tool_name = decision.get("tool", "")
                arguments = decision.get("arguments", {})
                print(f"[WebAgent Step {step}] Running tool: {tool_name}({arguments})")

                tool_result = self.registry.execute(tool_name, arguments)
                print(f"[WebAgent Step {step}] Tool status: {tool_result.get('status')}")

                history.append(
                    f"Step {step}: Called {tool_name}({arguments}) -> Result: {json.dumps(tool_result)}"
                )
            else:
                return f"Unknown action from AI: {decision}"

        return "Stopped: reached maximum step limit without finishing."


if __name__ == "__main__":
    web_registry = ToolRegistry()
    web_registry.register("web_search", web_search, "Search the live web.")
    web_registry.register("news_search", news_search, "Search recent news articles.")
    web_registry.register("fetch_webpage", fetch_webpage, "Read text from a public webpage.")

    brain = ClaudeCLIProvider()
    agent = WebAgent(brain=brain, registry=web_registry)
    print(agent.run("Find the latest stable Python release version and give me its official URL."))