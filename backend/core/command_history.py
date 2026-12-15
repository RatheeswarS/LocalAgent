"""Recent commands and how each was handled: instantly on the laptop, or with the Claude brain."""
import json
import threading
import uuid
from collections import deque
from datetime import date, datetime, timedelta
from pathlib import Path

from backend.core import telemetry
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
        response = self.inner.ask(*args, **kwargs)
        stats = telemetry.current()  # This thread's request: calls, tokens, cost and models, never mixed with others
        if stats is not None:
            stats.add_call(response.get("usage"), response.get("cost_usd"),
                           response.get("models") or ([kwargs["model"]] if kwargs.get("model") else []))
        return response

    def __getattr__(self, name):
        return getattr(self.inner, name)


USAGE_FIELDS = ("calls", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
KEEP_DAYS = 90


class CommandHistory:
    """The last few commands, saved to database/command_history.json so they survive restarts.

    Claude usage (calls, tokens, cost, models) is also added up per day in database/claude_usage.json, which
    keeps 90 days, so the daily totals stay right even though only the last 60 commands are kept.
    """

    def __init__(self, path: Path | None = None, keep: int = 60, usage_path: Path | None = None):
        self.path = path or DATA_DIR / "command_history.json"
        self.usage_path = usage_path or self.path.with_name("claude_usage.json")
        self._lock = threading.Lock()
        self._items: deque = deque(maxlen=keep)
        try:
            self._items.extend(json.loads(self.path.read_text(encoding="utf-8"))[-keep:])
        except (OSError, ValueError):
            pass
        try:
            self._days: dict = json.loads(self.usage_path.read_text(encoding="utf-8"))
            if not isinstance(self._days, dict):
                self._days = {}
        except (OSError, ValueError):
            self._days = {}

    def add(self, entry: dict) -> str:
        """Save one command. Returns its id (for annotate())."""
        entry = {"time": datetime.now().isoformat(timespec="seconds"), "id": uuid.uuid4().hex[:12], **entry}
        with self._lock:
            self._items.append(entry)
            self._count_usage(entry)
            self._write()
        return entry["id"]

    def annotate(self, entry_id: str, **timings: float) -> None:
        """Add stage timings measured after the reply, e.g. how long it took to speak."""
        with self._lock:
            for item in self._items:
                if item.get("id") == entry_id:
                    item.setdefault("timings", {}).update({k: round(float(v), 2) for k, v in timings.items()})
                    self._write(usage=False)
                    return

    def _count_usage(self, entry: dict) -> None:
        day = self._days.setdefault(entry["time"][:10], {"requests": 0, "claude_requests": 0, "cost_usd": 0.0,
                                                         **{f: 0 for f in USAGE_FIELDS}, "models": {}})
        day["requests"] += 1
        usage = entry.get("usage") or {}
        if entry.get("brain_calls"):
            day["claude_requests"] += 1
        day["calls"] += int(entry.get("brain_calls") or 0)
        for field in USAGE_FIELDS[1:]:
            day[field] += int(usage.get(field) or 0)
        day["cost_usd"] = round(day["cost_usd"] + float(usage.get("cost_usd") or 0.0), 6)
        for model in entry.get("models") or []:  # Which model ran the request, and how often it failed
            stats = day["models"].setdefault(model, {"requests": 0, "failed": 0})
            stats["requests"] += 1
            stats["failed"] += entry.get("status") == "error"
        cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
        for old in [d for d in self._days if d < cutoff]:
            del self._days[old]

    def _write(self, usage: bool = True) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(list(self._items), ensure_ascii=False, indent=1), encoding="utf-8")
            if usage:
                self.usage_path.write_text(json.dumps(self._days, indent=1), encoding="utf-8")
        except OSError:
            pass

    def daily_usage(self, days: int = 7) -> list[dict]:
        """Claude totals for the last few days, newest first (days with no use are included as zeros)."""
        with self._lock:
            out = []
            for back in range(days):
                day = (date.today() - timedelta(days=back)).isoformat()
                totals = self._days.get(day) or {}
                out.append({"date": day, "requests": totals.get("requests", 0),
                            "claude_requests": totals.get("claude_requests", 0),
                            "cost_usd": round(totals.get("cost_usd", 0.0), 4),
                            **{f: totals.get(f, 0) for f in USAGE_FIELDS},
                            "models": dict(totals.get("models") or {})})
            return out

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
