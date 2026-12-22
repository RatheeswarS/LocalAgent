import json
import os

# Intel Fortran runtime (used by the speech model's maths libs) aborts the whole server on a
# console window-close event unless this is set before those libraries load.
os.environ.setdefault("FOR_DISABLE_CONSOLE_CTRL_HANDLER", "1")
import queue
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import psutil
import truststore
from dotenv import load_dotenv
from fastapi import FastAPI, File, Header, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi import Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel

# Logs may go to a cp1252 file; never crash on emoji/Unicode in print()
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

# Load secret settings from your local .env file (before anything reads them)
load_dotenv()
truststore.inject_into_ssl()  # Trust Windows certificates (antivirus/corporate HTTPS scanning)
from backend.core.netfix import prefer_ipv4  # noqa: E402
prefer_ipv4()  # IPv6 is broken on this network: don't wait ~20 s for it on every connection

from backend.core.monitor import ProactiveMonitor  # noqa: E402
from backend.core.notifications import NotificationHub  # noqa: E402
from backend.core.persona import assistant_name, user_title, wake_word  # noqa: E402
from backend.core.sessions import TOKEN_PREFIX, LockedOut, LoginGuard  # noqa: E402
from backend.core import self_improve, startup_routine  # noqa: E402
from backend.core.practice_watch import PracticeWatch, wait_for_network  # noqa: E402
from backend.tools import chrome_bridge  # noqa: E402
from backend.main import build_appu  # noqa: E402
from backend.tools.practice_tools import PracticeSheet  # noqa: E402
from backend.tools.productivity_tools import TodoStore  # noqa: E402
from backend.tools.scheduler_tools import ReminderStore  # noqa: E402
from backend.tools.search_tools import search_laptop_files  # noqa: E402
from backend.tools.transfer_tools import (  # noqa: E402
    MAX_UPLOAD_BYTES,
    list_directories,
    list_folder_files,
    prepare_upload_path,
    resolve_approved_file,
)

APPU_PIN = os.getenv("APPU_PIN", "").strip()
FRONTEND_FILE = Path(__file__).resolve().parent.parent / "frontend" / "index.html"

reminders = ReminderStore()
todos = TodoStore()
hub = NotificationHub()
monitor = ProactiveMonitor(hub, reminders)  # run_command is set below, once Appu is built
practice = PracticeSheet()
appu = build_appu(
    practice=practice,
    reminders=reminders,
    todos=todos,
    notify=lambda title, message: hub.push(title, message, level="reminder"),
    show_screen=lambda: hub.push("Screen share", "Opening your laptop screen.", speak=False, action="open_screen"),
)
monitor.run_command = lambda command: appu.handle_request(command, source="schedule")
screen_viewer = {"last_frame": 0.0, "last_input": 0.0}
login_guard = LoginGuard()
voice = None


class RemoteInput(BaseModel):
    """One remote-control action from the phone. x/y are 0-1 fractions of the screen image."""
    action: str
    x: float | None = None
    y: float | None = None
    button: str = "left"
    text: str = ""
    key: str = ""
    amount: int = 0
UPGRADE_RESULT = Path(__file__).resolve().parent.parent / "logs" / "upgrade_result.json"
QUIET_START = Path(__file__).resolve().parent.parent / "logs" / "appu.quiet_start"  # Set by an unattended restart


