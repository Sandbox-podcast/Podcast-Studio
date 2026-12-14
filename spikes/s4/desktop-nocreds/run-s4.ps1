#requires -Version 7.0
<#
 S4 desktop-ai launcher (credential-free). Starts server-nocreds.mjs + a SEPARATE headless Edge
 (own temp profile, fake camera/mic), waits for the autorun page, then kills ONLY the PIDs it started
 and deletes the temp profile.
   .\run-s4.ps1 -Mode smoke              # <5 s, no upload (server forced into smoke mode)
   .\run-s4.ps1 -Mode record -Dur 120    # needs urls.json (from box step-b)
   add -ProxyParts to route part PUTs through the local server instead of browser->MinIO
   add -VideoFile <y4m file> / -AudioFile <wav file> to feed the fake camera/mic from files (take4 run)
 recorder.js is NOT in this folder: copy spikes/s4/dropin/public/recorder.js to .\public\recorder.js on the
 target machine, or set $env:S4_RECORDER_JS (see RUNBOOK.md). The launcher stops if the server cannot find it.
 Emergency stop: .\abort-s4.ps1
#>
param(
  [ValidateSet('smoke','record')][string]$Mode = 'smoke',
  [int]$Dur = 120,
  [int]$Port = 3340,
  [switch]$ProxyParts,
  [int]$TimeoutSec = 0,
  [string]$VideoFile = '',   # optional y4m file -> --use-file-for-fake-video-capture
  [string]$AudioFile = '',   # optional wav file -> --use-file-for-fake-audio-capture
  [string]$Label = 'synth',  # recorder session label (both 2026-10-07 runs used 'synth')
  [string]$Node = 'C:\nvm4w\nodejs\node.exe',
  [string]$Edge = 'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
)
$ErrorActionPreference = 'Stop'
$dir = $PSScriptRoot
# $node / $edge = the -Node / -Edge parameters (PowerShell names are case-insensitive)
$out = Join-Path $dir 'out'; New-Item -ItemType Directory -Force -Path $out | Out-Null
$runId = [guid]::NewGuid().ToString('N')
$stamp = "$(Get-Date -Format 'yyyyMMdd-HHmmss')-$runId"
$stopFile = Join-Path $out "stop-$runId.txt"
$pidFile = Join-Path $dir 'pids.json'
if ($TimeoutSec -le 0) { $TimeoutSec = if ($Mode -eq 'smoke') { 30 } else { $Dur + 180 } }

