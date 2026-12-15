"""Label recent voice clips so they become a speech-recognition test set.

The voice daemon keeps your last utterances in logs/voice_clips/ (named by time and what Whisper heard).
This walks through the ones not labelled yet: it plays each clip, shows what was heard, and asks what
you really said. Labelled copies go to database/voice_tests/ (git-ignored: they are recordings of you).

    python scripts/label_clips.py            label new clips
    python -m backend.voice.audio_eval       score the current Whisper settings on them
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.voice.audio_eval import LABELS, TEST_DIR  # noqa: E402

CLIP_DIR = ROOT / "logs" / "voice_clips"


def play(path: Path) -> None:
    try:
        import winsound
        winsound.PlaySound(str(path), winsound.SND_FILENAME)
    except (ImportError, RuntimeError):
        pass


def main() -> None:
    TEST_DIR.mkdir(parents=True, exist_ok=True)
    labels_path = TEST_DIR / LABELS
    try:
        labels = json.loads(labels_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        labels = []
    done = {item.get("source") for item in labels}
    clips = [c for c in sorted(CLIP_DIR.glob("*.wav")) if c.name not in done]
    if not clips:
        print("No new clips. Talk to Appu for a while, then run this again.")
        return
    print(f"{len(clips)} new clips. For each: Enter = what was heard is right, type the real words to correct it,")
    print("'n' = background noise / not meant for Appu, 'r' = replay, 's' = skip, 'q' = quit.\n")
    for clip in clips:
        heard = clip.stem.split("_", 1)[1].replace("_", " ") if "_" in clip.stem else ""
        while True:
            play(clip)
            answer = input(f"{clip.name}\n  heard: {heard!r}\n  said > ").strip()
            if answer.lower() != "r":
                break
        if answer.lower() == "q":
            break
        if answer.lower() == "s":
            continue
        if answer.lower() == "n":
            text, wake = heard if heard != "silence" else "", False
        else:
            text = answer or heard
            wake = input("  was it addressed to Appu? [Y/n] > ").strip().lower() != "n"
        name = f"{len(labels) + 1:04d}.wav"
        shutil.copy2(clip, TEST_DIR / name)
        labels.append({"file": name, "text": text, "wake": wake, "source": clip.name})
        labels_path.write_text(json.dumps(labels, indent=1), encoding="utf-8")
    print(f"\n{len(labels)} labelled clips in {TEST_DIR}.")


if __name__ == "__main__":
    main()
