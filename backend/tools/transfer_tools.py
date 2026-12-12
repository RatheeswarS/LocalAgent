import os
from datetime import datetime
from pathlib import Path
from backend.tools.search_tools import (
    APPROVED_FOLDERS,
    PROJECT_ROOT,
    SKIP_DIRS,
    SKIP_FILES,
)

UPLOAD_DIR = PROJECT_ROOT / "workspace" / "uploads"
MAX_UPLOAD_BYTES = int(os.getenv("APPU_MAX_UPLOAD_MB", "1024")) * 1024 * 1024  # 1 GB default cap


def _is_blocked_relative_path(relative_path: Path) -> bool:
    """Block secret files (.env) and private/system directories (memory, .git, .venv)."""
    filename = relative_path.name.lower()
    if filename in SKIP_FILES or filename.startswith(".env.") or filename.startswith("."):
        return True
    for parent in relative_path.parts[:-1]:
        if parent.lower() in SKIP_DIRS or parent.startswith("."):
            return True
    return False


def resolve_approved_file(folder: str, relative_path: str) -> Path:
    """Safely resolve a file inside an approved folder before allowing download."""
    folder_key = (folder or "").strip().lower()
    if folder_key not in APPROVED_FOLDERS:
        raise PermissionError(f"Blocked: '{folder}' is not an approved folder.")

    root = APPROVED_FOLDERS[folder_key].resolve()
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"Folder '{folder_key}' does not exist on this laptop.")

    clean_rel = (relative_path or "").strip()
    if not clean_rel:
        raise ValueError("Missing file path.")

    target = (root / clean_rel).resolve()

    # Security fence 1: path must remain inside the approved root folder
    if not target.is_relative_to(root):
        raise PermissionError("Blocked: path escapes approved folder.")

    rel_from_root = target.relative_to(root)

    # Security fence 2: block secrets (.env) and private folders (memory, .git, .venv)
    if _is_blocked_relative_path(rel_from_root):
        raise PermissionError("Blocked: access to private or hidden files is not allowed.")

    if not target.exists() or not target.is_file():
        raise FileNotFoundError(f"File not found: {clean_rel}")

    return target


def list_folder_files(folder: str = "workspace", limit: int = 30) -> dict:
    """List top-level files inside an approved folder, newest first."""
    folder_key = (folder or "workspace").strip().lower()
    if folder_key not in APPROVED_FOLDERS:
        return {
            "status": "error",
            "message": f"Blocked: '{folder}' is not an approved folder.",
            "approved_folders": list(APPROVED_FOLDERS.keys()),
        }

    root = APPROVED_FOLDERS[folder_key].resolve()
    if not root.exists() or not root.is_dir():
        return {"status": "success", "folder": folder_key, "count": 0, "files": []}

    items: list[dict] = []
    for entry in root.iterdir():
        if not entry.is_file():
            continue
        rel = entry.relative_to(root)
        if _is_blocked_relative_path(rel):
            continue
        try:
            stat = entry.stat()
            size_kb = round(stat.st_size / 1024, 1)
            modified = stat.st_mtime
        except OSError:
            size_kb = 0.0
            modified = 0.0

        items.append(
            {
                "name": entry.name,
                "folder": folder_key,
                "relative_path": entry.name,
                "size_kb": size_kb,
                "_mtime": modified,
            }
        )

    # Show the most recently modified files first
    items.sort(key=lambda item: item["_mtime"], reverse=True)
    clean_items = [
        {k: v for k, v in item.items() if k != "_mtime"}
        for item in items[: max(1, min(limit, 50))]
    ]

    return {
        "status": "success",
        "folder": folder_key,
        "count": len(clean_items),
        "files": clean_items,
    }


HOME_ROOT = Path.home().resolve()
WORKSPACE_ROOT = (PROJECT_ROOT / "workspace").resolve()

