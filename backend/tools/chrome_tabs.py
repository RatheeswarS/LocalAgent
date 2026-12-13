"""Read and focus tabs in the user's OWN Chrome via Windows UI Automation (no flags, no extension, no relaunch).

Why this approach: the existing tab tools only read window titles (EnumWindows), which shows one tab per window.
Chrome exposes its tab strip to accessibility tools, so UI Automation can list every tab, tell which one is
selected, read the active tab's address bar, and select a tab with SelectionItemPattern.Select - the same thing
a screen reader does. It works with the user's normal profile and needs no Chrome flags or relaunch.
Tradeoffs: only the ACTIVE tab's URL is visible per window (UIA has no URL for background tabs; that would need
CDP remote debugging or an extension), and calls take ~0.5-1.5 s because UIA runs in a short PowerShell process
using the .NET UIAutomationClient that ships with Windows (no extra Python dependency).

Safety: this module never opens or navigates tabs and never types into pages. The only actions are UIA Select on a
tab-strip item, pressing a tab's own Close button (close_chrome_tab / close_other_chrome_tabs), and raising the
Chrome window.
"""
import base64
import ctypes
import json
import os
import subprocess
from ctypes import wintypes

CHROME_PROCESSES = {"chrome.exe"}
UIA_TIMEOUT = 15
APPU_PROFILE_MARKER = "browser_profile"  # Appu's own automated Chrome (browser_tools.PROFILE_DIR) is not the user's

user32 = ctypes.windll.user32 if os.name == "nt" else None

# Walks the browser UI (skipping web page content) collecting tab-strip items and the address bar.
_UIA_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$A = [System.Windows.Automation.AutomationElement]
$CT = [System.Windows.Automation.ControlType]
$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
$req = ConvertFrom-Json $env:APPU_UIA_REQUEST

function Get-BrowserUi($el, $depth, $acc) {
  if ($depth -gt 30) { return }
  $child = $walker.GetFirstChild($el)
  while ($child -ne $null) {
    $ct = $child.Current.ControlType
    if ($ct -ne $CT::Document) {
      if ($ct -eq $CT::TabItem) { $acc.tabs.Add($child) | Out-Null }
      elseif ($ct -eq $CT::Edit -and $acc.edit -eq $null) { $acc.edit = $child }
      elseif ($ct -eq $CT::Edit -and $child.Current.ClassName -eq 'OmniboxViewViews') { $acc.edit = $child }
      Get-BrowserUi $child ($depth + 1) $acc
    }
    $child = $walker.GetNextSibling($child)
  }
}

function Get-Window($hwnd) {
  $win = $A::FromHandle([IntPtr][long]$hwnd)
  $acc = @{ tabs = New-Object System.Collections.ArrayList; edit = $null }
  Get-BrowserUi $win 0 $acc
  return $acc
}

function Test-Selected($tab) {
  $p = $null
  if ($tab.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$p)) { return [bool]$p.Current.IsSelected }
  return $false
}

