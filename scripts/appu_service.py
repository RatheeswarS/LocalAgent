import json
import os
import socket
import subprocess
import urllib.request
import sys
import time
from pathlib import Path
import psutil

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VENV_PYTHON = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "appu.log"
PID_FILE = LOG_DIR / "appu.pid"
UPGRADE_RESULT = LOG_DIR / "upgrade_result.json"
QUIET_START = LOG_DIR / "appu.quiet_start"  # Tells the server to skip the spoken greeting until the user is back
STOPPED_FLAG = LOG_DIR / "appu.stopped"  # Set by "stop": the autostart watchdog leaves Appu off until next boot

HOST = "127.0.0.1"
PORT = 8000


def is_server_listening() -> bool:
    """Return True if something is already accepting connections on 127.0.0.1:8000."""
    try:
        with socket.create_connection((HOST, PORT), timeout=0.5):
            return True
    except OSError:
        return False


def read_saved_pid() -> int | None:
    """Read the saved background process ID from logs/appu.pid."""
    if not PID_FILE.exists():
        return None
    try:
        return int(PID_FILE.read_text(encoding="utf-8").strip())
    except ValueError:
        return None


def stopped_on_purpose() -> bool:
    """True if Appu was stopped with "stop" since the laptop last booted."""
    try:
        return STOPPED_FLAG.stat().st_mtime > psutil.boot_time()
    except OSError:
        return False


def start_appu(auto: bool = False) -> None:
    """Launch Appu silently in the background with output logged to logs/appu.log.
    auto=True is the logon/watchdog task: it respects a deliberate "stop" made since boot."""
    if auto and stopped_on_purpose():
        print("Appu was stopped on purpose; not auto-starting until the next boot.")
        return
    STOPPED_FLAG.unlink(missing_ok=True)
    if is_server_listening():
        print(f"Appu is already running on http://{HOST}:{PORT}")
        return

    if not VENV_PYTHON.exists():
        print(f"Error: virtual environment Python not found at {VENV_PYTHON}")
        sys.exit(1)

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    # Not DETACHED_PROCESS: it cancels CREATE_NO_WINDOW, and the venv's python.exe starts a second python.exe,
    # which then opens a visible console window (closing that window would kill Appu).
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    with LOG_FILE.open("a", encoding="utf-8") as log_handle:
        proc = subprocess.Popen(
            [
                str(VENV_PYTHON),
                "-m",
                "uvicorn",
                "backend.server:app",
                "--host",
                HOST,
                "--port",
                str(PORT),
            ],
            cwd=str(PROJECT_ROOT),
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            creationflags=flags,
            env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
                 "FOR_DISABLE_CONSOLE_CTRL_HANDLER": "1"},  # stop Intel runtime aborting on console close
        )

    PID_FILE.write_text(str(proc.pid), encoding="utf-8")

    # Wait briefly to verify Uvicorn actually came online
    for _ in range(20):
        if is_server_listening():
            print(f"Appu started in background (PID {proc.pid}). Logs: {LOG_FILE}")
            return
        if proc.poll() is not None:
            PID_FILE.unlink(missing_ok=True)
            print(f"Appu exited unexpectedly. Check {LOG_FILE} for details.")
            sys.exit(1)
        time.sleep(0.5)

    print(f"Appu launched (PID {proc.pid}), still starting up. Check {LOG_FILE}.")


def stop_appu() -> None:
    """Stop the background Appu server safely."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    STOPPED_FLAG.touch()
    pid = read_saved_pid()
    if pid is None:
        if is_server_listening():
            print("Appu is running in another terminal (no PID file). Stop it with Ctrl+C there.")
        else:
            print("Appu is not running.")
        return

    try:
        proc = psutil.Process(pid)
        if "python" in proc.name().lower():
            me = os.getpid()
            for child in proc.children(recursive=True):
                if child.pid != me:  # A restart helper spawned by Appu must survive the stop
                    child.terminate()
            proc.terminate()
            proc.wait(timeout=5)
            print(f"Appu stopped (PID {pid}).")
        else:
            print(f"PID {pid} is no longer Python; clearing stale PID file.")
    except psutil.NoSuchProcess:
        print("Appu was already stopped.")
    except psutil.TimeoutExpired:
        proc.kill()
        print(f"Appu force-stopped (PID {pid}).")
    finally:
        PID_FILE.unlink(missing_ok=True)


def status_appu() -> None:
    """Print whether Appu is currently online."""
    pid = read_saved_pid()
    online = is_server_listening()
    if online:
        pid_note = f"PID {pid}" if pid else "manual terminal"
        print(f"Status: ONLINE on http://{HOST}:{PORT} ({pid_note})")
    else:
        print("Status: OFFLINE")


def is_healthy(timeout: float = 90) -> bool:
    """Wait until /health answers 200, or give up after `timeout` seconds."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://{HOST}:{PORT}/health", timeout=3) as response:
                if response.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(1.5)
    return False


def restart_appu(rollback_to: str | None = None, quiet: bool = False) -> None:
    """Restart the background server. If it fails to boot and rollback_to is set, revert git and retry.
    quiet: an unattended restart (self-improvement); greet only once the user is at the laptop."""
    time.sleep(2)  # Let the caller finish answering the request that triggered the restart
    if quiet:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        QUIET_START.touch()
    stop_appu()
    for _ in range(20):
        if not is_server_listening():
            break
        time.sleep(0.5)
    start_appu()
    if is_healthy():
        result = {"status": "success", "message": "Upgrade installed and Appu restarted successfully."
                  if rollback_to else "Appu restarted successfully."}
    elif rollback_to:
        stop_appu()
        subprocess.run(["git", "reset", "--hard", "-q", rollback_to], cwd=str(PROJECT_ROOT))
        if quiet:
            QUIET_START.touch()
        start_appu()
        ok = is_healthy()
        result = {
            "status": "rolled_back",
            "message": "The upgrade failed to start, so I rolled back to the previous version."
            + ("" if ok else " Appu still isn't responding; check logs/appu.log."),
        }
    else:
        result = {"status": "error", "message": "Appu did not come back online. Check logs/appu.log."}
    if rollback_to:  # Only self-upgrades report back through a notification on next boot
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        UPGRADE_RESULT.write_text(json.dumps(result), encoding="utf-8")
    print(result["message"])


if __name__ == "__main__":
    command = sys.argv[1].lower() if len(sys.argv) > 1 else "status"
    if command == "restart":
        target = sys.argv[sys.argv.index("--rollback-to") + 1] if "--rollback-to" in sys.argv else None
        restart_appu(target, quiet="--quiet" in sys.argv)
        sys.exit(0)
    if command == "start":
        start_appu(auto="--auto" in sys.argv)
    elif command == "stop":
        stop_appu()
    elif command == "status":
        status_appu()
    else:
        print("Usage: python scripts/appu_service.py [start|stop|status|restart]")