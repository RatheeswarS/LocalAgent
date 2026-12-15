import threading
import time

import psutil

from backend.core.notifications import NotificationHub
from backend.core.persona import assistant_name, user_title
from backend.tools.scheduler_tools import ReminderStore


class ProactiveMonitor:
    """Background watcher that fires reminders and warns about laptop health without being asked."""

    def __init__(self, hub: NotificationHub, reminders: ReminderStore,
                 reminder_interval: float = 15, health_interval: float = 60, run_command=None):
        """run_command(text) -> report: runs a scheduled command through the Manager (set by the server)."""
        self.run_command = run_command
        self.hub = hub
        self.reminders = reminders
        self.reminder_interval = reminder_interval
        self.health_interval = health_interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._flags: dict[str, bool] = {}
        self._cpu_high_streak = 0
        self._last_disk_alert = 0.0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="appu-monitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        last_health = 0.0
        while not self._stop.is_set():
            try:
                self.check_reminders()
                if time.time() - last_health >= self.health_interval:
                    last_health = time.time()
                    self.check_health()
            except Exception as error:  # The watcher must never die silently
                print(f"[Monitor] error: {error}")
            self._stop.wait(self.reminder_interval)

    def check_reminders(self) -> None:
        for reminder in self.reminders.pop_due():
            if reminder.get("command") and self.run_command:
                threading.Thread(target=self._run_scheduled, args=(reminder["command"],), name="appu-scheduled",
                                 daemon=True).start()
            else:
                self.hub.push(f"Reminder, {user_title()}", reminder["message"], level="reminder")

    def _run_scheduled(self, command: str) -> None:
        """A scheduled command: run it like a spoken one. Say nothing if it simply worked, report problems."""
        print(f"[Monitor] running scheduled command: {command}")
        try:
            report = self.run_command(command)
        except Exception as error:
            report = {"status": "error", "final_answer": str(error)}
        ok = report.get("status") in {"success", "needs_confirmation"}
        if report.get("quiet") and ok:
            self.hub.push("Scheduled", f"Done: {command}", level="info", speak=False)
        else:
            self.hub.push("Scheduled" if ok else "Scheduled command failed",
                          f"{command}: {report.get('final_answer') or 'Done.'}", level="info" if ok else "warning",
                          speak=not ok)

    def _once(self, key: str, condition: bool, reset: bool) -> bool:
        """True the first time `condition` holds; re-arms only after `reset` holds."""
        if condition and not self._flags.get(key):
            self._flags[key] = True
            return True
        if reset:
            self._flags[key] = False
        return False

    def check_health(self, stats: dict | None = None) -> None:
        stats = stats or self.read_stats()
        battery, plugged = stats.get("battery"), stats.get("plugged")
        name = assistant_name()

        if battery is not None:
            discharging = not plugged
            if self._once("battery_critical", discharging and battery <= 10, plugged or battery > 15):
                self.hub.push(f"{name}: battery critical", f"Battery at {battery}%, {user_title()}. Please plug in now.", level="warning")
            elif self._once("battery_low", discharging and battery <= 20, plugged or battery > 25):
                self.hub.push(f"{name}: battery low", f"Battery is down to {battery}%. I'd suggest finding a charger.", level="warning")
            if self._once("battery_full", plugged and battery >= 100, not plugged or battery < 95):
                self.hub.push(f"{name}: fully charged", "Battery is at 100%. You may unplug to preserve battery health.", level="info")

        cpu = stats.get("cpu", 0)
        self._cpu_high_streak = self._cpu_high_streak + 1 if cpu >= 90 else 0
        if self._once("cpu_high", self._cpu_high_streak >= 3, cpu < 70):
            self.hub.push(f"{name}: CPU running hot", f"CPU has been above 90% for a few minutes ({cpu:.0f}%).", level="warning")

        ram = stats.get("ram", 0)
        if self._once("ram_high", ram >= 92, ram < 85):
            self.hub.push(f"{name}: memory pressure", f"RAM usage is at {ram:.0f}%. Closing a few apps may help.", level="warning")

        disk_free = stats.get("disk_free_gb")
        if disk_free is not None and disk_free < 10 and time.time() - self._last_disk_alert > 6 * 3600:
            self._last_disk_alert = time.time()
            self.hub.push(f"{name}: low disk space", f"Only {disk_free:.1f} GB free on C:.", level="warning")

    @staticmethod
    def read_stats() -> dict:
        battery = psutil.sensors_battery()
        try:
            disk_free = psutil.disk_usage("C:\\").free / (1024**3)
        except OSError:
            disk_free = None
        return {
            "battery": round(battery.percent) if battery else None,
            "plugged": bool(battery.power_plugged) if battery else None,
            "cpu": psutil.cpu_percent(interval=0.5),
            "ram": psutil.virtual_memory().percent,
            "disk_free_gb": disk_free,
        }
