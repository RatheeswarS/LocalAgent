"""Reading the user's files freely; changing them only with the PIN."""
import time

import pytest

from backend.core import pin as pin_mod
from backend.tools import user_files
from backend.tools.registry import ToolRegistry

PIN = "482915"


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "HP"
    (home / "Documents").mkdir(parents=True)
    (home / "Documents" / "notes.txt").write_text("line one\nbuy milk\nline three\n", encoding="utf-8")
    (home / ".ssh").mkdir()
    (home / ".ssh" / "id_rsa").write_text("PRIVATE")
    (home / "project").mkdir()
    (home / "project" / ".env").write_text("APPU_PIN=1")
    monkeypatch.setattr(user_files, "HOME", home.resolve())
    monkeypatch.setattr(user_files, "BACKUP_DIR", tmp_path / "backups")
    monkeypatch.setattr(user_files, "_shortcut_base",
                        lambda first: home / "Documents" if first.lower() == "documents" else None)
    return home


# ---------------- reading

def test_read_file_with_line_numbers(home):
    result = user_files.read_user_file("documents/notes.txt")
    assert result["status"] == "success" and "2: buy milk" in result["content"] and result["total_lines"] == 3


def test_read_in_parts(home):
    result = user_files.read_user_file("documents/notes.txt", start_line=2, max_lines=1)
    assert result["content"] == "2: buy milk" and result["more"] is True


@pytest.mark.parametrize("path", [".ssh/id_rsa", "project/.env", "../outside.txt", "C:/Windows/win.ini"])
def test_secrets_and_outside_paths_are_refused(home, path):
    assert user_files.read_user_file(path)["status"] == "error"


def test_find_and_list(home):
    assert user_files.find_user_files("notes")["matches"] == ["~/Documents/notes.txt"]
    names = [item["name"] for item in user_files.list_user_folder("")["items"]]
    assert ".ssh" not in names and "Documents" in names


# ---------------- changing

def test_edit_replaces_exact_text_and_backs_up(home, tmp_path):
    result = user_files.edit_user_file("documents/notes.txt", "buy milk", "buy bread")
    assert result["status"] == "success"
    assert "buy bread" in (home / "Documents" / "notes.txt").read_text()
    assert list((tmp_path / "backups").iterdir())[0].read_text().count("buy milk") == 1


def test_edit_requires_unique_match(home):
    result = user_files.edit_user_file("documents/notes.txt", "line", "LINE")
    assert result["status"] == "error" and "2 times" in result["message"]
    assert user_files.edit_user_file("documents/notes.txt", "line", "LINE", replace_all=True)["status"] == "success"


def test_write_will_not_overwrite_without_asking(home):
    assert user_files.write_user_file("documents/notes.txt", "x")["status"] == "error"
    assert user_files.write_user_file("documents/new.txt", "hello")["status"] == "success"


# ---------------- PIN

@pytest.mark.parametrize("said", ["482915", "my pin is 4 8 2 9 1 5", "four eight two nine one five",
                                  "confirm, four eight two, nine one five", "48-29-15"])
def test_pin_matches_spoken_and_typed(said):
    assert pin_mod.pin_matches(said, PIN)


@pytest.mark.parametrize("said", ["confirm", "yes", "482916", "four eight two", ""])
def test_wrong_or_missing_pin(said):
    assert not pin_mod.pin_matches(said, PIN)


def test_redact_hides_pin():
    assert PIN not in pin_mod.redact_pin(f"confirm {PIN}", PIN)
    assert "4 8 2 9 1 5" not in pin_mod.redact_pin("pin 4 8 2 9 1 5", PIN)
    assert "nine" not in pin_mod.redact_pin("four eight two nine one five", PIN)
    assert pin_mod.redact_pin("open youtube", PIN) == "open youtube"


def test_pin_tools_are_always_risky():
    registry = ToolRegistry()
    registry.register("edit", lambda: {"status": "success"}, "edit", pin=True)
    assert registry.needs_pin("edit") and registry.execute("edit")["status"] == "needs_confirmation"
    assert "needs the user's PIN" in registry.describe()


# ---------------- full Manager flow

def _manager_with_pending(monkeypatch, ran):
    from backend.agents.manager_agent import ManagerAgent

    monkeypatch.setenv("APPU_PIN", PIN)
    manager = ManagerAgent.__new__(ManagerAgent)
    manager.recent_turns, manager.memory = [], None
    registry = ToolRegistry()
    registry.register("edit_user_file", lambda **a: ran.append(a) or {"status": "success", "message": "Updated notes.txt."}, "edit", pin=True)
    manager.pending = {"registry": registry, "tool": "edit_user_file", "arguments": {"file_path": "documents/notes.txt"},
                       "agent": "file_agent", "description": "change notes.txt", "created": time.time(), "needs_pin": True}
    return manager


def test_confirm_without_pin_changes_nothing(monkeypatch):
    ran = []
    manager = _manager_with_pending(monkeypatch, ran)
    report = manager._handle_pending("confirm", lambda e: None)
    assert ran == [] and "wasn't the right PIN" in report["final_answer"]
    assert manager.pending is None  # One attempt only


def test_correct_spoken_pin_runs_it_and_is_not_remembered(monkeypatch):
    ran = []
    manager = _manager_with_pending(monkeypatch, ran)
    report = manager._handle_pending("four eight two nine one five", lambda e: None)
    assert ran and "Updated notes.txt" in report["final_answer"]
    assert "nine" not in str(manager.recent_turns) and PIN not in str(manager.recent_turns)


def test_cancel_pin_request(monkeypatch):
    ran = []
    manager = _manager_with_pending(monkeypatch, ran)
    assert "Cancelled" in manager._handle_pending("cancel", lambda e: None)["final_answer"] and ran == []


def test_pin_prompt_wording():
    from backend.agents.manager_agent import ManagerAgent
    assert ManagerAgent.describe_action("edit_user_file", {"file_path": "appu/backend/tools/tab_tools.py"}) == "change tab_tools.py"
