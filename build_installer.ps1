param([switch]$TestUpgrade)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
function Run([string]$tool, [string[]]$params) {
    & $tool @params
    if ($LASTEXITCODE) { throw "$tool failed ($LASTEXITCODE)" }
}
# Use the package version for the installer filename, Windows metadata and checksums.
$version = python -c "from syno_bridge import __version__; print(__version__)"
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid version' }
$iscc = @($env:ISCC, (Get-Command ISCC.exe -ErrorAction Ignore).Source,
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") |
    Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
if (!$iscc) { throw 'Set ISCC to the path of Inno Setup 6 ISCC.exe' }
Run python @('make_version_file.py')
Run python @('-m','PyInstaller','--noconfirm','--clean','--onefile','--windowed',
    '--name','SynoTorrentBridge','--icon','icon.ico','--add-data','icon.ico;.', '--hidden-import','pystray._win32','--version-file','version_info.txt','main.py')
Run $iscc @("/DVersion=$version",'installer.iss')
$files = @('SynoTorrentBridge.exe',"SynoTorrentBridge-Setup-$version.exe")
$files | ForEach-Object { (Get-FileHash "dist\$_").Hash.ToLower() + '  ' + $_ } |
    Set-Content dist\SHA256SUMS.txt -Encoding ascii
if ($TestUpgrade) {
    Run $iscc @('/DSmoke',"/DVersion=$version",'installer.iss')
    & "$PSScriptRoot\tests\installer_runtime.ps1" -Version $version
}
