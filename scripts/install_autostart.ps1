# Registers a Task Scheduler task that starts Appu when you sign in to Windows,
# then re-checks every 10 minutes and relaunches it if it has crashed.
# A deliberate "appu_service.py stop" is respected until the next boot.
# Run once:   powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1
# Remove:     powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1 -Uninstall
param([switch]$Uninstall)

$TaskName = "Appu Autostart"
$Root = Split-Path -Parent $PSScriptRoot
$OldStartup = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\StartAppu.cmd"

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output "Removed '$TaskName'."
    return
}

$Pythonw = Join-Path $Root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $Pythonw)) { throw "pythonw.exe not found at $Pythonw" }

$Action = New-ScheduledTaskAction -Execute $Pythonw `
    -Argument "`"$Root\scripts\appu_service.py`" start --auto" -WorkingDirectory $Root

$Trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$Trigger.Delay = "PT10S"  # Let the desktop and audio devices settle
$Trigger.Repetition = (New-ScheduledTaskTrigger -Once -At (Get-Date) `
    -RepetitionInterval (New-TimeSpan -Minutes 10)).Repetition

$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 0)

$Principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings `
    -Principal $Principal -Description "Starts Appu at sign-in and relaunches it if it stops." -Force | Out-Null

if (Test-Path $OldStartup) {
    Remove-Item $OldStartup -Confirm:$false
    Write-Output "Removed old Startup-folder launcher (replaced by the task)."
}
Write-Output "Installed '$TaskName': Appu starts at sign-in and is re-checked every 10 minutes."