if ($req.mode -eq 'list') {
  $out = New-Object System.Collections.ArrayList
  foreach ($h in $req.hwnds) {
    try {
      $acc = Get-Window $h
      $tabs = @(); $i = 0
      foreach ($t in $acc.tabs) { $tabs += @{ index = $i; title = $t.Current.Name; active = (Test-Selected $t) }; $i++ }
      $url = ''
      if ($acc.edit -ne $null) {
        $vp = $null
        if ($acc.edit.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) { $url = $vp.Current.Value }
      }
      $out.Add(@{ hwnd = $h; tabs = $tabs; url = $url }) | Out-Null
    } catch {
      $out.Add(@{ hwnd = $h; tabs = @(); url = ''; error = $_.Exception.Message }) | Out-Null
    }
  }
  ConvertTo-Json -InputObject @($out) -Depth 6 -Compress
} elseif ($req.mode -eq 'select') {
  $acc = Get-Window $req.hwnd
  $target = $null
  if ($req.index -lt $acc.tabs.Count -and $acc.tabs[$req.index].Current.Name -eq $req.title) { $target = $acc.tabs[$req.index] }
  else { foreach ($t in $acc.tabs) { if ($t.Current.Name -eq $req.title) { $target = $t; break } } }
  if ($target -eq $null) { ConvertTo-Json @{ ok = $false; error = 'Tab is no longer open.' } -Compress; exit }
  $p = $null
  if ($target.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$p)) { $p.Select() }
  elseif ($target.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$p)) { $p.Invoke() }
  else { ConvertTo-Json @{ ok = $false; error = 'Chrome did not expose a way to select that tab.' } -Compress; exit }
  ConvertTo-Json @{ ok = $true; title = $target.Current.Name } -Compress
} elseif ($req.mode -eq 'close') {
  # Press each target tab's own Close button (no focus change, no tab cycling). Re-read the strip each time.
  $closed = New-Object System.Collections.ArrayList
  $failed = New-Object System.Collections.ArrayList
  foreach ($want in $req.targets) {
    $acc = Get-Window $want.hwnd
    $target = $null
    if ($want.index -lt $acc.tabs.Count -and $acc.tabs[$want.index].Current.Name -eq $want.title) { $target = $acc.tabs[$want.index] }
    else { foreach ($t in $acc.tabs) { if ($t.Current.Name -eq $want.title) { $target = $t; break } } }
    if ($target -eq $null) { $failed.Add($want.title) | Out-Null; continue }
    $button = $null
    $c = $walker.GetFirstChild($target)
    while ($c -ne $null) {
      if ($c.Current.ControlType -eq $CT::Button) { $button = $c; break }
      $c = $walker.GetNextSibling($c)
    }
    $p = $null
    if ($button -ne $null -and $button.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$p)) {
      $p.Invoke(); $closed.Add($want.title) | Out-Null; Start-Sleep -Milliseconds 120
    } else { $failed.Add($want.title) | Out-Null }
  }
  ConvertTo-Json @{ ok = ($closed.Count -gt 0); closed = @($closed); failed = @($failed) } -Compress
}
"""


class ChromeAutomationError(RuntimeError):
    pass


# ---------------------------------------------------------------- automation layer (mocked in tests)

def _chrome_windows() -> list[tuple[int, str]]:
    """(hwnd, window title) for every visible, titled window of the user's Chrome, top-most first."""
    if not user32:
        return []
    import psutil

    from backend.tools.screen_tools import _window_pid

    names: dict[int, bool] = {}
    found: list[tuple[int, str]] = []

    def is_users_chrome(pid: int) -> bool:
        if pid not in names:
            try:
                proc = psutil.Process(pid)
                ok = proc.name().lower() in CHROME_PROCESSES
                if ok:
                    try:
                        ok = not any(APPU_PROFILE_MARKER in part for part in proc.cmdline())
                    except psutil.Error:
                        pass
                names[pid] = ok
            except psutil.Error:
                names[pid] = False
        return names[pid]

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        length = user32.GetWindowTextLengthW(hwnd)
        if user32.IsWindowVisible(hwnd) and length and is_users_chrome(_window_pid(hwnd)):
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            found.append((int(hwnd), buffer.value))
        return True

    user32.EnumWindows(visit, 0)
    return found


def _uia(request: dict):
    """Run the UI Automation script with a JSON request; return its parsed JSON output."""
    encoded = base64.b64encode(_UIA_SCRIPT.encode("utf-16-le")).decode("ascii")
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
            capture_output=True, text=True, timeout=UIA_TIMEOUT, encoding="utf-8", errors="replace",
            env={**os.environ, "APPU_UIA_REQUEST": json.dumps(request)},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ChromeAutomationError(f"UI Automation did not respond: {exc}") from exc
    output = done.stdout.strip()
    if done.returncode != 0 or not output:
        raise ChromeAutomationError((done.stderr or "UI Automation failed.").strip().splitlines()[-1][:300])
    try:
        return json.loads(output.splitlines()[-1])
    except ValueError as exc:
        raise ChromeAutomationError("UI Automation returned unreadable output.") from exc


