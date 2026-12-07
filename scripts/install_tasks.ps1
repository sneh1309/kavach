# Windows scheduled tasks for Kavach. Times are converted from each market's own time zone
# to this PC's local time, and Kavach itself skips weekends / closed markets.
#   powershell -ExecutionPolicy Bypass -File scripts\install_tasks.ps1
# Remove all:  Unregister-ScheduledTask -TaskName "Kavach-*" -Confirm:$false

$root = Split-Path -Parent $PSScriptRoot
$exe  = Join-Path $root ".venv\Scripts\kavach.exe"
# The Autopilot runs HIDDEN (pythonw: no console window that can be closed by accident and kill the
# session) and Windows restarts it if it stops; a same-day restart restores open positions and the
# day's P&L, and the broker-side stop-loss protects positions while it is down. Output goes to data\console\.
$pyw  = Join-Path $root ".venv\Scripts\pythonw.exe"

function Local-Time([int]$h, [int]$m, [string]$tzId) {
    $tz = [TimeZoneInfo]::FindSystemTimeZoneById($tzId)
    $marketNow = [TimeZoneInfo]::ConvertTime([DateTime]::UtcNow, $tz)
    $marketTime = [DateTime]::SpecifyKind($marketNow.Date.AddHours($h).AddMinutes($m), "Unspecified")
    return [TimeZoneInfo]::ConvertTime($marketTime, $tz, [TimeZoneInfo]::Local)
}

function New-KavachTask($name, $arguments, $trigger, [int]$limitMinutes = 20, [switch]$Hidden) {
    # Short jobs are capped at 20 minutes; the Autopilot runs all session, so it gets a longer limit.
    if ($Hidden) {
        $action = New-ScheduledTaskAction -Execute $pyw -Argument "-m kavach $arguments" -WorkingDirectory $root
        $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes $limitMinutes) `
            -MultipleInstances IgnoreNew -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) `
            -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    } else {
        $action = New-ScheduledTaskAction -Execute $exe -Argument $arguments -WorkingDirectory $root
        $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes $limitMinutes) `
            -MultipleInstances IgnoreNew
    }
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    Write-Host "registered $name ($arguments) at $($trigger.StartBoundary)"
}

# Daily entry scans, 30 min after each market opens (Kavach skips weekends itself)
New-KavachTask "Kavach-Scan-India" "autoscan IN" (New-ScheduledTaskTrigger -Daily -At (Local-Time 9 45 "India Standard Time"))
New-KavachTask "Kavach-Scan-US"    "autoscan US" (New-ScheduledTaskTrigger -Daily -At (Local-Time 10 0 "Eastern Standard Time"))

# Autopilot (only if you enable it with -Autopilot). Each market: read the balance, pick today's movers
# from the tested universe, trade them, stop by itself after the close.
if ($args -contains "-Autopilot") {
    New-KavachTask "Kavach-Autopilot-India" "autotrade --auto --market IN" `
        (New-ScheduledTaskTrigger -Daily -At (Local-Time 9 5 "India Standard Time")) 420 -Hidden
    New-KavachTask "Kavach-Autopilot-US" "autotrade --auto --market US" `
        (New-ScheduledTaskTrigger -Daily -At (Local-Time 9 20 "Eastern Standard Time")) 420 -Hidden
    # Weekly re-test of every candidate stock/index (which ones still have an edge)
    New-KavachTask "Kavach-Universe" "universe --refresh" `
        (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At 5pm) 480
}

# Exit manager every 15 minutes, all day; it only acts for markets that are open
$t = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 15) `
     -RepetitionDuration (New-TimeSpan -Days 3650)
New-KavachTask "Kavach-Exits" "manage --open-only" $t

# Weekly: newest Claude model for the news reader
New-KavachTask "Kavach-UpdateModel" "update-model" (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At 6pm)