def start_voice() -> None:
    """Hands-free desktop voice: on unless APPU_VOICE=off in .env."""
    global voice
    if os.getenv("APPU_VOICE", "on").strip().lower() in {"off", "0", "false", "no"}:
        return
    try:
        from backend.voice.voice_daemon import VoiceDaemon
    except ImportError as error:
        print(f"[Voice] disabled, missing package: {error}")
        return
    voice = VoiceDaemon(
        handle_command=lambda command, timings=None: appu.handle_request(command, source="voice", timings=timings),
        on_spoken=lambda request_id, seconds: appu.history and appu.history.annotate(request_id, speak=seconds),
        model_size=os.getenv("APPU_WHISPER_MODEL", "base.en"),
        voice=os.getenv("APPU_TTS_VOICE", "en-GB-RyanNeural"),
        command_model_size=os.getenv("APPU_WHISPER_COMMAND_MODEL", "small.en"),
        show_orb=os.getenv("APPU_ORB", "on").strip().lower() not in {"off", "0", "false", "no"},
    )
    voice.start()
    appu.fast_router.orb_control = voice.set_orb_visible

    def speak_alert(item: dict) -> None:
        if item.get("speak") and item.get("level") in {"reminder", "warning"}:
            voice.say(f"{item['title']}. {item['message']}", alert=True)

    hub.subscribe(speak_alert)


def speak_startup(text: str) -> None:
    """Startup greeting/briefing: out loud via desktop voice, or as a spoken UI alert if voice is off."""
    if voice:
        voice.say(text, alert=True)
    else:
        hub.push(assistant_name(), text, level="info")


def improvements_briefing() -> str:
    """What Appu changed in itself while the user was away (also shown in the UI); "" if nothing new."""
    line = self_improve.brief_line()
    if line:
        hub.push("Self-improvement", line, speak=False)
    return line


def open_after_wake() -> None:
    """The laptop was opened again after sleep: same routine as at sign-in."""
    def work() -> None:
        wait_for_network()
        startup_routine.run_wake_routine(speak_startup, practice=practice.opening_line,
                                         improvements=improvements_briefing)

    threading.Thread(target=work, name="appu-wake-routine", daemon=True).start()


def sync_practice() -> None:
    """Tick problems LeetCode has accepted since the last check, and say so."""
    if not chrome_bridge.shared().connected():
        return
    result = practice.check_solved()
    if result["status"] != "success":
        print(f"[DSA] could not check LeetCode: {result['message']}", flush=True)
    elif result["newly_solved"]:
        hub.push("LeetCode", result["message"], level="reminder")


practice_watch = PracticeWatch(on_wake=open_after_wake, sync=sync_practice)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    chrome_bridge.write_extension_config(int(os.getenv("APPU_PORT", "8000")))
    monitor.start()
    start_voice()
    quiet = QUIET_START.exists()
    if UPGRADE_RESULT.exists():
        try:
            result = json.loads(UPGRADE_RESULT.read_text(encoding="utf-8"))
            hub.push("Self-upgrade", result.get("message", ""), speak=not quiet,
                     level="reminder" if result.get("status") == "success" else "warning")
        finally:
            UPGRADE_RESULT.unlink(missing_ok=True)
    hub.push(f"{assistant_name()} online", f"All systems operational, {user_title()}.", speak=False)
    practice_watch.start()
    if quiet:  # Restarted by a self-improvement while the user may be away: greet when they're back
        QUIET_START.unlink(missing_ok=True)
        practice_watch.expect_user()
    else:
        startup_routine.start_in_background(speak_startup, practice=practice.opening_line,
                                            improvements=improvements_briefing)
    yield
    practice_watch.stop()
    monitor.stop()
    if voice:
        voice.stop()


app = FastAPI(title="Appu Local Gateway", lifespan=lifespan)


class ChatRequest(BaseModel):
    """Defines the exact JSON format a browser or phone must send to /chat."""
    message: str


def verify_pin(x_appu_pin: str | None) -> None:
    """Allow a request only with a valid session token (from /verify) or the exact PIN.

    The X-Appu-Pin header carries either. A wrong PIN counts towards the lockout (5 tries, then 15 minutes);
    an expired or unknown token does not, so an old browser tab polling in the background can't lock you out.
    """
    if not APPU_PIN:
        raise HTTPException(
            status_code=500,
            detail="APPU_PIN is not set in your .env file.",
        )
    if login_guard.token_valid(x_appu_pin):
        return
    if x_appu_pin and x_appu_pin.startswith(TOKEN_PREFIX):
        raise HTTPException(status_code=401, detail="Session expired. Please enter your PIN again.")
    try:
        if login_guard.try_pin(x_appu_pin, APPU_PIN):
            return
    except LockedOut as locked:
        raise HTTPException(status_code=429, detail=str(locked), headers={"Retry-After": str(locked.seconds)})
    raise HTTPException(status_code=401, detail="Invalid PIN. Access denied.")


