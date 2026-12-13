"""What Appu has learned about how the user likes things: voice speed, voice, brevity, words to listen for.

Saved to database/preferences.json. Read on every use (cheap), so changes apply immediately everywhere.
"""
import json
import re
import threading
from pathlib import Path

from backend.core import json_store

DEFAULTS = {"tts_rate": 4, "tts_voice": "", "brief": False, "vocabulary": []}
MAX_VOCABULARY = 40
VOICES = {
    "female": "en-GB-SoniaNeural", "woman": "en-GB-SoniaNeural", "girl": "en-GB-SoniaNeural", "lady": "en-GB-SoniaNeural",
    "male": "en-GB-RyanNeural", "man": "en-GB-RyanNeural", "boy": "en-GB-RyanNeural", "british": "en-GB-RyanNeural",
    "default": "", "normal": "", "usual": "", "old": "", "original": "",
    "indian": "en-IN-PrabhatNeural", "indian male": "en-IN-PrabhatNeural", "indian female": "en-IN-NeerjaNeural",
    "american": "en-US-GuyNeural", "american male": "en-US-GuyNeural", "american female": "en-US-JennyNeural",
    "australian": "en-AU-WilliamNeural",
}
# Words that are never worth teaching the speech recogniser (they're common anyway)
COMMON = {"the", "a", "an", "and", "of", "in", "on", "for", "to", "with", "latest", "video", "videos", "new", "song",
          "songs", "official", "full", "live", "best", "top", "music", "i", "my", "youtube", "google", "chrome", "open",
          "play", "search", "tab", "window", "news", "today", "tamil", "english", "hindi"}


class Preferences:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else json_store.DATA_DIR / "preferences.json"
        self._lock = threading.Lock()

    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return {**DEFAULTS, **data} if isinstance(data, dict) else dict(DEFAULTS)
        except (OSError, ValueError):
            return dict(DEFAULTS)

    def update(self, **changes) -> dict:
        with self._lock:
            data = {**self.load(), **changes}
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                temp = self.path.with_suffix(".tmp")
                temp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
                temp.replace(self.path)
            except OSError:
                pass
            return data

    # ----- voice -----
    def tts_rate(self) -> str:
        rate = int(self.load().get("tts_rate", 4))
        return f"{rate:+d}%"

    def change_rate(self, delta: int | None) -> int:
        """delta=None resets to normal. Returns the new rate (percent)."""
        rate = 4 if delta is None else max(-40, min(60, int(self.load().get("tts_rate", 4)) + delta))
        self.update(tts_rate=rate)
        return rate

    def tts_voice(self, default: str) -> str:
        return self.load().get("tts_voice") or default

    # ----- speech recognition vocabulary -----
    def vocabulary(self) -> list[str]:
        return [str(word) for word in self.load().get("vocabulary", []) if str(word).strip()]

    def add_vocabulary(self, *words: str) -> list[str]:
        """Remember names so speech recognition hears them right next time. Newest first, no duplicates."""
        current = self.vocabulary()
        added = []
        for word in words:
            word = re.sub(r"\s+", " ", str(word)).strip(" .,'\"")
            if not (2 < len(word) <= 40) or word.lower() in COMMON:
                continue
            current = [w for w in current if w.lower() != word.lower()]
            current.insert(0, word)
            added.append(word)
        if added:
            self.update(vocabulary=current[:MAX_VOCABULARY])
        return added

    def stt_prompt(self, base: str) -> str:
        """Whisper's initial prompt: the wake phrase plus the names the user tends to say."""
        words = self.vocabulary()[:20]
        return f"{base} {', '.join(words)}." if words else base


def proper_names(text: str) -> list[str]:
    """'Madan Gowri latest video' -> ['Madan Gowri']: runs of Capitalised words worth teaching the recogniser."""
    names = []
    for run in re.findall(r"\b[A-Z][\w'’-]+(?:\s+[A-Z][\w'’-]+)*", text or ""):
        words = [w for w in run.split() if w.lower() not in COMMON]
        if words and len(" ".join(words)) > 2:
            names.append(" ".join(words))
    return names


_shared: Preferences | None = None


def shared() -> Preferences:
    global _shared
    if _shared is None or _shared.path.parent != json_store.DATA_DIR:
        _shared = Preferences()
    return _shared


def preference_notes() -> str:
    """Extra speaking rules the user has asked for, added to Claude's persona prompt."""
    return "- The user asked for BRIEF replies: one short sentence whenever possible." if shared().load().get("brief") else ""
