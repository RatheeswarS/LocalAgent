import os
import secrets
from pathlib import Path
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from backend.main import build_appu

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