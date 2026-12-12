from backend.agents.base_agent import BaseAgent


class WebAgent(BaseAgent):
    """Searches the live web/news, checks weather, and reads public pages."""

    name = "web_agent"
    description = "Search the live web and news, get weather forecasts, and read public webpages for up-to-date answers with sources."
    role = "You are Appu's Live Web Research Agent."
    extra_rules = [
        "Run 1 focused search first. Only fetch_webpage on 1-2 high-value URLs if snippets are not enough.",
        "For weather, use get_weather instead of a web search.",
        "Never invent facts, dates, or URLs. Include source URLs in your final_answer.",
    ]
    max_steps = 8


if __name__ == "__main__":
    from backend.main import build_registries
    from backend.providers.claude_cli import ClaudeCLIProvider

    agent = WebAgent(ClaudeCLIProvider(), build_registries()["web_agent"])
    print(agent.run("Find the latest stable Python release and its official URL."))
