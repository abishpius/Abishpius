# Remove the scheduled task. Published articles, logs and the private clone are kept.
param([string]$TaskName = '')
. "$PSScriptRoot\common.ps1"
if (-not $TaskName) { $TaskName = $DefaultTaskName }
if (Get-BlogTask $TaskName) {
    Unregister-ScheduledTask -TaskName $TaskName -TaskPath '\' -Confirm:$false
    Write-Host "$TaskName was removed"
} else { Write-Host "$TaskName is not installed" }
