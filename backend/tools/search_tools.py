import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
HOME_DIR = Path.home()

# Detect Desktop whether it lives locally or inside OneDrive
DESKTOP_DIR = (
    HOME_DIR / "Desktop"
    if (HOME_DIR / "Desktop").exists()
    else HOME_DIR / "OneDrive" / "Desktop"
)

# Security allowlist: Appu can ONLY search inside these four folders
APPROVED_FOLDERS = {
    "workspace": PROJECT_ROOT / "workspace",
    "desktop": DESKTOP_DIR,
    "documents": HOME_DIR / "Documents",
    "downloads": HOME_DIR / "Downloads",
}

# Skip noisy code/app-internal folders and private memory/secret folders
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".vscode",
    "memory",
    "resources",
    "help",
    "plugins",
    "extensions",
    "site-packages",
}
SKIP_FILES = {".env"}
SKIP_EXTENSIONS = {".woff", ".woff2", ".wasm", ".map", ".pyc", ".dll", ".tcl"}


def list_approved_folders() -> dict:
    """Return the approved laptop folders Appu is allowed to search."""
    available = {
        name: str(path)
        for name, path in APPROVED_FOLDERS.items()
        if path.exists() and path.is_dir()
    }
    return {"status": "success", "approved_folders": available}


def search_laptop_files(
    query: str,
    folder: str = "all",
    max_results: int = 15,
    max_depth: int = 3,
) -> dict:
    """Safely search approved laptop folders by filename (read-only, shallow-first)."""
    clean_query = query.strip().lower()
    if not clean_query:
        return {"status": "error", "message": "Please provide a search keyword or file extension."}

    folder_key = (folder or "all").strip().lower()
    if folder_key == "all":
        targets = list(APPROVED_FOLDERS.items())
    elif folder_key in APPROVED_FOLDERS:
        targets = [(folder_key, APPROVED_FOLDERS[folder_key])]
    else:
        return {
            "status": "error",
            "message": f"Blocked: '{folder}' is not an approved folder.",
            "approved_folders": list(APPROVED_FOLDERS.keys()),
        }

    limit = max(1, min(int(max_results), 30))
    matches: list[dict] = []
    seen_paths: set[Path] = set()
    scanned_count = 0
    max_scanned = 15000

    for label, root_path in targets:
        if not root_path.exists() or not root_path.is_dir():
            continue

        resolved_root = root_path.resolve()

        for current_root, dirs, files in os.walk(resolved_root):
            rel_parts = Path(current_root).relative_to(resolved_root).parts

            # Stop diving deeper than max_depth and skip noisy app/system subfolders
            if len(rel_parts) >= max_depth:
                dirs[:] = []
            else:
                dirs[:] = [
                    d for d in dirs
                    if d.lower() not in SKIP_DIRS and not d.startswith(".")
                ]

            for filename in files:
                scanned_count += 1
                if scanned_count > max_scanned:
                    break

                lower_name = filename.lower()
                if filename in SKIP_FILES or lower_name.startswith(".env."):
                    continue
                if Path(lower_name).suffix in SKIP_EXTENSIONS:
                    continue

                if clean_query in lower_name:
                    full_path = (Path(current_root) / filename).resolve()
                    if full_path in seen_paths:
                        continue
                    seen_paths.add(full_path)

                    try:
                        size_kb = round(full_path.stat().st_size / 1024, 1)
                    except OSError:
                        size_kb = 0.0

                    relative_path = str(full_path.relative_to(resolved_root))
                    matches.append(
                        {
                            "name": filename,
                            "folder": label,
                            "relative_path": relative_path,
                            "size_kb": size_kb,
                            "_depth": len(Path(relative_path).parts),
                        }
                    )

            if scanned_count > max_scanned:
                break

    # Put top-level files first so real documents beat deep nested folders
    matches.sort(key=lambda item: (item["_depth"], item["name"].lower()))
    truncated = len(matches) > limit
    clean_matches = [
        {k: v for k, v in item.items() if k != "_depth"}
        for item in matches[:limit]
    ]

    return {
        "status": "success",
        "query": query,
        "folder": folder_key,
        "count": len(clean_matches),
        "truncated": truncated,
        "matches": clean_matches,
    }


if __name__ == "__main__":
    print("--- TEST 1: Approved Folders ---")
    print(list_approved_folders())

    print("\n--- TEST 2: Search for 'CD' across all folders ---")
    print(search_laptop_files("CD", folder="all"))