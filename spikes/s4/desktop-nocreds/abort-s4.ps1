#requires -Version 7.0
# Signal only the launcher in this directory; it owns both child handles and the upload.
param([switch]$KeepUpload)
$ErrorActionPreference = 'Stop'
$pidFile = Join-Path $PSScriptRoot 'pids.json'
if (-not (Test-Path -LiteralPath $pidFile)) { throw 'No active S4 launcher in this directory.' }
$info = Get-Content -LiteralPath $pidFile -Raw | ConvertFrom-Json
if ($info.runId -isnot [string] -or $info.runId -cnotmatch '^[0-9a-f]{32}$') { throw 'Invalid or legacy run ID.' }
$stopFile = Join-Path $PSScriptRoot "out/stop-$($info.runId).txt"
$signal = if ($KeepUpload -or $info.mode -ne 'record') { 'keep' } else { 'abort' }
$lock = [IO.File]::Open($stopFile, 'CreateNew', 'Write', 'None')
try { $lock.Write([Text.Encoding]::UTF8.GetBytes($signal)) } finally { $lock.Dispose() }
"Stop requested for $($info.runId). Check the launcher output for confirmation."
