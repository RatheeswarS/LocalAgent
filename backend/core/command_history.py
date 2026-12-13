"""Recent commands and how each was handled: instantly on the laptop, or with the Claude brain."""
import json
import threading
from collections import deque
from datetime import datetime
from pathlib import Path

from backend.core.json_store import DATA_DIR

# Tools that hand work to Claude Code itself (not the planner brain, but still Claude)
CLAUDE_CODE_TOOLS = {"run_laptop_task", "start_self_upgrade"}


class CountingBrain:
    """Wraps the brain so the Manager can tell whether a request needed Claude, and how many times."""

    def __init__(self, inner):
        self.inner = inner
        self.calls = 0
        self._lock = threading.Lock()

    def ask(self, *args, **kwargs):
        with self._lock:
            self.calls += 1
        return self.inner.ask(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self.inner, name)


class CommandHistory:
    """The last few commands, saved to database/command_history.json so they survive restarts."""

    def __init__(self, path: Path | None = None, keep: int = 60):
        self.path = path or DATA_DIR / "command_history.json"
        self._lock = threading.Lock()
        self._items: deque = deque(maxlen=keep)
        try:
            self._items.extend(json.loads(self.path.read_text(encoding="utf-8"))[-keep:])
        except (OSError, ValueError):
            pass

    def add(self, entry: dict) -> None:
        entry = {"time": datetime.now().isoformat(timespec="seconds"), **entry}
        with self._lock:
            self._items.append(entry)
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(list(self._items), ensure_ascii=False, indent=1), encoding="utf-8")
            except OSError:
                pass

    def recent(self, limit: int = 20) -> list[dict]:
        with self._lock:
            return list(self._items)[-limit:][::-1]  # Newest first

    def summary(self) -> dict:
        with self._lock:
            items = list(self._items)
        counts = {"instant": 0, "claude": 0, "local": 0}
        for item in items:
            counts["claude" if item.get("used_claude") else "instant" if item.get("route") in {"instant", "learned"} else "local"] += 1
        return {"total": len(items), **counts}