def public_report(report: dict) -> dict:
    """Shape a Manager report for the browser (no internal outputs)."""
    return {
        "status": report.get("status"),
        "goal": report.get("goal"),
        "skill": report.get("skill_used"),
        "reply": report.get("final_answer"),
        "quiet": bool(report.get("quiet")),
        "subtasks": [
            {"id": step.get("id"), "agent": step.get("agent"), "status": step.get("status")}
            for step in (report.get("subtasks") or [])
        ],
    }


@app.get("/")
def serve_chat_ui():
    """Open Appu's mobile-friendly chat webpage (stamped with its version so phones auto-update)."""
    html = FRONTEND_FILE.read_text(encoding="utf-8").replace("__APPU_UI_VERSION__", ui_version())
    return Response(content=html, media_type="text/html", headers={"Cache-Control": "no-cache, no-store"})


def ui_version() -> str:
    """Changes whenever frontend/index.html is edited (e.g. by an update or self-upgrade)."""
    try:
        return str(int(FRONTEND_FILE.stat().st_mtime))
    except OSError:
        return "0"


@app.get("/health")
def health_check():
    """Quick check to confirm Appu's server is awake."""
    return {"status": "online", "assistant": assistant_name()}


@app.post("/verify")
def check_pin(x_appu_pin: str | None = Header(default=None)):
    """Check the PIN once and hand back a session token (valid 7 days) to send instead of the PIN."""
    verify_pin(x_appu_pin)
    if login_guard.token_valid(x_appu_pin):
        return {"status": "unlocked", "token": x_appu_pin}
    token, expires = login_guard.issue_token()
    return {"status": "unlocked", "token": token, "expires": int(expires)}


@app.post("/logout")
def logout(x_appu_pin: str | None = Header(default=None)):
    """Forget this device's session token."""
    login_guard.revoke(x_appu_pin)
    return {"status": "logged_out"}


@app.post("/chat")
def chat_with_appu(
    request: ChatRequest,
    x_appu_pin: str | None = Header(default=None),
):
    """Receive a PIN-verified message, run Appu, and return the reply."""
    verify_pin(x_appu_pin)
    return public_report(appu.handle_request(request.message))


@app.post("/chat/stream")
def chat_stream(
    request: ChatRequest,
    x_appu_pin: str | None = Header(default=None),
):
    """Same as /chat, but streams live progress events (Server-Sent Events) while agents work."""
    verify_pin(x_appu_pin)
    events: queue.Queue = queue.Queue()

    def worker() -> None:
        try:
            report = appu.handle_request(request.message, emit=events.put)
            events.put({"type": "final", **public_report(report)})
        except Exception as error:
            events.put({"type": "error", "message": f"Internal error: {error}"})
        finally:
            events.put(None)

    threading.Thread(target=worker, name="appu-chat", daemon=True).start()

    def stream():
        while True:
            try:
                item = events.get(timeout=15)
            except queue.Empty:
                yield ": keepalive\n\n"
                continue
            if item is None:
                break
            yield f"data: {json.dumps(item, ensure_ascii=False, default=str)}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/notifications")
def get_notifications(
    after: int = Query(default=0, ge=0),
    x_appu_pin: str | None = Header(default=None),
):
    """Proactive alerts (reminders, battery, CPU) newer than `after`."""
    verify_pin(x_appu_pin)
    return {"status": "success", "latest_id": hub.latest_id(), "items": hub.since(after)}


