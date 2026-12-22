"""Always-on desktop voice for Appu: say "Appu, ..." and it listens, acts, and answers out loud.

Pipeline: microphone -> energy VAD (utterances) -> faster-whisper (offline) -> wake word check
-> ManagerAgent -> spoken reply (edge-tts neural voice, Windows SAPI fallback).
"""
import asyncio
import ctypes
import os
import queue
import random
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

from backend.core.persona import assistant_name, user_title
from backend.core import preferences
from backend.core.pin import redact_pin, spoken_digits

SAMPLE_RATE = 16000
CONVERSATION_SECONDS = 15  # After Appu replies, instructions work without saying "Appu" for this long
FRAME = 480  # 30 ms

def log(message: str) -> None:
    from backend.core.pin import redact_pin
    print(f"[Voice] {redact_pin(message)}", flush=True)


CLIP_DIR = Path(__file__).resolve().parent.parent.parent / "logs" / "voice_clips"


def normalize(audio: np.ndarray, target_peak: float = 0.9, max_gain: float = 40.0) -> np.ndarray:
    """Bring quiet laptop-mic speech up to a healthy level before transcription."""
    audio = audio - float(np.mean(audio))
    peak = float(np.max(np.abs(audio))) or 1e-6
    return (audio * min(target_peak / peak, max_gain)).astype(np.float32)


def save_clip(audio: np.ndarray, label: str, keep: int | None = None) -> None:
    """Keep the last few utterances locally (logs/ is git-ignored) for debugging recognition and for labelling
    into a test set (scripts/label_clips.py). APPU_VOICE_CLIPS sets how many are kept (default 20)."""
    if keep is None:
        try:
            keep = max(1, int(os.getenv("APPU_VOICE_CLIPS", "20")))
        except ValueError:
            keep = 20
    import wave
    try:
        CLIP_DIR.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^a-z0-9]+", "_", label.lower())[:40].strip("_") or "clip"
        path = CLIP_DIR / f"{time.strftime('%H%M%S')}_{safe}.wav"
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(SAMPLE_RATE)
            wav.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
        for old in sorted(CLIP_DIR.glob("*.wav"))[:-keep]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


BLUETOOTH_MIC_HINTS = ("headset", "hands-free", "handsfree", "bthhfenum", "bluetooth", "hf audio", "airpods", "buds")
VIRTUAL_INPUT_HINTS = ("sound mapper", "primary sound capture", "stereo mix", "what u hear", "loopback")


def is_bluetooth_mic(name: str) -> bool:
    """Opening a Bluetooth headset's mic switches it to hands-free (call) mode, which drops ALL audio on it -
    YouTube, music - to mono phone quality for as long as the mic stays open. Appu avoids these."""
    lowered = name.lower()
    return any(hint in lowered for hint in BLUETOOTH_MIC_HINTS)


def pick_microphones(devices: list[dict], default_name: str, wasapi: int | None, wanted: str = "") -> list[tuple[int, dict]]:
    """Input devices to try, best first.

    APPU_MIC (wanted) picks by part of the name and may even choose a Bluetooth mic. Otherwise Bluetooth and
    virtual inputs are skipped (the Windows default is often the earbuds' headset mic), the default is used if
    it is a real built-in mic, then the laptop's mic array, WASAPI first (Windows noise suppression applied)."""
    ranked = []
    for index, device in enumerate(devices):
        if device["max_input_channels"] <= 0:
            continue
        name = device["name"].lower()
        if wanted:
            if wanted not in name:
                continue
        elif is_bluetooth_mic(name) or any(hint in name for hint in VIRTUAL_INPUT_HINTS) or "@system32" in name:
            continue
        is_default = name[:24] in default_name or default_name[:24] in name
        builtin = "array" in name or "microphone" in name
        ranked.append(((device["hostapi"] != wasapi, not is_default, not builtin, index), index, device))
    ranked.sort(key=lambda item: item[0])
    return [(index, device) for _, index, device in ranked]


def open_microphone(sd, callback):
    """Open the best microphone (see pick_microphones). APPU_MIC in .env can pick one by part of its name,
    e.g. APPU_MIC=Array, or APPU_MIC=Enco to use the earbuds anyway (music drops to call quality while Appu runs)."""
    wanted = os.getenv("APPU_MIC", "").strip().lower()
    default = sd.query_devices(kind="input")
    wasapi = next((i for i, api in enumerate(sd.query_hostapis()) if "WASAPI" in api["name"]), None)
    candidates = pick_microphones(list(sd.query_devices()), default["name"].lower(), wasapi, wanted)
    if not candidates:
        if is_bluetooth_mic(default["name"]):
            log("WARNING: only a Bluetooth headset mic is available; using it lowers the headset's sound quality.")
        candidates = [(None, default)]
    for index, device in candidates:
        channels = min(2, device["max_input_channels"])
        extra = sd.WasapiSettings(auto_convert=True) if index is not None and device["hostapi"] == wasapi else None
        try:
            stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=channels, dtype="float32", blocksize=FRAME,
                                    device=index, callback=callback, extra_settings=extra)
            stream.start()
            log(f"microphone: {device['name']} ({sd.query_hostapis(device['hostapi'])['name']}, {channels} ch)")
            return stream
        except Exception as error:
            log(f"could not open {device['name']}: {error}")
    raise RuntimeError("No usable microphone found.")