# Folders under the user's home that uploads may NEVER land in. AppData covers the
# Startup folder (auto-run on login), browser profiles, and app configs.
BLOCKED_HOME_DIRS = {"appdata", ".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".claude", ".config"}


def _is_blocked_destination(folder: Path) -> str | None:
    """Return a reason string if `folder` is not an allowed upload destination."""
    resolved = folder.resolve()
    if not resolved.is_relative_to(HOME_ROOT):
        return f"Uploads must stay inside your user folder ({HOME_ROOT})."
    rel_parts = resolved.relative_to(HOME_ROOT).parts
    for part in rel_parts:
        if part.lower() in BLOCKED_HOME_DIRS or part.startswith("."):
            return f"'{part}' is a protected system/secret folder."
    # Appu's own code and secrets are off-limits; only its workspace/ is writable
    project = PROJECT_ROOT.resolve()
    if resolved.is_relative_to(project) and not resolved.is_relative_to(WORKSPACE_ROOT):
        return "Appu's own code folder is protected (use workspace/ instead)."
    return None


def resolve_upload_dir(destination: str = "", create: bool = True) -> Path:
    """Turn a destination like 'Desktop/Projects', 'downloads', or 'C:/Users/HP/Music' into a safe folder.

    Empty -> workspace/uploads. Shortcut names (workspace, desktop, documents, downloads) are accepted.
    Relative paths are resolved against the user's home folder. Missing folders are created.
    """
    text = (destination or "").strip().strip('"')
    if not text:
        target = UPLOAD_DIR
    else:
        first, _, rest = text.replace("\\", "/").partition("/")
        if first.lower() in APPROVED_FOLDERS:
            target = APPROVED_FOLDERS[first.lower()] / rest
        else:
            candidate = Path(text).expanduser()
            target = candidate if candidate.is_absolute() else HOME_ROOT / candidate

    reason = _is_blocked_destination(target)
    if reason:
        raise PermissionError(f"Blocked: {reason}")
    if target.exists() and not target.is_dir():
        raise ValueError(f"'{target}' is a file, not a folder.")
    if create:
        target.mkdir(parents=True, exist_ok=True)
    return target.resolve()


def list_directories(path: str = "") -> dict:
    """List sub-folders of an allowed folder, for the phone's destination picker."""
    try:
        folder = resolve_upload_dir(path, create=False) if path else HOME_ROOT
    except (PermissionError, ValueError) as error:
        return {"status": "error", "message": str(error)}
    if not folder.exists():
        return {"status": "error", "message": "Folder not found."}

    children = []
    for entry in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
        try:
            if entry.is_dir() and _is_blocked_destination(entry) is None:
                children.append(entry.name)
        except OSError:
            continue
    parent = folder.parent if folder != HOME_ROOT and folder.parent.is_relative_to(HOME_ROOT) else None
    return {
        "status": "success",
        "path": str(folder),
        "relative": str(folder.relative_to(HOME_ROOT)) if folder != HOME_ROOT else "",
        "parent": str(parent.relative_to(HOME_ROOT)) if parent and parent != HOME_ROOT else ("" if parent else None),
        "folders": children[:200],
    }


def prepare_upload_path(original_filename: str, destination: str = "") -> Path:
    """Create a safe destination file path without overwriting existing files."""
    folder = resolve_upload_dir(destination)

    # Strip any folder paths sent by the client browser
    safe_name = Path(original_filename or "").name.strip()
    if not safe_name or safe_name.startswith(".") or safe_name.lower() in SKIP_FILES:
        raise ValueError("Invalid or hidden filename.")

    target = folder / safe_name
    if target.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target = folder / f"{target.stem}_{stamp}{target.suffix}"

    resolved_dest = target.resolve()
    if resolved_dest.parent != folder:
        raise PermissionError("Blocked: invalid upload destination.")
    return resolved_dest


# Independent self-test: verify listing, real file resolution, and security blocks
if __name__ == "__main__":
    print("--- TEST 1: List files in workspace ---")
    print(list_folder_files("workspace"))

    print("\n--- TEST 2: Security Block (escape workspace to .env) ---")
    try:
        resolve_approved_file("workspace", "../.env")
        print("FAIL: should have been blocked!")
    except PermissionError as err:
        print(f"PASS (Blocked as expected): {err}")

    print("\n--- TEST 3: Security Block (Documents/Appu/.env) ---")
    try:
        resolve_approved_file("documents", "Appu/.env")
        print("FAIL: should have been blocked!")
    except PermissionError as err:
        print(f"PASS (Blocked as expected): {err}")

    print("\n--- TEST 4: Resolve real workspace file (hello.txt) ---")
    print("PASS:", resolve_approved_file("workspace", "hello.txt"))