@app.get("/status")
def get_status(x_appu_pin: str | None = Header(default=None)):
    """Live data for the HUD: laptop vitals, upcoming reminders, open todos, persona settings."""
    verify_pin(x_appu_pin)
    battery = psutil.sensors_battery()
    ram = psutil.virtual_memory()
    try:
        disk = psutil.disk_usage("C:\\")
        disk_info = {"free_gb": round(disk.free / 1024**3, 1), "percent": disk.percent}
    except OSError:
        disk_info = None
    return {
        "status": "success",
        "assistant": assistant_name(),
        "user_title": user_title(),
        "wake_word": wake_word(),
        "cpu_percent": psutil.cpu_percent(interval=None),
        "ram_percent": ram.percent,
        "disk": disk_info,
        "battery": {"percent": round(battery.percent), "plugged": battery.power_plugged} if battery else None,
        "reminders": reminders.list_reminders()["reminders"][:4],
        "open_todos": todos.open_count(),
        "awaiting_confirmation": appu.pending is not None,
        "voice": voice.status() if voice else {"state": "off"},
        "chrome_extension": chrome_bridge.shared().connected(),
        "ui_version": ui_version(),
        "latest_notification_id": hub.latest_id(),
    }


@app.get("/history")
def command_history(limit: int = 15, x_appu_pin: str | None = Header(default=None)):
    """Recent commands and how each was handled: instantly on the laptop, or with the Claude brain."""
    verify_pin(x_appu_pin)
    history = appu.history
    if history is None:
        return {"status": "success", "items": [], "summary": {"total": 0, "instant": 0, "claude": 0, "local": 0}, "usage": []}
    return {"status": "success", "items": history.recent(max(1, min(int(limit), 60))), "summary": history.summary(),
            "usage": history.daily_usage(7)}


class RenameRequest(BaseModel):
    key: str
    new_phrase: str


def require_learner():
    if appu.learner is None:
        raise HTTPException(status_code=404, detail="Local learning is off.")
    return appu.learner


@app.get("/learned")
def learned_list(x_appu_pin: str | None = Header(default=None)):
    """Everything Appu learned locally (recipes, shortcuts, corrections), and this week's most used recipes."""
    verify_pin(x_appu_pin)
    learner = require_learner()
    return {"status": "success", "items": learner.list_recipes(), "top_week": learner.top_this_week(),
            "summary": learner.summary()}


@app.delete("/learned")
def learned_delete(key: str = Query(..., min_length=1), x_appu_pin: str | None = Header(default=None)):
    verify_pin(x_appu_pin)
    if not require_learner().delete(key):
        raise HTTPException(status_code=404, detail="Nothing learned with that phrase.")
    return {"status": "success"}


@app.post("/learned/rename")
def learned_rename(request: RenameRequest, x_appu_pin: str | None = Header(default=None)):
    verify_pin(x_appu_pin)
    result = require_learner().rename(request.key, request.new_phrase)
    if result["status"] != "success":
        raise HTTPException(status_code=400, detail=result["message"])
    return result


class PracticeMark(BaseModel):
    number: int
    state: Literal["open", "done", "skipped"]


def practice_result(result: dict) -> dict:
    if result["status"] != "success":
        raise HTTPException(status_code=400, detail=result["message"])
    return result


@app.get("/dsa")
def practice_list(x_appu_pin: str | None = Header(default=None)):
    """The DSA checklist: every problem with its state."""
    verify_pin(x_appu_pin)
    return practice.listing()


@app.post("/dsa/mark")
def practice_mark(request: PracticeMark, x_appu_pin: str | None = Header(default=None)):
    """Tick, untick or skip a problem by hand."""
    verify_pin(x_appu_pin)
    return practice_result(practice.set_state(request.number, request.state))