def transcribe(model, audio: np.ndarray, prompt: str | None = "", hotwords: bool = False) -> str:
    """Transcribe one utterance; drop low-confidence segments (noise, coughs, TV mumble).

    prompt="" biases toward the wake word; prompt=None disables the bias (used while Appu is talking,
    so its own voice isn't misheard as "Hey Appu").
    """
    prefs = preferences.shared()
    segments, _info = model.transcribe(
        normalize(audio), language="en", beam_size=5,
        # Names the user tends to say (learned from past commands) bias recognition towards them
        initial_prompt=prefs.stt_prompt(f"Hey {assistant_name()}.") if prompt == "" else prompt,
        condition_on_previous_text=False, without_timestamps=True,
        **({"hotwords": " ".join([assistant_name(), *prefs.vocabulary()[:10]])} if hotwords else {}),
    )
    kept = [s.text for s in segments if not (s.no_speech_prob > 0.6 and s.avg_logprob < -1.0)]
    return " ".join(kept).strip()


WAKE_VARIANTS = ["appu", "apu", "appoo", "apoo", "appo", "happu", "uppu", "abu", "a poo", "app who", "app you", "up who",
                 "apoo", "aapu", "apple", "hapu", "upu", "oppu", "appuh", "a pu", "ap who", "abbu", "apo"]
# How Whisper mishears "Appu" when it's spoken fast or quietly. Only trusted when the rest sounds like a command.
WEAK_WAKE = re.compile(r"^(?:h?[aeou]h?p{1,2}(?:u|oo|o|y|ie|i|a|er)?|hope|happen|oppo|op|up|ah|apart|epic)$")
GREETING = r"(?:hey|hi|hay|ok|okay|yo|hello|oi|a|the)"
COMMAND_START = re.compile(
    r"^(?:please |can you |could you |would you |will you |just |now |and |so |ok |okay |actually |i want you to |"
    r"i need you to |go ahead and )*"
    r"(?:open|close|launch|start|stop|play|pause|resume|continue|skip|next|previous|go|switch|change|show|hide|search|"
    r"find|look|google|turn|set|put|make|take|tell|what|what's|whats|who|when|where|why|how|which|is|are|do|does|"
    r"remind|add|remove|delete|send|read|check|call|text|message|mute|unmute|volume|brightness|scroll|zoom|refresh|"
    r"reload|minimi[sz]e|maximi[sz]e|lock|copy|paste|type|write|save|create|list|give|bring|move|jump|full|"
    r"increase|decrease|lower|raise|louder|quieter|yes|yeah|yep|no|nope|confirm|confirmed|cancel|i confirm|"
    r"go back|back|forward|enough|shut|quiet|tab|new tab|reopen|restore|navigate|download|upload|explain|summari[sz]e|"
    r"translate|define|restart|reboot|upgrade|update|install|fix|remember|always|never|don't|be|wake|sleep|focus|let's|let me|help|i want|i need|i'd like|i wanna|can|could|would|will)\b"
)


# ---------------------------------------------------------------- wake word

def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]", " ", text.lower())).strip()


def is_command_like(text: str) -> bool:
    """Does this sound like something said TO Appu (an instruction or question), not background chatter?"""
    heard = _normalize(text)
    return len(heard.split()) >= 1 and bool(COMMAND_START.match(heard))


def wake_word_required() -> bool:
    return os.getenv("APPU_WAKE_WORD", "off").strip().lower() in {"on", "1", "true", "yes"}


def find_wake(transcript: str, name: str | None = None) -> tuple[str | None, str]:
    """Return (strength, command). strength: 'strong' (clearly 'Appu'), 'weak' (probably a mishearing), or None.

    The wake word may come first ("Appu, open YouTube") or last ("open YouTube, Appu").
    """
    heard = _normalize(transcript)
    words = heard.split()
    if not words:
        return None, ""
    variants = list(dict.fromkeys(([_normalize(name)] if name else []) + WAKE_VARIANTS))
    alternation = "|".join(re.escape(v) for v in sorted(variants, key=len, reverse=True))
    strong = re.compile(rf"\b(?:{GREETING} )?(?:{alternation})\b")

    match = strong.search(heard)
    if match:
        before = heard[: match.start()].strip(" ,.")
        after = re.sub(r"^(?:please|now|thanks|thank you)$", "", heard[match.end():].strip(" ,.")).strip()
        # "Appu, open X" / "hey, Appu open X" -> after; "open X, Appu" -> before; "yes I can, Appu, I confirm" -> after
        if len(before.split()) <= 1:
            return "strong", after
        if not after:
            return "strong", before
        # Name in the middle: only a wake if one side is an instruction (not "I told Appu yesterday")
        if is_command_like(after):
            return "strong", after
        if is_command_like(before):
            return "strong", before
        return None, ""

    # Weak: a mishearing in the first two words (after an optional greeting), or the very last word
    index = 1 if words[0] in {"hey", "hi", "hay", "ok", "okay", "yo", "hello", "oi"} and len(words) > 1 else 0
    if WEAK_WAKE.match(words[index]):
        command = " ".join(words[index + 1:]).strip(" ,.")
        if command and is_command_like(command):
            return "weak", command
    if len(words) > 2 and WEAK_WAKE.match(words[-1]):
        command = " ".join(words[:-1]).strip(" ,.")
        if is_command_like(command):
            return "weak", command
    return None, ""


# "go select" / "go silence" are how Whisper mishears "go silent". The pattern must match the whole utterance, so
# "go select the first tab" is still a normal command.
SLEEP_PATTERN = re.compile(
    r"^(?:(?:please|ok|okay|now|just|can you|could you)\s+)*(?:be silent|go silent|go select|go silence|silent mode|"
    r"stay silent|be quiet now|"
    r"go to sleep|sleep|sleep mode|go sleep|stop listening|don'?t listen|stop taking (?:my )?commands|take a break|"
    r"mute yourself|shush|leave me alone|do not disturb|don'?t disturb me|that'?s all for now|go quiet)"
    r"(?:\s+(?:now|for now|please|for a while))*$"
)
WAKE_UP_PATTERN = re.compile(r"\b(?:wake up|wakey|get up|start listening|i'?m back|come back|you can listen|listen again)\b")
OUTRO_HALLUCINATIONS = re.compile(r"^(?:thanks? (?:you )?for watching|see you (?:next time|in the next)|please subscribe|"
                                  r"i'?ll see you next time|thank you(?: very much)?(?: for watching)?|bye(?: bye)?)\b")