def _focus_window(hwnd: int) -> bool:
    """Restore (if minimized) and raise the Chrome window. Skips the raise if it's already in front."""
    if not user32:
        return False
    from backend.tools.screen_tools import force_foreground

    if user32.GetForegroundWindow() == hwnd and not user32.IsIconic(hwnd):
        return True
    return force_foreground(hwnd)


# ---------------------------------------------------------------- tools

def _window_label(title: str) -> str:
    return title.removesuffix(" - Google Chrome")


def _collect_tabs() -> list[dict]:
    """Flat list of tabs across all user Chrome windows. Raises ChromeAutomationError on UIA failure."""
    windows = _chrome_windows()
    if not windows:
        return []
    titles = dict(windows)
    data = _uia({"mode": "list", "hwnds": [hwnd for hwnd, _ in windows]})
    tabs = []
    for number, window in enumerate(data if isinstance(data, list) else [data], start=1):
        hwnd = int(window.get("hwnd", 0))
        for tab in window.get("tabs") or []:
            active = bool(tab.get("active"))
            tabs.append({
                "title": str(tab.get("title", "")),
                "active": active,
                "url": (window.get("url") or None) if active else None,
                "index": int(tab.get("index", 0)),
                "window": number,
                "window_title": _window_label(titles.get(hwnd, "")),
                "hwnd": hwnd,
            })
    return tabs


def _public(tab: dict) -> dict:
    return {key: tab[key] for key in ("title", "active", "url", "window", "window_title") if tab.get(key) is not None}


def list_chrome_tabs() -> dict:
    """Every tab in the user's own Chrome windows, with the active tab marked and its URL."""
    try:
        tabs = _collect_tabs()
    except ChromeAutomationError as exc:
        return {"status": "error", "message": f"Couldn't read Chrome's tabs: {exc}"}
    if not tabs:
        return {"status": "error", "message": "No Chrome tabs found. Is Chrome open?"}
    return {"status": "success", "tabs": [_public(t) for t in tabs]}


def switch_chrome_tab(title_query: str) -> dict:
    """Focus the tab in the user's own Chrome whose title contains `title_query` (case-insensitive).

    Never opens, closes, or navigates tabs. With several matches nothing is switched; the candidates are returned.
    """
    query = (title_query or "").strip().lower()
    if not query:
        return {"status": "error", "result": "invalid", "message": "Say which tab to switch to."}
    try:
        tabs = _collect_tabs()
    except ChromeAutomationError as exc:
        return {"status": "error", "result": "automation_error", "message": f"Couldn't read Chrome's tabs: {exc}"}
    if not tabs:
        return {"status": "error", "result": "no_chrome", "message": "Chrome isn't open (no Chrome windows found)."}

    exact = [t for t in tabs if t["title"].strip().lower() == query]
    partial = [t for t in tabs if query in t["title"].lower()]
    if len(exact) == 1:
        target = exact[0]
    elif len(partial) == 1:
        target = partial[0]
    elif not partial:
        titles = [t["title"] for t in tabs]
        return {"status": "error", "result": "no_match", "available_tabs": titles,
                "message": f"No Chrome tab matches '{title_query}'. Open tabs: " + "; ".join(titles)}
    else:
        candidates = exact or partial
        return {"status": "error", "result": "multiple_matches", "candidates": [_public(t) for t in candidates],
                "message": f"{len(candidates)} tabs match '{title_query}': "
                           + "; ".join(t["title"] for t in candidates) + ". Which one?"}

    try:
        selected = _uia({"mode": "select", "hwnd": target["hwnd"], "index": target["index"], "title": target["title"]})
    except ChromeAutomationError as exc:
        return {"status": "error", "result": "automation_error", "message": f"Couldn't switch tab: {exc}"}
    if not isinstance(selected, dict) or not selected.get("ok"):
        reason = selected.get("error") if isinstance(selected, dict) else None
        return {"status": "error", "result": "automation_error", "message": f"Couldn't switch tab: {reason or 'unknown error'}"}
    focused = _focus_window(target["hwnd"])
    return {"status": "success", "result": "switched", "title": target["title"], "window": target["window"],
            "window_title": target["window_title"], "window_focused": bool(focused),
            "message": f"Switched to {target['title']}."}


