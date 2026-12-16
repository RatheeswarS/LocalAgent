import numpy as np

from backend.voice.voice_daemon import FRAME, DeadMicDetector


def _frames(level: float, count: int):
    return [np.full(FRAME, level, dtype=np.float32) for _ in range(count)]


def test_digital_silence_reported_once_then_recovery():
    detector = DeadMicDetector(seconds=1)  # ~33 frames
    results = [detector.feed(frame) for frame in _frames(0.0, 100)]
    assert results.count("dead") == 1 and detector.dead
    assert detector.feed(_frames(0.002, 1)[0]) == "alive"
    assert not detector.dead


def test_quiet_room_is_not_a_dead_mic():
    detector = DeadMicDetector(seconds=1)
    assert all(detector.feed(frame) is None for frame in _frames(0.0008, 200))  # Normal room noise
