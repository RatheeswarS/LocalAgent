import json
from backend.agents.file_agent import FileAgent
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

AGENT_DIRECTORY = {
    "direct": "Answer general questions, greetings, summaries, or explanations without using laptop or web tools.",
    "file_agent": "List, read, and create text or markdown files inside Appu's approved workspace.",
    "system_agent": "Open approved Windows apps (calculator, notepad, chrome, edge, vscode, explorer, paint, settings), open http/https URLs in the browser, check live laptop battery/CPU/RAM/disk status, or search for files across approved laptop folders (workspace, Desktop, Documents, Downloads).",
    "web_agent": "Search the live web, check recent news, and read public webpages to answer up-to-date or research questions.",
    "memory": "Save a new important fact, decision, or preference permanently into Appu's long-term memory.",
    "unsupported": "Use ONLY when the request requires a capability Appu does not have yet (e.g., email, WhatsApp, or deleting files).",
}

PLANNER_SYSTEM_PROMPT = f"""You are Appu's Manager (Orchestrator) Agent.
Your job is to understand the user's request, break it into clear subtasks, and assign each subtask to the right agent.

Available agents:
{json.dumps(AGENT_DIRECTORY, indent=2)}

RULES:
1. Reply with ONLY a single valid JSON object. No markdown, no extra text.
2. Use this exact JSON structure:
{{
  "goal": "Short summary of the user's request",
  "skill": "exact_skill_name_or_null",
  "subtasks": [
    {{
      "id": 1,
      "agent": "direct | file_agent | system_agent | web_agent | memory | unsupported",
      "instruction": "Clear, specific task instruction for that agent"
    }}
  ]
}}
3. Keep simple requests to 1 subtask. Break complex multi-part requests into ordered subtasks (e.g., web_agent to research -> file_agent to save a briefing).
4. For "memory" subtasks, write ONLY the clean fact or preference to save as the instruction.
5. If one of the Available Skills matches the user's request, set "skill" to its exact name; otherwise set "skill" to null.
6. Never pretend a capability exists if it is not in Available agents; assign it to "unsupported".
"""

DIRECT_SYSTEM_PROMPT = (
    "You are Appu, a helpful local Windows personal AI assistant. "
    "Use the user's saved memory and any provided skill playbook naturally, and answer clearly and concisely."
)


def parse_json_object(raw_text: str) -> dict:
    """Safely extract a JSON object from the AI's text reply."""
    text = raw_text.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"No JSON object found in reply: {text[:150]}")
    return json.loads(text[start : end + 1])


