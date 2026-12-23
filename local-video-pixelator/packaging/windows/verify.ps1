$ErrorActionPreference = 'Stop'
$tests = (Resolve-Path tests).Path
$base = 'dist/Local-Video-Pixelator-Windows-x64'
$expected = (Get-Content "$base.sha256").Split(' ')[0]
if ((Get-FileHash "$base.zip").Hash -ne $expected) { throw 'Checksum mismatch' }
$extract = Join-Path $env:RUNNER_TEMP 'Portable test'
Expand-Archive "$base.zip" $extract
Set-Location (Join-Path $extract 'Local Video Pixelator')
$runtime = (Resolve-Path runtime/python.exe).Path
$env:PATH = "$PWD\tools;$env:SystemRoot\System32;$env:SystemRoot"
$env:MPLBACKEND = 'Agg'
foreach ($tool in 'ffmpeg', 'ffprobe', 'exiftool') {
    if ((Get-Command $tool).Source -ne "$PWD\tools\$tool.exe") { throw "Missing $tool" }
}
function Invoke-PortableTests([string]$Pattern) {
    $output = & $runtime -I -B -m unittest discover -s $tests -p $Pattern -v 2>&1
    $code = $LASTEXITCODE
    $output | Out-Host
    if ($code -ne 0) {
        $details = ($output | Select-Object -Last 80) -join "`n"
        throw "$Pattern failed with exit code $code`n$details"
    }
}

Invoke-PortableTests 'test_pixelator.py'
Invoke-PortableTests 'test_clip_selection.py'
Invoke-PortableTests 'test_size_and_tracks.py'
Invoke-PortableTests 'test_reliability.py'
Invoke-PortableTests 'test_gpu_export.py'
Invoke-PortableTests 'test_export_clock.py'
Invoke-PortableTests 'test_recovery.py'
Invoke-PortableTests 'test_job.py'
Invoke-PortableTests 'test_scan_queue.py'

$launcher = Start-Process '.\Local Video Pixelator.exe' -PassThru
try {
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 1
        $server = Get-Process -Name python -ErrorAction SilentlyContinue |
            Where-Object { $_.Path -eq $runtime } | Select-Object -First 1
        if (!$server) { continue }
        $listener = Get-NetTCPConnection -OwningProcess $server.Id -State Listen -ErrorAction SilentlyContinue |
            Where-Object LocalAddress -eq '127.0.0.1' | Select-Object -First 1
        if ($listener) { break }
    }
    if (!$listener) { throw 'Launcher did not start a local server' }
    $page = Invoke-WebRequest "http://127.0.0.1:$($listener.LocalPort)/local-video-pixelator-index.html"
    if ($page.Content -notmatch 'Video workspace') { throw 'Editor page unavailable' }
    $theme = Invoke-WebRequest "http://127.0.0.1:$($listener.LocalPort)/design/theme.css"
    if ($theme.Headers['Content-Type'] -notmatch 'text/css') { throw 'Theme unavailable' }
} finally {
    if ($server) { $server | Stop-Process -ErrorAction SilentlyContinue }
    if (!$launcher.HasExited) { $launcher | Stop-Process }
}
