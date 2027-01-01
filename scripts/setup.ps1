# Prepare this computer: a private clone, a Python environment, and checks of Claude Code and Git.
# Safe to run again, for example after Python packages change.
. "$PSScriptRoot\common.ps1"
New-Item -ItemType Directory -Force $StateDir | Out-Null

if (-not (Test-Path (Join-Path $Clone '.git'))) {
    Write-Host "Cloning the repository into $Clone"
    Invoke-Native git @('clone', '--quiet', '-c', 'core.autocrlf=false', '--branch', 'master', $RepoUrl, $Clone)
} else {
    Invoke-Native git @('-C', $Clone, 'pull', '--quiet', '--ff-only', 'origin', 'master')
}

if (-not (Test-Path $Python)) {
    $base = (Get-Command python -ErrorAction SilentlyContinue).Source
    if (-not $base) { throw 'Python 3.12 or later is not installed.' }
    Invoke-Native $base @('-c', 'import sys; sys.exit(sys.version_info < (3, 12))')
    Write-Host 'Creating the Python environment'
    Invoke-Native $base @('-m', 'venv', (Join-Path $StateDir 'venv'))
}
Write-Host 'Installing Python packages'
Invoke-Native $Python @('-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', '-r', (Join-Path $Clone 'automation\requirements.txt'))

Push-Location $Clone
try {
    Invoke-Native $Python @('-c', 'from automation import local; local.record_setup()')
    Invoke-Native $Python @('-m', 'automation.main', '--status')
} finally { Pop-Location }
Write-Host "`nSetup finished. Next: scripts\run-blog.ps1 -DryRun, then scripts\install-schedule.ps1"
