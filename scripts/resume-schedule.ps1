# Turn scheduled runs back on.
param([string]$TaskName = '')
. "$PSScriptRoot\common.ps1"
if (-not $TaskName) { $TaskName = $DefaultTaskName }
if (-not (Get-BlogTask $TaskName)) { throw "$TaskName is not installed" }
Enable-ScheduledTask -TaskName $TaskName -TaskPath '\' | Out-Null
Write-Host "$TaskName is on. Next run: $((Get-BlogTask $TaskName | Get-ScheduledTaskInfo).NextRunTime)"
