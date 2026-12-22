"""Safety net: tests may never start a real self-upgrade or change Appu's real git repo."""
from pathlib import Path

import pytest

from backend.core import command_history, json_store, self_improve
from backend.tools import chrome_bridge, dev_tools, practice_tools

MUTATING = {"worktree", "branch", "merge", "rebase", "commit", "add", "checkout", "reset", "push", "stash"}


@pytest.fixture(autouse=True)
def no_real_upgrades(tmp_path, monkeypatch):
    real_git = dev_tools._git
    real_root = dev_tools.PROJECT_ROOT.resolve()

    def guarded(args, cwd=dev_tools.PROJECT_ROOT, timeout=60):
        read_only = args[:1] == ["branch"] and ("--merged" in args or "--format" in " ".join(args))
        if Path(cwd).resolve() == real_root and args and args[0] in MUTATING and not read_only:
            raise AssertionError(f"test tried to change Appu's real repo: git {' '.join(args)}")
        return real_git(args, cwd, timeout)

    monkeypatch.setattr(dev_tools, "_git", guarded)
    # Never launch the user's Chrome or wait for it in tests
    monkeypatch.setattr(chrome_bridge, "ensure_connected", lambda wait_seconds=0: chrome_bridge.shared().connected())
    monkeypatch.setattr(dev_tools, "_run_claude", lambda *a, **k: {"ok": False, "text": "disabled in tests"})
    monkeypatch.setattr(dev_tools, "JOB_FILE", tmp_path / "upgrade_job.json")
    monkeypatch.setattr(dev_tools, "WORKTREE_DIR", tmp_path / "upgrade-worktree")
    for name in ("JOURNAL_FILE", "STATE_FILE", "LOCK_FILE", "LOG_FILE"):  # Never touch the real self-improvement files
        monkeypatch.setattr(self_improve, name, tmp_path / "self_improve" / getattr(self_improve, name).name)
    monkeypatch.setattr(self_improve, "WORKTREE_DIR", tmp_path / "autoimprove-worktree")
    monkeypatch.setattr(command_history, "DATA_DIR", tmp_path / "database")  # Never write the real history
    monkeypatch.setattr(json_store, "DATA_DIR", tmp_path / "database")  # ...nor real learned recipes/preferences
    monkeypatch.setattr(practice_tools, "CHECKLIST_FILE", tmp_path / "dsa_checklist.md")  # ...nor the real checklist
    for name in ("APPU_AGENT_MODEL", "APPU_MODEL", "APPU_CONFIRMATIONS", "APPU_SEPARATE_BROWSER", "APPU_MAX_STEPS", "APPU_WAKE_WORD"):  # The user's .env model choices must not change test brains
        monkeypatch.delenv(name, raising=False)
