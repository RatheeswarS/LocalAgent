import json
from backend.agents.file_agent import FileAgent
from backend.providers.claude_cli import ClaudeCLIProvider
from backend.tools.file_tools import list_files, read_file, write_file
from backend.tools.registry import ToolRegistry

AGENT_DIRECTORY = {
    "direct": "Answer general questions, greetings, summaries, or explanations without using laptop tools.",
    "file_agent": "List, read, and create text files inside Appu's approved workspace.",
    "unsupported": "Use ONLY when the request requires a capability Appu does not have yet (e.g., email, WhatsApp, web browsing, or opening Windows apps).",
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
  "subtasks": [
    {{
      "id": 1,
      "agent": "direct | file_agent | unsupported",
      "instruction": "Clear, specific task instruction for that agent"
    }}
  ]
}}
3. Keep simple requests to 1 subtask. Break complex multi-part requests into ordered subtasks.
4. Never pretend a capability exists if it is not in Available agents; assign it to "unsupported".
"""

DIRECT_SYSTEM_PROMPT = (
    "You are Appu, a helpful local Windows personal AI assistant. "
    "Complete the given instruction clearly and concisely."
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
    """Central orchestrator that plans, delegates, tracks, and reports tasks."""

    def __init__(self, brain: ClaudeCLIProvider, file_agent: FileAgent):
        # Shares one brain across the Manager and its specialist agents
        self.brain = brain
        self.file_agent = file_agent

    def create_plan(self, user_request: str) -> dict:
        """Turn a natural-language request into a tracked execution plan."""
        prompt = f"User request: {user_request}\n\nCreate the JSON execution plan:"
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
        """Plan a request, delegate each subtask, track status, and return the final report."""
        print(f"\n[Manager] Planning request: {user_request}")
        plan_result = self.create_plan(user_request)

        if plan_result["status"] != "success":
            return {"status": "error", "final_answer": plan_result["message"], "plan": None}

        plan = plan_result["plan"]
        subtasks = plan.get("subtasks", [])
        completed_results: list[str] = []

        for subtask in subtasks:
            step_id = subtask.get("id")
            agent_name = subtask.get("agent")
            instruction = subtask.get("instruction", "")

            # Execution tracking: mark this subtask as running
            subtask["status"] = "running"
            print(f"\n[Manager] Subtask {step_id} -> {agent_name}: {instruction}")

            # Agent communication: pass previous subtask outputs as context
            full_instruction = instruction
            if completed_results:
                context_block = "\n".join(completed_results)
                full_instruction = (
                    f"Results from earlier subtasks:\n{context_block}\n\n"
                    f"Your current task:\n{instruction}"
                )

            if agent_name == "file_agent":
                output = self.file_agent.run(full_instruction)
                subtask["status"] = "completed"
            elif agent_name == "direct":
                reply = self.brain.ask(full_instruction, system_prompt=DIRECT_SYSTEM_PROMPT)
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
        return {
            "status": "success",
            "goal": plan.get("goal"),
            "subtasks": subtasks,
            "final_answer": final_answer,
        }


# End-to-end test: let ManagerAgent plan AND execute a real multi-step file task
if __name__ == "__main__":
    registry = ToolRegistry()
    registry.register("list_files", list_files, "List files in workspace.")
    registry.register("read_file", read_file, "Read a file in workspace.")
    registry.register("write_file", write_file, "Create a file in workspace.")

    shared_brain = ClaudeCLIProvider()
    file_agent = FileAgent(brain=shared_brain, registry=registry)
    manager = ManagerAgent(brain=shared_brain, file_agent=file_agent)

    task = "Read summary.txt in my workspace and create a new file notes.txt with 2 short bullet points."
    report = manager.handle_request(task)

    print("\n=== EXECUTION SUMMARY ===")
    for step in report.get("subtasks", []):
        print(f"Subtask {step['id']} [{step['agent']}] -> {step['status']}")

    print(f"\n=== APPU'S FINAL ANSWER ===\n{report['final_answer']}")