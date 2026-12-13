import subprocess
from email.message import EmailMessage
from pathlib import Path

import numpy as np
import pytest

from backend.tools import dev_tools, transfer_tools
from backend.tools.browser_tools import _safe_url
from backend.tools.email_tools import _plain_body
from backend.voice.voice_daemon import FRAME, UtteranceSegmenter, clean_for_speech, match_wake


# ---------------- uploads anywhere (fenced) ----------------

@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    project = home / "Documents" / "Appu"
    (project / "workspace").mkdir(parents=True)
    monkeypatch.setattr(transfer_tools, "HOME_ROOT", home.resolve())
    monkeypatch.setattr(transfer_tools, "PROJECT_ROOT", project)
    monkeypatch.setattr(transfer_tools, "WORKSPACE_ROOT", (project / "workspace").resolve())
    monkeypatch.setattr(transfer_tools, "UPLOAD_DIR", project / "workspace" / "uploads")
    monkeypatch.setattr(transfer_tools, "APPROVED_FOLDERS", {"desktop": home / "Desktop"})
    return home


def test_upload_destinations_allowed(fake_home):
    assert transfer_tools.resolve_upload_dir("Music/Mixes") == (fake_home / "Music" / "Mixes").resolve()
    assert transfer_tools.resolve_upload_dir("desktop/Projects") == (fake_home / "Desktop" / "Projects").resolve()
    assert transfer_tools.resolve_upload_dir("").name == "uploads"
    path = transfer_tools.prepare_upload_path("../../evil.txt", "Music")
    assert path.parent == (fake_home / "Music").resolve() and path.name == "evil.txt"


@pytest.mark.parametrize("dest", [
    "AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup",
    ".ssh",
    "Documents/Appu/backend",
    "Documents/Appu",
    "../outside",
    "C:/Windows/System32",
])
def test_upload_destinations_blocked(fake_home, dest):
    with pytest.raises(PermissionError):
        transfer_tools.resolve_upload_dir(dest)


def test_upload_never_overwrites(fake_home):
    (fake_home / "Music").mkdir()
    (fake_home / "Music" / "song.mp3").write_text("x")
    assert transfer_tools.prepare_upload_path("song.mp3", "Music").name != "song.mp3"


def test_list_directories_hides_protected(fake_home):
    (fake_home / "AppData").mkdir()
    (fake_home / ".ssh").mkdir()
    (fake_home / "Music").mkdir()
    folders = transfer_tools.list_directories("")["folders"]
    assert "Music" in folders and "AppData" not in folders and ".ssh" not in folders
    assert transfer_tools.list_directories("Nope/Missing")["status"] == "error"
    assert not (fake_home / "Nope").exists()


# ---------------- voice ----------------

@pytest.mark.parametrize("heard, command", [
    ("Appu, what's the weather?", "what's the weather?"),
    ("Hey Apu open YouTube", "open youtube"),
    ("Okay Appu.", ""),
    ("appu play some music", "play some music"),
])
def test_wake_word_matches(heard, command):
    woke, cmd = match_wake(heard, "Appu")
    assert woke and cmd.rstrip("?") == command.rstrip("?")


@pytest.mark.parametrize("heard", ["I was talking to my friend yesterday", "the app is slow", "happy birthday to you"])
def test_wake_word_ignores_normal_speech(heard):
    assert match_wake(heard, "Appu")[0] is False


def test_segmenter_finds_one_utterance():
    seg = UtteranceSegmenter()
    rng = np.random.default_rng(0)
    quiet = [rng.normal(0, 0.001, FRAME).astype(np.float32) for _ in range(40)]
    loud = [(0.1 * np.sin(np.linspace(0, 200, FRAME))).astype(np.float32) for _ in range(40)]
    results = [seg.feed(f) for f in quiet + loud + quiet]
    utterances = [r for r in results if r is not None]
    assert len(utterances) == 1
    assert len(utterances[0]) >= 40 * FRAME


def test_clean_for_speech():
    text = clean_for_speech("**Done**, sir. See https://example.com/x and ```code```")
    assert "http" not in text and "*" not in text and "code omitted" in text


# ---------------- email / browser helpers ----------------

def test_plain_body_prefers_text_and_strips_html():
    msg = EmailMessage()
    msg.set_content("Plain hello")
    msg.add_alternative("<p>HTML <script>x</script>hello</p>", subtype="html")
    assert _plain_body(msg) == "Plain hello"
    html_only = EmailMessage()
    html_only.set_content("<p>Hi <b>there</b></p><style>p{}</style>", subtype="html")
    assert _plain_body(html_only) == "Hi there"


def test_browser_url_safety():
    assert _safe_url("youtube.com") == "https://youtube.com"
    for bad in ["file:///C:/Windows/win.ini", "javascript:alert(1)", "chrome://settings"]:
        with pytest.raises(ValueError):
            _safe_url(bad)


# ---------------- git safety ----------------

def _init_repo(path: Path):
    for args in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "T"]):
        subprocess.run(["git", *args], cwd=path, check=True)


def test_git_commit_refuses_secrets(tmp_path, monkeypatch):
    monkeypatch.setattr(dev_tools, "HOME_ROOT", tmp_path.resolve())
    _init_repo(tmp_path)
    (tmp_path / "app.py").write_text("print(1)")
    (tmp_path / ".env").write_text("KEY=1")
    result = dev_tools.git_commit("first", repo=str(tmp_path))
    assert result["status"] == "error" and ".env" in result["message"]
    (tmp_path / ".env").unlink()
    assert dev_tools.git_commit("first", repo=str(tmp_path))["status"] == "success"
    assert dev_tools.git_status(repo=str(tmp_path))["changed_count"] == 0


