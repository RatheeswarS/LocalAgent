"""SelfUpgrader merging against a real throwaway git repo (no Claude, no restart)."""
import subprocess

import pytest

from backend.tools import dev_tools


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "Appu"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    (root / "a.txt").write_text("one\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    original = dev_tools._git
    monkeypatch.setattr(dev_tools, "_git", lambda args, cwd=root, timeout=60: original(args, cwd, timeout))
    monkeypatch.setattr(dev_tools, "WORKTREE_DIR", tmp_path / "Appu-upgrade")
    monkeypatch.setattr(dev_tools, "PID_FILE", tmp_path / "no.pid")  # No service: no restart
    monkeypatch.setattr(dev_tools.SelfUpgrader, "_run_tests", staticmethod(lambda folder: {"ok": True, "line": "ok"}))
    return root


def upgrade_branch(root, name, filename, text):
    git(root, "branch", name, "main")
    git(root, "checkout", "-q", name)
    (root / filename).write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", f"upgrade {name}")
    git(root, "checkout", "-q", "main")


def test_merges_branch_after_main_moved_on(repo, tmp_path):
    upgrade_branch(repo, "appu/upgrade-1", "b.txt", "feature\n")
    (repo / "c.txt").write_text("user work\n")  # main moves on: no fast-forward possible
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "user commit")

    upgrader = dev_tools.SelfUpgrader(job_file=tmp_path / "job.json")
    assert upgrader.pending_branches() == ["appu/upgrade-1"]
    result = upgrader.merge_pending_upgrades()
    assert result["status"] == "success" and result["merged"] == ["appu/upgrade-1"]
    assert (repo / "b.txt").exists() and (repo / "c.txt").exists()
    assert "appu/upgrade-1" not in git(repo, "branch")
    assert upgrader.pending_branches() == []


def test_conflicting_branch_is_skipped_and_main_untouched(repo, tmp_path):
    upgrade_branch(repo, "appu/upgrade-2", "a.txt", "upgrade version\n")
    (repo / "a.txt").write_text("user version\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "user edit")
    before = git(repo, "rev-parse", "HEAD")

    result = dev_tools.SelfUpgrader(job_file=tmp_path / "job.json").merge_pending_upgrades()
    assert result["status"] == "error" and "conflicts" in result["message"]
    assert git(repo, "rev-parse", "HEAD") == before and (repo / "a.txt").read_text() == "user version\n"
    assert "appu/upgrade-2" in git(repo, "branch")  # Kept so nothing is lost


def test_apply_ready_job(repo, tmp_path):
    upgrade_branch(repo, "appu/upgrade-3", "d.txt", "new tool\n")
    upgrader = dev_tools.SelfUpgrader(job_file=tmp_path / "job.json")
    upgrader.job = {"id": "3", "branch": "appu/upgrade-3", "request": "add a tool", "state": "ready"}
    result = upgrader.apply_upgrade()
    assert result["status"] == "success" and (repo / "d.txt").exists()
    assert upgrader.job["state"] == "applied"


def test_guard_blocks_real_upgrades_in_tests():
    with pytest.raises(AssertionError, match="real repo"):
        dev_tools.SelfUpgrader().start_self_upgrade("Add a joke-telling skill to Appu")
