"""Run one unattended self-improvement attempt (see backend/core/self_improve.py).

Started by the "Appu Self-Improve" scheduled task (scripts/install_self_improve.ps1).
    python scripts/self_improve.py           # Respects the busy/interval/daily-cap checks
    python scripts/self_improve.py --force   # Run now regardless
"""
import json
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
LOG = PROJECT_ROOT / "logs" / "self_improve.log"


def main() -> int:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as log:
        sys.stdout = sys.stderr = log
        from dotenv import load_dotenv
        load_dotenv(PROJECT_ROOT / ".env")
        from backend.core import self_improve
        print(f"\n[{datetime.now():%Y-%m-%d %H:%M:%S}] self-improvement run", flush=True)
        try:
            result = self_improve.run_once(force="--force" in sys.argv)
        except Exception as error:  # Never leave the scheduled task with a crash and no trace
            import traceback
            traceback.print_exc()
            result = {"state": "error", "reason": str(error)}
        print(json.dumps({k: v for k, v in result.items() if k != "summary"}, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
