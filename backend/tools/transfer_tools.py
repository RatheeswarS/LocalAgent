from datetime import datetime
from pathlib import Path
from backend.tools.search_tools import (
    APPROVED_FOLDERS,
    PROJECT_ROOT,
    SKIP_DIRS,
    SKIP_FILES,
)

UPLOAD_DIR = PROJECT_ROOT / "workspace" / "uploads"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB safety cap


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


def prepare_upload_path(original_filename: str) -> Path:
    """Create a safe destination inside workspace/uploads/ without overwriting existing files."""
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

    # Strip any folder paths sent by the client browser
    safe_name = Path(original_filename or "").name.strip()
    if not safe_name or safe_name.startswith(".") or safe_name.lower() in SKIP_FILES:
        raise ValueError("Invalid or hidden filename.")

    destination = UPLOAD_DIR / safe_name
    if destination.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        destination = UPLOAD_DIR / f"{destination.stem}_{stamp}{destination.suffix}"

    resolved_dest = destination.resolve()
    if not resolved_dest.is_relative_to(UPLOAD_DIR.resolve()):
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