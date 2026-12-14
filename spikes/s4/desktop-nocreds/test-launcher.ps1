#requires -Version 7.0
# Windows-only. No real media, credentials, handoff files or external storage.
$ErrorActionPreference = 'Stop'
if (-not $IsWindows) { throw 'Windows with Edge and PowerShell 7 required.' }
$launcher = Join-Path $PSScriptRoot 'run-s4.ps1'
$pidFile = Join-Path $PSScriptRoot 'pids.json'
foreach ($name in 'urls.json','create.json','probe.json','pids.json') {
  if (Test-Path -LiteralPath (Join-Path $PSScriptRoot $name)) { throw "Use a clean checkout: $name exists." }
}
$node = (Get-Command node -CommandType Application | Select-Object -First 1).Source
$pwsh = Join-Path $PSHOME 'pwsh.exe'
function Free-Port {
  $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
  $listener.Start()
  try { $listener.LocalEndpoint.Port } finally { $listener.Stop() }
}
function Run-Smoke($seconds) {
  $arguments = @('-NoProfile','-File',$launcher,'-Mode','smoke','-TimeoutSec',"$seconds",'-Node',$node,'-Port',"$(Free-Port)")
  $result = & $pwsh @arguments 2>&1 | Out-String
  if (Test-Path -LiteralPath $pidFile) { throw "Launcher lock remains after exit: $result" }
  return @{ code = $LASTEXITCODE; output = $result }
}
$pass = Run-Smoke 30
if ($pass.code -ne 0 -or $pass.output -notmatch 'done ok=True') { throw "Smoke failed: $($pass.output)" }
# Leave the successful on-disk summary in place. A fresh smoke takes at least two seconds.
$timeout = Run-Smoke 1
if ($timeout.code -eq 0 -or $timeout.output -notmatch 'TIMEOUT' -or $timeout.output -match 'done ok=True') {
  throw "Timeout did not fail cleanly: $($timeout.output)"
}
$port = Free-Port
$child = Start-Process -FilePath $pwsh -WindowStyle Hidden -PassThru -ArgumentList @(
  '-NoProfile','-File',('"{0}"' -f $launcher),'-Mode','smoke','-TimeoutSec','15','-Node',('"{0}"' -f $node),'-Port',"$port"
)
$until = [DateTime]::UtcNow.AddSeconds(12)
while (-not (Test-Path -LiteralPath $pidFile) -and -not $child.HasExited -and [DateTime]::UtcNow -lt $until) {
  Start-Sleep -Milliseconds 100
}
if (-not (Test-Path -LiteralPath $pidFile)) { throw 'No lock from child.' }
$owner = Get-Content -LiteralPath $pidFile -Raw | ConvertFrom-Json
if ($owner.runner -ne $child.Id) { throw 'Different run owns the lock.' }
& (Join-Path $PSScriptRoot 'abort-s4.ps1')
if (-not $child.WaitForExit(15000) -or $child.ExitCode -eq 0 -or (Test-Path -LiteralPath $pidFile)) {
  throw 'Targeted stop was not acknowledged.'
}
'PASS: local synthetic smoke, stale-result timeout, targeted stop.'
