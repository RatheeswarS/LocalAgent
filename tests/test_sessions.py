"""Web login: lockout after 5 wrong PINs, and session tokens instead of sending the PIN every time."""
import json

import pytest

from backend.core.sessions import LockedOut, LoginGuard


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def test_five_wrong_pins_lock_for_15_minutes_then_doubles(tmp_path):
    clock = Clock()
    guard = LoginGuard(tmp_path / "s.json", clock=clock)
    for _ in range(5):
        assert guard.try_pin("0000", "482915") is False
    with pytest.raises(LockedOut):
        guard.try_pin("482915", "482915")  # Even the right PIN is refused while locked
    clock.now += 15 * 60 + 1
    for _ in range(5):
        guard.try_pin("1111", "482915")
    assert 29 * 60 < guard.locked_for() <= 30 * 60  # Second lockout: 30 minutes


def test_correct_pin_resets_the_count(tmp_path):
    guard = LoginGuard(tmp_path / "s.json", clock=Clock())
    for _ in range(4):
        guard.try_pin("0000", "482915")
    assert guard.try_pin("482915", "482915") is True
    for _ in range(4):
        guard.try_pin("0000", "482915")
    assert guard.locked_for() == 0


def test_lockout_survives_restart(tmp_path):
    clock = Clock()
    guard = LoginGuard(tmp_path / "s.json", clock=clock)
    for _ in range(5):
        guard.try_pin("0000", "482915")
    assert LoginGuard(tmp_path / "s.json", clock=clock).locked_for() > 0


def test_tokens_last_seven_days_and_are_stored_hashed(tmp_path):
    clock = Clock()
    guard = LoginGuard(tmp_path / "s.json", clock=clock)
    token, _expires = guard.issue_token()
    assert token.startswith("tok_") and guard.token_valid(token)
    assert token not in (tmp_path / "s.json").read_text()
    assert LoginGuard(tmp_path / "s.json", clock=clock).token_valid(token)  # Still logged in after a restart
    clock.now += 7 * 24 * 3600 + 1
    assert not guard.token_valid(token)
    assert not guard.token_valid("482915") and not guard.token_valid("tok_forged")


def test_revoke(tmp_path):
    guard = LoginGuard(tmp_path / "s.json", clock=Clock())
    token, _ = guard.issue_token()
    guard.revoke(token)
    assert not guard.token_valid(token)
    assert json.loads((tmp_path / "s.json").read_text())["tokens"] == {}
