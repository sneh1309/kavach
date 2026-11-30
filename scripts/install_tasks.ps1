# Windows scheduled tasks for Kavach. Times are converted from each market's own time zone
# to this PC's local time, and Kavach itself skips weekends / closed markets.
#   powershell -ExecutionPolicy Bypass -File scripts\install_tasks.ps1
# Remove all:  Unregister-ScheduledTask -TaskName "Kavach-*" -Confirm:$false

$root = Split-Path -Parent $PSScriptRoot
$exe  = Join-Path $root ".venv\Scripts\kavach.exe"

function Local-Time([int]$h, [int]$m, [string]$tzId) {
    $tz = [TimeZoneInfo]::FindSystemTimeZoneById($tzId)
    $marketNow = [TimeZoneInfo]::ConvertTime([DateTime]::UtcNow, $tz)
    $marketTime = [DateTime]::SpecifyKind($marketNow.Date.AddHours($h).AddMinutes($m), "Unspecified")
    return [TimeZoneInfo]::ConvertTime($marketTime, $tz, [TimeZoneInfo]::Local)
}

function New-KavachTask($name, $arguments, $trigger) {
    $action = New-ScheduledTaskAction -Execute $exe -Argument $arguments -WorkingDirectory $root
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 20) `
        -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    Write-Host "registered $name ($arguments) at $($trigger.StartBoundary)"
}

# Daily entry scans, 30 min after each market opens (Kavach skips weekends itself)
New-KavachTask "Kavach-Scan-India" "autoscan IN" (New-ScheduledTaskTrigger -Daily -At (Local-Time 9 45 "India Standard Time"))
New-KavachTask "Kavach-Scan-US"    "autoscan US" (New-ScheduledTaskTrigger -Daily -At (Local-Time 10 0 "Eastern Standard Time"))

# Autopilot (only if you enable it with -Autopilot): starts 09:05 IST, stops by itself after the close
if ($args -contains "-Autopilot") {
    New-KavachTask "Kavach-Autopilot-India" "autotrade" (New-ScheduledTaskTrigger -Daily -At (Local-Time 9 5 "India Standard Time"))
}

# Exit manager every 15 minutes, all day; it only acts for markets that are open
$t = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Minutes 15) `
     -RepetitionDuration (New-TimeSpan -Days 3650)
New-KavachTask "Kavach-Exits" "manage --open-only" $t

# Weekly: newest Claude model for the news reader
New-KavachTask "Kavach-UpdateModel" "update-model" (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At 6pm)
