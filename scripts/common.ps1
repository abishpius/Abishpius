# Shared paths and helpers. Loaded by the other scripts.
$ErrorActionPreference = 'Stop'
$DefaultTaskName = 'AbishPius-AutoBlog'
$RepoUrl  = 'https://github.com/abishpius/Abishpius.git'
$StateDir = if ($env:BLOG_STATE_DIR) { $env:BLOG_STATE_DIR } else { Join-Path $env:LOCALAPPDATA 'AbishPiusBlog' }
$Clone    = Join-Path $StateDir 'repo'
$Python   = Join-Path $StateDir 'venv\Scripts\python.exe'

function Invoke-Native {
    # Run a program and stop if it reports failure.
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$(Split-Path $Program -Leaf) failed with exit code $LASTEXITCODE" }
}

function Assert-Setup {
    if (-not ((Test-Path $Python) -and (Test-Path (Join-Path $Clone '.git')))) {
        throw 'Not set up yet. Run scripts\setup.ps1 first.'
    }
}

function Get-BlogTask {
    param([string]$TaskName)
    # Exact name in the root folder only, so no other task can ever match.
    Get-ScheduledTask -TaskPath '\' -ErrorAction SilentlyContinue | Where-Object { $_.TaskName -eq $TaskName }
}
