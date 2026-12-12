import os
import secrets
from pathlib import Path
from dotenv import load_dotenv
from fastapi import FastAPI, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from backend.main import build_appu
from backend.tools.search_tools import search_laptop_files
from backend.tools.transfer_tools import (
    MAX_UPLOAD_BYTES,
    list_folder_files,
    prepare_upload_path,
    resolve_approved_file,
)

# Load secret settings from your local .env file
load_dotenv()
APPU_PIN = os.getenv("APPU_PIN", "").strip()

FRONTEND_FILE = Path(__file__).resolve().parent.parent / "frontend" / "index.html"

app = FastAPI(title="Appu Local Gateway")
appu = build_appu()


class ChatRequest(BaseModel):
    """Defines the exact JSON format a browser or phone must send to /chat."""
    message: str


def verify_pin(x_appu_pin: str | None) -> None:
    """Block any request that does not include the exact secret PIN."""
    if not APPU_PIN:
        raise HTTPException(
            status_code=500,
            detail="APPU_PIN is not set in your .env file.",
        )
    if not x_appu_pin or not secrets.compare_digest(x_appu_pin, APPU_PIN):
        raise HTTPException(status_code=401, detail="Invalid PIN. Access denied.")


@app.get("/")
def serve_chat_ui():
    """Open Appu's mobile-friendly chat webpage."""
    return FileResponse(FRONTEND_FILE)


@app.get("/health")
def health_check():
    """Quick check to confirm Appu's server is awake."""
    return {"status": "online", "assistant": "Appu"}


@app.post("/verify")
def check_pin(x_appu_pin: str | None = Header(default=None)):
    """Let the webpage check if the user entered the right PIN."""
    verify_pin(x_appu_pin)
    return {"status": "unlocked"}


@app.post("/chat")
def chat_with_appu(
    request: ChatRequest,
    x_appu_pin: str | None = Header(default=None),
):
    """Receive a PIN-verified message, run Appu, and return the reply."""
    verify_pin(x_appu_pin)
    report = appu.handle_request(request.message)
    return {
        "status": report.get("status"),
        "goal": report.get("goal"),
        "reply": report.get("final_answer"),
        "subtasks": [
            {"id": step["id"], "agent": step["agent"], "status": step["status"]}
            for step in (report.get("subtasks") or [])
        ],
    }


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


@app.post("/files/upload")
async def upload_file(
    file: UploadFile = File(...),
    x_appu_pin: str | None = Header(default=None),
):
    """Receive a file from your phone and save it safely into workspace/uploads/."""
    verify_pin(x_appu_pin)
    try:
        dest = prepare_upload_path(file.filename or "")
    except (ValueError, PermissionError) as err:
        raise HTTPException(status_code=400, detail=str(err))

    total_bytes = 0
    try:
        with dest.open("wb") as out_file:
            while chunk := await file.read(1024 * 1024):  # Read 1 MB at a time
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_BYTES:
                    out_file.close()
                    dest.unlink(missing_ok=True)
                    raise HTTPException(
                        status_code=413,
                        detail="File is too large (50 MB max).",
                    )
                out_file.write(chunk)
    finally:
        await file.close()

    return {
        "status": "success",
        "filename": dest.name,
        "saved_to": f"workspace/uploads/{dest.name}",
        "size_kb": round(total_bytes / 1024, 1),
    }