"""Read any text file in the user's own folder; change files only after the user says their PIN.

Reading is free. edit_user_file / write_user_file are registered as PIN-protected tools: the Manager asks
"Say your PIN to confirm" and only runs them when the spoken/typed PIN matches APPU_PIN.

Never touched: secrets (.env, keys, credentials, tokens), .ssh/.gnupg/cloud-credential folders, AppData
(browser profiles, saved passwords), and anything outside the user's home folder.
Every change first copies the original file to workspace/backups/, so nothing is lost.
"""
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

HOME = Path.home().resolve()
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
BACKUP_DIR = PROJECT_ROOT / "workspace" / "backups"

MAX_READ_BYTES = 2_000_000
MAX_WRITE_CHARS = 500_000
DEFAULT_LINES = 400
SEARCH_LIMIT_FILES = 60_000

BLOCKED_DIRS = {".ssh", ".gnupg", "appdata", ".aws", ".azure", ".kube", ".docker", ".git", ".config", ".password-store"}
SKIP_WHILE_SEARCHING = BLOCKED_DIRS | {"node_modules", ".venv", "venv", "__pycache__", ".cache", "site-packages", "$recycle.bin"}
SECRET_NAME = re.compile(
    r"^(\.env(\..*)?|id_rsa.*|id_ed25519.*|id_ecdsa.*|.*\.pem|.*\.key|.*\.pfx|.*\.p12|.*\.kdbx|credentials.*|"
    r".*secret.*|token.*\.json|.*\.keystore|known_hosts|authorized_keys|.*\.ovpn|.*password.*)$",
    re.I,
)
SHORTCUTS = {
    "desktop": "Desktop", "documents": "Documents", "downloads": "Downloads", "pictures": "Pictures",
    "music": "Music", "videos": "Videos", "appu": None,
}


class FileAccessError(Exception):
    pass


def _shortcut_base(first: str) -> Path | None:
    key = first.lower()
    if key == "appu":
        return PROJECT_ROOT
    if key in SHORTCUTS:
        for base in (HOME / "OneDrive", HOME):
            if (base / SHORTCUTS[key]).exists():
                return base / SHORTCUTS[key]
    return None


def resolve_user_path(user_path: str) -> Path:
    """Turn 'Documents/notes.txt', 'appu/backend/main.py', '~/x' or an absolute path into a safe path in HOME."""
    raw = (user_path or "").strip().strip('"').replace("\\", "/")
    if not raw:
        raise FileAccessError("Say which file.")
    if raw.startswith("~"):
        raw = str(HOME) + raw[1:]
    candidate = Path(raw)
    if not candidate.is_absolute():
        parts = raw.split("/", 1)
        base = _shortcut_base(parts[0])
        candidate = (base / parts[1]) if base and len(parts) > 1 else (base if base else HOME / raw)
    target = candidate.resolve()
    if not target.is_relative_to(HOME):
        raise FileAccessError(f"'{user_path}' is outside your user folder, so I can't touch it.")
    relative = target.relative_to(HOME).parts
    if any(part.lower() in BLOCKED_DIRS for part in relative):
        raise FileAccessError(f"'{user_path}' is in a protected folder (keys, passwords or app data).")
    if SECRET_NAME.match(target.name):
        raise FileAccessError(f"'{target.name}' looks like a secret (keys, passwords, tokens), so I won't open it.")
    return target


def _display(path: Path) -> str:
    try:
        return "~/" + path.relative_to(HOME).as_posix()
    except ValueError:
        return str(path)


def _read_text(path: Path) -> str:
    data = path.read_bytes()
    if b"\x00" in data[:8000]:
        raise FileAccessError(f"{path.name} isn't a text file.")
    for encoding in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


# ---------------------------------------------------------------- reading (no PIN)

def read_user_file(file_path: str, start_line: int = 1, max_lines: int = DEFAULT_LINES) -> dict:
    """Read a text file anywhere in the user's folder (e.g. 'appu/backend/tools/tab_tools.py',
    'Documents/notes.txt'). Long files come in parts: pass start_line to read further."""
    try:
        path = resolve_user_path(file_path)
        if not path.exists():
            return {"status": "error", "message": f"There's no file at {_display(path)}. Try find_user_files."}
        if not path.is_file():
            return {"status": "error", "message": f"{_display(path)} is a folder. Use list_user_folder."}
        if path.stat().st_size > MAX_READ_BYTES:
            return {"status": "error", "message": f"{path.name} is too big to read ({path.stat().st_size // 1024} KB)."}
        lines = _read_text(path).splitlines()
    except (FileAccessError, OSError) as error:
        return {"status": "error", "message": str(error)}
    start = max(1, int(start_line))
    count = max(1, min(int(max_lines), 2000))
    chunk = lines[start - 1:start - 1 + count]
    end = start + len(chunk) - 1
    return {
        "status": "success",
        "path": _display(path),
        "total_lines": len(lines),
        "showing": f"lines {start}-{end}" if chunk else "no lines (past the end)",
        "more": end < len(lines),
        "content": "\n".join(f"{start + i}: {line}" for i, line in enumerate(chunk)),
    }


