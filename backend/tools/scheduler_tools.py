from datetime import datetime, timedelta
from pathlib import Path

from backend.core.json_store import DATA_DIR, JsonStore

REPEAT_STEPS = {
    "none": None,
    "hourly": timedelta(hours=1),
    "daily": timedelta(days=1),
    "weekly": timedelta(weeks=1),
}
TIME_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S")


def parse_when(at: str, now: datetime) -> datetime:
    """Parse 'YYYY-MM-DD HH:MM' or just 'HH:MM' (today, or tomorrow if already past)."""
    text = (at or "").strip()
    for fmt in TIME_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass
    try:
        clock = datetime.strptime(text, "%H:%M").time()
    except ValueError as error:
        raise ValueError(f"Could not understand time '{at}'. Use 'YYYY-MM-DD HH:MM' or 'HH:MM'.") from error
    candidate = datetime.combine(now.date(), clock)
    return candidate if candidate > now else candidate + timedelta(days=1)


class ReminderStore:
    """Persistent reminders/timers in database/reminders.json, fired by the Proactive Monitor."""

    def __init__(self, path: Path | None = None):
        self.store = JsonStore(path or DATA_DIR / "reminders.json")

    def add_reminder(self, message: str, in_minutes: float = 0, at: str = "", repeat: str = "none") -> dict:
        """Create a reminder either `in_minutes` from now or `at` a clock time."""
        clean = (message or "").strip()
        if not clean:
            return {"status": "error", "message": "Reminder message cannot be empty."}

        repeat_key = (repeat or "none").strip().lower()
        if repeat_key not in REPEAT_STEPS:
            return {"status": "error", "message": f"repeat must be one of {list(REPEAT_STEPS)}."}

        now = datetime.now()
        try:
            if at:
                due = parse_when(at, now)
            else:
                minutes = float(in_minutes)
                if minutes <= 0:
                    return {"status": "error", "message": "Provide in_minutes > 0 or an 'at' time."}
                due = now + timedelta(minutes=minutes)
        except (ValueError, TypeError) as error:
            return {"status": "error", "message": str(error)}

        if due <= now:
            return {"status": "error", "message": "That time is already in the past."}

        with self.store.lock:
            items = self.store.load()
            reminder = {
                "id": JsonStore.next_id(items),
                "message": clean,
                "due": due.isoformat(timespec="seconds"),
                "repeat": repeat_key,
                "created": now.isoformat(timespec="seconds"),
            }
            items.append(reminder)
            self.store.save(items)

        return {
            "status": "success",
            "message": f"Reminder #{reminder['id']} set for {due.strftime('%a %d %b %H:%M')}"
            + (f", repeating {repeat_key}" if repeat_key != "none" else "")
            + ".",
            "reminder": reminder,
        }

    def schedule_command(self, command: str, in_minutes: float = 0, at: str = "", repeat: str = "none") -> dict:
        """Run a command later as if the user said it then, e.g. 'open YouTube in Chrome' at 07:00 daily."""
        clean = (command or "").strip()
        if not clean:
            return {"status": "error", "message": "The scheduled command cannot be empty."}
        result = self.add_reminder(f"Scheduled: {clean}", in_minutes=in_minutes, at=at, repeat=repeat)
        if result["status"] != "success":
            return result
        with self.store.lock:
            items = self.store.load()
            for item in items:
                if item["id"] == result["reminder"]["id"]:
                    item["command"] = clean
                    result["reminder"] = item
            self.store.save(items)
        result["message"] = result["message"].replace("Reminder", "Scheduled command", 1)
        return result

    def set_timer(self, minutes: float, label: str = "Timer") -> dict:
        """Start a countdown timer that alerts when it finishes."""
        return self.add_reminder(f"Timer finished: {label}", in_minutes=minutes)

    def list_reminders(self) -> dict:
        """List all upcoming reminders and timers, soonest first."""
        items = sorted(self.store.load(), key=lambda item: item["due"])
        return {"status": "success", "count": len(items), "reminders": items}

    def cancel_reminder(self, reminder_id: int) -> dict:
        """Cancel a reminder by its id."""
        with self.store.lock:
            items = self.store.load()
            remaining = [item for item in items if int(item["id"]) != int(reminder_id)]
            if len(remaining) == len(items):
                return {"status": "error", "message": f"No reminder with id {reminder_id}."}
            self.store.save(remaining)
        return {"status": "success", "message": f"Cancelled reminder #{reminder_id}."}

    def pop_due(self, now: datetime | None = None) -> list[dict]:
        """Return reminders that are due; reschedule repeating ones and drop one-time ones."""
        current = now or datetime.now()
        fired: list[dict] = []
        with self.store.lock:
            items = self.store.load()
            keep: list[dict] = []
            for item in items:
                due = datetime.fromisoformat(item["due"])
                if due > current:
                    keep.append(item)
                    continue
                fired.append(dict(item))
                step = REPEAT_STEPS.get(item.get("repeat", "none"))
                if step:
                    while due <= current:
                        due += step
                    item["due"] = due.isoformat(timespec="seconds")
                    keep.append(item)
            if fired:
                self.store.save(keep)
        return fired

    def upcoming_today(self) -> list[dict]:
        end_of_day = datetime.combine(datetime.now().date(), datetime.max.time())
        return [
            item for item in self.list_reminders()["reminders"]
            if datetime.fromisoformat(item["due"]) <= end_of_day
        ]
