import ctypes
import os
import time
from datetime import datetime
from pathlib import Path

from backend.core.winutil import run_powershell

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
SCREENSHOT_DIR = PROJECT_ROOT / "workspace" / "screenshots"

# Windows virtual-key codes for media keys
VK = {
    "volume_up": 0xAF,
    "volume_down": 0xAE,
    "mute": 0xAD,
    "play_pause": 0xB3,
    "next": 0xB0,
    "previous": 0xB1,
    "stop": 0xB2,
}
KEYEVENTF_KEYUP = 0x0002


def _press(vk_code: int, times: int = 1) -> None:
    user32 = ctypes.windll.user32
    for _ in range(times):
        user32.keybd_event(vk_code, 0, 0, 0)
        user32.keybd_event(vk_code, 0, KEYEVENTF_KEYUP, 0)
        time.sleep(0.02)


def _windows_only() -> dict | None:
    if os.name != "nt":
        return {"status": "error", "message": "Media controls only work on Windows."}
    return None


def adjust_volume(direction: str, steps: int = 5) -> dict:
    """Turn system volume 'up' or 'down' by a number of steps (~2% each)."""
    if (err := _windows_only()):
        return err
    key = (direction or "").strip().lower()
    if key not in {"up", "down"}:
        return {"status": "error", "message": "direction must be 'up' or 'down'."}
    count = max(1, min(int(steps), 50))
    _press(VK[f"volume_{key}"], count)
    return {"status": "success", "message": f"Volume turned {key} by {count} steps (~{count * 2}%)."}


def toggle_mute() -> dict:
    """Mute or unmute system audio."""
    if (err := _windows_only()):
        return err
    _press(VK["mute"])
    return {"status": "success", "message": "Toggled mute."}


def media_control(action: str) -> dict:
    """Control the active media player: 'play_pause', 'next', 'previous', or 'stop'."""
    if (err := _windows_only()):
        return err
    key = (action or "").strip().lower().replace(" ", "_").replace("-", "_")
    key = {"play": "play_pause", "pause": "play_pause", "prev": "previous", "skip": "next"}.get(key, key)
    if key not in {"play_pause", "next", "previous", "stop"}:
        return {"status": "error", "message": "action must be play_pause, next, previous, or stop."}
    _press(VK[key])
    return {"status": "success", "message": f"Sent media command: {key}."}


def get_brightness() -> dict:
    """Read the laptop screen brightness (0-100)."""
    result = run_powershell(
        "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness | Select-Object -First 1).CurrentBrightness"
    )
    if not result["ok"] or not result["output"].strip().isdigit():
        return {"status": "error", "message": "Brightness is not available on this display (external monitors are not supported)."}
    return {"status": "success", "brightness": int(result["output"].strip())}


def set_brightness(level: int) -> dict:
    """Set the laptop screen brightness to a level between 0 and 100."""
    value = max(0, min(int(level), 100))
    result = run_powershell(
        "$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | Select-Object -First 1;"
        "Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness "
        "-Arguments @{Timeout=[uint32]1; Brightness=[byte][int]$env:APPU_BRIGHTNESS} | Out-Null",
        env_vars={"APPU_BRIGHTNESS": value},
    )
    if not result["ok"]:
        return {"status": "error", "message": f"Could not set brightness: {result['error'][:200]}"}
    return {"status": "success", "message": f"Brightness set to {value}%."}


def take_screenshot() -> dict:
    """Capture all screens to a PNG inside workspace/screenshots/."""
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    target = SCREENSHOT_DIR / filename
    result = run_powershell(
        "Add-Type -AssemblyName System.Windows.Forms, System.Drawing;"
        "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen;"
        "$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height;"
        "$g = [System.Drawing.Graphics]::FromImage($bmp);"
        "$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size);"
        "$bmp.Save($env:APPU_SHOT_PATH, [System.Drawing.Imaging.ImageFormat]::Png);"
        "$g.Dispose(); $bmp.Dispose()",
        env_vars={"APPU_SHOT_PATH": str(target)},
    )
    if not result["ok"] or not target.exists():
        return {"status": "error", "message": f"Screenshot failed: {result['error'][:200]}"}
    return {
        "status": "success",
        "message": f"Screenshot saved to workspace/screenshots/{filename} (download it from the Files tab).",
        "path": f"screenshots/{filename}",
    }


def lock_screen() -> dict:
    """Lock the Windows session immediately."""
    if (err := _windows_only()):
        return err
    if not ctypes.windll.user32.LockWorkStation():
        return {"status": "error", "message": "Windows refused to lock the workstation."}
    return {"status": "success", "message": "Laptop locked."}


if __name__ == "__main__":
    print(get_brightness())
    print(take_screenshot())
