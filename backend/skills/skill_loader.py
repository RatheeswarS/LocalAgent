import re
from pathlib import Path

SKILL_NAME_PATTERN = re.compile(r"[a-z0-9_]{3,40}")

# Store reusable Markdown playbooks in Appu/skills/ (separate from code in backend/skills/)
SKILLS_ROOT = Path(__file__).resolve().parent.parent.parent / "skills"

STARTER_SKILLS = {
    "workspace_audit.md": """# Skill: workspace_audit
Summary: Inspect all files inside Appu's workspace and produce a clean status report.

Instructions:
1. List every file in the workspace root.
2. Read the contents of each text file found.
3. Present the final answer using this exact structure:
   - **Total Files:** number of files found
   - **File Breakdown:** one bullet per file with filename and a 1-line purpose
   - **Needs Attention:** flag any outdated notes, empty files, or temporary test files
""",
    "meeting_notes.md": """# Skill: meeting_notes
Summary: Turn rough notes or project updates into a structured team meeting summary.

Instructions:
1. Extract the core points from the user's message or workspace file.
2. Format the output using these exact headings:
   - **Summary:** 2 short sentences max
   - **Key Decisions:** bulleted list
   - **Action Items:** bulleted list in the format `[Owner] Task`
   - **Open Questions:** bulleted list (or "None")
3. If the user asks to save the notes, create a cleanly named `.txt` or `.md` file in the workspace.
""",
}


class SkillLoader:
    """Loads reusable Markdown playbooks from Appu's skills/ folder."""

    def __init__(self):
        SKILLS_ROOT.mkdir(parents=True, exist_ok=True)
        # Create starter playbooks only if the skills folder has no .md files yet
        if not any(SKILLS_ROOT.glob("*.md")):
            for filename, content in STARTER_SKILLS.items():
                (SKILLS_ROOT / filename).write_text(content.strip() + "\n", encoding="utf-8")

    def list_skills(self) -> dict[str, str]:
        """Return a mapping of skill_name -> 1-line summary for every .md file in skills/."""
        catalog: dict[str, str] = {}
        for skill_file in sorted(SKILLS_ROOT.glob("*.md")):
            summary = "No summary provided."
            for line in skill_file.read_text(encoding="utf-8").splitlines():
                if line.lower().startswith("summary:"):
                    summary = line.split(":", 1)[1].strip()
                    break
            catalog[skill_file.stem] = summary
        return catalog

    def load_catalog(self) -> str:
        """Format available skills as a short bullet list for the Manager planner."""
        skills = self.list_skills()
        if not skills:
            return "(No skills installed yet.)"
        return "\n".join(f"- {name}: {summary}" for name, summary in skills.items())

    def get_skill(self, skill_name: str | None) -> str | None:
        """Safely read the full Markdown instructions for a chosen skill."""
        if not skill_name or skill_name.lower() == "null":
            return None

        clean_name = skill_name.strip().removesuffix(".md")
        target = (SKILLS_ROOT / f"{clean_name}.md").resolve()

        # Security check: ensure the file strictly stays inside Appu/skills/
        if not target.is_relative_to(SKILLS_ROOT.resolve()) or not target.exists():
            return None

        return target.read_text(encoding="utf-8").strip()

    def save_skill(self, skill_name: str, content: str) -> dict:
        """Save a NEW skill playbook. Names are lowercase snake_case; existing skills are never overwritten."""
        clean_name = (skill_name or "").strip().lower().removesuffix(".md")
        if not SKILL_NAME_PATTERN.fullmatch(clean_name):
            return {"status": "error", "message": "Skill name must be 3-40 chars of lowercase letters, digits, or underscores."}
        body = (content or "").strip()
        if "summary:" not in body.lower() or len(body) < 40:
            return {"status": "error", "message": "Skill content must include a 'Summary:' line and instructions."}
        if len(body) > 8000:
            return {"status": "error", "message": "Skill content is too long (8000 chars max)."}

        target = (SKILLS_ROOT / f"{clean_name}.md").resolve()
        if not target.is_relative_to(SKILLS_ROOT.resolve()):
            return {"status": "error", "message": "Invalid skill path."}
        if target.exists():
            return {"status": "error", "message": f"A skill named '{clean_name}' already exists."}

        target.write_text(body + "\n", encoding="utf-8")
        return {"status": "success", "message": f"Learned new skill '{clean_name}'.", "name": clean_name}


# Independent self-test: create starter skills and print the catalog
if __name__ == "__main__":
    loader = SkillLoader()
    print("--- AVAILABLE SKILLS ---")
    print(loader.load_catalog())
    print("\n--- SAMPLE SKILL CONTENT (workspace_audit) ---")
    print(loader.get_skill("workspace_audit"))