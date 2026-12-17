from backend.voice.voice_daemon import is_bluetooth_mic, pick_microphones

WASAPI = 2


def _dev(name, api, channels=1):
    return {"name": name, "hostapi": api, "max_input_channels": channels}


DEVICES = [
    _dev("Microsoft Sound Mapper - Input", 0, 2),
    _dev("Headset (OPPO Enco Buds2)", 0),
    _dev("Microphone Array (Intel Smart ", 0, 4),
    _dev("Headset (OPPO Enco Buds2)", WASAPI),
    _dev("Microphone Array (Intel Smart Sound Technology for Digital Microphones)", WASAPI, 2),
    _dev("Headset (@System32\\drivers\\bthhfenum.sys,#2;%1 Hands-Free%0\r\n;(OPPO Enco Buds2))", 3),
    _dev("Stereo Mix (Realtek HD Audio Stereo input)", 3, 2),
    _dev("Speakers", WASAPI, 0),
]


def test_bluetooth_default_is_skipped_for_builtin_mic():
    picked = pick_microphones(DEVICES, "headset (oppo enco buds2)", WASAPI)
    names = [device["name"] for _, device in picked]
    assert names[0].startswith("Microphone Array (Intel Smart Sound") and picked[0][1]["hostapi"] == WASAPI
    assert not any(is_bluetooth_mic(name) or "Mapper" in name or "Stereo Mix" in name for name in names)


def test_app_mic_setting_can_still_choose_the_earbuds():
    picked = pick_microphones(DEVICES, "headset (oppo enco buds2)", WASAPI, wanted="enco")
    assert picked and all("Enco" in device["name"] for _, device in picked)
    assert picked[0][1]["hostapi"] == WASAPI


def test_bluetooth_names():
    assert is_bluetooth_mic("Headset (OPPO Enco Buds2)")
    assert is_bluetooth_mic("Input (Ratheeswar's A54 Hands-Free HF Audio)")
    assert not is_bluetooth_mic("Microphone Array (Intel Smart Sound Technology)")
    assert not is_bluetooth_mic("Microphone (Realtek HD Audio Mic input)")
