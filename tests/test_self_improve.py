import json
import subprocess
from datetime import datetime, timedelta

import pytest

from backend.core import claude_bin, self_improve, startup_routine

LOG = """[Voice] command: open youtube  [timing: speech-to-text 1.2s]
[Voice] reply: Opening YouTube.
[Manager] timings: stt 1.2s, instant 0.1s, total 1.3s
[Voice] command: tell me the latest news in tech  [timing: speech-to-text 2.11s]

[Manager] Planning: tell me the latest news in tech
[web_agent step 1] tool: news_search({'query': 'tech'})
[Voice] reply: Brain error: '"C:\\\\npm\\\\claude.exe"' is not recognized as an internal or external command,
[Voice] ignored (no wake word, level 0.03): See you in the next video.
[Email] slot u/0: signed in as someone@gmail.com
"""


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.delenv("APPU_SELF_IMPROVE", raising=False)
    monkeypatch.delenv("APPU_SELF_IMPROVE_EVERY_HOURS", raising=False)
    monkeypatch.delenv("APPU_SELF_IMPROVE_MAX_PER_DAY", raising=False)
    startup_routine._reset_for_tests()
    yield
    startup_routine._reset_for_tests()


def test_evidence_puts_the_failing_latest_command_first_and_hides_emails():
    evidence = self_improve.gather_evidence(LOG)
    assert evidence["latest"].startswith("[Voice] command: tell me the latest news in tech")
    assert "is not recognized" in evidence["latest"]
    assert "someone@gmail.com" not in evidence["latest"] + evidence["problems"]
    assert "See you in the next video" not in evidence["problems"]  # Background chatter isn't a problem
    assert "is not recognized" in evidence["problems"]
    assert "stt 1.2s" in evidence["timings"]


def test_read_new_log_only_reads_what_is_new():
    self_improve.LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    self_improve.LOG_FILE.write_text("old line\n", encoding="utf-8")
    state = {}
    assert "old line" in self_improve._read_new_log(state)
    with self_improve.LOG_FILE.open("a", encoding="utf-8") as log:
        log.write("new line\n")
    assert self_improve._read_new_log(state).strip() == "new line"


NOW = datetime(2026, 12, 22, 3, 0)


@pytest.mark.parametrize("state, idle, running, expected", [
    ({}, 3600, False, ""),
    ({}, 60, False, "using the laptop"),
    ({}, 3600, True, "upgrade"),
    ({"last_run": (NOW - timedelta(hours=1)).isoformat()}, 3600, False, "less than 3 hours"),
    ({"last_run": (NOW - timedelta(hours=3)).isoformat()}, 3600, False, ""),
    ({"runs": {"2026-12-22": 4}}, 3600, False, "limit"),
])
def test_when_to_run(state, idle, running, expected):
    reason = self_improve.why_skip(state, NOW, idle, running)
    assert (expected in reason) if expected else reason == ""


def test_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("APPU_SELF_IMPROVE", "off")
    assert "turned off" in self_improve.why_skip({}, NOW, 3600, False)


def test_parse_result():
    title, summary = self_improve._parse_result("Done.\nTITLE: I fixed the news crash\nSUMMARY: The path was wrong.\nmore")
    assert title == "I fixed the news crash"
    assert summary.startswith("The path was wrong.")


def _write_journal(entries):
    self_improve.JOURNAL_FILE.parent.mkdir(parents=True, exist_ok=True)
    self_improve.JOURNAL_FILE.write_text(json.dumps(entries), encoding="utf-8")


def test_brief_line_tells_each_improvement_once(monkeypatch):
    monkeypatch.setattr(self_improve, "_in_main", lambda commit: True)
    _write_journal([
        {"state": "merged", "title": "I fixed the news crash.", "commit": "abc", "told": False},
        {"state": "waiting", "title": "I sped up the planner", "told": False},
        {"state": "merged", "title": "Old one", "told": True},
    ])
    line = self_improve.brief_line()
    assert "improved myself 1 time: I fixed the news crash." in line
    assert "Old one" not in line
    assert "needs your OK: I sped up the planner" in line and "merge your upgrades" in line
    assert self_improve.brief_line() == ""  # Already told


def test_rolled_back_change_is_not_claimed(monkeypatch):
    monkeypatch.setattr(self_improve, "_in_main", lambda commit: False)
    _write_journal([{"state": "merged", "title": "I broke boot", "commit": "abc", "told": False}])
    line = self_improve.brief_line()
    assert "I broke boot" not in line and "didn't pass" in line


def test_wake_routine_mentions_improvements_in_the_greeting():
    spoken = []
    startup_routine.run_wake_routine(spoken.append, lambda: {"status": "success", "total_unread": 0, "emails": []},
                                     improvements=lambda: "While you were away I improved myself 1 time: X.")
    assert spoken[0] == "Hello sir. While you were away I improved myself 1 time: X. Now I'm checking your Gmail."


def test_skipped_run_changes_nothing(monkeypatch):
    monkeypatch.setattr(self_improve, "_idle_seconds", lambda: 0)
    assert self_improve.run_once(now=NOW)["state"] == "skipped"
    assert not self_improve.STATE_FILE.exists()


# ---------------- Claude Code path (the "is not recognized" crash while Claude Code updates itself) ----------------

def test_prefers_the_real_exe_behind_the_npm_shim(tmp_path, monkeypatch):
    shim = tmp_path / "npm" / "claude.cmd"
    exe = tmp_path / "npm" / claude_bin.NPM_EXE
    exe.parent.mkdir(parents=True)
    shim.write_text("@echo off")
    exe.write_text("")
    monkeypatch.delenv("APPU_CLAUDE_PATH", raising=False)
    monkeypatch.setattr(claude_bin.shutil, "which", lambda name: str(shim))
    assert claude_bin.find_claude() == str(exe)


def test_looks_missing():
    assert claude_bin.looks_missing("'\"C:\\x\\claude.exe\"' is not recognized as an internal or external command,")
    assert not claude_bin.looks_missing("Rate limited")


def test_brain_retries_when_claude_is_mid_update(monkeypatch):
    from backend.providers import claude_cli
    calls = []
    missing = subprocess.CompletedProcess([], 1, stdout="", stderr="'claude.exe' is not recognized as an internal or external command,")
    ok = subprocess.CompletedProcess([], 0, stdout=json.dumps({"result": "Hi", "usage": {}}), stderr="")

    def fake_run(command, **kwargs):
        calls.append(command[0])
        return missing if len(calls) == 1 else ok

    monkeypatch.setattr(claude_cli, "find_claude", lambda: "claude.exe")
    monkeypatch.setattr(claude_cli, "wait_for_claude", lambda: "claude.exe")
    monkeypatch.setattr(claude_cli.subprocess, "run", fake_run)
    brain = claude_cli.ClaudeCLIProvider()
    assert brain.ask("hello") ["reply"] == "Hi"
    assert len(calls) == 2
