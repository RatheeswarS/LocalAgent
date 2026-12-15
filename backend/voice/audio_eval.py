"""Measure speech recognition on real, labelled voice clips, so a Whisper change can be checked before it ships.

Labelled clips live in database/voice_tests/ (git-ignored: they are recordings of your voice):
    database/voice_tests/labels.json   [{"file": "0001.wav", "text": "hey appu open youtube", "wake": true}, ...]
    database/voice_tests/0001.wav ...

Make them with:     python scripts/label_clips.py      (labels the recent clips in logs/voice_clips)
Check them with:    python -m backend.voice.audio_eval [--fast base.en] [--command small.en]
or as a test:       python -m pytest -m audio
"""
import argparse
import json
import re
import wave
from pathlib import Path

import numpy as np

from backend.core.json_store import DATA_DIR

TEST_DIR = DATA_DIR / "voice_tests"
LABELS = "labels.json"


def load_labels(folder: Path = TEST_DIR) -> list[dict]:
    try:
        items = json.loads((folder / LABELS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [i for i in items if isinstance(i, dict) and (folder / str(i.get("file", ""))).exists()]


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wav:
        frames = wav.readframes(wav.getnframes())
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32767.0


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", (text or "").lower())


def word_error_rate(reference: str, heard: str) -> float:
    """Edits (substitutions, insertions, deletions) per reference word."""
    ref, hyp = words(reference), words(heard)
    if not ref:
        return 0.0 if not hyp else 1.0
    row = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, start=1):
        previous, row[0] = row[0], i
        for j, h in enumerate(hyp, start=1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (r != h))
    return row[-1] / len(ref)


def evaluate(fast_model_size: str = "base.en", command_model_size: str = "small.en", folder: Path = TEST_DIR,
             whisper_cls=None) -> dict:
    """Run every labelled clip through both Whisper passes the daemon uses. Returns per-clip results and totals."""
    from backend.voice.voice_daemon import match_wake, strip_wake_words, transcribe

    if whisper_cls is None:
        from faster_whisper import WhisperModel as whisper_cls
    fast = whisper_cls(fast_model_size, device="cpu", compute_type="int8")
    accurate = fast if command_model_size == fast_model_size else whisper_cls(command_model_size, device="cpu", compute_type="int8")
    results = []
    for item in load_labels(folder):
        audio = read_wav(folder / item["file"])
        quick = transcribe(fast, audio)
        careful = transcribe(accurate, audio, hotwords=True)
        woke = match_wake(quick)[0] or match_wake(careful)[0]
        expected_wake = bool(item.get("wake", True))
        command = strip_wake_words(match_wake(careful)[1]) if woke else careful
        reference = strip_wake_words(match_wake(item["text"])[1]) if expected_wake else item["text"]
        results.append({"file": item["file"], "said": item["text"], "fast": quick, "accurate": careful,
                        "wake_expected": expected_wake, "wake_heard": woke,
                        "wer": round(word_error_rate(reference, command), 3)})
    n = len(results)
    return {
        "fast_model": fast_model_size, "command_model": command_model_size, "clips": n, "results": results,
        "wake_accuracy": round(sum(r["wake_expected"] == r["wake_heard"] for r in results) / n, 3) if n else None,
        "false_wakes": sum(r["wake_heard"] and not r["wake_expected"] for r in results),
        "missed_wakes": sum(r["wake_expected"] and not r["wake_heard"] for r in results),
        "mean_wer": round(sum(r["wer"] for r in results) / n, 3) if n else None,
    }


def main() -> None:
    import os

    parser = argparse.ArgumentParser(description="Score Whisper settings on your labelled voice clips.")
    parser.add_argument("--fast", default=os.getenv("APPU_WHISPER_MODEL", "base.en"))
    parser.add_argument("--command", default=os.getenv("APPU_WHISPER_COMMAND_MODEL", "small.en"))
    args = parser.parse_args()
    report = evaluate(args.fast, args.command)
    if not report["clips"]:
        print(f"No labelled clips in {TEST_DIR}. Run: python scripts/label_clips.py")
        return
    for r in report["results"]:
        flag = "ok " if r["wake_expected"] == r["wake_heard"] and r["wer"] <= 0.25 else "BAD"
        print(f"{flag} {r['file']}  WER {r['wer']:.2f}  wake {r['wake_heard']!s:5} (want {r['wake_expected']!s:5})  "
              f"said: {r['said']!r}  heard: {r['accurate']!r}")
    print(f"\n{report['clips']} clips · fast={report['fast_model']} command={report['command_model']} · "
          f"wake accuracy {report['wake_accuracy']:.0%} ({report['false_wakes']} false, {report['missed_wakes']} missed) · "
          f"mean WER {report['mean_wer']:.2f}")


if __name__ == "__main__":
    main()
