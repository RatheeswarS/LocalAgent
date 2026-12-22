# Registers "Appu Self-Improve": every 3 hours Appu looks at its own log, fixes the latest problem (or makes one
# small improvement) with Claude Code, tests it, and installs it if it is safe. It wakes the laptop from sleep to
# do this, even with the lid closed, and lets it sleep again afterwards. What it did is read out the next time you
# open the laptop.
# Run once:   powershell -ExecutionPolicy Bypass -File scripts\install_self_improve.ps1
# On battery too (off by default: a laptop working in a closed bag gets hot):  ... -AllowBattery
# Remove:     powershell -ExecutionPolicy Bypass -File scripts\install_self_improve.ps1 -Uninstall
param([switch]$Uninstall, [switch]$AllowBattery, [int]$EveryHours = 3)

$TaskName = "Appu Self-Improve"
$Root = Split-Path -Parent $PSScriptRoot

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output "Removed '$TaskName'."
    return
}

$Pythonw = Join-Path $Root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $Pythonw)) { throw "pythonw.exe not found at $Pythonw" }

$Action = New-ScheduledTaskAction -Execute $Pythonw -Argument "`"$Root\scripts\self_improve.py`"" -WorkingDirectory $Root

$Start = (Get-Date).Date.AddHours(1)  # 01:00, then every few hours
if ($Start -lt (Get-Date)) { $Start = $Start.AddDays(1) }
$Trigger = New-ScheduledTaskTrigger -Once -At $Start -RepetitionInterval (New-TimeSpan -Hours $EveryHours)

$SettingsArgs = @{
    WakeToRun          = $true
    StartWhenAvailable = $true
    MultipleInstances  = "IgnoreNew"
    ExecutionTimeLimit = (New-TimeSpan -Minutes 45)
}
if ($AllowBattery) { $SettingsArgs.AllowStartIfOnBatteries = $true; $SettingsArgs.DontStopIfGoingOnBatteries = $true }
$Settings = New-ScheduledTaskSettingsSet @SettingsArgs

$Principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings `
    -Principal $Principal -Description "Appu improves its own code with Claude Code and briefs you about it." -Force | Out-Null

# Let scheduled tasks wake the laptop on mains power (and on battery if asked)
powercfg /setacvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 1 | Out-Null
if ($AllowBattery) { powercfg /setdcvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 1 | Out-Null }
powercfg /setactive SCHEME_CURRENT | Out-Null

Write-Output "Installed '$TaskName': every $EveryHours hours from $($Start.ToString('HH:mm')), waking the laptop if needed."
if (-not $AllowBattery) { Write-Output "It only runs on mains power; add -AllowBattery to change that." }