class ManagerAgent:
    """Central orchestrator that plans, loads skills, delegates, tracks, and remembers tasks."""

    def __init__(
        self,
        brain: ClaudeCLIProvider,
        file_agent: FileAgent,
        system_agent: SystemAgent | None = None,
        web_agent: WebAgent | None = None,
        memory: MemoryStore | None = None,
        skills: SkillLoader | None = None,
    ):
        self.brain = brain
        self.file_agent = file_agent
        self.system_agent = system_agent
        self.web_agent = web_agent
        self.memory = memory
        self.skills = skills

    def create_plan(
        self,
        user_request: str,
        memory_context: str = "",
        skills_catalog: str = "",
    ) -> dict:
        """Turn a natural-language request into a tracked execution plan."""
        prompt = ""
        if memory_context:
            prompt += f"Known memory about the user:\n{memory_context}\n\n"
        if skills_catalog:
            prompt += f"Available Skills:\n{skills_catalog}\n\n"
        prompt += f"User request: {user_request}\n\nCreate the JSON execution plan:"

        response = self.brain.ask(prompt, system_prompt=PLANNER_SYSTEM_PROMPT)

        if response["status"] != "success":
            return {"status": "error", "message": response["message"]}

        try:
            plan = parse_json_object(response["reply"])
        except (ValueError, json.JSONDecodeError) as error:
            return {"status": "error", "message": f"Invalid plan JSON: {error}"}

        for subtask in plan.get("subtasks", []):
            subtask["status"] = "pending"
            subtask["output"] = None

        return {"status": "success", "plan": plan}

    def handle_request(self, user_request: str) -> dict:
        """Plan a request with memory and skills, run each subtask, and log the conversation."""
        print(f"\n[Manager] Planning request: {user_request}")
        memory_context = self.memory.load_context() if self.memory else ""
        skills_catalog = self.skills.load_catalog() if self.skills else ""

        plan_result = self.create_plan(
            user_request,
            memory_context=memory_context,
            skills_catalog=skills_catalog,
        )
        if plan_result["status"] != "success":
            return {"status": "error", "final_answer": plan_result["message"], "plan": None}

        plan = plan_result["plan"]
        subtasks = plan.get("subtasks", [])

        skill_name = plan.get("skill")
        skill_text = self.skills.get_skill(skill_name) if self.skills else None
        if skill_text:
            print(f"[Manager] Loaded skill playbook: {skill_name}")

        completed_results: list[str] = []

        for subtask in subtasks:
            step_id = subtask.get("id")
            agent_name = subtask.get("agent")
            instruction = subtask.get("instruction", "")

            subtask["status"] = "running"
            print(f"\n[Manager] Subtask {step_id} -> {agent_name}: {instruction}")

            full_instruction = instruction
            if skill_text:
                full_instruction = (
                    f"Follow this skill playbook closely:\n{skill_text}\n\n"
                    f"Your current task:\n{full_instruction}"
                )
            if completed_results:
                context_block = "\n".join(completed_results)
                full_instruction = (
                    f"Results from earlier subtasks:\n{context_block}\n\n"
                    f"{full_instruction}"
                )

            if agent_name == "file_agent":
                output = self.file_agent.run(full_instruction)
                subtask["status"] = "completed"
            elif agent_name == "system_agent":
                if self.system_agent:
                    output = self.system_agent.run(full_instruction)
                    subtask["status"] = "completed"
                else:
                    output = "System Agent is not connected."
                    subtask["status"] = "failed"
            elif agent_name == "web_agent":
                if self.web_agent:
                    output = self.web_agent.run(full_instruction)
                    subtask["status"] = "completed"
                else:
                    output = "Web Agent is not connected."
                    subtask["status"] = "failed"
            elif agent_name == "memory":
                if self.memory:
                    saved = self.memory.save_fact(instruction)
                    output = saved["message"]
                    subtask["status"] = "completed" if saved["status"] == "success" else "failed"
                else:
                    output = "Memory store is not connected."
                    subtask["status"] = "failed"
            elif agent_name == "direct":
                direct_prompt = (
                    f"Known memory about the user:\n{memory_context}\n\n{full_instruction}"
                    if memory_context
                    else full_instruction
                )
                reply = self.brain.ask(direct_prompt, system_prompt=DIRECT_SYSTEM_PROMPT)
                if reply["status"] == "success":
                    output = reply["reply"]
                    subtask["status"] = "completed"
                else:
                    output = f"Error: {reply['message']}"
                    subtask["status"] = "failed"
            elif agent_name == "unsupported":
                output = f"Not supported yet: {instruction}"
                subtask["status"] = "completed"
            else:
                output = f"Unknown agent '{agent_name}'."
                subtask["status"] = "failed"

            subtask["output"] = output
            completed_results.append(f"Subtask {step_id} ({agent_name}) output:\n{output}")
            print(f"[Manager] Subtask {step_id} finished [{subtask['status']}].")

        final_answer = subtasks[-1]["output"] if subtasks else "No subtasks were generated."

        if self.memory:
            self.memory.log_interaction(user_request, final_answer)

        return {
            "status": "success",
            "goal": plan.get("goal"),
            "skill_used": skill_name if skill_text else None,
            "subtasks": subtasks,
            "final_answer": final_answer,
        }


# Live multi-agent test: web research -> save briefing to workspace
if __name__ == "__main__":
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
    manager = ManagerAgent(
        brain=shared_brain,
        file_agent=FileAgent(brain=shared_brain, registry=file_registry),
        system_agent=SystemAgent(brain=shared_brain, registry=system_registry),
        web_agent=WebAgent(brain=shared_brain, registry=web_registry),
        memory=MemoryStore(),
        skills=SkillLoader(),
    )

    report = manager.handle_request(
        "Research what Tailscale Serve does and save a short briefing as tailscale_brief.md in my workspace."
    )
    print(f"\n=== SKILL USED: {report.get('skill_used')} ===")
    print(f"\n=== APPU'S FINAL ANSWER ===\n{report['final_answer']}")