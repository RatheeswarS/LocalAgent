"""Always-on desktop voice for Appu: say "Appu, ..." and it listens, acts, and answers out loud.

Pipeline: microphone -> energy VAD (utterances) -> faster-whisper (offline) -> wake word check
-> ManagerAgent -> spoken reply (edge-tts neural voice, Windows SAPI fallback).
"""
import asyncio
import ctypes
import os
import queue
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

from backend.core.persona import assistant_name, user_title
from backend.core.winutil import run_powershell

SAMPLE_RATE = 16000
FRAME = 480  # 30 ms

def log(message: str) -> None:
    print(f"[Voice] {message}", flush=True)


def transcribe(model, audio: np.ndarray) -> str:
    """Transcribe one utterance; drop low-confidence segments (noise, coughs, TV mumble)."""
    segments, _info = model.transcribe(
        audio, language="en", beam_size=1, initial_prompt=f"Hey {assistant_name()}.",
        condition_on_previous_text=False, without_timestamps=True,
    )
    kept = [s.text for s in segments if not (s.no_speech_prob > 0.6 and s.avg_logprob < -1.0)]
    return " ".join(kept).strip()


WAKE_VARIANTS = ["appu", "apu", "appoo", "apoo", "appo", "happu", "uppu", "abu", "a poo", "app who", "app you", "up who"]


# ---------------------------------------------------------------- wake word

def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]", " ", text.lower())).strip()


def match_wake(transcript: str, name: str | None = None) -> tuple[bool, str]:
    """Return (woke, command). Wake word must appear in the first few words of the utterance."""
    heard = _normalize(transcript)
    variants = list(WAKE_VARIANTS)
    if name and _normalize(name) not in variants:
        variants.insert(0, _normalize(name))
    words = heard.split()
    head = " ".join(words[:4])
    for variant in sorted(variants, key=len, reverse=True):
        match = re.search(rf"\b(?:(?:hey|hi|ok|okay|yo) )?{re.escape(variant)}\b", head)
        if match:
            start = len(heard[: match.start()].split()) if match.start() else 0
            consumed = start + len(match.group(0).split())
            return True, " ".join(words[consumed:]).strip(" ,.")
    return False, ""


# ---------------------------------------------------------------- VAD

