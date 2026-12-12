import os
import subprocess


def run_powershell(script: str, env_vars: dict | None = None, timeout: int = 15) -> dict:
    """Run a fixed PowerShell script. Dynamic values go through env vars, never the script text."""
    env = dict(os.environ)
    env.update({key: str(value) for key, value in (env_vars or {}).items()})
    prelude = "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; $ErrorActionPreference = 'Stop';\n"
    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", prelude + script],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "output": "", "error": f"PowerShell timed out after {timeout}s."}
    except OSError as error:
        return {"ok": False, "output": "", "error": str(error)}

    return {
        "ok": completed.returncode == 0,
        "output": completed.stdout.strip(),
        "error": completed.stderr.strip(),
    }
