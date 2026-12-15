import os
import shutil
import subprocess
import webbrowser
import psutil

# Security allowlist: Appu can ONLY launch apps explicitly listed here
APPROVED_APPS = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "paint": "mspaint.exe",
    "explorer": "explorer.exe",
    "chrome": "chrome",
    "edge": "msedge",
    "vscode": "code",
    "settings": "ms-settings:",
    "camera": "microsoft.windows.camera:",
    "webcam": "microsoft.windows.camera:",
}


# Apps Appu may close (process names). Closing always needs user confirmation.
CLOSABLE_APPS = {
    "chrome": ["chrome.exe"],
    "edge": ["msedge.exe"],
    "notepad": ["notepad.exe"],
    "calculator": ["calculatorapp.exe", "calc.exe"],
    "paint": ["mspaint.exe"],
    "camera": ["windowscamera.exe"],
    "spotify": ["spotify.exe"],
    "discord": ["discord.exe"],
    "whatsapp": ["whatsapp.exe", "whatsapp.root.exe"],
    "telegram": ["telegram.exe"],
    "steam": ["steam.exe"],
    "vscode": ["code.exe"],  # Visual Studio Code (Code.exe)
}
# Spoken names (incl. common speech-to-text mishearings) -> CLOSABLE_APPS key.
CLOSE_ALIASES = {
    "vs code": "vscode",
    "visual studio code": "vscode",
    "code": "vscode",
    "vsco": "vscode",
    "escort": "vscode",
}
DISTRACTION_APPS = ["discord", "whatsapp", "telegram", "steam", "spotify"]


def resolve_closable_app(app_name: str) -> str | None:
    """Map a spoken app name to its CLOSABLE_APPS key (case-insensitive, trimmed), or None if not approved."""
    name = " ".join((app_name or "").strip().lower().split())
    if name in CLOSE_ALIASES:
        return CLOSE_ALIASES[name]
    key = name.replace(" ", "")
    return key if key in CLOSABLE_APPS else None


def close_app(app_name: str) -> dict:
    """Close every window of an approved app (e.g. 'spotify', 'discord', 'chrome', 'vs code')."""
    key = resolve_closable_app(app_name)
    if key is None:
        return {
            "status": "error",
            "message": f"Blocked: '{app_name}' is not in the closable apps list.",
            "closable_apps": sorted(CLOSABLE_APPS),
        }
    targets = set(CLOSABLE_APPS[key])
    closed = 0
    for proc in psutil.process_iter(["name"]):
        try:
            if (proc.info["name"] or "").lower() in targets:
                proc.terminate()
                closed += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    if not closed:
        return {"status": "success", "closed": 0, "message": f"'{key}' was not running."}
    return {"status": "success", "closed": closed, "message": f"Closed {key} ({closed} process(es))."}


def list_approved_apps() -> dict:
    """Return the list of Windows apps Appu is permitted to open."""
    unique_apps = sorted(set(APPROVED_APPS.keys()))
    return {"status": "success", "approved_apps": unique_apps}


def open_app(app_name: str) -> dict:
    """Safely launch an approved Windows application by its friendly name."""
    key = app_name.strip().lower().replace(" ", "")
    if key not in APPROVED_APPS:
        return {
            "status": "error",
            "message": f"Blocked: '{app_name}' is not in the approved apps list.",
            "approved_apps": sorted(APPROVED_APPS.keys()),
        }

    target = APPROVED_APPS[key]
    try:
        resolved = shutil.which(target)
        if resolved and not resolved.lower().endswith((".cmd", ".bat")):
            subprocess.Popen([resolved])
        else:
            # os.startfile uses Windows ShellExecute to find registered apps and URIs safely
            os.startfile(resolved or target)
        return {"status": "success", "message": f"Opened '{key}' on your laptop."}
    except OSError as error:
        return {
            "status": "error",
            "message": f"Could not open '{key}' (is it installed?): {error}",
        }


def _raise_browser_soon() -> None:
    """Pull the browser window in front once the tab is open (without delaying the reply)."""
    import threading

    def work():
        try:
            from backend.tools.screen_tools import bring_browser_to_front
            bring_browser_to_front()
        except Exception as error:
            print(f"[system] could not raise browser: {error}")

    threading.Thread(target=work, daemon=True).start()


def open_url(url: str) -> dict:
    """Open a safe http/https webpage in your laptop's default browser."""
    clean_url = url.strip()
    if not clean_url.startswith(("http://", "https://")):
        return {
            "status": "error",
            "message": "Blocked: URL must start with http:// or https://.",
        }

    opened = webbrowser.open(clean_url)
    if not opened:
        return {"status": "error", "message": f"Failed to open URL: {clean_url}"}
    _raise_browser_soon()
    return {"status": "success", "message": f"Opened {clean_url} in your browser."}


def get_system_status() -> dict:
    """Read live laptop health stats: CPU, RAM, C: drive space, and battery."""
    ram = psutil.virtual_memory()
    disk = psutil.disk_usage("C:\\")
    battery = psutil.sensors_battery()

    if battery:
        battery_info = {
            "percent": round(battery.percent),
            "plugged_in": battery.power_plugged,
        }
    else:
        battery_info = "No battery detected"

    return {
        "status": "success",
        "cpu_percent": psutil.cpu_percent(interval=0.5),
        "ram_used_gb": round(ram.used / (1024**3), 1),
        "ram_total_gb": round(ram.total / (1024**3), 1),
        "ram_percent": ram.percent,
        "disk_c_free_gb": round(disk.free / (1024**3), 1),
        "disk_c_total_gb": round(disk.total / (1024**3), 1),
        "battery": battery_info,
    }


# Independent self-test: check laptop stats, test security block, and open Calculator
if __name__ == "__main__":
    print("--- TEST 1: Live Laptop Health ---")
    print(get_system_status())

    print("\n--- TEST 2: Security Block (should refuse powershell) ---")
    print(open_app("powershell"))

    print("\n--- TEST 3: Launch Approved App (Calculator) ---")
    print(open_app("calculator"))