# ---------------------------------------------------------------- closing tabs

def _close(targets: list[dict]) -> dict:
    try:
        done = _uia({"mode": "close", "targets": [
            {"hwnd": t["hwnd"], "index": t["index"], "title": t["title"]} for t in targets
        ]})
    except ChromeAutomationError as exc:
        return {"status": "error", "result": "automation_error", "message": f"Couldn't close the tab: {exc}"}
    closed = [str(t) for t in (done.get("closed") or [])] if isinstance(done, dict) else []
    failed = [str(t) for t in (done.get("failed") or [])] if isinstance(done, dict) else []
    if not closed:
        return {"status": "error", "result": "automation_error", "failed": failed,
                "message": "Chrome didn't let me close that tab."}
    label = closed[0] if len(closed) == 1 else f"{len(closed)} tabs"
    note = f" Couldn't close: {'; '.join(failed)}." if failed else ""
    return {"status": "success", "result": "closed", "closed": closed, "failed": failed,
            "message": f"Closed {label}.{note}"}


def close_chrome_tab(title_query: str = "", close_all_matches: bool = False) -> dict:
    """Close a tab in the user's own Chrome.

    title_query empty -> the tab you're looking at (active tab of the front Chrome window).
    Otherwise the tab whose title contains title_query (case-insensitive). If several match, nothing is closed
    and the candidates are returned, unless close_all_matches=true (e.g. "close all YouTube tabs").
    Closed tabs can be brought back with Ctrl+Shift+T.
    """
    try:
        tabs = _collect_tabs()
    except ChromeAutomationError as exc:
        return {"status": "error", "result": "automation_error", "message": f"Couldn't read Chrome's tabs: {exc}"}
    if not tabs:
        return {"status": "error", "result": "no_chrome", "message": "Chrome isn't open (no Chrome windows found)."}

    query = (title_query or "").strip().lower()
    if query in {"", "this", "current", "this tab", "current tab", "active", "active tab"}:
        front = [t for t in tabs if t["window"] == 1 and t["active"]]
        if not front:
            return {"status": "error", "result": "no_match", "message": "Couldn't tell which tab is active."}
        return _close(front)

    exact = [t for t in tabs if t["title"].strip().lower() == query]
    partial = [t for t in tabs if query in t["title"].lower()]
    if not partial:
        titles = [t["title"] for t in tabs]
        return {"status": "error", "result": "no_match", "available_tabs": titles,
                "message": f"No Chrome tab matches '{title_query}'. Open tabs: " + "; ".join(titles)}
    if close_all_matches:
        return _close(partial)
    if len(exact) == 1:
        return _close(exact)
    if len(partial) == 1:
        return _close(partial)
    return {"status": "error", "result": "multiple_matches", "candidates": [_public(t) for t in partial],
            "message": f"{len(partial)} tabs match '{title_query}': " + "; ".join(t["title"] for t in partial)
                       + ". Which one, or all of them?"}


def close_other_chrome_tabs() -> dict:
    """Close every tab in the front Chrome window except the one you're looking at."""
    try:
        tabs = _collect_tabs()
    except ChromeAutomationError as exc:
        return {"status": "error", "result": "automation_error", "message": f"Couldn't read Chrome's tabs: {exc}"}
    others = [t for t in tabs if t["window"] == 1 and not t["active"]]
    if not others:
        return {"status": "success", "result": "nothing_to_close", "closed": [], "message": "There are no other tabs."}
    return _close(others)