def list_user_folder(folder_path: str = "") -> dict:
    """List what's inside a folder in the user's folder ('' = home, 'desktop', 'appu/backend')."""
    try:
        path = resolve_user_path(folder_path) if folder_path.strip() else HOME
        if not path.is_dir():
            return {"status": "error", "message": f"{_display(path)} isn't a folder."}
        items = []
        for entry in sorted(path.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower()))[:300]:
            if entry.name.lower() in BLOCKED_DIRS or SECRET_NAME.match(entry.name):
                continue
            items.append({"name": entry.name, "type": "folder" if entry.is_dir() else "file"})
    except (FileAccessError, OSError) as error:
        return {"status": "error", "message": str(error)}
    return {"status": "success", "folder": _display(path), "items": items}


def find_user_files(name: str, folder_path: str = "") -> dict:
    """Find files by (part of) their name, e.g. 'tab_tools.py' or 'resume', in the user's folder or a subfolder."""
    wanted = (name or "").strip().lower()
    if len(wanted) < 2:
        return {"status": "error", "message": "Give me part of the file name."}
    try:
        root = resolve_user_path(folder_path) if folder_path.strip() else HOME
    except FileAccessError as error:
        return {"status": "error", "message": str(error)}
    found, visited = [], 0
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d.lower() not in SKIP_WHILE_SEARCHING and not d.startswith("$")]
        for file in files:
            visited += 1
            if wanted in file.lower() and not SECRET_NAME.match(file):
                found.append(_display(Path(current) / file))
                if len(found) >= 25:
                    return {"status": "success", "matches": found, "note": "Showing the first 25."}
        if visited > SEARCH_LIMIT_FILES:
            return {"status": "success", "matches": found, "note": "Stopped early; name a folder to search deeper."}
    if not found:
        return {"status": "error", "message": f"No file named like '{name}' in {_display(root)}."}
    return {"status": "success", "matches": found}


# ---------------------------------------------------------------- changing (PIN required)

def _backup(path: Path) -> str:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    copy = BACKUP_DIR / f"{datetime.now():%Y%m%d-%H%M%S}_{path.name}"
    shutil.copy2(path, copy)
    return f"workspace/backups/{copy.name}"


def edit_user_file(file_path: str, find_text: str, replace_text: str, replace_all: bool = False) -> dict:
    """Change part of a text file: replace find_text (copied exactly from read_user_file, without the
    line-number prefixes) with replace_text. The original is backed up first. Needs the user's PIN."""
    try:
        path = resolve_user_path(file_path)
        if not path.is_file():
            return {"status": "error", "message": f"There's no file at {_display(path)}."}
        text = _read_text(path)
    except (FileAccessError, OSError) as error:
        return {"status": "error", "message": str(error)}
    if not find_text:
        return {"status": "error", "message": "find_text is empty: say exactly what to change."}
    count = text.count(find_text)
    if count == 0:
        return {"status": "error", "message": "That text isn't in the file (it must match exactly). Read the file again."}
    if count > 1 and not replace_all:
        return {"status": "error", "message": f"That text appears {count} times. Include more surrounding text, or set replace_all=true."}
    updated = text.replace(find_text, replace_text) if replace_all else text.replace(find_text, replace_text, 1)
    if len(updated) > MAX_WRITE_CHARS:
        return {"status": "error", "message": "The result would be too large."}
    backup = _backup(path)
    path.write_text(updated, encoding="utf-8", newline="")
    changed = count if replace_all else 1
    return {"status": "success", "message": f"Updated {path.name} ({changed} change{'s' if changed != 1 else ''}). The original is saved in {backup}.",
            "path": _display(path), "backup": backup}


def write_user_file(file_path: str, content: str, overwrite: bool = False) -> dict:
    """Create a text file in the user's folder, or replace one with overwrite=true (backed up first). Needs the PIN."""
    try:
        path = resolve_user_path(file_path)
    except FileAccessError as error:
        return {"status": "error", "message": str(error)}
    if len(content or "") > MAX_WRITE_CHARS:
        return {"status": "error", "message": "That's too much text for one file."}
    backup = None
    if path.exists():
        if not path.is_file():
            return {"status": "error", "message": f"{_display(path)} is a folder."}
        if not overwrite:
            return {"status": "error", "message": f"{path.name} already exists. Use overwrite=true to replace it, or edit_user_file to change part of it."}
        backup = _backup(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content or "", encoding="utf-8", newline="")
    except OSError as error:
        return {"status": "error", "message": f"Couldn't write {path.name}: {error}"}
    note = f" The old version is saved in {backup}." if backup else ""
    return {"status": "success", "message": f"{'Replaced' if backup else 'Created'} {_display(path)}.{note}", "path": _display(path)}
