from datetime import datetime
from pathlib import Path

from backend.core.json_store import DATA_DIR, JsonStore
from backend.core.winutil import run_powershell
from backend.tools.scheduler_tools import ReminderStore
from backend.tools.system_tools import DISTRACTION_APPS, close_app

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
NOTES_FILE = PROJECT_ROOT / "workspace" / "notes" / "quick_notes.md"
MAX_CLIPBOARD_CHARS = 4000
PRIORITIES = {"low", "normal", "high"}


class TodoStore:
    """Persistent todo list in database/todos.json."""

    def __init__(self, path: Path | None = None):
        self.store = JsonStore(path or DATA_DIR / "todos.json")

    def add_todo(self, task: str, priority: str = "normal", due: str = "") -> dict:
        """Add a task to the todo list. priority: low | normal | high. due: optional free text date."""
        clean = (task or "").strip()
        if not clean:
            return {"status": "error", "message": "Task cannot be empty."}
        level = (priority or "normal").strip().lower()
        if level not in PRIORITIES:
            level = "normal"
        with self.store.lock:
            items = self.store.load()
            todo = {
                "id": JsonStore.next_id(items),
                "task": clean,
                "priority": level,
                "due": (due or "").strip(),
                "done": False,
                "created": datetime.now().isoformat(timespec="seconds"),
            }
            items.append(todo)
            self.store.save(items)
        return {"status": "success", "message": f"Added todo #{todo['id']}: {clean}", "todo": todo}

    def list_todos(self, include_done: bool = False) -> dict:
        """List todos, high priority first. Completed items are hidden unless include_done=true."""
        order = {"high": 0, "normal": 1, "low": 2}
        items = [item for item in self.store.load() if include_done or not item.get("done")]
        items.sort(key=lambda item: (item.get("done", False), order.get(item.get("priority"), 1), item["id"]))
        return {"status": "success", "count": len(items), "todos": items}

    def complete_todo(self, todo_id: int) -> dict:
        """Mark a todo as done by its id."""
        with self.store.lock:
            items = self.store.load()
            for item in items:
                if int(item["id"]) == int(todo_id):
                    item["done"] = True
                    item["completed"] = datetime.now().isoformat(timespec="seconds")
                    self.store.save(items)
                    return {"status": "success", "message": f"Completed: {item['task']}"}
        return {"status": "error", "message": f"No todo with id {todo_id}."}

    def remove_todo(self, todo_id: int) -> dict:
        """Delete a todo by its id."""
        with self.store.lock:
            items = self.store.load()
            remaining = [item for item in items if int(item["id"]) != int(todo_id)]
            if len(remaining) == len(items):
                return {"status": "error", "message": f"No todo with id {todo_id}."}
            self.store.save(remaining)
        return {"status": "success", "message": f"Removed todo #{todo_id}."}

    def open_count(self) -> int:
        return sum(1 for item in self.store.load() if not item.get("done"))


def save_quick_note(text: str) -> dict:
    """Append a timestamped note to workspace/notes/quick_notes.md."""
    clean = (text or "").strip()
    if not clean:
        return {"status": "error", "message": "Note cannot be empty."}
    NOTES_FILE.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    with NOTES_FILE.open("a", encoding="utf-8") as file:
        file.write(f"- [{stamp}] {clean}\n")
    return {"status": "success", "message": "Note saved to workspace/notes/quick_notes.md."}


def read_quick_notes(last_n: int = 20) -> dict:
    """Read the most recent quick notes."""
    if not NOTES_FILE.exists():
        return {"status": "success", "notes": [], "message": "No quick notes yet."}
    lines = [line for line in NOTES_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]
    count = max(1, min(int(last_n), 100))
    return {"status": "success", "notes": lines[-count:]}


def read_clipboard() -> dict:
    """Read the current text on the laptop clipboard."""
    result = run_powershell("Get-Clipboard -Raw")
    if not result["ok"]:
        return {"status": "error", "message": f"Could not read clipboard: {result['error'][:200]}"}
    text = result["output"]
    return {
        "status": "success",
        "truncated": len(text) > MAX_CLIPBOARD_CHARS,
        "text": text[:MAX_CLIPBOARD_CHARS] or "(clipboard is empty or not text)",
    }


def write_clipboard(text: str) -> dict:
    """Copy text to the laptop clipboard (replaces what's there)."""
    if not text:
        return {"status": "error", "message": "Nothing to copy."}
    result = run_powershell("Set-Clipboard -Value $env:APPU_CLIP", env_vars={"APPU_CLIP": text[:20000]})
    if not result["ok"]:
        return {"status": "error", "message": f"Could not write clipboard: {result['error'][:200]}"}
    return {"status": "success", "message": f"Copied {len(text)} characters to the clipboard."}


class FocusTools:
    """Pomodoro-style focus sessions built on top of the reminder store."""

    def __init__(self, reminders: ReminderStore):
        self.reminders = reminders

    def start_focus_session(self, minutes: int = 25, close_distractions: bool = False) -> dict:
        """Start a focus timer; optionally close distracting apps (needs confirmation)."""
        length = max(5, min(int(minutes), 180))
        timer = self.reminders.add_reminder(
            f"Focus session complete ({length} min). Time for a short break.", in_minutes=length
        )
        closed: list[str] = []
        if close_distractions:
            for app in DISTRACTION_APPS:
                outcome = close_app(app)
                if outcome.get("closed"):
                    closed.append(app)
        return {
            "status": timer["status"],
            "message": f"Focus session started for {length} minutes."
            + (f" Closed: {', '.join(closed)}." if closed else ""),
        }
