# Phase-2 post-run (desktop-ai): HEAD + GET the completed object and results.json via presigned URLs -> out\ ; sha256 vs page.
$ErrorActionPreference = 'Stop'
$dir = $PSScriptRoot; $out = Join-Path $dir 'out'
$u = Get-Content (Join-Path $dir 'urls.json') -Raw | ConvertFrom-Json
$name = ($u.key -split '/')[-1]
$a = Join-Path $out 'autorun-record.json'
$s = Get-Content -LiteralPath $a -Raw | ConvertFrom-Json
if ($s.mode -cne 'record' -or $s.key -cne $u.key -or $s.uploadId -cne $u.uploadId -or
    $s.localSha256 -notmatch '^[a-fA-F0-9]{64}$' -or $s.localBytes -le 0) {
  throw 'No matching recording summary for this handoff.'
}
$h = Invoke-WebRequest -Uri $u.head -Method Head -UseBasicParsing
"HEAD $($u.key) -> $($h.StatusCode) len=$($h.Headers['Content-Length']) etag=$($h.Headers['ETag'])"
$dst = Join-Path $out $name
$sw = [Diagnostics.Stopwatch]::StartNew()
Invoke-WebRequest -Uri $u.get -OutFile $dst -UseBasicParsing
$sw.Stop()
$sha = (Get-FileHash -Algorithm SHA256 $dst).Hash.ToLower()
"GET -> $dst size=$((Get-Item $dst).Length) ms=$($sw.ElapsedMilliseconds) sha256=$sha"
$rj = Join-Path $out ([IO.Path]::ChangeExtension($name, '.results.bucket.json'))
if ($sha -ne $s.localSha256 -or (Get-Item -LiteralPath $dst).Length -ne $s.localBytes) {
  throw 'Downloaded recording does not match the page digest and size.'
}
Invoke-WebRequest -Uri $u.resultsGet -OutFile $rj -UseBasicParsing
$report = Get-Content -LiteralPath $rj -Raw | ConvertFrom-Json
if ($report.integrity.localSha256 -ne $sha -or $report.integrity.uploadId -cne $u.uploadId -or $report.integrity.key -cne $u.key) {
  throw 'Downloaded report does not match this recording.'
}
"Verified recording and report: sha256=$sha bytes=$($s.localBytes)"
