"""VS Code is closable via spoken aliases; existing apps unchanged; unknown apps blocked. No real processes touched."""
import pytest

from backend.tools import system_tools
from backend.tools.system_tools import CLOSABLE_APPS, close_app, resolve_closable_app


class FakeProc:
    def __init__(self, name):
        self.info = {"name": name}
        self.terminated = False

    def terminate(self):
        self.terminated = True


@pytest.fixture
def fake_procs(monkeypatch):
    procs = [FakeProc("Code.exe"), FakeProc("Code.exe"), FakeProc("chrome.exe"), FakeProc("Spotify.exe")]
    monkeypatch.setattr(system_tools.psutil, "process_iter", lambda attrs=None: iter(procs))
    return procs


ALIASES = ["vs code", "vscode", "visual studio code", "code", "vsco", "escort",
           "  VS Code ", "VSCODE", "Visual Studio Code\t", " Code", "VSCO", " Escort  "]


@pytest.mark.parametrize("alias", ALIASES)
def test_alias_resolves_to_code_exe(alias):
    key = resolve_closable_app(alias)
    assert key == "vscode"
    assert [p.lower() for p in CLOSABLE_APPS[key]] == ["code.exe"]


def test_vscode_in_approved_close_list():
    assert "vscode" in CLOSABLE_APPS
    blocked = close_app("not-an-app")
    assert "vscode" in blocked["closable_apps"]


@pytest.mark.parametrize("alias", ALIASES)
def test_close_vscode_terminates_only_code(alias, fake_procs):
    result = close_app(alias)
    assert result["status"] == "success" and result["closed"] == 2
    assert [p.terminated for p in fake_procs] == [True, True, False, False]


EXISTING = {
    "chrome": ["chrome.exe"], "edge": ["msedge.exe"], "notepad": ["notepad.exe"],
    "calculator": ["calculatorapp.exe", "calc.exe"], "paint": ["mspaint.exe"], "camera": ["windowscamera.exe"],
    "spotify": ["spotify.exe"], "discord": ["discord.exe"], "whatsapp": ["whatsapp.exe", "whatsapp.root.exe"],
    "telegram": ["telegram.exe"], "steam": ["steam.exe"],
}


@pytest.mark.parametrize("app,procs", EXISTING.items())
def test_existing_apps_unchanged(app, procs):
    assert resolve_closable_app(app) == app
    assert resolve_closable_app(f"  {app.upper()} ") == app
    assert CLOSABLE_APPS[app] == procs


def test_existing_app_close_still_works(fake_procs):
    result = close_app("Spotify")
    assert result["status"] == "success" and result["closed"] == 1
    assert [p.terminated for p in fake_procs] == [False, False, False, True]


@pytest.mark.parametrize("name", ["photoshop", "visual studio", "vs", "codex", "", None, "explorer", "task manager"])
def test_unknown_apps_rejected(name, fake_procs):
    assert resolve_closable_app(name) is None
    result = close_app(name)
    assert result["status"] == "error" and "Blocked" in result["message"]
    assert not any(p.terminated for p in fake_procs)


def test_fast_router_leaves_vscode_close_to_manager():
    """'close vs code' must not be treated as a website tab; it goes through the confirmation gate."""
    import re

    from backend.agents.fast_router import FastRouter

    router = FastRouter.__new__(FastRouter)
    for said in ["vs code", "escort", "visual studio code"]:
        assert router._close_site(re.match(r"(.*)", said)) is None
