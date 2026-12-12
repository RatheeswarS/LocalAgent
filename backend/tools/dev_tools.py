import json
import re
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
HOME_ROOT = Path.home().resolve()
VENV_PYTHON = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
WORKTREE_DIR = PROJECT_ROOT.parent / f"{PROJECT_ROOT.name}-upgrade"
SERVICE_SCRIPT = PROJECT_ROOT / "scripts" / "appu_service.py"
PID_FILE = PROJECT_ROOT / "logs" / "appu.pid"

UPGRADE_TIMEOUT = 25 * 60
OPERATOR_TIMEOUT = 10 * 60
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Files that must never be committed by Appu, even if .gitignore misses them
SECRET_PATTERNS = re.compile(
    r"(^|/)(\.env(\..*)?|id_rsa.*|id_ed25519.*|.*\.pem|.*\.key|.*\.pfx|credentials.*\.json|.*secret.*|token.*\.json)$",
    re.I,
)

UPGRADE_GUIDE = """You are upgrading "Appu", a local personal AI assistant (Python FastAPI backend + single-file HTML frontend).
You are working in a git worktree on a dedicated branch. The user asked for this upgrade by voice/chat:

=== REQUEST ===
{request}
=== END REQUEST ===

Project conventions:
- Agents live in backend/agents/ (subclass BaseAgent: name, description, role, extra_rules). Register new agents in backend/main.py build_appu().
- Tools are plain functions returning {{"status": "success"|"error", ...}} dicts, registered per agent in backend/main.py build_registries().
  Mark dangerous tools with risky=True so the user must confirm them.
- Skills are Markdown playbooks in skills/ (# Skill: name / Summary: ... / Instructions:).
- Frontend is frontend/index.html (vanilla JS, no build step).

Rules:
1. Implement the request completely and minimally. Keep the existing security model (PIN, allowlists, confirmation gate).
2. Never read, print, or modify .env, memory/, database/, or any secrets.
3. Add or update tests in tests/ for new logic. Run the tests with exactly: {python} -m pytest -q
   All tests must pass before you finish.
4. Do NOT run git commands; the user's assistant commits for you.
5. New Python dependencies: avoid them. If truly required, add to requirements.txt and say so in your summary.
6. Finish with a short plain-English summary (max 8 lines): what changed, which files, anything the user must do.
"""

OPERATOR_GUIDE = """You are acting on the user's Windows laptop on behalf of their assistant "Appu". The user explicitly approved this task:

=== TASK ===
{task}
=== END TASK ===

Rules: do exactly the task, nothing more. Never delete or overwrite user files unless the task explicitly says so.
Never read or reveal passwords, .env files, or credentials. Prefer PowerShell for Windows operations.
Finish with a short plain-English report (max 8 lines) of what you did and the result."""


def _git(args: list[str], cwd: Path = PROJECT_ROOT, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=timeout, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL,
    )


def _claude_path() -> str | None:
    return shutil.which("claude")


def _run_claude(prompt: str, cwd: Path, allowed_tools: str, timeout: int) -> dict:
    """Run Claude Code headless with file-editing tools enabled. Prompt goes via stdin."""
    claude = _claude_path()
    if not claude:
        return {"ok": False, "text": "The 'claude' CLI was not found on PATH."}
    command = [
        claude, "-p", "--output-format", "json", "--no-session-persistence",
        "--permission-mode", "acceptEdits", "--allowedTools", allowed_tools,
    ]
    try:
        completed = subprocess.run(
            command, input=prompt, cwd=str(cwd), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, creationflags=NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "text": f"Claude Code timed out after {timeout // 60} minutes."}
    try:
        data = json.loads(completed.stdout)
        return {"ok": not data.get("is_error"), "text": str(data.get("result", "")).strip()}
    except json.JSONDecodeError:
        return {"ok": False, "text": (completed.stderr or completed.stdout or "No output from Claude Code.")[-1500:]}


def _resolve_repo(repo: str = "") -> Path:
    """Default to Appu's repo; otherwise any git repo inside the user's home folder."""
    if not (repo or "").strip():
        return PROJECT_ROOT
    candidate = Path(repo.strip().strip('"')).expanduser()
    if not candidate.is_absolute():
        candidate = HOME_ROOT / candidate
    candidate = candidate.resolve()
    if not candidate.is_relative_to(HOME_ROOT):
        raise PermissionError("Repositories must be inside your user folder.")
    if not (candidate / ".git").exists():
        raise FileNotFoundError(f"'{candidate}' is not a git repository.")
    return candidate


# ---------------- git tools ----------------