def is_sleep_command(command: str) -> bool:
    return bool(SLEEP_PATTERN.match(_normalize(command)))


def is_wake_up(transcript: str, name: str | None = None) -> bool:
    """'Wake up, Appu' / 'Appu, wake up' / 'hey Appu, start listening'. Needs the name, so TV can't wake it."""
    heard = _normalize(transcript)
    if not WAKE_UP_PATTERN.search(heard):
        return False
    variants = list(dict.fromkeys(([_normalize(name)] if name else []) + WAKE_VARIANTS))
    return any(re.search(rf"\b{re.escape(v)}\b", heard) for v in variants)


def strip_wake_words(command: str, name: str | None = None) -> str:
    """'hey appu hey appu' -> '', 'appu open youtube' -> 'open youtube' (Whisper often repeats the name)."""
    previous = None
    while command and previous != command:
        previous = command
        strength, rest = find_wake(command, name)
        if strength == "strong":
            command = rest
    return command.strip(" ,.")


def is_hallucination(text: str) -> bool:
    """Whisper's typical inventions on background audio: the same sentence over and over, video outros."""
    heard = _normalize(text)
    if not heard:
        return True
    if OUTRO_HALLUCINATIONS.match(heard):
        return True
    sentences = [x.strip().lower() for x in re.split(r"[.!?]+", text) if x.strip()]
    if len(sentences) >= 3 and max(sentences.count(x) for x in sentences) * 2 >= len(sentences):
        return True
    words = heard.split()
    if len(words) >= 8:  # "i'll be at the end of the video i will be at the end of the video ..."
        words = words[:60]
        for size in range(4, len(words) // 2 + 1):  # Any phrase of 4+ words said twice in a row
            for start in range(0, len(words) - 2 * size + 1):
                if words[start:start + size] == words[start + size:start + 2 * size]:
                    return True
    return False


def word_overlap(first: str, second: str) -> float:
    """Share of the second transcript's words that the first one also heard (loose: first 4 letters)."""
    stem = lambda w: w[:4]
    a = {stem(w) for w in _normalize(first).split()}
    b = [stem(w) for w in _normalize(second).split() if len(w) > 2]
    return sum(w in a for w in b) / len(b) if b else 0.0


def match_wake(transcript: str, name: str | None = None) -> tuple[bool, str]:
    """Return (woke, command)."""
    strength, command = find_wake(transcript, name)
    return strength is not None, command


STOP_PATTERN = re.compile(
    r"^(?:(?:ok|okay|please|just|now) )*(?:stop(?: talking| it| that| speaking| please)?|enough|that'?s enough|"
    r"shut up|(?:be )?quiet|silence|hush)\b"
)
CONTINUE_PATTERN = re.compile(
    r"^(?:(?:yes|yeah|yep|sure|ok|okay|please)[ ,]*)*(?:go on|continue|carry on|keep going|tell me more|more|go ahead|please)?$"
)


def is_stop_command(command: str) -> bool:
    return bool(STOP_PATTERN.match(_normalize(command)))


def is_continue_command(command: str) -> bool:
    heard = _normalize(command)
    return bool(heard) and bool(CONTINUE_PATTERN.match(heard))


# ---------------------------------------------------------------- VAD

class UtteranceSegmenter:
    """Adaptive energy VAD: feed 30 ms frames, get back complete utterances as float32 arrays."""

    def __init__(self, min_level: float = 0.0025, ratio: float = 3.5, start_frames: int = 4,
                 end_frames: int = 36, preroll: int = 10, max_seconds: float = 15, min_seconds: float = 0.35):
        self.min_level, self.ratio = min_level, ratio
        self.start_frames, self.end_frames, self.preroll = start_frames, end_frames, preroll
        self.max_frames = int(max_seconds * SAMPLE_RATE / FRAME)
        self.min_frames = int(min_seconds * SAMPLE_RATE / FRAME)
        self.noise = min_level / 2
        self.reset()

    def reset(self):
        self.history: list[np.ndarray] = []
        self.active: list[np.ndarray] = []
        self.loud_run = 0
        self.quiet_run = 0
        self.in_speech = False

    def feed(self, frame: np.ndarray) -> np.ndarray | None:
        level = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)))
        threshold = max(self.noise * self.ratio, self.min_level)
        loud = level > threshold

        if not self.in_speech:
            self.noise = 0.95 * self.noise + 0.05 * min(level, threshold)
            self.history = (self.history + [frame])[-self.preroll:]
            self.loud_run = self.loud_run + 1 if loud else 0
            if self.loud_run >= self.start_frames:
                self.in_speech = True
                self.active = list(self.history)
                self.quiet_run = 0
            return None

        self.active.append(frame)
        self.quiet_run = 0 if loud else self.quiet_run + 1
        if self.quiet_run >= self.end_frames or len(self.active) >= self.max_frames:
            speech_frames = len(self.active) - self.quiet_run
            audio = np.concatenate(self.active)
            self.reset()
            return audio if speech_frames >= self.min_frames else None
        return None


# ---------------------------------------------------------------- speech output

