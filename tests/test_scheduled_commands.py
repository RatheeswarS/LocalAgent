"""Scheduled commands run through the Manager at their time; IPv4 is tried before broken IPv6."""
import socket
import time
from datetime import datetime, timedelta

from backend.core import netfix
from backend.core.monitor import ProactiveMonitor
from backend.core.notifications import NotificationHub
from backend.tools.scheduler_tools import ReminderStore


def test_scheduled_command_runs_at_its_time_and_repeats(tmp_path):
    store = ReminderStore(tmp_path / "r.json")
    result = store.schedule_command("open YouTube in Chrome", at="07:00", repeat="daily")
    assert result["status"] == "success" and result["message"].startswith("Scheduled command")
    assert result["reminder"]["command"] == "open YouTube in Chrome"
    ran = []
    hub = NotificationHub(desktop_toasts=False)
    monitor = ProactiveMonitor(hub, store, run_command=lambda c: ran.append(c) or {"status": "success", "quiet": True})
    due = datetime.fromisoformat(result["reminder"]["due"])
    fired = store.pop_due(due + timedelta(seconds=1))
    assert [f["command"] for f in fired] == ["open YouTube in Chrome"]
    assert store.list_reminders()["count"] == 1  # Daily: rescheduled, not dropped
    monitor._run_scheduled("open YouTube in Chrome")
    assert ran == ["open YouTube in Chrome"]


def test_monitor_starts_due_commands(tmp_path):
    store = ReminderStore(tmp_path / "r.json")
    store.schedule_command("open spotify", in_minutes=0.01)
    ran = []
    monitor = ProactiveMonitor(NotificationHub(desktop_toasts=False), store, run_command=lambda c: ran.append(c) or {"status": "success"})
    time.sleep(1)
    monitor.check_reminders()
    for _ in range(50):
        if ran:
            break
        time.sleep(0.02)
    assert ran == ["open spotify"]


def test_failed_scheduled_command_is_reported(tmp_path):
    hub = NotificationHub(desktop_toasts=False)
    monitor = ProactiveMonitor(hub, ReminderStore(tmp_path / "r.json"),
                               run_command=lambda c: {"status": "error", "final_answer": "Spotify isn't installed."})
    monitor._run_scheduled("open spotify")
    item = hub.since(0)[-1]
    assert item["level"] == "warning" and "isn't installed" in item["message"]


def test_ipv4_first(monkeypatch):
    v6 = (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 993, 0, 0))
    v4 = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 993))
    monkeypatch.setattr(netfix, "_original", lambda *a, **k: [v6, v4])
    assert netfix._ipv4_first("imap.gmail.com", 993) == [v4, v6]
