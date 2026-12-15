"""Per-request measurements, kept per thread so two requests running side by side never mix their numbers.

What one request records: how many times it asked Claude, the tokens and cost Claude reported, which models
answered, and how long each stage took (speech-to-text, planning, each agent turn and tool, summarising).
"""
import threading
import time
from contextlib import contextmanager

_local = threading.local()


class RequestStats:
    def __init__(self):
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.cache_read_tokens = 0
        self.cache_write_tokens = 0
        self.cost_usd = 0.0
        self.models: set[str] = set()
        self.stages: list[tuple[str, float]] = []

    def add_call(self, usage: dict | None = None, cost_usd: float | None = None, models=()) -> None:
        self.calls += 1
        usage = usage or {}
        self.input_tokens += int(usage.get("input_tokens") or 0)
        self.output_tokens += int(usage.get("output_tokens") or 0)
        self.cache_read_tokens += int(usage.get("cache_read_input_tokens") or 0)
        self.cache_write_tokens += int(usage.get("cache_creation_input_tokens") or 0)
        self.cost_usd += float(cost_usd or 0.0)
        self.models.update(m for m in models if m)

    def timings(self) -> dict[str, float]:
        """Stage name -> total seconds (a stage that ran several times is added up), in first-seen order."""
        totals: dict[str, float] = {}
        for name, seconds in self.stages:
            totals[name] = round(totals.get(name, 0.0) + seconds, 2)
        return totals

    def usage(self) -> dict:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "cost_usd": round(self.cost_usd, 6),
        }


def begin() -> RequestStats:
    """Start measuring a new request on this thread."""
    _local.stats = RequestStats()
    return _local.stats


def current() -> RequestStats | None:
    return getattr(_local, "stats", None)


def record_stage(name: str, seconds: float) -> None:
    stats = current()
    if stats is not None:
        stats.stages.append((name, max(0.0, float(seconds))))


@contextmanager
def stage(name: str):
    """with stage("plan"): ...  -> adds the elapsed time to this thread's request."""
    started = time.perf_counter()
    try:
        yield
    finally:
        record_stage(name, time.perf_counter() - started)
