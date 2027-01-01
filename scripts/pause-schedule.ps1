# Stop scheduled runs until resume-schedule.ps1 is used.
param([string]$TaskName = '')
. "$PSScriptRoot\common.ps1"
if (-not $TaskName) { $TaskName = $DefaultTaskName }
if (-not (Get-BlogTask $TaskName)) { throw "$TaskName is not installed" }
Disable-ScheduledTask -TaskName $TaskName -TaskPath '\' | Out-Null
Write-Host "$TaskName is paused"
