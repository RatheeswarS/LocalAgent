import json
import re
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

from backend.core.claude_bin import find_claude, wait_for_claude

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
HOME_ROOT = Path.home().resolve()
VENV_PYTHON = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
WORKTREE_DIR = PROJECT_ROOT.parent / f"{PROJECT_ROOT.name}-upgrade"
SERVICE_SCRIPT = PROJECT_ROOT / "scripts" / "appu_service.py"
PID_FILE = PROJECT_ROOT / "logs" / "appu.pid"
JOB_FILE = PROJECT_ROOT / "database" / "upgrade_job.json"
UPGRADE_BRANCH_PREFIX = "appu/upgrade-"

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
    return find_claude() or wait_for_claude()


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
    """Runs self-upgrades in an isolated git worktree, tests them, and merges them into Appu.

    The job is saved to database/upgrade_job.json, so "install the upgrade" still works after a restart and
    no upgrade branch is ever forgotten. Branches left over from older runs can be merged with
    merge_pending_upgrades().
    """

    def __init__(self, notify=None, job_file: Path | None = None):
        self.notify = notify or (lambda title, message: None)
        self.job_file = job_file or JOB_FILE
        self._lock = threading.Lock()
        self.job: dict | None = self._load_job()

    # ---------- persistence ----------
    def _load_job(self) -> dict | None:
        try:
            job = json.loads(self.job_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if job.get("state") == "running":  # Appu stopped while building: that attempt is gone
            job["state"] = "failed"
            job["summary"] = "Interrupted by a restart before it finished."
        return job

    def _save(self) -> None:
        try:
            self.job_file.parent.mkdir(parents=True, exist_ok=True)
            self.job_file.write_text(json.dumps(self.job, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _set_state(self, state: str, **fields) -> None:
        self.job.update(state=state, **fields)
        self._save()

    def _main_is_clean(self) -> bool:
        return not _git(["status", "--porcelain", "--untracked-files=no"]).stdout.strip()

    # ---------- start / build ----------
    def start_self_upgrade(self, request: str) -> dict:
        """Begin upgrading Appu's own code for a request (e.g. 'add a tool that closes Chrome tabs').

        Runs in the background in an isolated branch; you'll be told when it's built and tested.
        """
        clean = (request or "").strip()
        if len(clean) < 8:
            return {"status": "error", "message": "Tell me a bit more about what the upgrade should do."}
        with self._lock:
            if self.job and self.job["state"] == "running":
                return {"status": "error", "message": f"I'm still building the last upgrade ({self.job['request'][:60]}). Give me a few minutes."}
            if self.job and self.job["state"] == "ready":
                return {"status": "error", "message": "There's a finished upgrade waiting. Say 'install the upgrade' or 'discard the upgrade' first."}
            self._remove_worktree()

            job_id = datetime.now().strftime("%Y%m%d-%H%M%S")
            branch = f"{UPGRADE_BRANCH_PREFIX}{job_id}"
            added = _git(["worktree", "add", "-q", "-b", branch, str(WORKTREE_DIR), "HEAD"])
            if added.returncode != 0:
                return {"status": "error", "message": f"Could not create upgrade workspace: {added.stderr[-300:]}"}
            self.job = {
                "id": job_id, "branch": branch, "request": clean, "state": "running",
                "base": _git(["rev-parse", "HEAD"]).stdout.strip(), "summary": "", "diffstat": "",
                "started": datetime.now().isoformat(timespec="seconds"),
            }
            self._save()
        threading.Thread(target=self._work, name="appu-upgrade", daemon=True).start()
        return {"status": "success", "message": "On it. I'm building that upgrade in the background and will tell you when it's ready, usually in 3 to 15 minutes."}

    def _work(self) -> None:
        job = self.job
        python = str(VENV_PYTHON).replace("\\", "/")
        outcome = _run_claude(
            UPGRADE_GUIDE.format(request=job["request"], python=python),
            cwd=WORKTREE_DIR,
            allowed_tools=f"Read Edit Write Glob Grep Bash({python} -m pytest:*)",
            timeout=UPGRADE_TIMEOUT,
        )
        summary = outcome["text"][:2500]
        if not outcome["ok"]:
            self._set_state("failed", summary=summary)
            self.notify("Upgrade failed", f"I couldn't build the upgrade: {summary[:200]}")
            return

        tests = self._run_tests(WORKTREE_DIR)
        if not tests["ok"]:
            self._set_state("failed", summary=summary, tests=tests["line"])
            self.notify("Upgrade failed tests", f"The upgrade didn't pass the tests ({tests['line']}), so I left Appu unchanged.")
            return

        _git(["add", "-A"], WORKTREE_DIR)
        staged = _git(["diff", "--cached", "--name-only"], WORKTREE_DIR).stdout.split()
        if not staged:
            self._set_state("failed", summary=summary)
            self.notify("Upgrade made no changes", f"The upgrade didn't change anything: {summary[:200]}")
            return
        if any(SECRET_PATTERNS.search(name) for name in staged):
            self._set_state("failed", summary=summary)
            self.notify("Upgrade blocked", "The upgrade tried to add secret-looking files, so I threw it away.")
            return
        _git(["commit", "-q", "-m", f"Appu self-upgrade: {job['request'][:60]}\n\n{summary[:1500]}"], WORKTREE_DIR)
        diffstat = _git(["diff", "--stat", f"{job['base']}..HEAD"], WORKTREE_DIR).stdout.strip()[-1500:]
        self._set_state("ready", summary=summary, tests=tests["line"], diffstat=diffstat)
        first_line = next((line.strip(" -*") for line in summary.splitlines() if line.strip()), "Done.")
        self.notify("Upgrade ready", f"Your upgrade is built and tested. {first_line[:160]} Say 'install the upgrade' to use it.")

    @staticmethod
    def _run_tests(folder: Path) -> dict:
        tests = subprocess.run(
            [str(VENV_PYTHON), "-m", "pytest", "-q"], cwd=str(folder), capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=600, creationflags=NO_WINDOW,
        )
        return {"ok": tests.returncode == 0, "line": (tests.stdout.strip().splitlines() or ["(no output)"])[-1]}

    # ---------- status ----------
    def upgrade_status(self) -> dict:
        """Current/last self-upgrade (state, summary, files changed, tests) plus any leftover upgrade branches."""
        pending = self.pending_branches()
        if not self.job:
            message = "No upgrade has been started."
        else:
            message = {
                "running": f"Still building: {self.job['request'][:80]}.",
                "ready": "An upgrade is built and tested. Say 'install the upgrade' to use it.",
                "failed": f"The last upgrade didn't work out: {self.job.get('summary', '')[:150]}",
                "applied": "The last upgrade is installed.",
                "discarded": "The last upgrade was discarded.",
            }.get(self.job["state"], self.job["state"])
        if pending:
            message += f" {len(pending)} older upgrade branch{'es' if len(pending) != 1 else ''} can be merged: say 'merge your upgrades'."
        job = {k: v for k, v in (self.job or {}).items() if k != "base"}
        return {"status": "success", "message": message, **job, "pending_branches": pending}

    def pending_branches(self) -> list[str]:
        """appu/upgrade-* branches with commits that aren't in main yet (oldest first)."""
        listed = _git(["for-each-ref", "--sort=committerdate", "--format=%(refname:short)", f"refs/heads/{UPGRADE_BRANCH_PREFIX}*"])
        pending = []
        for branch in listed.stdout.split():
            if self.job and self.job.get("state") == "running" and branch == self.job.get("branch"):
                continue
            ahead = _git(["rev-list", "--count", f"HEAD..{branch}"]).stdout.strip()
            if ahead and ahead != "0":
                pending.append(branch)
        return pending

    # ---------- merge ----------
    def _integrate(self, branch: str) -> dict:
        """Bring one upgrade branch into main: fast-forward, or rebase onto main + re-test first."""
        if _git(["merge", "--ff-only", "-q", branch]).returncode == 0:
            return {"ok": True}
        self._remove_worktree()
        if _git(["worktree", "add", "-q", str(WORKTREE_DIR), branch]).returncode != 0:
            return {"ok": False, "reason": "couldn't check out the branch"}
        rebased = _git(["rebase", "-q", "main"], WORKTREE_DIR, timeout=120)
        if rebased.returncode != 0:
            _git(["rebase", "--abort"], WORKTREE_DIR)
            self._remove_worktree()
            return {"ok": False, "reason": "it conflicts with newer changes"}
        tests = self._run_tests(WORKTREE_DIR)
        self._remove_worktree()
        if not tests["ok"]:
            return {"ok": False, "reason": f"tests failed after catching up with main ({tests['line']})"}
        if _git(["merge", "--ff-only", "-q", branch]).returncode != 0:
            return {"ok": False, "reason": "main has uncommitted changes in the same files; commit them first"}
        return {"ok": True}

    def apply_upgrade(self) -> dict:
        """Install the finished upgrade into Appu and restart (auto-rollback if it fails to boot)."""
        job = self.job
        if not job or job["state"] != "ready":
            pending = self.pending_branches()
            if pending:
                return self.merge_pending_upgrades()
            return {"status": "error", "message": "There's no finished upgrade to install."}
        previous = _git(["rev-parse", "HEAD"]).stdout.strip()
        self._remove_worktree()
        result = self._integrate(job["branch"])
        if not result["ok"]:
            return {"status": "error", "message": f"I couldn't install the upgrade: {result['reason']}. Appu is unchanged."}
        _git(["branch", "-D", job["branch"]])
        self._set_state("applied")
        return self._restart(previous, "Upgrade installed.")

    def merge_pending_upgrades(self) -> dict:
        """Merge every leftover Appu upgrade branch into main (re-tested), delete them, and restart once."""
        branches = self.pending_branches()
        if self.job and self.job["state"] == "ready" and self.job["branch"] not in branches:
            branches.append(self.job["branch"])
        if not branches:
            self._delete_merged_branches()
            return {"status": "success", "merged": [], "message": "There are no upgrade branches waiting to be merged."}
        previous = _git(["rev-parse", "HEAD"]).stdout.strip()
        self._remove_worktree()
        merged, skipped = [], []
        for branch in branches:
            result = self._integrate(branch)
            if result["ok"]:
                merged.append(branch)
                _git(["branch", "-D", branch])
                if self.job and self.job.get("branch") == branch:
                    self._set_state("applied")
            else:
                skipped.append(f"{branch} ({result['reason']})")
        self._delete_merged_branches()
        note = f" Skipped {len(skipped)}: {'; '.join(skipped)}." if skipped else ""
        if not merged:
            return {"status": "error", "merged": [], "skipped": skipped, "message": f"Nothing could be merged.{note}"}
        restart = self._restart(previous, f"Merged {len(merged)} upgrade{'s' if len(merged) != 1 else ''}.{note}")
        return {**restart, "merged": merged, "skipped": skipped}

    def _delete_merged_branches(self) -> None:
        listed = _git(["branch", "--merged", "main", "--format=%(refname:short)"]).stdout.split()
        for branch in listed:
            if branch.startswith(UPGRADE_BRANCH_PREFIX):
                _git(["branch", "-d", branch])

    def _restart(self, previous: str, done: str) -> dict:
        if not PID_FILE.exists():
            return {"status": "success", "message": f"{done} Please restart Appu to load the new code."}
        subprocess.Popen(
            [str(VENV_PYTHON), str(SERVICE_SCRIPT), "restart", "--rollback-to", previous],
            cwd=str(PROJECT_ROOT), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=NO_WINDOW | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            close_fds=True,
        )
        return {"status": "success", "message": f"{done} Restarting in a few seconds; I'll roll back automatically if anything breaks."}

    def discard_upgrade(self) -> dict:
        """Throw away the current upgrade attempt."""
        if not self.job or self.job["state"] not in {"ready", "failed"}:
            if self.job and self.job["state"] == "running":
                return {"status": "error", "message": "It's still being built; I'll let you know when it's done, then you can discard it."}
            return {"status": "error", "message": "There's no upgrade to discard."}
        self._remove_worktree()
        _git(["branch", "-D", self.job["branch"]])
        self._set_state("discarded")
        return {"status": "success", "message": "Upgrade discarded. Nothing was changed."}

    @staticmethod
    def _remove_worktree() -> None:
        if WORKTREE_DIR.exists():
            _git(["worktree", "remove", "--force", str(WORKTREE_DIR)])
            shutil.rmtree(WORKTREE_DIR, ignore_errors=True)
        _git(["worktree", "prune"])


if __name__ == "__main__":
    print(git_status())
    sys.exit(0)
