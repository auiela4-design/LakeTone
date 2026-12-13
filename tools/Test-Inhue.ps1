#requires -Version 5.1
# Run only in a disposable, interactive Windows 11 account or VM.
[CmdletBinding()]
param(
    [switch]$DisposableProfile,
    [switch]$Build,
    [string]$Python
)
$ErrorActionPreference = 'Stop'
if (-not $DisposableProfile) {
    throw 'Refusing to run. Use a disposable Windows 11 profile/VM and explicitly pass -DisposableProfile.'
}
if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw 'Windows is required. Do not use this script to simulate a Windows pass.'
}

$repo = Split-Path -Parent $PSScriptRoot
if (-not $Python) { $Python = Join-Path $repo '.venv\Scripts\python.exe' }
$pythonExe = (Get-Item -LiteralPath $Python -ErrorAction Stop).FullName
if ([IO.Path]::GetFileName($pythonExe) -ine 'python.exe') {
    throw 'Supply the full path of an existing python.exe, preferably from the project venv.'
}
foreach ($file in @('src\main.py', 'src\scene.py', 'tests\test_scene_integration.py', 'build.ps1')) {
    if (-not (Test-Path -LiteralPath (Join-Path $repo $file) -PathType Leaf)) {
        throw "Incomplete checkout: missing $file"
    }
}

# No project .build, dist or application settings are used for output.
$tempRoot = (Get-Item -LiteralPath ([IO.Path]::GetTempPath())).FullName
$work = Join-Path $tempRoot ('Inhue-verify-' + [guid]::NewGuid().ToString('N'))
$null = New-Item -Path $work -ItemType Directory
$report = [ordered]@{
    startedUtc = [DateTime]::UtcNow.ToString('o')
    status = 'failed'
    phase = 'setup'
    unitTests = $null
    packagedSelfTest = 'not-run'
    sha256 = $null
    liveApplications = 'not-verified'
}
$before = @{}
$dirs = @{
    USERPROFILE = 'profile'; HOME = 'profile'; APPDATA = 'profile\AppData\Roaming'
    LOCALAPPDATA = 'profile\AppData\Local'; CODEX_HOME = 'profile\codex-fixture'
    TEMP = 'temp'; TMP = 'temp'; PYINSTALLER_CONFIG_DIR = 'pyinstaller'
}
$vars = @('PYTHONPATH','PYTHONHOME','PYTHONDONTWRITEBYTECODE','PYTHONNOUSERSITE','PYTHONUTF8','PYSTRAY_BACKEND')
foreach ($key in (@($dirs.Keys) + $vars)) {
    $before[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
}
Write-Host "Inhue verification directory: $work"
try {
    foreach ($key in $dirs.Keys) {
        $dir = Join-Path $work $dirs[$key]
        $null = [IO.Directory]::CreateDirectory($dir)
        [Environment]::SetEnvironmentVariable($key, $dir, 'Process')
    }
    foreach ($key in @('PYTHONPATH','PYTHONHOME','PYSTRAY_BACKEND')) {
        [Environment]::SetEnvironmentVariable($key, $null, 'Process')
    }
    $env:PYTHONDONTWRITEBYTECODE = '1'
    $env:PYTHONNOUSERSITE = '1'
    $env:PYTHONUTF8 = '1'

    $report.phase = 'unittest'
    $driver = Join-Path $work 'run_suite.py'
    $results = Join-Path $work 'suite.json'
    @'
from pathlib import Path
import json, sys, unittest
repo, workspace = map(Path, sys.argv[1:3])
suite = unittest.defaultTestLoader.discover(str(repo / "tests"))
with (workspace / "suite.log").open("w", encoding="utf-8") as log:
    result = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
counts = dict(ran=result.testsRun, failures=len(result.failures),
              errors=len(result.errors), skipped=len(result.skipped),
              expectedFailures=len(result.expectedFailures),
              unexpectedSuccesses=len(result.unexpectedSuccesses))
(workspace / "suite.json").write_text(json.dumps(counts), encoding="utf-8")
print(json.dumps(counts))
sys.exit(0 if result.wasSuccessful() and result.testsRun > len(result.skipped) else 1)
'@ | Set-Content -LiteralPath $driver -Encoding ASCII

    & $pythonExe -I -B -X utf8 $driver $repo $work
    $testExit = $LASTEXITCODE
    if (Test-Path -LiteralPath $results -PathType Leaf) {
        $report.unitTests = Get-Content -LiteralPath $results -Raw | ConvertFrom-Json
    }
    if (($testExit -ne 0) -or ($null -eq $report.unitTests)) {
        throw "Tests failed or incomplete. Check $work\suite.log and console output."
    }

    if ($Build) {
        $report.phase = 'build-and-self-test'
        $report.packagedSelfTest = 'not-confirmed'
        $out = Join-Path $work 'dist'
        $scratch = Join-Path $work 'build'
        & (Join-Path $repo 'build.ps1') -Verify -Python $pythonExe -Scratch $scratch -Destination $out
        if ($LASTEXITCODE -ne 0) { throw 'Build helper or verification failed.' }
        $exe = Join-Path $out 'Inhue.exe'
        $report.sha256 = (Get-FileHash -Algorithm SHA256 -LiteralPath $exe).Hash
        $report.packagedSelfTest = 'passed'
    }
    $report.phase = 'complete'
    $report.status = if ($report.unitTests.skipped -gt 0) { 'passed-with-skips' } else { 'passed' }
} finally {
    foreach ($key in $before.Keys) {
        [Environment]::SetEnvironmentVariable($key, $before[$key], 'Process')
    }
    $report.finishedUtc = [DateTime]::UtcNow.ToString('o')
    $report | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $work 'report.json') -Encoding UTF8
    Write-Host "Summary: $work\report.json"
}
