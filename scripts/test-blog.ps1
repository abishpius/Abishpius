# Run all tests for the copy of the code that this script belongs to. Makes no AI calls.
. "$PSScriptRoot\common.ps1"
if (-not (Test-Path $Python)) { throw 'Not set up yet. Run scripts\setup.ps1 first.' }
Push-Location (Split-Path $PSScriptRoot)
try { & $Python -m pytest -q; $code = $LASTEXITCODE } finally { Pop-Location }
exit $code
