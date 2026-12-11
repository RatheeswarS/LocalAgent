import json
from pathlib import Path

# Locate Appu's allowed workspace folder automatically
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
WORKSPACE_DIR = (PROJECT_ROOT / "workspace").resolve()


def resolve_safe_path(user_path: str) -> Path:
    """
    Convert a requested path into a full path inside Appu's workspace.
    Blocks any attempt to escape outside the workspace folder.
    """
    target_path = (WORKSPACE_DIR / user_path).resolve()

    if not target_path.is_relative_to(WORKSPACE_DIR):
        raise PermissionError(
            f"Access denied: '{user_path}' is outside Appu's workspace."
        )

    return target_path


def write_file(file_path: str, content: str, overwrite: bool = False) -> dict:
    """Create a text file inside Appu's workspace."""
    try:
        safe_path = resolve_safe_path(file_path)

        # Security rule: never overwrite an existing file unless explicitly allowed
        if safe_path.exists() and not overwrite:
            return {
                "status": "error",
                "message": f"File '{file_path}' already exists. Overwriting requires explicit approval.",
            }

        # Create parent subfolders if needed (e.g., 'notes/day1.txt')
        safe_path.parent.mkdir(parents=True, exist_ok=True)
        safe_path.write_text(content, encoding="utf-8")

        return {
            "status": "success",
            "message": f"Created file '{file_path}'.",
            "path": str(safe_path),
        }
    except Exception as error:
        return {"status": "error", "message": str(error)}


def read_file(file_path: str) -> dict:
    """Read a text file from Appu's workspace."""
    try:
        safe_path = resolve_safe_path(file_path)

        if not safe_path.exists():
            return {"status": "error", "message": f"File '{file_path}' not found."}
        if not safe_path.is_file():
            return {"status": "error", "message": f"'{file_path}' is a folder, not a file."}

        content = safe_path.read_text(encoding="utf-8")
        return {
            "status": "success",
            "path": file_path,
            "content": content,
        }
    except Exception as error:
        return {"status": "error", "message": str(error)}


def list_files(folder_path: str = "") -> dict:
    """List files and subfolders inside a workspace directory."""
    try:
        safe_path = resolve_safe_path(folder_path)

        if not safe_path.exists() or not safe_path.is_dir():
            return {"status": "error", "message": f"Folder '{folder_path}' not found."}

        items = []
        for entry in sorted(safe_path.iterdir()):
            items.append({
                "name": entry.name,
                "type": "folder" if entry.is_dir() else "file",
            })

        return {
            "status": "success",
            "folder": folder_path or "workspace (root)",
            "items": items,
        }
    except Exception as error:
        return {"status": "error", "message": str(error)}


# Independent test suite for our first three tools
if __name__ == "__main__":
    print("--- TEST 1: Create a file ---")
    print(json.dumps(write_file("hello.txt", "Hello from Appu!"), indent=2))

    print("\n--- TEST 2: Read that file ---")
    print(json.dumps(read_file("hello.txt"), indent=2))

    print("\n--- TEST 3: List workspace contents ---")
    print(json.dumps(list_files(), indent=2))

    print("\n--- TEST 4: Try overwriting without approval (should block) ---")
    print(json.dumps(write_file("hello.txt", "Sneaky overwrite"), indent=2))

    print("\n--- TEST 5: Try reading outside workspace (should block) ---")
    print(json.dumps(read_file("../.env"), indent=2))