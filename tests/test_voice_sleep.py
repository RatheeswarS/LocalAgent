"""Sleep mode ("be silent" ... "wake up, Appu") and filtering of background audio."""
import pytest

from backend.voice import voice_daemon as vd


@pytest.mark.parametrize("said", ["be silent", "go silent", "Be silent now.", "go to sleep", "sleep", "stop listening",
                                  "please be silent", "stop taking my commands", "shush", "do not disturb",
                                  "go select", "Go select.", "go silence"])  # Logged mishearing of "go silent"
def test_sleep_commands(said):
    assert vd.is_sleep_command(said)


@pytest.mark.parametrize("said", ["set a sleep timer for 10 minutes", "put the laptop to sleep at 10", "play silent night",
                                  "go select the first tab", "select all", "go to select"])
def test_not_sleep_commands(said):
    assert not vd.is_sleep_command(said)


@pytest.mark.parametrize("said", ["Wake up, Appu.", "Appu, wake up", "hey appu wake up", "wake up appu", "Appu, I'm back.",
                                  "appu start listening"])
def test_wake_up(said):
    assert vd.is_wake_up(said, "Appu")


@pytest.mark.parametrize("said", ["wake up", "wake up everyone", "time to wake up", "Appu open youtube", "hello"])
def test_not_wake_up(said):
    assert not vd.is_wake_up(said, "Appu")


@pytest.mark.parametrize("heard", [
    "I am not a man. I am a man. I am a man.",
    "i'll be at the end of the video i will be at the end of the video i will be at the end of the video",
    "i will be at the end of the video i will be at the end of the video",
    "Thanks for watching.", "I'll see you next time.", "Thank you very much.",
    "Hello everyone. I am here with you. I am here with you. I am here with you.",
])
def test_background_audio_is_ignored(heard):
    assert vd.is_hallucination(heard)


@pytest.mark.parametrize("heard", ["Appu, open YouTube.", "pause the movie", "switch to chrome", "close this tab and open gmail"])
def test_real_commands_pass(heard):
    assert not vd.is_hallucination(heard)


def test_repeated_name_is_not_a_command():
    assert vd.strip_wake_words("hey appu hey appu", "Appu") == ""
    assert vd.strip_wake_words("appu open youtube", "Appu") == "open youtube"


def test_second_listen_must_agree_with_first():
    # Logged false wakes: accurate model invented "Appu ..." from unrelated audio
    assert vd.word_overlap("We want those more of those whole TVs.", "is a part of our team") < 0.5
    assert vd.word_overlap("pastor open youtube", "open youtube") >= 0.5


class FakeDaemon:
    """Just enough of VoiceDaemon for set_sleeping / say."""
    set_sleeping = vd.VoiceDaemon.set_sleeping
    say = vd.VoiceDaemon.say
    _set_state = vd.VoiceDaemon._set_state

    def __init__(self, tmp_path):
        self.sleeping = False
        self.muted = False
        self.state = "idle"
        self.orb = None
        self._unsaid = ""
        self.follow_up_until = self.conversation_until = 99.0
        self.STATE_FILE = tmp_path / "voice_state.json"
        import queue
        self._speech_queue = queue.Queue()
        self._speech_epoch = 0
        self.stopped = 0

    def stop_speaking(self):
        self.stopped += 1
        return True


def test_sleep_silences_replies_but_not_reminders(tmp_path, monkeypatch):
    monkeypatch.setattr(vd, "tones", lambda *a: None)
    d = FakeDaemon(tmp_path)
    d.set_sleeping(True)
    assert d.sleeping and d.state == "sleeping" and d.stopped == 1
    assert d.follow_up_until == 0 and d.conversation_until == 0
    assert '"sleeping": true' in d.STATE_FILE.read_text()
    d._set_state("idle")
    assert d.state == "sleeping"
    d.say("Switched to Chrome.")
    assert d._speech_queue.empty()  # Replies are not spoken while asleep
    d.say("Reminder. Call mom.", alert=True)
    assert d._speech_queue.qsize() == 1  # Reminders still are
    d.set_sleeping(False)
    assert not d.sleeping and d.state == "idle"
