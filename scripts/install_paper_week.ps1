# PAPER testing on a dedicated test laptop: auto-pick paper sessions in India and the US every
# weekday, then the lab (replay of every tradable name) after each close, and the weekly re-test.
# Nothing here can place a real order: every session runs with --paper.
#
# Every task runs HIDDEN through scripts\session.pyw: no console window (closing one used to kill
# the session), `git pull` first so each session runs the latest fixes you approved and pushed,
# and Windows restarts a session that stops (a same-day restart restores positions and day P&L).
# Output: data\console\   Session logs: data\sessions\
#
#   powershell -ExecutionPolicy Bypass -File scripts\install_paper_week.ps1 [-Until 2026-12-31]
# Pause:   Get-ScheduledTask -TaskName "Kavach-Paper-*" | Disable-ScheduledTask
# Remove:  Unregister-ScheduledTask -TaskName "Kavach-Paper-*" -Confirm:$false
param([string]$Until = "")

$root = Split-Path -Parent $PSScriptRoot
$pyw  = Join-Path $root ".venv\Scripts\pythonw.exe"
$launcher = Join-Path $root "scripts\session.pyw"
if (-not (Test-Path $pyw)) { throw "Run scripts\install.ps1 first (no .venv found)" }

function Local-Time([int]$h, [int]$m, [string]$tzId) {
    $tz = [TimeZoneInfo]::FindSystemTimeZoneById($tzId)
    $marketNow = [TimeZoneInfo]::ConvertTime([DateTime]::UtcNow, $tz)
    $marketTime = [DateTime]::SpecifyKind($marketNow.Date.AddHours($h).AddMinutes($m), "Unspecified")
    return [TimeZoneInfo]::ConvertTime($marketTime, $tz, [TimeZoneInfo]::Local)
}

function New-PaperTask($name, $arguments, $trigger, [int]$limitMinutes) {
    if ($Until) { $trigger.EndBoundary = ([DateTime]::Parse($Until)).ToString("s") }
    $action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$launcher`" $arguments" -WorkingDirectory $root
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit (New-TimeSpan -Minutes $limitMinutes) `
        -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    Write-Host "registered $name ($arguments) at $($trigger.StartBoundary)"
}

# India 09:05 IST and US 09:20 ET. Kavach skips weekends and market holidays itself (India's
# trading day starts on the previous evening in North American time, so every day is listed).
$every = "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"
New-PaperTask "Kavach-Paper-India" "autotrade --auto --market IN --paper" `
    (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $every -At (Local-Time 9 5 "India Standard Time")) 420
New-PaperTask "Kavach-Paper-US" "autotrade --auto --market US --paper" `
    (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $every -At (Local-Time 9 20 "Eastern Standard Time")) 420
# Lab after each close: replay the day for every tradable name and log how the market moved
New-PaperTask "Kavach-Paper-Lab-India" "lab IN" `
    (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $every -At (Local-Time 15 50 "India Standard Time")) 90
New-PaperTask "Kavach-Paper-Lab-US" "lab US" `
    (New-ScheduledTaskTrigger -Weekly -DaysOfWeek $every -At (Local-Time 16 30 "Eastern Standard Time")) 90
# Weekly re-test (Sunday) so the tested-edge list stays current
New-PaperTask "Kavach-Paper-Universe" "universe --refresh" `
    (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At 1pm) 480
