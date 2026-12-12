from datetime import datetime
from pathlib import Path

# Store private memory notebooks in Appu/memory/ (separate from code in backend/memory/)
MEMORY_ROOT = Path(__file__).resolve().parent.parent.parent / "memory"
DAILY_DIR = MEMORY_ROOT / "daily"
PROFILE_FILE = MEMORY_ROOT / "user_profile.md"
LONG_TERM_FILE = MEMORY_ROOT / "long_term_memory.md"

DEFAULT_PROFILE = """# User Profile
- Name: (tell Appu your name, e.g. "remember my name is ...")
- Preferences: Clear, concise answers.
"""

DEFAULT_LONG_TERM = """# Long-Term Memory
- Important facts and decisions saved by Appu appear below.
"""


class MemoryStore:
    """Manages Appu's three persistent memory notebooks: profile, long-term, and daily logs."""

    def __init__(self):
        MEMORY_ROOT.mkdir(parents=True, exist_ok=True)
        DAILY_DIR.mkdir(parents=True, exist_ok=True)

        if not PROFILE_FILE.exists():
            PROFILE_FILE.write_text(DEFAULT_PROFILE, encoding="utf-8")
        if not LONG_TERM_FILE.exists():
            LONG_TERM_FILE.write_text(DEFAULT_LONG_TERM, encoding="utf-8")

    def _today_log_file(self) -> Path:
        """Return the file path for today's daily chat log (e.g., 2026-12-12.md)."""
        today = datetime.now().strftime("%Y-%m-%d")
        return DAILY_DIR / f"{today}.md"

    def save_fact(self, fact: str) -> dict:
        """Save a new important fact into long_term_memory.md."""
        clean_fact = fact.strip()
        if not clean_fact:
            return {"status": "error", "message": "Cannot save an empty memory."}

        today = datetime.now().strftime("%Y-%m-%d")
        entry = f"- [{today}] {clean_fact}\n"
        with LONG_TERM_FILE.open("a", encoding="utf-8") as file:
            file.write(entry)

        return {"status": "success", "message": f"Remembered: {clean_fact}"}

    def update_profile(self, note: str) -> dict:
        """Add a stable preference or profile detail to user_profile.md."""
        clean_note = note.strip()
        if not clean_note:
            return {"status": "error", "message": "Cannot save an empty profile note."}

        entry = f"- {clean_note}\n"
        with PROFILE_FILE.open("a", encoding="utf-8") as file:
            file.write(entry)

        return {"status": "success", "message": f"Updated user profile: {clean_note}"}

    def log_interaction(self, user_message: str, appu_reply: str) -> None:
        """Record a user-Appu conversation turn in today's daily memory log."""
        now = datetime.now().strftime("%H:%M")
        log_file = self._today_log_file()
        entry = f"### [{now}]\n- **User:** {user_message}\n- **Appu:** {appu_reply}\n\n"
        with log_file.open("a", encoding="utf-8") as file:
            file.write(entry)

    def load_context(self, max_daily_chars: int = 2000) -> str:
        """Combine profile, long-term memory, and recent daily logs into one context block."""
        profile = PROFILE_FILE.read_text(encoding="utf-8").strip()
        long_term = LONG_TERM_FILE.read_text(encoding="utf-8").strip()

        daily_file = self._today_log_file()
        if daily_file.exists():
            daily_text = daily_file.read_text(encoding="utf-8").strip()
            # Keep only the most recent part of today's log so prompts stay fast
            if len(daily_text) > max_daily_chars:
                daily_text = "...(earlier today omitted)...\n" + daily_text[-max_daily_chars:]
        else:
            daily_text = "(No conversations logged yet today.)"

        return (
            f"{profile}\n\n"
            f"{long_term}\n\n"
            f"# Today's Recent Activity\n{daily_text}"
        )


# Independent self-test: create notebooks, save a memory, log a chat, and read it all back
if __name__ == "__main__":
    store = MemoryStore()

    print("--- TEST 1: Save a long-term memory ---")
    print(store.save_fact("Prefers simple plain-English explanations for every coding step."))

    print("\n--- TEST 2: Log a sample interaction ---")
    store.log_interaction("Hi Appu!", "Hello! Ready to help on your laptop.")
    print("Logged interaction to today's daily file.")

    print("\n--- TEST 3: Load full memory context for Appu's brain ---")
    print(store.load_context())