def git_status(repo: str = "") -> dict:
    """Show branch, changed files, and unpushed commits for a repo (default: Appu itself)."""
    try:
        path = _resolve_repo(repo)
    except (PermissionError, FileNotFoundError) as error:
        return {"status": "error", "message": str(error)}
    branch = _git(["rev-parse", "--abbrev-ref", "HEAD"], path).stdout.strip()
    changes = _git(["status", "--short"], path).stdout.strip().splitlines()
    ahead = _git(["rev-list", "--count", "@{u}..HEAD"], path)
    return {
        "status": "success",
        "repo": str(path),
        "branch": branch,
        "changed_files": changes[:50],
        "changed_count": len(changes),
        "unpushed_commits": int(ahead.stdout.strip()) if ahead.returncode == 0 and ahead.stdout.strip().isdigit() else None,
        "last_commit": _git(["log", "-1", "--format=%h %s (%cr)"], path).stdout.strip(),
    }


def git_commit(message: str, repo: str = "") -> dict:
    """Stage ALL changes and commit them with the given message (secret files are refused)."""
    clean_message = (message or "").strip()
    if not clean_message:
        return {"status": "error", "message": "A commit message is required."}
    try:
        path = _resolve_repo(repo)
    except (PermissionError, FileNotFoundError) as error:
        return {"status": "error", "message": str(error)}

    _git(["add", "-A"], path)
    staged = _git(["diff", "--cached", "--name-only"], path).stdout.strip().splitlines()
    if not staged:
        return {"status": "success", "message": "Nothing to commit; the working tree is clean."}
    secrets = [name for name in staged if SECRET_PATTERNS.search(name)]
    if secrets:
        _git(["reset", "-q"], path)
        return {"status": "error", "message": f"Refused: these look like secret files and were not committed: {secrets}. Add them to .gitignore."}

    result = _git(["commit", "-q", "-m", clean_message], path)
    if result.returncode != 0:
        return {"status": "error", "message": f"Commit failed: {(result.stderr or result.stdout)[-400:]}"}
    sha = _git(["log", "-1", "--format=%h"], path).stdout.strip()
    return {"status": "success", "message": f"Committed {len(staged)} file(s) as {sha}: {clean_message}", "files": staged[:30]}


def git_push(repo: str = "") -> dict:
    """Push the current branch to its remote."""
    try:
        path = _resolve_repo(repo)
    except (PermissionError, FileNotFoundError) as error:
        return {"status": "error", "message": str(error)}
    branch = _git(["rev-parse", "--abbrev-ref", "HEAD"], path).stdout.strip()
    result = _git(["push", "-u", "origin", branch], path, timeout=180)
    if result.returncode != 0:
        return {"status": "error", "message": f"Push failed: {(result.stderr or result.stdout)[-400:]}"}
    return {"status": "success", "message": f"Pushed branch '{branch}' to origin."}


# ---------------- operator ("do anything") ----------------

def run_laptop_task(task: str) -> dict:
    """Hand an open-ended laptop task to Claude Code with full tools. ALWAYS needs user confirmation."""
    clean = (task or "").strip()
    if not clean:
        return {"status": "error", "message": "Describe the task."}
    outcome = _run_claude(
        OPERATOR_GUIDE.format(task=clean),
        cwd=HOME_ROOT,
        allowed_tools="Read Edit Write Glob Grep Bash PowerShell WebFetch WebSearch",
        timeout=OPERATOR_TIMEOUT,
    )
    return {"status": "success" if outcome["ok"] else "error", "message": outcome["text"][:3000]}


# ---------------- self-upgrade ----------------

