param(
    [string]$Python = "python",
    [string]$Scratch = "$PSScriptRoot\.build",
    [string]$Destination = "$PSScriptRoot\dist",
    [switch]$Verify
)
$ErrorActionPreference="Stop"
$src=Join-Path $PSScriptRoot src
if ($Verify) {
    & $Python -B -X utf8 -m unittest discover -s "$PSScriptRoot\tests"
    if ($LASTEXITCODE) { throw "Test suite failed" }
}
New-Item -ItemType Directory -Force -Path $Scratch,$Destination | Out-Null
$probe=Join-Path $Scratch WallpaperQuery.exe
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:exe "/out:$probe" "$src\WallpaperQuery.cs"
if ($LASTEXITCODE) { throw "WallpaperQuery build failed" }
$libdir=& $Python -c "import materialyoucolor,pathlib;print(pathlib.Path(materialyoucolor.__file__).parents[1]/'materialyoucolor.libs')"
if ($LASTEXITCODE) { throw "Install requirements.txt first" }
$extra=@()
if (Test-Path -LiteralPath $libdir) { $extra+=@("--add-binary","$libdir\*.dll;materialyoucolor.libs") }
$versionFile=Join-Path $Scratch "Inhue-version.txt"
& $Python -B -X utf8 "$PSScriptRoot\tools\release_info.py" $versionFile
if ($LASTEXITCODE) { throw "Version resource generation failed" }
& $Python -m PyInstaller --version-file $versionFile --onefile --windowed --noconfirm --noupx --name Inhue --icon "$src\inhue.ico" --workpath "$Scratch\obj" --specpath $Scratch --distpath $Destination --hidden-import pystray._win32 --add-binary "$probe;." @extra "$src\main.py"
if ($LASTEXITCODE) { throw "PyInstaller build failed" }

$exe=Join-Path $Destination "Inhue.exe"
$info=(Get-Item -LiteralPath $exe).VersionInfo
if ($info.ProductVersion -ne "1.3.0" -or $info.FileVersion -ne "1.3.0") { throw "Incorrect Windows version metadata" }
if ($Verify) {
    $test=Start-Process -FilePath $exe -ArgumentList "--self-test" -WindowStyle Hidden -PassThru -Wait
    if ($test.ExitCode -ne 0) { throw "Packaged self-test failed: $($test.ExitCode)" }
    Write-Host "Packaged offline test passed."
}
Get-FileHash -Algorithm SHA256 -LiteralPath $exe
