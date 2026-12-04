# One PAPER test week: auto-pick paper sessions in India and the US every weekday, then the lab
# (replay of every tradable name) after each close. Nothing here can place a real order: every
# session runs with --paper. The tasks stop by themselves after the end date.
#   powershell -ExecutionPolicy Bypass -File scripts\install_paper_week.ps1 [-Until 2026-12-12]
# Remove:  Unregister-ScheduledTask -TaskName "Kavach-Paper-*" -Confirm:$false
param([string]$Until = "2026-12-12")

$root = Split-Path -Parent $PSScriptRoot
$exe  = Join-Path $root ".venv\Scripts\kavach.exe"
$end  = ([DateTime]::Parse($Until)).ToString("s")

function Local-Time([int]$h, [int]$m, [string]$tzId) {
    $tz = [TimeZoneInfo]::FindSystemTimeZoneById($tzId)
    $marketNow = [TimeZoneInfo]::ConvertTime([DateTime]::UtcNow, $tz)
    $marketTime = [DateTime]::SpecifyKind($marketNow.Date.AddHours($h).AddMinutes($m), "Unspecified")
    return [TimeZoneInfo]::ConvertTime($marketTime, $tz, [TimeZoneInfo]::Local)
}

function New-PaperTask($name, $arguments, $at, [int]$limitMinutes) {
    $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday, Saturday, Sunday -At $at
    $trigger.EndBoundary = $end
    $action = New-ScheduledTaskAction -Execute $exe -Argument $arguments -WorkingDirectory $root
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun `
        -ExecutionTimeLimit (New-TimeSpan -Minutes $limitMinutes) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    Write-Host "registered $name ($arguments) daily at $($at.ToString('HH:mm')) local, until $Until"
}

# India 09:05 IST and US 09:20 ET. Kavach skips weekends and market holidays itself (India's
# trading day starts on the previous evening in North American time, so every day of the week is listed).
New-PaperTask "Kavach-Paper-India" "autotrade --auto --market IN --paper" (Local-Time 9 5 "India Standard Time") 420
New-PaperTask "Kavach-Paper-US"    "autotrade --auto --market US --paper" (Local-Time 9 20 "Eastern Standard Time") 420
# Lab after each close: replay the day for every tradable name and log how the market moved
New-PaperTask "Kavach-Paper-Lab-India" "lab IN" (Local-Time 15 50 "India Standard Time") 90
New-PaperTask "Kavach-Paper-Lab-US"    "lab US" (Local-Time 16 30 "Eastern Standard Time") 90
# Re-test the universe on Sunday so the tested-edge list stays current
$t = New-ScheduledTaskTrigger -Once -At ([DateTime]::Parse("2026-12-06 13:00"))
$a = New-ScheduledTaskAction -Execute $exe -Argument "universe --refresh" -WorkingDirectory $root
$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 480)
Register-ScheduledTask -TaskName "Kavach-Paper-Universe" -Action $a -Trigger $t -Settings $s -Force | Out-Null
Write-Host "registered Kavach-Paper-Universe (universe --refresh) Sunday 6 Dec 13:00"