class SelfUpgrader:
    """Runs self-upgrades in an isolated git worktree, tests them, and applies only after confirmation."""

    def __init__(self, notify=None):
        self.notify = notify or (lambda title, message: None)
        self.job: dict | None = None
        self._lock = threading.Lock()

    def _main_is_clean(self) -> bool:
        return not _git(["status", "--porcelain", "--untracked-files=no"]).stdout.strip()

    def start_self_upgrade(self, request: str) -> dict:
        """Begin upgrading Appu's own code for a request. Runs in the background; you'll be notified."""
        clean = (request or "").strip()
        if len(clean) < 8:
            return {"status": "error", "message": "Describe the upgrade in a bit more detail."}
        with self._lock:
            if self.job and self.job["state"] in {"running", "ready"}:
                return {"status": "error", "message": f"Upgrade #{self.job['id']} is already {self.job['state']}. Apply or discard it first."}
            if not self._main_is_clean():
                return {"status": "error", "message": "Appu's repo has uncommitted changes. Commit them first (say 'commit the project')."}
            if WORKTREE_DIR.exists():
                _git(["worktree", "remove", "--force", str(WORKTREE_DIR)])
                shutil.rmtree(WORKTREE_DIR, ignore_errors=True)

            job_id = datetime.now().strftime("%Y%m%d-%H%M%S")
            branch = f"appu/upgrade-{job_id}"
            added = _git(["worktree", "add", "-q", "-b", branch, str(WORKTREE_DIR), "HEAD"])
            if added.returncode != 0:
                return {"status": "error", "message": f"Could not create upgrade workspace: {added.stderr[-300:]}"}
            self.job = {
                "id": job_id, "branch": branch, "request": clean, "state": "running",
                "base": _git(["rev-parse", "HEAD"]).stdout.strip(), "summary": "", "diffstat": "",
            }
        threading.Thread(target=self._work, name="appu-upgrade", daemon=True).start()
        return {"status": "success", "message": f"Upgrade #{job_id} started. I'll notify you when it's built and tested (usually 3-15 minutes)."}

    def _work(self) -> None:
        job = self.job
        python = str(VENV_PYTHON).replace("\\", "/")
        outcome = _run_claude(
            UPGRADE_GUIDE.format(request=job["request"], python=python),
            cwd=WORKTREE_DIR,
            allowed_tools=f"Read Edit Write Glob Grep Bash({python} -m pytest:*)",
            timeout=UPGRADE_TIMEOUT,
        )
        job["summary"] = outcome["text"][:2500]
        if not outcome["ok"]:
            job["state"] = "failed"
            self.notify("Upgrade failed", f"Upgrade #{job['id']} could not be built: {job['summary'][:300]}")
            return

        tests = subprocess.run(
            [str(VENV_PYTHON), "-m", "pytest", "-q"], cwd=str(WORKTREE_DIR), capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=600, creationflags=NO_WINDOW,
        )
        job["tests"] = (tests.stdout.strip().splitlines() or ["(no output)"])[-1]
        if tests.returncode != 0:
            job["state"] = "failed"
            self.notify("Upgrade failed tests", f"Upgrade #{job['id']}: {job['tests']}. Nothing was changed.")
            return

        _git(["add", "-A"], WORKTREE_DIR)
        staged = _git(["diff", "--cached", "--name-only"], WORKTREE_DIR).stdout.split()
        if not staged:
            job["state"] = "failed"
            self.notify("Upgrade made no changes", f"Upgrade #{job['id']}: {job['summary'][:300]}")
            return
        if any(SECRET_PATTERNS.search(name) for name in staged):
            job["state"] = "failed"
            self.notify("Upgrade blocked", "The upgrade tried to add secret-looking files. Discarded for safety.")
            return
        _git(["commit", "-q", "-m", f"Appu self-upgrade: {job['request'][:60]}\n\n{job['summary'][:1500]}"], WORKTREE_DIR)
        job["diffstat"] = _git(["diff", "--stat", f"{job['base']}..HEAD"], WORKTREE_DIR).stdout.strip()[-1500:]
        job["state"] = "ready"
        self.notify(
            "Upgrade ready",
            f"Upgrade #{job['id']} passed tests ({job['tests']}). {job['summary'][:250]} Say 'apply the upgrade' to install it.",
        )

    def upgrade_status(self) -> dict:
        """Show the current/last self-upgrade job: state, summary, files changed, test result."""
        if not self.job:
            return {"status": "success", "message": "No upgrade has been started."}
        return {"status": "success", **{k: v for k, v in self.job.items() if k != "base"}}

    def apply_upgrade(self) -> dict:
        """Merge the tested upgrade into Appu and restart (auto-rollback if it fails to boot)."""
        job = self.job
        if not job or job["state"] != "ready":
            return {"status": "error", "message": "There is no tested upgrade ready to apply."}
        if not self._main_is_clean():
            return {"status": "error", "message": "Appu's repo has uncommitted changes; commit them first."}
        previous = _git(["rev-parse", "HEAD"]).stdout.strip()
        merged = _git(["merge", "--ff-only", "-q", job["branch"]])
        if merged.returncode != 0:
            return {"status": "error", "message": f"Could not merge the upgrade (main moved on?): {merged.stderr[-300:]}"}
        self._cleanup(delete_branch=True)
        job["state"] = "applied"

        if not PID_FILE.exists():
            return {"status": "success", "message": "Upgrade merged. Appu wasn't started by the background service, so please restart it manually to load the new code."}
        subprocess.Popen(
            [str(VENV_PYTHON), str(SERVICE_SCRIPT), "restart", "--rollback-to", previous],
            cwd=str(PROJECT_ROOT), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=NO_WINDOW | getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            close_fds=True,
        )
        return {"status": "success", "message": "Upgrade merged. Restarting in a few seconds; I'll roll back automatically if anything fails."}

    def discard_upgrade(self) -> dict:
        """Throw away the current upgrade attempt."""
        if not self.job or self.job["state"] not in {"ready", "failed", "running"}:
            return {"status": "error", "message": "There is no upgrade to discard."}
        if self.job["state"] == "running":
            return {"status": "error", "message": "The upgrade is still being built; wait for it to finish, then discard."}
        self._cleanup(delete_branch=True)
        self.job["state"] = "discarded"
        return {"status": "success", "message": "Upgrade discarded. Nothing was changed."}

    def _cleanup(self, delete_branch: bool) -> None:
        _git(["worktree", "remove", "--force", str(WORKTREE_DIR)])
        shutil.rmtree(WORKTREE_DIR, ignore_errors=True)
        _git(["worktree", "prune"])
        if delete_branch and self.job:
            _git(["branch", "-D", self.job["branch"]])


if __name__ == "__main__":
    print(git_status())
    sys.exit(0)
