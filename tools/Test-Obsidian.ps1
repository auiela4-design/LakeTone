# Windows 11 interactive test only. Run from a fresh PowerShell process.
param([Parameter(Mandatory)][string]$Inhue,
      [Parameter(Mandatory)][string]$Obsidian,
      [Parameter(Mandatory)][string]$Python,
      [Parameter(Mandatory)][string]$Scratch,
      [switch]$AllowFixtureScreenshots)
$ErrorActionPreference='Stop'
if (!$AllowFixtureScreenshots) {throw 'Test window capture requires permission'}
if (Get-Process -Name Obsidian -ErrorAction SilentlyContinue) {throw 'Another Obsidian session exists'}
$exe=(Get-Item -LiteralPath $Inhue).FullName
$app=(Get-Item -LiteralPath $Obsidian).FullName
$py=(Get-Item -LiteralPath $Python).FullName
if ((Get-Item -LiteralPath $exe).VersionInfo.ProductVersion -ne '1.3.0') {throw 'Inhue version'}
if ((Get-AuthenticodeSignature -LiteralPath $app).Status -ne 'Valid' -or
    (Get-Item -LiteralPath $app).VersionInfo.ProductName -ne 'Obsidian') {throw 'Unverified Obsidian'}
$root=Join-Path (Get-Item -LiteralPath $Scratch).FullName ('InhueQA-'+[guid]::NewGuid().ToString('N'))
$script=Join-Path $PSScriptRoot 'obsidian_window.py'
$vars=@{HOME='profile';USERPROFILE='profile';APPDATA='profile\Roaming';LOCALAPPDATA='profile\Local';TEMP='temp';TMP='temp';CODEX_HOME='profile\mock'}
$before=@{}
foreach($key in (@($vars.Keys)+@('INHUE_FIXTURE','INHUE_TEST_HOST'))){
    $before[$key]=[Environment]::GetEnvironmentVariable($key,'Process')
}
function Invoke-FixtureAction([string]$Stage) {
    & $py -I -B -X utf8 $script $Stage
    if ($LASTEXITCODE) {throw "Fixture step failed: $Stage"}
}
function Start-NotesFixture {
    $proc=Start-Process -FilePath $app -ArgumentList @(('--user-data-dir="'+$env:APPDATA+'\obsidian"'),'--disable-background-networking','--no-first-run','--force-device-scale-factor=1') -WorkingDirectory (Split-Path $app) -WindowStyle Normal -PassThru
    $proc.Id | Set-Content -Encoding Ascii -LiteralPath (Join-Path $root 'pid')
    Start-Sleep -Seconds 7
    return $proc
}
function Wait-FixtureFile([string]$Name){
    $limit=[DateTime]::UtcNow.AddSeconds(90)
    while(!(Test-Path -LiteralPath (Join-Path $lab $Name))){
        if($worker.HasExited -or [DateTime]::UtcNow -gt $limit){throw "No confirmation for $Name"}
        Start-Sleep -Milliseconds 250
    }
}
$notes=$null
$worker=$null
try {
    foreach($key in $vars.Keys){
        $dir=Join-Path $root $vars[$key]
        [void][IO.Directory]::CreateDirectory($dir)
        [Environment]::SetEnvironmentVariable($key,$dir,'Process')
    }
    $env:INHUE_FIXTURE=$root
    $env:INHUE_TEST_HOST=$app
    $lab=Join-Path $env:TEMP 'Inhue-Visual-1.2.1'
    Write-Host "Fixture: $root"
    $worker=Start-Process -FilePath $exe -ArgumentList '--self-test-scenes' -WindowStyle Hidden -PassThru
    Wait-FixtureFile 'InhueLab\.obsidian'
    Invoke-FixtureAction init
    $notes=Start-NotesFixture
    Invoke-FixtureAction original
    $appearance=Join-Path $lab 'InhueLab\.obsidian\appearance.json'
    $initial=(Get-FileHash -LiteralPath $appearance).Hash
    foreach($stage in 'A','B'){
        [void](New-Item -ItemType File -Path (Join-Path $lab "show-$stage"))
        Wait-FixtureFile "ready-$stage"
        Start-Sleep -Seconds 2
        Invoke-FixtureAction $stage
        $status=Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $lab 'Inhue\data\status.json') | ConvertFrom-Json
        $asset=Get-Item -LiteralPath $status.palette.scene_asset
        if($asset.DirectoryName -ne (Join-Path $lab 'Inhue\data\scenes')){throw 'Unexpected asset'}
        Copy-Item -LiteralPath $asset.FullName -Destination (Join-Path $root "master-$stage.png")
        if ((Get-FileHash -LiteralPath $appearance).Hash -ne $initial){throw 'Appearance changed'}
    }
    Invoke-FixtureAction close
    if (!$notes.WaitForExit(15000)){throw 'Test window did not close'}
    $notes=Start-NotesFixture
    Invoke-FixtureAction restart
    [void](New-Item -ItemType File -Path (Join-Path $lab 'withdraw'))
    Wait-FixtureFile restored
    Start-Sleep -Seconds 2
    Invoke-FixtureAction withdraw
    if ((Get-FileHash -LiteralPath $appearance).Hash -ne $initial){throw 'Appearance changed'}
    if (!$worker.WaitForExit(30000) -or $worker.ExitCode -ne 0){throw 'Fixture failed'}
    Write-Host 'Capture complete. Inspect the images separately.'
} finally {
    try {
        if($notes -and !$notes.HasExited){
            Invoke-FixtureAction close
            [void]$notes.WaitForExit(15000)
        }
    } finally {
        foreach($key in $before.Keys){[Environment]::SetEnvironmentVariable($key,$before[$key],'Process')}
    }
}