@app.post("/dsa/open")
def practice_open(number: int = Query(default=0, ge=0), x_appu_pin: str | None = Header(default=None)):
    """Open a problem in Chrome on the laptop (0 = the next unchecked one)."""
    verify_pin(x_appu_pin)
    return practice_result(practice.open_problem(number))


@app.post("/dsa/check")
def practice_check(x_appu_pin: str | None = Header(default=None)):
    """Check LeetCode now for newly accepted problems."""
    verify_pin(x_appu_pin)
    return practice_result(practice.check_solved())


@app.websocket("/extension/ws")
async def chrome_extension_socket(socket: WebSocket):
    """Appu's Chrome extension (chrome_extension/) connects here to work inside the user's own Chrome.

    Only a Chrome extension may connect (websites can't fake the Origin header), and it must send the
    secret key from its config.js first."""
    import asyncio
    import secrets as _secrets

    if not (socket.headers.get("origin") or "").startswith("chrome-extension://"):
        await socket.close(code=1008)
        return
    await socket.accept()
    try:
        hello = json.loads(await asyncio.wait_for(socket.receive_text(), timeout=10))
    except Exception:
        await socket.close(code=1008)
        return
    if hello.get("type") != "hello" or not _secrets.compare_digest(str(hello.get("key", "")), chrome_bridge.bridge_key()):
        chrome_bridge.note_rejected()
        await socket.close(code=1008)
        return
    if chrome_bridge.needs_reload(hello.get("version")):  # Extension code changed on disk: make Chrome load it
        await socket.send_text(json.dumps({"type": "reload"}))
        await socket.close()
        return
    bridge = chrome_bridge.shared()
    bridge.attach(socket, asyncio.get_running_loop(), hello.get("version"))
    try:
        while True:
            message = json.loads(await socket.receive_text())
            if message.get("type") == "result":
                bridge.deliver(message)
    except (WebSocketDisconnect, RuntimeError, ValueError):
        pass
    finally:
        bridge.detach(socket)


@app.post("/voice/stop")
def voice_stop(x_appu_pin: str | None = Header(default=None)):
    """Silence the laptop voice mid-reply (the HUD reactor's tap-to-stop). Running tasks keep going."""
    verify_pin(x_appu_pin)
    if not voice:
        return {"status": "success", "stopped": False, "message": "Desktop voice is off."}
    return {"status": "success", "stopped": voice.stop_speaking()}


@app.post("/voice/sleep")
def voice_sleep(sleeping: bool = Query(default=True), x_appu_pin: str | None = Header(default=None)):
    """Put the desktop voice to sleep (ignores everything until 'wake up, Appu') or wake it."""
    verify_pin(x_appu_pin)
    if not voice:
        return {"status": "success", "sleeping": False, "message": "Desktop voice is off."}
    voice.set_sleeping(sleeping)
    return {"status": "success", "sleeping": voice.sleeping}


@app.get("/files/list")
def browse_files(
    folder: str = Query(default="workspace"),
    x_appu_pin: str | None = Header(default=None),
):
    """List top-level files inside an approved laptop folder."""
    verify_pin(x_appu_pin)
    result = list_folder_files(folder=folder)
    if result["status"] != "success":
        raise HTTPException(status_code=403, detail=result["message"])
    return result


@app.get("/files/search")
def search_files(
    query: str = Query(..., min_length=1),
    folder: str = Query(default="all"),
    x_appu_pin: str | None = Header(default=None),
):
    """Search approved laptop folders by filename for quick phone downloads."""
    verify_pin(x_appu_pin)
    result = search_laptop_files(query=query, folder=folder, max_results=20)
    if result["status"] != "success":
        raise HTTPException(status_code=400, detail=result["message"])
    return result


