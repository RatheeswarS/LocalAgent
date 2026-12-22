import pytest

from backend.core.persona import persona_prompt
from backend.voice.voice_daemon import VoiceDaemon, is_continue_command, is_stop_command, split_for_speech


@pytest.mark.parametrize("said", ["stop", "stop talking", "ok stop", "enough", "that's enough", "shut up", "be quiet", "Stop."])
def test_stop_words(said):
    assert is_stop_command(said)


@pytest.mark.parametrize("said", ["open youtube", "stop the timer later", "play music", ""])
def test_not_stop(said):
    assert is_stop_command(said) == said.startswith("stop")


@pytest.mark.parametrize("said, expected", [("go on", True), ("yes please", True), ("tell me more", True),
                                            ("yeah, continue", True), ("open chrome", False), ("", False)])
def test_continue_words(said, expected):
    assert is_continue_command(said) is expected


def test_short_reply_spoken_whole():
    assert split_for_speech("It's 4 pm, sir.") == ("It's 4 pm, sir.", "")


def test_long_reply_split():
    reply = "First point here. Second point here. " + "More detail follows in this sentence. " * 6
    spoken, rest = split_for_speech(reply)
    assert spoken == "First point here. Second point here."
    assert rest.startswith("More detail")


def test_markdown_removed_before_speaking():
    spoken, _ = split_for_speech("**Done.** See https://example.com for more.")
    assert "*" not in spoken and "http" not in spoken


def test_stop_speaking_drops_queue():
    daemon = VoiceDaemon(handle_command=lambda c: {}, show_orb=False)
    daemon.sleeping = False  # The real voice_state.json may say Appu is asleep, which silences say()
    daemon.say("one")
    daemon.say("two")
    assert daemon.stop_speaking() is True
    assert daemon._speech_queue.empty()
    assert daemon.stop_speaking() is False


def test_persona_asks_for_short_spoken_replies():
    prompt = persona_prompt()
    assert "ONE or TWO short sentences" in prompt and "JARVIS" in prompt


@pytest.mark.parametrize("tool, args, said, expected", [
    ("close_app", {"app_name": "spotify"}, "close spotify", "close Spotify"),
    ("run_laptop_task", {"task": "In the user's open Google Chrome window on Windows, close ONLY the YouTube tab..." * 3},
     "Appu, can you close my YouTube tab please?", "close your youtube tab"),
    ("send_email", {"to": "boss@example.com", "subject": "x", "body": "y" * 500}, "email my boss", "send the email to boss@example.com"),
    ("git_push", {}, "push it", "push the changes to GitHub"),
])
def test_confirmation_is_short(tool, args, said, expected):
    from backend.agents.manager_agent import ManagerAgent
    assert ManagerAgent.describe_action(tool, args, said) == expected


def test_wake_word_off_by_default(monkeypatch):
    monkeypatch.delenv("APPU_WAKE_WORD", raising=False)
    assert VoiceDaemon(handle_command=lambda c: {}, show_orb=False).require_wake is False
    monkeypatch.setenv("APPU_WAKE_WORD", "on")
    assert VoiceDaemon(handle_command=lambda c: {}, show_orb=False).require_wake is True