function Log($m) { Write-Output ("[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss.fff'), $m) }
$srvScript = Join-Path $dir 'server-nocreds.mjs'
function Check-Stop {
  if (-not (Test-Path -LiteralPath $stopFile)) { return }
  $script:abortUpload = $Mode -eq 'record' -and (Get-Content -LiteralPath $stopFile -Raw) -eq 'abort'
  throw 'Stopped at operator request.'
}

foreach ($f in @($VideoFile, $AudioFile)) { if ($f -and -not (Test-Path -LiteralPath $f)) { throw "media file not found: $f" } }
if (Test-Path -LiteralPath $pidFile) { throw 'pids.json exists; inspect the active or interrupted run before starting another.' }
if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) { throw "port $Port already in use" }

$urls = Join-Path $dir 'urls.json'
if ($Mode -eq 'record') {
  if (-not (Test-Path $urls)) { throw 'record mode needs urls.json (box step-b)' }
  $u = Get-Content $urls -Raw | ConvertFrom-Json
  # read the raw ISO string (ConvertFrom-Json turns it into a DateTime; re-parsing under fr-FR swaps day/month)
  $rawExp = [regex]::Match((Get-Content $urls -Raw), '"expiresAt":\s*"([^"]+)"').Groups[1].Value
  $exp = [datetimeoffset]::Parse($rawExp, [Globalization.CultureInfo]::InvariantCulture)
  $need = [datetimeoffset]::Now.AddSeconds($Dur + 300)
  if ($exp -lt $need) { throw "presigned URLs expire at $exp (< now+dur+5min); regenerate on box" }
  Log "record key=$($u.key) uploadId=$($u.uploadId.Substring(0,12))... expires=$exp"
}
$oldUrls, $oldPort, $oldProxy = $env:S4_URLS, $env:S4_PORT, $env:PROXY_PARTS
$prof = Join-Path $env:TEMP "s4-edge-profile-$runId"
$srv = $edgeProc = $null
$script:abortUpload = $false
$t0 = Get-Date
# Claim this working directory before starting anything; never replace another run's lock.
$lock = [IO.File]::Open($pidFile, 'CreateNew', 'Write', 'None')
try {
  try {
    $meta = @{ runner = $PID; runId = $runId; mode = $Mode; port = $Port; startedAt = $t0.ToString('o') }
    $lock.Write([Text.Encoding]::UTF8.GetBytes(($meta | ConvertTo-Json)))
  } finally { $lock.Dispose() }
  $env:S4_URLS = if ($Mode -eq 'record') { $urls } else { 'smoke-only' }
  $env:S4_PORT = "$Port"
  $env:PROXY_PARTS = if ($ProxyParts) { '1' } else { '0' }
  $srv = Start-Process -FilePath $node -ArgumentList "`"$srvScript`"" -WorkingDirectory $dir -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $out "server-$Mode-$stamp.log") -RedirectStandardError (Join-Path $out "server-$Mode-$stamp.err")
  $ok = $false
  for ($i = 0; $i -lt 50; $i++) { Check-Stop; try { $h = Invoke-RestMethod "http://127.0.0.1:$Port/api/health" -TimeoutSec 2; $ok = $true; break } catch { Start-Sleep -Milliseconds 200 } }
  if (-not $ok) { throw 'server health timeout' }
  if ($srv.HasExited -or $h.pid -ne $srv.Id -or ($Mode -eq 'smoke' -and $h.mode -ne 'smoke')) { throw 'Unexpected S4 server' }
  if (-not $h.recorderJs) { throw 'server cannot find recorder.js (copy dropin/public/recorder.js to public\ or set S4_RECORDER_JS)' }
  Log "server pid=$($srv.Id) mode=$($h.mode) proxyParts=$($h.proxyParts) recorderJs=$($h.recorderJs)"

  $page = "http://localhost:$Port/autorun.html?mode=$Mode&dur=$Dur&w=1280&h=720&fps=30&vbr=2500000&label=$([uri]::EscapeDataString($Label))"
  $edgeArgs = @('--headless=new', "--user-data-dir=`"$prof`"", '--no-first-run', '--no-default-browser-check', '--disable-sync',
    '--disable-extensions', '--disable-background-networking', '--disable-component-update', '--disable-features=msEdgeSidebarV2,EdgeCollections',
    '--disable-background-timer-throttling', '--disable-renderer-backgrounding', '--disable-backgrounding-occluded-windows',
    '--use-fake-device-for-media-stream=fps=30', '--use-fake-ui-for-media-stream', '--autoplay-policy=no-user-gesture-required',
    '--mute-audio', '--window-size=1280,800')
  if ($VideoFile) { $edgeArgs += "--use-file-for-fake-video-capture=`"$((Resolve-Path -LiteralPath $VideoFile).Path)`"" }
  if ($AudioFile) { $edgeArgs += "--use-file-for-fake-audio-capture=`"$((Resolve-Path -LiteralPath $AudioFile).Path)`"" }
  $edgeArgs += $page
  Log ("fake media: video={0} audio={1}" -f ($(if ($VideoFile) { $VideoFile } else { 'chromium-pattern' })), ($(if ($AudioFile) { $AudioFile } else { 'chromium-beep' })))
  $edgeProc = Start-Process -FilePath $edge -ArgumentList $edgeArgs -PassThru -WindowStyle Hidden
  Log "edge pid=$($edgeProc.Id) profile=$prof"
  Log "page $page"

  $deadline = (Get-Date).AddSeconds($TimeoutSec); $lastMsg = ''
  $st = $null
  while ((Get-Date) -lt $deadline) {
    Check-Stop
    Start-Sleep -Milliseconds 250
    if ((Get-Date) -ge $deadline) { break }
    try { $st = Invoke-RestMethod "http://127.0.0.1:$Port/api/autorun/state" -TimeoutSec 3 } catch { continue }
    if ($st.autorun.lastLog -and $st.autorun.lastLog.t -ne $lastMsg) {
      $lastMsg = $st.autorun.lastLog.t
      Log ("page: {0} {1}" -f $st.autorun.lastLog.msg, ($st.autorun.lastLog.data | ConvertTo-Json -Compress -Depth 5))
    }
    if ($st.autorun.done) { break }
  }
  Check-Stop
  if (-not $st.autorun.done) { throw "TIMEOUT after $TimeoutSec s (autorun not done)" }
  $summary = $st.autorun.summary
  if ($summary.mode -cne $Mode -or $summary.ok -isnot [bool] -or -not $summary.ok -or $summary.pageErrors.Count) {
    throw 'S4 autorun failed. Check this run in out/ before retrying.'
  }
  Log ("done ok=True elapsed={0:N1}s" -f ((Get-Date) - $t0).TotalSeconds)
  $summary | ConvertTo-Json -Depth 12
}
finally {
  $env:S4_URLS, $env:S4_PORT, $env:PROXY_PARTS = $oldUrls, $oldPort, $oldProxy
  # Stop our child handles. Edge can relaunch and return before the browser exits.
  foreach ($child in @($edgeProc, $srv)) {
    if ($child -and -not $child.HasExited) {
      try { $child.Kill($true); [void]$child.WaitForExit(5000) } catch { Write-Warning 'Child cleanup incomplete' }
    }
  }
  # Match only this exact, synthetic, headless run (not every s4-edge-profile-*).
  if ($edgeProc) {
    $restarted = @(Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object {
      $_.CommandLine -and $_.CommandLine.Contains($prof) -and $_.CommandLine.Contains($page) -and
      $_.CommandLine.Contains('--headless=new') -and $_.CommandLine.Contains('--use-fake-device-for-media-stream')
    })
    foreach ($candidate in $restarted) {
      $browser = Get-Process -Id $candidate.ProcessId -ErrorAction SilentlyContinue
      if ($browser -and $browser.ProcessName -eq 'msedge' -and [math]::Abs(($browser.StartTime - $candidate.CreationDate).TotalSeconds) -lt 1) {
        try { $browser.Kill($true); [void]$browser.WaitForExit(5000) } catch { Write-Warning 'Browser cleanup incomplete' }
      }
    }
  }
  if ($script:abortUpload) {
    # Use the handoff read when this run started, not a possibly replaced urls.json.
    try {
      $r = Invoke-WebRequest -Uri $u.abort -Method Delete -TimeoutSec 10 -SkipHttpErrorCheck
      Log "abort multipart HTTP $($r.StatusCode)"
    } catch { Write-Warning 'Could not confirm multipart abort.' }
  }
  if (($srv -and -not $srv.HasExited) -or ($edgeProc -and -not $edgeProc.HasExited)) {
    throw 'A child process is still running. Inspect pids.json before retrying.'
  }
  for ($i = 0; $i -lt 10 -and (Test-Path -LiteralPath $prof); $i++) {
    $profileDir = Get-Item -LiteralPath $prof -Force
    if ($profileDir.FullName -ne [IO.Path]::GetFullPath($prof) -or $profileDir.Name -ne "s4-edge-profile-$runId" -or
        $profileDir.Parent.FullName -ne (Get-Item -LiteralPath $env:TEMP).FullName -or
        ($profileDir.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
      throw 'Refusing to remove an unexpected profile directory.'
    }
    try { Remove-Item -LiteralPath $profileDir.FullName -Recurse -Force -ErrorAction Stop } catch { Start-Sleep -Milliseconds 500 }
  }
  if (Test-Path -LiteralPath $prof) { throw 'Temporary Edge profile remains; inspect pids.json.' }
  Remove-Item -LiteralPath $stopFile -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath $pidFile -ErrorAction SilentlyContinue
}
