<#
.SYNOPSIS
  Registers three Windows scheduled tasks for the current user (no administrator rights needed).
    ForeignFlowRadar-Collector  weekdays 08:40, restarts on failure, runs up to 11 hours
    ForeignFlowRadar-Health     weekdays 09:00-15:10, every 5 minutes
    ForeignFlowRadar-Bot        at logon, always on: answers Telegram commands even when the collector is off
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\install-tasks.ps1
  powershell -ExecutionPolicy Bypass -File scripts\install-tasks.ps1 -Remove
#>
param([switch]$Remove)
$ErrorActionPreference = "Stop"
$names = "ForeignFlowRadar-Collector", "ForeignFlowRadar-Health", "ForeignFlowRadar-Bot"
if ($Remove) {
    foreach ($name in $names) { Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue }
    Write-Host "Đã gỡ các tác vụ."
    return
}
$scripts = $PSScriptRoot
$weekdays = "Monday", "Tuesday", "Wednesday", "Thursday", "Friday"
$shell = "powershell.exe"
$common = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File"

$collector = New-ScheduledTaskAction -Execute $shell -Argument "$common `"$scripts\run-collector.ps1`""
$collectorTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $weekdays -At 08:40
$collectorSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit (New-TimeSpan -Hours 11) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $names[0] -Action $collector -Trigger $collectorTrigger `
    -Settings $collectorSettings -Description "Thu bản tin SSI cho Foreign Flow Radar" -Force | Out-Null

$health = New-ScheduledTaskAction -Execute $shell -Argument "$common `"$scripts\run-health.ps1`""
$healthTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $weekdays -At 09:00
$healthTrigger.Repetition = (New-ScheduledTaskTrigger -Once -At 09:00 -RepetitionInterval (New-TimeSpan -Minutes 5) `
    -RepetitionDuration (New-TimeSpan -Hours 6 -Minutes 10)).Repetition
$healthSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 2) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $names[1] -Action $health -Trigger $healthTrigger `
    -Settings $healthSettings -Description "Kiểm tra sức khỏe bộ thu Foreign Flow Radar" -Force | Out-Null

$bot = New-ScheduledTaskAction -Execute $shell -Argument "$common `"$scripts\run-bot.ps1`""
$botTrigger = New-ScheduledTaskTrigger -AtLogOn
$botSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $names[2] -Action $bot -Trigger $botTrigger `
    -Settings $botSettings -Description "Bot Telegram trả lời /start, /theodoi, /thitruong" -Force | Out-Null

Write-Host "Đã đăng ký: $($names -join ', '). Điền SSI_API_KEY/SSI_API_SECRET trong .env trước khi chạy."
