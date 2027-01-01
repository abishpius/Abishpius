# Show the schedule, the last results, and whether Claude Code and Git are ready.
param([string]$TaskName = '')
. "$PSScriptRoot\common.ps1"
if (-not $TaskName) { $TaskName = $DefaultTaskName }
function Write-Row($name, $value) { Write-Host ("{0,-30}{1}" -f "${name}:", $value) }
if ($task = Get-BlogTask $TaskName) {
    $info = $task | Get-ScheduledTaskInfo
    Write-Row 'Task enabled' $(if ($task.State -eq 'Disabled') { 'no (paused)' } else { "yes ($($task.State))" })
    Write-Row 'Next scheduled run' $(if ($info.NextRunTime) { $info.NextRunTime } else { 'none' })
} else { Write-Row 'Task enabled' 'not installed' }
Assert-Setup
Push-Location $Clone
try { & $Python -m automation.main --status; $code = $LASTEXITCODE } finally { Pop-Location }
exit $code