@app.get("/files/download")
def download_file(
    folder: str = Query(...),
    path: str = Query(...),
    x_appu_pin: str | None = Header(default=None),
):
    """Stream an approved laptop file straight to your phone/browser."""
    verify_pin(x_appu_pin)
    try:
        target = resolve_approved_file(folder=folder, relative_path=path)
    except PermissionError as err:
        raise HTTPException(status_code=403, detail=str(err))
    except FileNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err))
    except ValueError as err:
        raise HTTPException(status_code=400, detail=str(err))

    return FileResponse(path=target, filename=target.name)


@app.get("/screen/frame")
def screen_frame(
    request: Request,
    w: int = Query(default=1280, ge=320, le=2560),
    q: int = Query(default=60, ge=20, le=90),
    x_appu_pin: str | None = Header(default=None),
):
    """One JPEG of the laptop screen. The phone polls this for a live view."""
    verify_pin(x_appu_pin)
    import time as _time
    from backend.tools.screen_tools import capture_jpeg

    now = _time.time()
    if now - screen_viewer["last_frame"] > 60:  # New viewing session: tell the person at the laptop
        client = request.client.host if request.client else "unknown device"
        hub.push("Screen being viewed", f"Your screen is being viewed remotely from {client}.", level="warning", speak=False)
    screen_viewer["last_frame"] = now
    try:
        frame = capture_jpeg(max_width=w, quality=q)
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"Screen capture failed: {error}")
    return Response(content=frame, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post("/screen/input")
def screen_input(
    command: RemoteInput,
    request: Request,
    x_appu_pin: str | None = Header(default=None),
):
    """Remote control: click, double-click, right-click, scroll, type, or press keys on the laptop."""
    verify_pin(x_appu_pin)
    if os.getenv("APPU_REMOTE_CONTROL", "on").strip().lower() in {"off", "0", "false", "no"}:
        raise HTTPException(status_code=403, detail="Remote control is disabled (APPU_REMOTE_CONTROL=off).")
    import time as _time
    from backend.tools.screen_tools import remote_input

    now = _time.time()
    if now - screen_viewer["last_input"] > 120:  # New control session: alert whoever is at the laptop
        client = request.client.host if request.client else "unknown device"
        hub.push("Remote control active", f"Your laptop is being controlled remotely from {client}.", level="warning", speak=False)
    screen_viewer["last_input"] = now
    result = remote_input(command.action, command.x, command.y, command.button, command.text, command.key, command.amount)
    if result["status"] != "success":
        raise HTTPException(status_code=400, detail=result["message"])
    return result


@app.get("/files/dirs")
def browse_directories(
    path: str = Query(default=""),
    x_appu_pin: str | None = Header(default=None),
):
    """List sub-folders for the phone's upload destination picker (user folder only)."""
    verify_pin(x_appu_pin)
    result = list_directories(path)
    if result["status"] != "success":
        raise HTTPException(status_code=403, detail=result["message"])
    return result


@app.post("/files/upload")
async def upload_file(
    file: UploadFile = File(...),
    dest: str = Query(default=""),
    x_appu_pin: str | None = Header(default=None),
):
    """Receive a file from your phone and save it into any allowed folder (default workspace/uploads/)."""
    verify_pin(x_appu_pin)
    try:
        target = prepare_upload_path(file.filename or "", dest)
    except (ValueError, PermissionError) as err:
        raise HTTPException(status_code=400, detail=str(err))

    total_bytes = 0
    try:
        with target.open("wb") as out_file:
            while chunk := await file.read(1024 * 1024):  # Read 1 MB at a time
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_BYTES:
                    out_file.close()
                    target.unlink(missing_ok=True)
                    raise HTTPException(
                        status_code=413,
                        detail=f"File is too large ({MAX_UPLOAD_BYTES // (1024 * 1024)} MB max).",
                    )
                out_file.write(chunk)
    finally:
        await file.close()

    hub.push("File received", f"{target.name} saved to {target.parent}", speak=False)
    return {
        "status": "success",
        "filename": target.name,
        "saved_to": str(target),
        "size_kb": round(total_bytes / 1024, 1),
    }