def test_git_repo_must_be_inside_home(tmp_path, monkeypatch):
    monkeypatch.setattr(dev_tools, "HOME_ROOT", (tmp_path / "home").resolve())
    assert dev_tools.git_status(repo=str(tmp_path))["status"] == "error"


def test_upgrade_needs_a_real_request_and_something_to_apply(tmp_path, monkeypatch):
    upgrader = dev_tools.SelfUpgrader(job_file=tmp_path / "job.json")
    monkeypatch.setattr(upgrader, "pending_branches", lambda: [])
    assert upgrader.start_self_upgrade("hi")["status"] == "error"
    assert upgrader.apply_upgrade()["status"] == "error"


def test_upgrade_job_survives_restart(tmp_path):
    job_file = tmp_path / "job.json"
    first = dev_tools.SelfUpgrader(job_file=job_file)
    first.job = {"id": "1", "branch": "appu/upgrade-1", "request": "add a tool", "state": "ready"}
    first._save()
    assert dev_tools.SelfUpgrader(job_file=job_file).job["state"] == "ready"


def test_interrupted_build_is_marked_failed(tmp_path):
    job_file = tmp_path / "job.json"
    job_file.write_text('{"id": "1", "branch": "appu/upgrade-1", "request": "x", "state": "running"}', encoding="utf-8")
    job = dev_tools.SelfUpgrader(job_file=job_file).job
    assert job["state"] == "failed" and "restart" in job["summary"]


def test_busy_upgrader_refuses_second_start(tmp_path):
    upgrader = dev_tools.SelfUpgrader(job_file=tmp_path / "job.json")
    upgrader.job = {"id": "1", "branch": "b", "request": "add a weather tool", "state": "running"}
    assert "still building" in upgrader.start_self_upgrade("add a tool that closes tabs")["message"]
    upgrader.job["state"] = "ready"
    assert "install the upgrade" in upgrader.start_self_upgrade("add a tool that closes tabs")["message"]


class FakeUpgrader:
    def __init__(self, state=None, pending=()):
        self.job = {"state": state} if state else None
        self.pending = list(pending)
        self.calls = []

    def start_self_upgrade(self, request):
        self.calls.append(("start", request))
        return {"message": "On it."}

    def pending_branches(self):
        return self.pending

    def apply_upgrade(self):
        self.calls.append(("apply",))
        return {"message": "Upgrade installed."}

    def merge_pending_upgrades(self):
        self.calls.append(("merge",))
        return {"message": "Merged."}

    def discard_upgrade(self):
        self.calls.append(("discard",))
        return {"message": "Discarded."}

    def upgrade_status(self):
        self.calls.append(("status",))
        return {"message": "Still building."}


@pytest.mark.parametrize("said", [
    "upgrade yourself to close chrome tabs by name",
    "add a tool that reads my calendar",
    "Appu, can you add a new feature to tell me the weather every morning and then read it out loud",
    "give yourself the ability to control spotify",
    "build a new command for checking cricket scores",
    "update your code so that the orb glows red when the battery is low",
])
def test_upgrade_phrases_start_upgrade_directly(said):
    from backend.agents.fast_router import FastRouter
    up = FakeUpgrader()
    assert FastRouter(upgrader=up).try_handle(said) == "On it."
    assert up.calls[0][0] == "start"


@pytest.mark.parametrize("said, call", [
    ("install the upgrade", "apply"), ("apply the update", "apply"), ("merge your branches", "merge"),
    ("merge all pending upgrades", "merge"), ("discard the upgrade", "discard"),
    ("how's the upgrade going", "status"), ("is the upgrade ready", "status"),
])
def test_upgrade_follow_ups(said, call):
    from backend.agents.fast_router import FastRouter
    up = FakeUpgrader(state="ready")
    assert FastRouter(upgrader=up).try_handle(said)
    assert up.calls == [(call,)]


def test_install_it_only_means_upgrade_when_one_is_waiting():
    from backend.agents.fast_router import FastRouter
    assert FastRouter(upgrader=FakeUpgrader()).try_handle("install it") is None
    up = FakeUpgrader(state="ready")
    assert FastRouter(upgrader=up).try_handle("install it") == "Upgrade installed."


@pytest.mark.parametrize("heard, command", [
    ("Search for the Thunderbolts movie Appu.", "search for the thunderbolts movie"),
    ("Yeah, I confirm Appu.", "yeah i confirm"),
    ("Open YouTube, Appu please", "open youtube"),
    ("Hey, Appu open youtube", "open youtube"),
    ("Yes i can appu i confirm", "i confirm"),
    ("Hey up, open youtube", "open youtube"),          # misheard name, but clearly an instruction
    ("Happy, pause the movie", "pause the movie"),
])
def test_wake_word_anywhere(heard, command):
    woke, cmd = match_wake(heard, "Appu")
    assert woke and cmd == command


@pytest.mark.parametrize("heard", ["I was talking to Appu yesterday", "Hope and watch out for me.", "Thanks for watching.",
                                   "Happy new year everyone", "Up in the sky"])
def test_chatter_is_not_a_wake(heard):
    assert match_wake(heard, "Appu")[0] is False


def test_command_like():
    from backend.voice.voice_daemon import is_command_like
    assert is_command_like("Pause the movie.") and is_command_like("switch to the chrome tab")
    assert not is_command_like("Thanks for watching.") and not is_command_like("It's been so long now man")