class UtteranceSegmenter:
    """Adaptive energy VAD: feed 30 ms frames, get back complete utterances as float32 arrays."""

    def __init__(self, min_level: float = 0.008, ratio: float = 3.0, start_frames: int = 4,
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


def chime() -> None:
    """Short 'I'm listening' tone. Very brief so the mic can stay open while it plays."""
    try:
        import winsound
        winsound.Beep(988, 70)
        winsound.Beep(1319, 90)
    except Exception:
        pass


class Speaker:
    """Neural voice via edge-tts (needs internet), falling back to the offline Windows voice."""

    def __init__(self, voice: str):
        self.voice = voice
        self._winmm = ctypes.windll.winmm if os.name == "nt" else None

    def say(self, text: str) -> None:
        spoken = clean_for_speech(text)
        if not spoken:
            return
        try:
            self._neural(spoken)
        except Exception as error:
            log(f"neural TTS unavailable ({error}); using Windows voice")
            run_powershell(
                "Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
                "$v = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -eq 'en-GB' } | Select-Object -First 1;"
                "if ($v) { $s.SelectVoice($v.VoiceInfo.Name) }; $s.Speak($env:APPU_SAY)",
                env_vars={"APPU_SAY": spoken}, timeout=120,
            )

    def _neural(self, text: str) -> None:
        import edge_tts

        path = Path(tempfile.gettempdir()) / f"appu_tts_{threading.get_ident()}.mp3"
        asyncio.run(edge_tts.Communicate(text, self.voice, rate="+4%").save(str(path)))
        mci = self._winmm.mciSendStringW
        mci("close appu_tts", None, 0, None)
        if mci(f'open "{path}" type mpegvideo alias appu_tts', None, 0, None) != 0:
            raise RuntimeError("could not open audio device")
        mci("play appu_tts wait", None, 0, None)
        mci("close appu_tts", None, 0, None)
        path.unlink(missing_ok=True)


# ---------------------------------------------------------------- desktop orb

class Orb:
    """Small always-on-top glowing orb showing Appu's state. Click: talk. Right-click: mute/unmute mic."""

    COLORS = {"idle": "#1fb5d6", "listening": "#ff5c6c", "thinking": "#3ee0ff", "speaking": "#7ff7ff",
              "muted": "#4a5868", "loading": "#ffb547"}

    def __init__(self, on_click: Callable[[], None], on_toggle_mute: Callable[[], None]):
        self.state = "loading"
        self.on_click, self.on_toggle_mute = on_click, on_toggle_mute
        threading.Thread(target=self._run, name="appu-orb", daemon=True).start()

    def _run(self):
        try:
            import tkinter as tk
        except ImportError:
            return
        root = tk.Tk()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        key = "#010203"
        root.configure(bg=key)
        root.attributes("-transparentcolor", key)
        size = 74
        x = root.winfo_screenwidth() - size - 24
        y = root.winfo_screenheight() - size - 72
        root.geometry(f"{size}x{size}+{x}+{y}")
        canvas = tk.Canvas(root, width=size, height=size, bg=key, highlightthickness=0)
        canvas.pack()
        drag = {"x": 0, "y": 0, "moved": False}

        def press(event):
            drag.update(x=event.x, y=event.y, moved=False)

        def move(event):
            drag["moved"] = True
            root.geometry(f"+{root.winfo_x() + event.x - drag['x']}+{root.winfo_y() + event.y - drag['y']}")

        def release(_event):
            if not drag["moved"]:
                self.on_click()

        canvas.bind("<ButtonPress-1>", press)
        canvas.bind("<B1-Motion>", move)
        canvas.bind("<ButtonRelease-1>", release)
        canvas.bind("<Button-3>", lambda _e: self.on_toggle_mute())

        tick = {"t": 0.0}

        def draw():
            tick["t"] += 0.12
            state = self.state
            color = self.COLORS.get(state, "#1fb5d6")
            speed = {"thinking": 3.0, "listening": 2.2, "speaking": 4.0}.get(state, 1.0)
            pulse = (np.sin(tick["t"] * speed) + 1) / 2
            canvas.delete("all")
            c = size / 2
            ring = 30 + pulse * 3
            canvas.create_oval(c - ring, c - ring, c + ring, c + ring, outline=color, width=2)
            canvas.create_oval(c - 24, c - 24, c + 24, c + 24, outline=color, width=1, dash=(3, 4))
            core = 11 + pulse * (6 if state in {"speaking", "listening"} else 3)
            canvas.create_oval(c - core, c - core, c + core, c + core, fill=color, outline="")
            canvas.create_oval(c - 5, c - 5, c + 5, c + 5, fill="#e8fdff", outline="")
            root.after(50, draw)

        draw()
        root.mainloop()


# ---------------------------------------------------------------- daemon

class VoiceDaemon:
    def __init__(self, handle_command: Callable[[str], dict], model_size: str = "base.en",
                 voice: str = "en-GB-RyanNeural", show_orb: bool = True, command_model_size: str = "small.en"):
        self.handle_command = handle_command
        self.model_size = model_size
        self.command_model_size = command_model_size
        self._command_model = None
        self.speaker = Speaker(voice)
        self.show_orb = show_orb
        self.state = "loading"
        self.muted = False
        self.follow_up_until = 0.0
        self._follow_up_after_speech = 0.0
        self._speaking = threading.Event()
        self._busy = threading.Event()
        self._speech_queue: queue.Queue = queue.Queue()
        self._audio: queue.Queue = queue.Queue(maxsize=400)
        self._stop = threading.Event()
        self.orb: Orb | None = None
        self.error: str | None = None

    # ----- public -----
    def start(self):
        if self.show_orb and os.name == "nt":
            self.orb = Orb(on_click=self.listen_now, on_toggle_mute=self.toggle_mute)
        threading.Thread(target=self._speech_worker, name="appu-tts", daemon=True).start()
        threading.Thread(target=self._main, name="appu-voice", daemon=True).start()

    def stop(self):
        self._stop.set()

    def say(self, text: str):
        """Queue text to be spoken (used for replies and proactive alerts)."""
        if text:
            self._speech_queue.put(text)

    def listen_now(self):
        """Orb click: skip the wake word and take the next utterance as a command."""
        if self.muted:
            self.toggle_mute()
        self.follow_up_until = time.time() + 8
        self._set_state("listening")

    def toggle_mute(self):
        self.muted = not self.muted
        self._set_state("muted" if self.muted else "idle")

    def status(self) -> dict:
        return {"state": self.state, "muted": self.muted, "error": self.error, "model": self.model_size}

    # ----- internals -----
    def _set_state(self, state: str):
        self.state = state
        if self.orb:
            self.orb.state = state

    def _speech_worker(self):
        while not self._stop.is_set():
            text = self._speech_queue.get()
            self._speaking.set()
            self._set_state("speaking")
            try:
                self.speaker.say(text)
            except Exception as error:
                log(f"speech failed: {error}")
            finally:
                time.sleep(0.3)  # Let the room echo die down before listening again
                self._drain_audio()
                if self._speech_queue.empty():
                    self._speaking.clear()
                    if self._follow_up_after_speech:
                        self.follow_up_until = time.time() + self._follow_up_after_speech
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

        def on_audio(indata, _frames, _time, _status):
            if not self._speaking.is_set() and not self.muted:
                try:
                    self._audio.put_nowait(indata[:, 0].copy())
                except queue.Full:
                    pass

        try:
            stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=FRAME, callback=on_audio)
            stream.start()
        except Exception as error:
            self.error = f"Microphone unavailable: {error}"
            log(self.error)
            self._set_state("muted")
            return

        self._set_state("idle")
        log(f"online. Say '{assistant_name()}, ...' to talk.")
        if self.command_model_size and self.command_model_size != self.model_size:
            threading.Thread(target=self._load_command_model, args=(WhisperModel,), daemon=True).start()

        while not self._stop.is_set():
            try:
                frame = self._audio.get(timeout=0.5)
            except queue.Empty:
                if self.state == "listening" and time.time() > self.follow_up_until and not self._busy.is_set():
                    self._set_state("idle")
                continue
            utterance = segmenter.feed(frame)
            if utterance is None or self._busy.is_set():
                continue

            in_follow_up = time.time() < self.follow_up_until
            text = transcribe(model, utterance)
            if not text:
                continue

            if in_follow_up:
                woke, command = match_wake(text, assistant_name())
                command = command if woke else text
            else:
                woke, command = match_wake(text, assistant_name())
                if not woke:
                    log(f"ignored (no wake word): {text}")
                    continue

            if woke and len(command) < 3:
                log(f"wake word heard ({text!r}); listening for the command")
                self.follow_up_until = time.time() + 10
                self._set_state("listening")
                threading.Thread(target=chime, daemon=True).start()
                continue

            # Re-transcribe the command with the larger, more accurate model when it's loaded
            if self._command_model is not None:
                better = transcribe(self._command_model, utterance)
                if better:
                    woke2, command2 = match_wake(better, assistant_name())
                    command = command2 if woke2 and len(command2) >= 3 else (better if not woke2 else command)
            log(f"command: {command}")
            self.follow_up_until = 0
            threading.Thread(target=self._run_command, args=(command,), daemon=True).start()
        stream.stop()

    def _load_command_model(self, whisper_cls):
        try:
            log(f"loading accurate command model '{self.command_model_size}' in background...")
            self._command_model = whisper_cls(self.command_model_size, device="cpu", compute_type="int8")
            log("accurate command model ready.")
        except Exception as error:
            log(f"command model unavailable, using '{self.model_size}': {error}")

    def _run_command(self, command: str):
        self._busy.set()
        self._set_state("thinking")
        try:
            report = self.handle_command(command)
            reply = report.get("final_answer") or "Done."
        except Exception as error:
            reply = f"I'm afraid something went wrong: {error}"
            report = {}
        finally:
            self._busy.clear()
        # After speaking, keep listening briefly without the wake word so you can reply or confirm
        self._follow_up_after_speech = 12 if report.get("status") == "needs_confirmation" else 6
        self.say(reply)
