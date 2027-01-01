# Run the blog pipeline now, in the private clone.
#   run-blog.ps1 -ResearchOnly        rank topics
#   run-blog.ps1 -DryRun              write a reviewed draft and preview it locally
#   run-blog.ps1 -Publish             write and publish (at any time of day, at most one article a day)
#   Add -Topic "subject or URL" to choose the topic yourself.
param([switch]$ResearchOnly, [switch]$DryRun, [switch]$Publish, [string]$Topic = '')
. "$PSScriptRoot\common.ps1"
Assert-Setup
$mode = @()
if ($ResearchOnly) { $mode += '--research-only' }
if ($DryRun) { $mode += '--dry-run' }
if ($Publish) { $mode += '--publish' }
if ($mode.Count -ne 1) { throw 'Choose exactly one of -ResearchOnly, -DryRun or -Publish' }
if (-not $Publish) { Invoke-Native git @('-C', $Clone, 'pull', '--quiet', '--ff-only', 'origin', 'master') }
$arguments = @('-m', 'automation.main') + $mode
if ($Topic) { $arguments += "--topic=$($Topic.Replace('"', ''))" }
Push-Location $Clone
try { & $Python @arguments; $code = $LASTEXITCODE } finally { Pop-Location }
Write-Host "`nSummary: $(Join-Path $StateDir 'drafts\summary.md')"
if ($DryRun -and (Test-Path (Join-Path $StateDir 'drafts\draft.md'))) {
    Write-Host "Preview: & '$Python' -m http.server 8000 -d '$(Join-Path $StateDir 'drafts\preview')'  then open http://localhost:8000/blog/"
}
exit $code
