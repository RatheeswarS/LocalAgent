import json
import threading
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DATA_DIR = PROJECT_ROOT / "database"


class JsonStore:
    """Tiny thread-safe JSON list store (reminders, todos). Writes atomically."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    def load(self) -> list[dict]:
        with self.lock:
            if not self.path.exists():
                return []
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                return data if isinstance(data, list) else []
            except (json.JSONDecodeError, OSError):
                return []

    def save(self, items: list[dict]) -> None:
        with self.lock:
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
            temp.replace(self.path)

    @staticmethod
    def next_id(items: list[dict]) -> int:
        return max((int(item.get("id", 0)) for item in items), default=0) + 1
