"""Web login protection: lockout after repeated wrong PINs, and session tokens so the PIN isn't sent every time.

- 5 wrong PINs in a row lock the login for 15 minutes; each further lockout doubles (30, 60 ... max 24 h).
  A correct PIN clears the count. The state is saved, so restarting the server doesn't reset a lockout.
- A correct PIN returns a random token (valid 7 days). The browser sends the token instead of the PIN.
  Only a SHA-256 hash of each token is stored on disk.
"""
import hashlib
import json
import secrets
import threading
import time
from pathlib import Path

from backend.core import json_store

TOKEN_PREFIX = "tok_"
MAX_FAILURES = 5
LOCK_SECONDS = 15 * 60
MAX_LOCK_SECONDS = 24 * 3600
TOKEN_SECONDS = 7 * 24 * 3600


class LockedOut(Exception):
    def __init__(self, seconds: int):
        self.seconds = seconds
        minutes = max(1, round(seconds / 60))
        super().__init__(f"Too many wrong PINs. Try again in {minutes} minute{'s' if minutes != 1 else ''}.")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class LoginGuard:
    def __init__(self, path: Path | None = None, clock=time.time):
        self.path = Path(path) if path else json_store.DATA_DIR / "sessions.json"
        self.clock = clock
        self._lock = threading.Lock()
        state = self._load()
        self.tokens: dict[str, float] = dict(state.get("tokens") or {})  # hash -> expiry time
        self.failures = int(state.get("failures") or 0)
        self.lockouts = int(state.get("lockouts") or 0)
        self.locked_until = float(state.get("locked_until") or 0.0)

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self) -> None:
        now = self.clock()
        self.tokens = {h: exp for h, exp in self.tokens.items() if exp > now}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"tokens": self.tokens, "failures": self.failures, "lockouts": self.lockouts,
                                             "locked_until": self.locked_until}), encoding="utf-8")
        except OSError:
            pass

    def locked_for(self) -> int:
        return max(0, int(self.locked_until - self.clock()))

    def try_pin(self, given: str | None, pin: str) -> bool:
        """Check a PIN attempt. Raises LockedOut while locked (without checking the PIN at all)."""
        with self._lock:
            if self.locked_for():
                raise LockedOut(self.locked_for())
            if given and pin and secrets.compare_digest(given.encode("utf-8"), pin.encode("utf-8")):
                if self.failures or self.lockouts:
                    self.failures = self.lockouts = 0
                    self._save()
                return True
            self.failures += 1
            if self.failures >= MAX_FAILURES:
                self.failures = 0
                self.locked_until = self.clock() + min(MAX_LOCK_SECONDS, LOCK_SECONDS * 2 ** self.lockouts)
                self.lockouts += 1
                print(f"[Security] {MAX_FAILURES} wrong PINs: web login locked for {self.locked_for() // 60} minutes")
            self._save()
            return False

    def issue_token(self) -> tuple[str, float]:
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        expires = self.clock() + TOKEN_SECONDS
        with self._lock:
            self.tokens[_hash(token)] = expires
            self._save()
        return token, expires

    def token_valid(self, token: str | None) -> bool:
        if not token or not token.startswith(TOKEN_PREFIX):
            return False
        with self._lock:
            expires = self.tokens.get(_hash(token))
            return bool(expires and expires > self.clock())

    def revoke(self, token: str | None) -> None:
        if token:
            with self._lock:
                if self.tokens.pop(_hash(token), None):
                    self._save()
