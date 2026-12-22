import json
import os
import subprocess
import tempfile
from pathlib import Path

from backend.core.claude_bin import find_claude, looks_missing, wait_for_claude


class ClaudeCLIProvider:
    """Connects Appu to Claude using the official Claude Code CLI."""

    def __init__(self):
        self.claude_path = find_claude() or wait_for_claude()
        if not self.claude_path:
            raise FileNotFoundError(
                "Could not find the 'claude' CLI. Make sure Claude Code is installed."
            )

    # Appu only needs a bare text answer. Skip everything Claude Code would otherwise load for each call
    # (user hooks, MCP servers, skills, CLAUDE.md files): about half the hidden tokens of every request.
    LEAN_FLAGS = ["--strict-mcp-config", "--disable-slash-commands", "--setting-sources", ""]
    WORK_DIR = Path(tempfile.gettempdir()) / "appu_brain"  # Neutral folder: no project CLAUDE.md is picked up

    def ask(self, prompt: str, system_prompt: str | None = None, model: str | None = None) -> dict:
        """Send a prompt via stdin (safe for multi-line text on Windows) and return a clean dict.

        model: e.g. 'haiku' or 'sonnet'; defaults to APPU_MODEL from .env, else Claude Code's default.
        """
        command = [
            "",  # The executable: filled in per attempt, since a Claude Code update can move or briefly remove it
            "-p",
            "--output-format",
            "json",
            "--tools",
            "",
            "--no-session-persistence",
            *self.LEAN_FLAGS,
        ]
        model = (model or os.getenv("APPU_MODEL", "")).strip()
        if model:
            command.extend(["--model", model])
        self.WORK_DIR.mkdir(parents=True, exist_ok=True)

        temp_path = None
        try:
            if system_prompt:
                # Save system prompt to a temporary file so newlines/quotes never break on Windows
                with tempfile.NamedTemporaryFile(
                    mode="w", suffix=".txt", encoding="utf-8", delete=False
                ) as temp_file:
                    temp_file.write(system_prompt)
                    temp_path = temp_file.name
                command.extend(["--system-prompt-file", temp_path])

            completed = self._run(command, prompt)
        except subprocess.TimeoutExpired:
            return {"status": "error", "message": "Claude timed out after 60 seconds."}
        finally:
            # Always clean up the temporary file even if an error occurs
            if temp_path:
                Path(temp_path).unlink(missing_ok=True)

        if not completed.stdout.strip():
            return {
                "status": "error",
                "message": completed.stderr.strip() or "Empty response from Claude CLI.",
            }

        try:
            data = json.loads(completed.stdout)
        except json.JSONDecodeError:
            return {
                "status": "error",
                "message": f"Invalid JSON received: {completed.stdout[:200]}",
            }

        if data.get("is_error"):
            return {
                "status": "error",
                "message": data.get("result", "Unknown Claude CLI error."),
                **usage_of(data),
            }

        return {
            "status": "success",
            "reply": data.get("result", ""),
            **usage_of(data),
        }


    def _run(self, command: list[str], prompt: str) -> subprocess.CompletedProcess:
        """Run the CLI; if Windows can't find it (Claude Code is updating itself), wait for the update and retry once."""
        for attempt in range(2):
            self.claude_path = find_claude() or self.claude_path
            command[0] = self.claude_path
            try:
                completed = subprocess.run(
                    command,
                    input=prompt,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=60,
                    cwd=self.WORK_DIR,
                )
            except FileNotFoundError:
                if attempt:
                    raise
            else:
                if attempt or completed.stdout.strip() or not looks_missing(completed.stderr):
                    return completed
            print("[Brain] Claude Code is missing (probably updating itself); waiting, then retrying.", flush=True)
            self.claude_path = wait_for_claude() or self.claude_path
        return completed


def usage_of(data: dict) -> dict:
    """Tokens, cost and models from the CLI's JSON result, so every request's real cost can be recorded."""
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    models = data.get("modelUsage") if isinstance(data.get("modelUsage"), dict) else {}
    return {
        "usage": {key: int(usage.get(key) or 0) for key in (
            "input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")},
        "cost_usd": float(data.get("total_cost_usd") or 0.0),
        "models": sorted(models),
    }


# Self-test: verify multi-line prompts and system prompts work cleanly on Windows
if __name__ == "__main__":
    brain = ClaudeCLIProvider()
    response = brain.ask(
        prompt="Line 1: Who are you?\nLine 2: What is 5 + 5?",
        system_prompt="You are Appu.\nAnswer in one short sentence.",
    )
    print(json.dumps(response, indent=2, ensure_ascii=False))