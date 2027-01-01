# Create or replace the scheduled task. Running it again never creates a second one.
# The task uses your own account with normal rights, only while you are signed in. No password is stored.
param([string]$TaskName = '', [string]$WorkingDirectory = '', [string]$Program = '')
. "$PSScriptRoot\common.ps1"
if (-not $TaskName) { $TaskName = $DefaultTaskName }
if (-not $WorkingDirectory) { Assert-Setup; $WorkingDirectory = $Clone }
if (-not $Program) { $Program = Join-Path $StateDir 'venv\Scripts\pythonw.exe' } # pythonw opens no window
if (-not (Test-Path $Program)) { throw "$Program does not exist" }
if ((Get-TimeZone).Id -ne 'Eastern Standard Time') {
    Write-Warning 'Windows is not set to Eastern time. The task starts at 7:00 PM local time, and runs outside 7-10 PM Eastern publish nothing.'
}

# A start time without a UTC offset follows the Windows clock, including daylight saving time.
$triggers = foreach ($time in '19:00', '19:30', '20:00') {
    $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday, Wednesday, Friday -At $time
    $trigger.StartBoundary = (Get-Date).ToString('yyyy-MM-dd') + "T${time}:00"
    $trigger
}
$action = New-ScheduledTaskAction -Execute $Program -Argument '-m automation.main --publish --trigger schedule' -WorkingDirectory $WorkingDirectory
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
# Not set on purpose: WakeToRun and StartWhenAvailable, so the computer is never woken and missed runs are not replayed.
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 60)
Register-ScheduledTask -TaskName $TaskName -TaskPath '\' -Action $action -Trigger $triggers -Principal $principal -Settings $settings `
    -Description 'Researches, writes and publishes a blog article. The 7:30 and 8:00 PM starts do nothing if 7:00 PM succeeded.' -Force | Out-Null
$next = (Get-BlogTask $TaskName | Get-ScheduledTaskInfo).NextRunTime
Write-Host "Installed $TaskName. Next run: $next"
