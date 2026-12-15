"""Speech recognition on real, labelled clips (python -m pytest -m audio), plus the scoring helpers."""
import json
import os
import wave
from types import SimpleNamespace

import numpy as np
import pytest

from backend.voice import audio_eval
from backend.voice.audio_eval import evaluate, load_labels, word_error_rate


def test_word_error_rate():
    assert word_error_rate("open youtube music", "open youtube music") == 0
    assert word_error_rate("open youtube music", "open you tube music") == pytest.approx(2 / 3)
    assert word_error_rate("", "") == 0 and word_error_rate("", "hello") == 1


def _clip(folder, name):
    with wave.open(str(folder / name), "wb") as wav:
        wav.setnchannels(1), wav.setsampwidth(2), wav.setframerate(16000)
        wav.writeframes((np.zeros(1600)).astype(np.int16).tobytes())


def test_evaluate_scores_wake_and_words(tmp_path):
    _clip(tmp_path, "0001.wav")
    _clip(tmp_path, "0002.wav")
    (tmp_path / "labels.json").write_text(json.dumps([
        {"file": "0001.wav", "text": "hey appu open youtube", "wake": True},
        {"file": "0002.wav", "text": "the tv in the background", "wake": False},
        {"file": "missing.wav", "text": "x", "wake": True},
    ]))
    heard = iter(["hey appu open you tube", "hey appu open you tube", "the tv in the background", "the tv in the background"])

    class FakeWhisper:
        def __init__(self, *a, **k):
            pass

        def transcribe(self, audio, **kwargs):
            return [SimpleNamespace(text=next(heard), no_speech_prob=0.0, avg_logprob=0.0)], None

    report = evaluate("base.en", "base.en", folder=tmp_path, whisper_cls=FakeWhisper)
    assert report["clips"] == 2 and report["wake_accuracy"] == 1.0 and report["false_wakes"] == 0
    assert report["results"][0]["wer"] == pytest.approx(2 / 2)  # "open youtube" heard as "open you tube"
    assert report["results"][1]["wer"] == 0


@pytest.mark.audio
@pytest.mark.skipif(not load_labels(), reason="no labelled clips yet: run python scripts/label_clips.py")
def test_real_clips_meet_the_bar():
    """Run after changing Whisper models, prompts or wake-word rules. Bars can be tuned in the environment."""
    report = evaluate(os.getenv("APPU_WHISPER_MODEL", "base.en"), os.getenv("APPU_WHISPER_COMMAND_MODEL", "small.en"))
    bad = [r for r in report["results"] if r["wake_expected"] != r["wake_heard"] or r["wer"] > 0.5]
    for r in bad:
        print(f"{r['file']}: said {r['said']!r}, heard {r['accurate']!r}, wake {r['wake_heard']} (want {r['wake_expected']})")
    assert report["wake_accuracy"] >= float(os.getenv("APPU_AUDIO_MIN_WAKE_ACCURACY", "0.9"))
    assert report["mean_wer"] <= float(os.getenv("APPU_AUDIO_MAX_WER", "0.3"))