def clean_for_speech(text: str, limit: int = 600) -> str:
    text = re.sub(r"```.*?```", " code omitted. ", text or "", flags=re.S)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_`#>|\[\]]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > limit:
        cut = text[:limit]
        text = cut[: cut.rfind(".") + 1] if "." in cut[200:] else cut + "..."
    return text


def split_for_speech(text: str, max_sentences: int = 2, max_chars: int = 240) -> tuple[str, str]:
    """Return (spoken_now, rest). Speak a short opening; the rest is offered with "Shall I go on?"."""
    clean = clean_for_speech(text, limit=4000)
    sentences = re.split(r"(?<=[.!?])\s+", clean)
    head: list[str] = []
    for sentence in sentences:
        if head and (len(head) >= max_sentences or len(" ".join(head + [sentence])) > max_chars):
            break
        head.append(sentence)
    rest = " ".join(sentences[len(head):]).strip()
    if len(rest) < 40:  # Not worth stopping for a tiny remainder
        return clean, ""
    return " ".join(head), rest


def chime() -> None:
    """Short 'I'm listening' tone. Very brief so the mic can stay open while it plays."""
    try:
        import winsound
        winsound.Beep(988, 70)
        winsound.Beep(1319, 90)
    except Exception:
        pass


def tones(*notes: tuple[int, int]) -> None:
    """Soft non-verbal cue (sleep / wake) so Appu doesn't have to talk."""
    try:
        import winsound
        for freq, ms in notes:
            winsound.Beep(freq, ms)
    except Exception:
        pass


class Speaker:
    """Neural voice via edge-tts (needs internet), falling back to the offline Windows voice.

    Speech can be cut off at any moment: should_stop() is polled while audio plays.
    """

    def __init__(self, voice: str):
        self.voice = voice
        self._winmm = ctypes.windll.winmm if os.name == "nt" else None

    def say(self, text: str, should_stop: Callable[[], bool] = lambda: False, limit: int = 600) -> None:
        spoken = clean_for_speech(text, limit=limit)
        if not spoken or should_stop():
            return
        try:
            self._neural(spoken, should_stop)
        except Exception as error:
            if should_stop():
                return
            log(f"neural TTS unavailable ({error}); using Windows voice")
            self._windows_voice(spoken, should_stop)

    def _neural(self, text: str, should_stop: Callable[[], bool]) -> None:
        import edge_tts

        path = Path(tempfile.gettempdir()) / f"appu_tts_{threading.get_ident()}.mp3"
        prefs = preferences.shared()  # "Speak slower" / "use a female voice" apply from the next sentence
        asyncio.run(edge_tts.Communicate(text, prefs.tts_voice(self.voice), rate=prefs.tts_rate()).save(str(path)))
        if should_stop():
            path.unlink(missing_ok=True)
            return
        mci = self._winmm.mciSendStringW
        mci("close appu_tts", None, 0, None)
        if mci(f'open "{path}" type mpegvideo alias appu_tts', None, 0, None) != 0:
            raise RuntimeError("could not open audio device")
        mci("play appu_tts", None, 0, None)
        mode = ctypes.create_unicode_buffer(32)
        try:
            while not should_stop():
                time.sleep(0.05)
                if mci("status appu_tts mode", mode, 32, None) != 0 or mode.value != "playing":
                    break
        finally:
            mci("stop appu_tts", None, 0, None)
            mci("close appu_tts", None, 0, None)
            path.unlink(missing_ok=True)

    @staticmethod
    def _windows_voice(text: str, should_stop: Callable[[], bool]) -> None:
        script = (
            "Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            "$v = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -eq 'en-GB' } | Select-Object -First 1;"
            "if ($v) { $s.SelectVoice($v.VoiceInfo.Name) }; $s.Speak($env:APPU_SAY)"
        )
        proc = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            env={**os.environ, "APPU_SAY": text}, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        deadline = time.time() + 120
        while proc.poll() is None:
            if should_stop() or time.time() > deadline:
                proc.kill()
                break
            time.sleep(0.05)


# ---------------------------------------------------------------- desktop orb

class Orb:
    """Always-on-top arc-reactor orb showing Appu's state.

    Drag anywhere on the disc to move it (position is remembered). Click: talk (or stop talking, while
    Appu is speaking). Right-click: menu (talk, stop talking, mute, reset position, hide).
    """

    COLORS = {"idle": "#1fb5d6", "listening": "#ff5c6c", "thinking": "#3ee0ff", "speaking": "#7ff7ff",
              "muted": "#4a5868", "loading": "#ffb547", "sleeping": "#2a3b52"}
    SIZE = 84
    POSITION_FILE = Path(__file__).resolve().parent.parent.parent / "database" / "orb.json"

    def __init__(self, on_click: Callable[[], None], on_toggle_mute: Callable[[], None],
                 on_stop: Callable[[], None] = lambda: None, on_toggle_sleep: Callable[[], None] = lambda: None):
        self.state = "loading"
        self.on_click, self.on_toggle_mute, self.on_stop = on_click, on_toggle_mute, on_stop
        self.on_toggle_sleep = on_toggle_sleep
        self.visible = True
        self._reset_requested = False
        threading.Thread(target=self._run, name="appu-orb", daemon=True).start()

    # ----- called from other threads (applied by the Tk loop) -----
    def set_visible(self, visible: bool) -> None:
        self.visible = visible

    def reset_position(self) -> None:
        self._reset_requested = True

    # ----- position persistence -----
    def _default_position(self, root) -> tuple[int, int]:
        return root.winfo_screenwidth() - self.SIZE - 24, root.winfo_screenheight() - self.SIZE - 72

    def _load_position(self, root) -> tuple[int, int]:
        import json
        try:
            data = json.loads(self.POSITION_FILE.read_text(encoding="utf-8"))
            x, y = int(data["x"]), int(data["y"])
            # Keep it on screen even if the display layout changed
            x = max(0, min(x, root.winfo_screenwidth() - self.SIZE))
            y = max(0, min(y, root.winfo_screenheight() - self.SIZE))
            return x, y
        except Exception:
            return self._default_position(root)

    def _save_position(self, x: int, y: int) -> None:
        import json
        try:
            self.POSITION_FILE.parent.mkdir(parents=True, exist_ok=True)
            self.POSITION_FILE.write_text(json.dumps({"x": x, "y": y}), encoding="utf-8")
        except OSError:
            pass

    def _run(self):
        try:
            import tkinter as tk
        except ImportError:
            return
        root = tk.Tk()
        root.title("Appu")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        key = "#010203"
        root.configure(bg=key)
        root.attributes("-transparentcolor", key)
        size = self.SIZE
        x, y = self._load_position(root)
        root.geometry(f"{size}x{size}+{x}+{y}")
        canvas = tk.Canvas(root, width=size, height=size, bg=key, highlightthickness=0, cursor="fleur")
        canvas.pack()
        drag = {"x": 0, "y": 0, "moved": False}

        def press(event):
            drag.update(x=event.x_root - root.winfo_x(), y=event.y_root - root.winfo_y(), moved=False)

        def move(event):
            nx, ny = event.x_root - drag["x"], event.y_root - drag["y"]
            if abs(nx - root.winfo_x()) + abs(ny - root.winfo_y()) > 2:
                drag["moved"] = True
            root.geometry(f"+{nx}+{ny}")

        def release(_event):
            if drag["moved"]:
                self._save_position(root.winfo_x(), root.winfo_y())
            elif self.state == "speaking":
                self.on_stop()
            elif self.state == "sleeping":
                self.on_toggle_sleep()  # Click a sleeping orb to wake Appu
            else:
                self.on_click()

        menu = tk.Menu(root, tearoff=0, bg="#0a1424", fg="#d7e9f7", activebackground="#1a7a99", activeforeground="#ffffff")
        menu.add_command(label="Talk now", command=self.on_click)
        menu.add_command(label="Stop talking  (Ctrl+Shift+Space)", command=self.on_stop)
        menu.add_command(label="Mute / unmute mic", command=self.on_toggle_mute)
        menu.add_command(label="Sleep / wake up  (say 'be silent' / 'wake up, Appu')", command=self.on_toggle_sleep)
        menu.add_separator()
        menu.add_command(label="Reset position", command=self.reset_position)
        menu.add_command(label="Hide orb (say 'Appu, show the orb')", command=lambda: self.set_visible(False))

        def popup(event):
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()

        canvas.bind("<ButtonPress-1>", press)
        canvas.bind("<B1-Motion>", move)
        canvas.bind("<ButtonRelease-1>", release)
        canvas.bind("<Button-3>", popup)

        tick = {"t": 0.0, "shown": True}

        def draw():
            if self._reset_requested:
                self._reset_requested = False
                dx, dy = self._default_position(root)
                root.geometry(f"+{dx}+{dy}")
                self._save_position(dx, dy)
            if self.visible != tick["shown"]:
                tick["shown"] = self.visible
                root.deiconify() if self.visible else root.withdraw()
                if self.visible:
                    root.attributes("-topmost", True)

            tick["t"] += 0.12
            state = self.state
            color = self.COLORS.get(state, "#1fb5d6")
            speed = {"thinking": 3.0, "listening": 2.2, "speaking": 4.0, "sleeping": 0.35}.get(state, 1.0)
            pulse = (np.sin(tick["t"] * speed) + 1) / 2
            canvas.delete("all")
            c = size / 2
            # Solid dark backdrop: makes the whole disc grabbable (transparent pixels are click-through)
            canvas.create_oval(c - 40, c - 40, c + 40, c + 40, fill="#071120", outline="#16304d", width=1)
            ring = 34 + pulse * 3
            canvas.create_oval(c - ring, c - ring, c + ring, c + ring, outline=color, width=2)
            canvas.create_oval(c - 27, c - 27, c + 27, c + 27, outline=color, width=1, dash=(3, 4))
            core = 12 + pulse * (7 if state in {"speaking", "listening"} else 3)
            canvas.create_oval(c - core, c - core, c + core, c + core, fill=color, outline="")
            if state == "speaking":  # Stop glyph: click the orb to silence Appu
                canvas.create_rectangle(c - 5, c - 5, c + 5, c + 5, fill="#071120", outline="")
            else:
                canvas.create_oval(c - 5, c - 5, c + 5, c + 5, fill="#e8fdff", outline="")
            root.after(50, draw)

        draw()
        root.mainloop()


# ---------------------------------------------------------------- stop hotkey

def watch_stop_hotkey(on_press: Callable[[], None]) -> None:
    """Global Ctrl+Shift+Space: stop Appu talking. Runs its own Windows message loop (call in a thread)."""
    if os.name != "nt":
        return
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    mod_control, mod_shift, mod_norepeat, vk_space, wm_hotkey = 0x2, 0x4, 0x4000, 0x20, 0x0312
    if not user32.RegisterHotKey(None, 1, mod_control | mod_shift | mod_norepeat, vk_space):
        log("Ctrl+Shift+Space is taken by another app; stop hotkey disabled.")
        return
    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if msg.message == wm_hotkey:
            on_press()


# ---------------------------------------------------------------- daemon

class VoiceDaemon:
    def __init__(self, handle_command: Callable[..., dict], model_size: str = "base.en",
                 voice: str = "en-GB-RyanNeural", show_orb: bool = True, command_model_size: str = "small.en",
                 on_spoken: Callable[[str, float], None] | None = None):
        """handle_command(text) -> report. If it accepts timings=..., the speech-to-text time is passed along.
        on_spoken(request_id, seconds) hears how long each reply took to say, for the command history."""
        self.handle_command = handle_command
        self.on_spoken = on_spoken
        self.model_size = model_size
        self.command_model_size = command_model_size
        self._command_model = None
        self.speaker = Speaker(voice)
        self.show_orb = show_orb
        self.state = "loading"
        self.muted = False
        self.sleeping = self._load_sleeping()
        self.follow_up_until = 0.0
        self.conversation_until = 0.0  # After a reply: instructions are accepted without the wake word
        # Off by default: any instruction or question is a command, no "Appu" needed. Background chatter
        # ("see you in the next video") is still ignored. APPU_WAKE_WORD=on in .env brings the wake word back.
        self.require_wake = wake_word_required()
        self._follow_up_after_speech = 0.0
        self._speaking = threading.Event()
        self._busy = threading.Event()
        self._inflight = 0  # Commands running right now (each on its own thread)
        self._inflight_lock = threading.Lock()
        self._speech_queue: queue.Queue = queue.Queue()
        self._speech_epoch = 0  # Bumped by stop_speaking(); queued/playing speech from older epochs is dropped
        self._unsaid = ""  # Rest of a long reply, offered with "Shall I go on?"
        self._last_ack = 0.0
        self._commands: queue.Queue = queue.Queue()
        self._audio: queue.Queue = queue.Queue(maxsize=400)
        self._stop = threading.Event()
        self.orb: Orb | None = None
        self.error: str | None = None

    # ----- public -----
    def start(self):
        if self.show_orb and os.name == "nt":
            self.orb = Orb(on_click=self.listen_now, on_toggle_mute=self.toggle_mute, on_stop=self.stop_speaking,
                           on_toggle_sleep=lambda: self.set_sleeping(not self.sleeping))
        threading.Thread(target=watch_stop_hotkey, args=(self._hotkey,), name="appu-stop-hotkey", daemon=True).start()
        threading.Thread(target=self._speech_worker, name="appu-tts", daemon=True).start()
        threading.Thread(target=self._main, name="appu-voice", daemon=True).start()
        threading.Thread(target=self._command_worker, name="appu-voice-commands", daemon=True).start()

    def stop(self):
        self._stop.set()

    def say(self, text: str, limit: int = 600, alert: bool = False, request_id: str | None = None):
        """Queue text to be spoken. While asleep only alerts (reminders) are spoken, never replies."""
        if text and (alert or not self.sleeping):
            self._speech_queue.put((self._speech_epoch, text, limit, request_id))

    def stop_speaking(self) -> bool:
        """Cut Appu off mid-sentence and drop anything still queued to say. Running tasks keep going."""
        was_speaking = self._speaking.is_set() or not self._speech_queue.empty()
        self._speech_epoch += 1
        while not self._speech_queue.empty():
            try:
                self._speech_queue.get_nowait()
            except queue.Empty:
                break
        self._follow_up_after_speech = 0
        if was_speaking:
            log("speech stopped by user")
        return was_speaking

    # ----- sleep mode: "be silent" ... "wake up, Appu" -----
    STATE_FILE = Path(__file__).resolve().parent.parent.parent / "database" / "voice_state.json"

    def _load_sleeping(self) -> bool:
        import json
        try:
            return bool(json.loads(self.STATE_FILE.read_text(encoding="utf-8")).get("sleeping"))
        except (OSError, ValueError):
            return False

    def set_sleeping(self, sleeping: bool) -> None:
        """Asleep: no speaking, no commands, no follow-ups; only 'wake up, Appu' (or the orb / hotkey) wakes it."""
        import json
        if sleeping == self.sleeping:
            return
        if sleeping:
            self.stop_speaking()
            self._unsaid = ""
            self.follow_up_until = self.conversation_until = 0.0
        self.sleeping = sleeping
        try:
            self.STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            self.STATE_FILE.write_text(json.dumps({"sleeping": sleeping}), encoding="utf-8")
        except OSError:
            pass
        log("going silent. Say 'wake up, Appu' to wake me." if sleeping else "awake and listening.")
        self._set_state("sleeping" if sleeping else ("muted" if self.muted else "idle"))
        threading.Thread(target=tones, args=((660, 90), (440, 140)) if sleeping else ((523, 70), (784, 110)),
                         daemon=True).start()

    def _hotkey(self):
        """Ctrl+Shift+Space: wake Appu if it's asleep, otherwise stop it talking."""
        if self.sleeping:
            self.set_sleeping(False)
        else:
            self.stop_speaking()

    def listen_now(self):
        """Orb click: skip the wake word and take the next utterance as a command."""
        if self.muted:
            self.toggle_mute()
        self.follow_up_until = time.time() + 8
        self._set_state("listening")

    def toggle_mute(self):
        self.muted = not self.muted
        self._set_state("muted" if self.muted else "idle")

    def set_orb_visible(self, visible: bool) -> bool:
        if not self.orb:
            return False
        self.orb.set_visible(visible)
        return True

    def status(self) -> dict:
        return {"state": self.state, "muted": self.muted, "sleeping": self.sleeping, "error": self.error,
                "model": self.model_size}

    # ----- internals -----
    def _set_state(self, state: str):
        if self.sleeping and state in {"idle", "listening", "speaking"}:
            state = "sleeping"
        self.state = state
        if self.orb:
            self.orb.state = state

    def _speech_worker(self):
        while not self._stop.is_set():
            epoch, text, limit, request_id = self._speech_queue.get()
            if epoch != self._speech_epoch:
                continue
            self._speaking.set()
            self._set_state("speaking")
            started = time.perf_counter()
            try:
                self.speaker.say(text, should_stop=lambda: epoch != self._speech_epoch, limit=limit)
            except Exception as error:
                log(f"speech failed: {error}")
            finally:
                spoke = round(time.perf_counter() - started, 2)
                log(f"timing: speaking {spoke}s")
                if request_id and self.on_spoken:
                    try:
                        self.on_spoken(request_id, spoke)
                    except Exception as error:
                        log(f"could not record speaking time: {error}")
                time.sleep(0.3)  # Let the room echo die down before listening again
                self._drain_audio()
                if self._speech_queue.empty():
                    self._speaking.clear()
                    if self._follow_up_after_speech:
                        self.follow_up_until = time.time() + self._follow_up_after_speech
                        self.conversation_until = time.time() + CONVERSATION_SECONDS
                        self._follow_up_after_speech = 0
                    if self._busy.is_set():
                        self._set_state("thinking")
                    elif time.time() < self.follow_up_until:
                        self._set_state("listening")
                    else:
                        self._set_state("muted" if self.muted else "idle")

    def _drain_audio(self):
        while not self._audio.empty():
            try:
                self._audio.get_nowait()
            except queue.Empty:
                break

    def _main(self):
        try:
            import sounddevice as sd
            from faster_whisper import WhisperModel

            log(f"loading speech model '{self.model_size}' (first run downloads it)...")
            model = WhisperModel(self.model_size, device="cpu", compute_type="int8")
        except Exception as error:
            self.error = f"Voice engine failed to start: {error}"
            log(self.error)
            self._set_state("muted")
            return

        segmenter = UtteranceSegmenter()
        # While Appu talks, only listen for "Appu, stop": short chunks, louder threshold (ignore its own echo)
        barge = UtteranceSegmenter(min_level=0.006, end_frames=12, max_seconds=6, min_seconds=0.3)
        barge_active = False

        def on_audio(indata, _frames, _time, _status):
            if not self.muted:
                try:
                    self._audio.put_nowait((indata.mean(axis=1).astype(np.float32), self._speaking.is_set()))
                except queue.Full:
                    pass

        try:
            stream = open_microphone(sd, on_audio)
        except Exception as error:
            self.error = f"Microphone unavailable: {error}"
            log(self.error)
            self._set_state("muted")
            return

        self._set_state("idle")
        log(f"online. Say '{assistant_name()}, ...' to talk." if self.require_wake else "online. Just talk: no wake word needed.")
        if self.command_model_size and self.command_model_size != self.model_size:
            threading.Thread(target=self._load_command_model, args=(WhisperModel,), daemon=True).start()

        while not self._stop.is_set():
            try:
                frame, during_speech = self._audio.get(timeout=0.5)
            except queue.Empty:
                if self.state == "listening" and time.time() > self.follow_up_until and not self._busy.is_set():
                    self._set_state("idle")
                continue
            if during_speech:
                if not barge_active:
                    barge_active = True
                    barge.reset()
                    segmenter.reset()
                chunk = barge.feed(frame)
                if chunk is not None:
                    heard = transcribe(model, chunk, prompt=None)
                    strength, command = find_wake(heard, assistant_name())
                    if strength == "strong" and is_stop_command(command):
                        log(f"barge-in: {heard!r}")
                        self.stop_speaking()
                    elif (strength == "strong" and not self.sleeping and len(command) >= 3
                          and is_command_like(command) and not is_hallucination(command)):
                        # "Appu, open YouTube" while Appu is talking: stop talking and take the command now,
                        # instead of making you wait for the sentence (e.g. the startup Gmail briefing) to end.
                        command = strip_wake_words(command, assistant_name())
                        log(f"barge-in command: {command}")
                        self.stop_speaking()
                        self._unsaid = ""
                        self.follow_up_until = 0
                        threading.Thread(target=chime, daemon=True).start()
                        self._commands.put((command, None))
                        self._set_state("thinking")
                continue
            if barge_active:
                barge_active = False
                segmenter.reset()
            utterance = segmenter.feed(frame)
            if utterance is None:
                continue

            in_follow_up = time.time() < self.follow_up_until
            heard_at = time.perf_counter()  # Speech-to-text time: every Whisper pass until the command is known
            text = transcribe(model, utterance)
            level = float(np.sqrt(np.mean(utterance ** 2)))
            if redact_pin(text) == text:  # Never keep a recording of the PIN being spoken
                save_clip(utterance, text or "silence")
            if not text:
                log(f"no speech recognised (level {level:.4f})")
                continue

            name = assistant_name()
            # Asleep: ignore everything except "wake up, Appu"
            if self.sleeping:
                heard = text
                if not is_wake_up(heard, name) and WAKE_UP_PATTERN.search(_normalize(heard)) and self._command_model is not None:
                    heard = transcribe(self._command_model, utterance)  # "wake up" heard, name unclear: listen again
                if is_wake_up(heard, name):
                    self.set_sleeping(False)
                continue

            if is_hallucination(text):
                log(f"ignored (background audio, level {level:.4f}): {text}")
                continue
            woke, command = match_wake(text, name)
            command = strip_wake_words(command, name) if woke else command
            rechecked = None
            # Second chance: the fast model often mishears "Appu" ("pastor", "assume"). Only trusted when the result is an
            # instruction and both passes heard mostly the same words (the accurate model
            # sometimes invents "Appu" out of background audio).
            if (self.require_wake and not woke and not in_follow_up and self._command_model is not None
                    and len(_normalize(text).split()) >= 2):
                rechecked = transcribe(self._command_model, utterance, hotwords=True)
                woke2, command2 = match_wake(rechecked, name)
                command2 = strip_wake_words(command2, name)
                if woke2 and len(command2) >= 3 and is_command_like(command2) and word_overlap(text, command2) >= 0.5:
                    log(f"wake word found on second listen: {text!r} -> {rechecked!r}")
                    text, woke, command = rechecked, True, command2
            in_conversation = time.time() < self.conversation_until
            if not woke:
                candidate = rechecked or text
                answer_like = is_command_like(candidate) or len(spoken_digits(candidate)) >= 4  # e.g. the PIN
                if (in_follow_up or in_conversation or not self.require_wake) and answer_like and not is_hallucination(candidate):
                    command = candidate
                    if self.require_wake and not in_follow_up:
                        log(f"follow-up without wake word: {command}")
                else:
                    log(f"ignored ({'no wake word' if self.require_wake else 'not an instruction'}, level {level:.4f}): {candidate}")
                    continue

            if woke and len(command) < 3:
                log(f"wake word heard ({text!r}); listening for the command")
                self.follow_up_until = time.time() + 10
                self._set_state("listening")
                threading.Thread(target=chime, daemon=True).start()
                continue

            # Re-transcribe the command with the larger, more accurate model when it's loaded
            if self._command_model is not None and rechecked is None:
                better = transcribe(self._command_model, utterance, hotwords=True)
                if better and not is_hallucination(better):
                    woke2, command2 = match_wake(better, name)
                    command2 = strip_wake_words(command2, name)
                    if woke2 and len(command2) >= 3 and word_overlap(command, command2) >= 0.4:
                        command = command2
                    elif not woke and word_overlap(command, better) >= 0.4:
                        command = better
                    # Otherwise keep the first pass: the second may have swallowed or invented "Appu"

            if is_sleep_command(command):
                self.set_sleeping(True)
                continue
            if WAKE_UP_PATTERN.fullmatch(_normalize(command)):  # "Wake up, Appu" while already awake
                threading.Thread(target=tones, args=((523, 70), (784, 110)), daemon=True).start()
                continue
            self.follow_up_until = 0
            # "Appu, stop" while it's talking (or with a reply on hold) just silences it. When nothing is
            # being said, "stop" goes to the manager as usual (e.g. to cancel a pending confirmation).
            if is_stop_command(command) and (self.stop_speaking() or self._unsaid):
                self._unsaid = ""
                self._set_state("thinking" if self._busy.is_set() else "idle")
                log(f"stop: {command}")
                continue
            if self._unsaid and is_continue_command(command):
                rest, self._unsaid = self._unsaid, ""
                log("continuing the previous reply")
                self.say(rest, limit=4000)
                continue
            self._unsaid = ""
            stt_seconds = round(time.perf_counter() - heard_at, 2)
            running = self._busy.is_set()
            log(f"command{' (alongside the previous one)' if running else ''}: {command}  [timing: speech-to-text {stt_seconds}s]")
            threading.Thread(target=chime, daemon=True).start()  # "Got it"
            self._commands.put((command, stt_seconds))
            self._set_state("thinking")
        stream.stop()

    def _load_command_model(self, whisper_cls):
        try:
            log(f"loading accurate command model '{self.command_model_size}' in background...")
            self._command_model = whisper_cls(self.command_model_size, device="cpu", compute_type="int8")
            log("accurate command model ready.")
        except Exception as error:
            log(f"command model unavailable, using '{self.model_size}': {error}")

    def _command_worker(self):
        """Start spoken commands in the order they were heard, each on its own thread, so an instant command
        ("pause the music") never waits behind a slow Claude task. The Manager still runs Claude requests
        one at a time."""
        while not self._stop.is_set():
            item = self._commands.get()
            command, stt_seconds = item if isinstance(item, tuple) else (item, None)
            with self._inflight_lock:
                self._inflight += 1
                self._busy.set()
            self._set_state("thinking")
            threading.Thread(target=self._run_command, args=(command, stt_seconds), name="appu-voice-command",
                             daemon=True).start()

    def _call_handler(self, command: str, stt_seconds: float | None) -> dict:
        if stt_seconds is not None:
            try:
                return self.handle_command(command, timings={"stt": stt_seconds})
            except TypeError as error:
                if "timings" not in str(error):
                    raise
        return self.handle_command(command)

    def _last_running(self) -> bool:
        """True when no other command is running or waiting (so follow-up listening and idle state apply)."""
        with self._inflight_lock:
            return self._inflight == 0 and self._commands.empty()

    def _run_command(self, command: str, stt_seconds: float | None = None):
        ack = threading.Timer(3.5, self._acknowledge)  # Only fires for slow tasks
        ack.daemon = True
        ack.start()
        try:
            report = self._call_handler(command, stt_seconds)
            reply = report.get("final_answer") or "Done."
        except Exception as error:
            report, reply = {}, f"I'm afraid something went wrong: {error}"
        finally:
            ack.cancel()
            with self._inflight_lock:
                self._inflight -= 1
                if self._inflight == 0 and self._commands.empty():
                    self._busy.clear()
        log(f"reply: {reply[:200]}")
        request_id = report.get("request_id")
        # After speaking, keep listening briefly without the wake word so you can reply or confirm
        confirming = report.get("status") == "needs_confirmation"
        alone = self._last_running()
        if alone:
            self._follow_up_after_speech = 5 if confirming else 6  # 5 s to say "confirm", no wake word needed
        if confirming:
            self.say(reply, request_id=request_id)
            return
        if report.get("quiet"):  # The action simply worked: stay silent, speak only about problems
            self._unsaid = ""
            if alone:
                self.conversation_until = time.time() + CONVERSATION_SECONDS
                self._follow_up_after_speech = 0
                self._set_state("muted" if self.muted else "idle")
            return
        spoken, self._unsaid = split_for_speech(reply)
        self.say(f"{spoken} Shall I go on?" if self._unsaid else spoken, limit=4000, request_id=request_id)

    def _acknowledge(self):
        """A brief, human "on it" for slow tasks, at most once every 45 s."""
        if not self._busy.is_set() or self._speaking.is_set() or time.time() - self._last_ack < 45:
            return
        self._last_ack = time.time()
        title = user_title()
        self.say(random.choice([f"On it, {title}.", "One moment.", "Give me a second.",
                                f"Working on it, {title}.", "Bear with me."]))
