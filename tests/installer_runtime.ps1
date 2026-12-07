# Regression test for an update launched by an older PyInstaller onefile app.
# Only use the installer built with /DSmoke, which isolates Windows integration.
param([Parameter(Mandatory)][string]$Version)
$ErrorActionPreference = 'Stop'
$setup = (Resolve-Path "dist\SynoTorrentBridge-Sandbox-Setup-$Version.exe").Path
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\SynoTorrentBridge-Sandbox.User_is1'
if (Test-Path $key) { throw 'A sandbox install already exists' }
$dir = Join-Path ([IO.Path]::GetTempPath()) ("Bridge Test " + [guid]::NewGuid())
$exe = Join-Path $dir 'SynoTorrentBridge.exe'
$uninstall = Join-Path $dir 'unins000.exe'
function Run-Setup([string]$Path, [string[]]$Options) {
    $p = Start-Process -FilePath $Path -WindowStyle Hidden -PassThru -ArgumentList $Options
    if (!$p.WaitForExit(90000)) { throw "Timed out: $Path" }
    if ($p.ExitCode) { throw "Installer exit code $($p.ExitCode)" }
}
$flags = @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART')
$install = $flags + @('/DIR="' + $dir + '"')
$old = @{}
foreach ($keyName in 'APPDATA','_PYI_ARCHIVE_FILE','_PYI_PARENT_PROCESS_LEVEL','_PYI_APPLICATION_HOME_DIR','PYINSTALLER_RESET_ENVIRONMENT') {
    $old[$keyName] = [Environment]::GetEnvironmentVariable($keyName)
}
try {
    $env:APPDATA = Join-Path $dir 'profile'
    Run-Setup $setup $install
    if (!(Test-Path "$dir\bridge-install.ini")) { throw 'Missing installer marker' }
    # The old onefile bootloader already removed its temporary Python DLL.
    $env:PYINSTALLER_RESET_ENVIRONMENT = $null
    $env:_PYI_ARCHIVE_FILE = $exe
    $env:_PYI_PARENT_PROCESS_LEVEL = '1'
    $env:_PYI_APPLICATION_HOME_DIR = Join-Path $dir '_MEI_gone'
    Run-Setup $setup ($install + '/UPDATE=1')
    if ((Get-FileHash $exe).Hash -ne (Get-FileHash dist\SynoTorrentBridge.exe).Hash) { throw 'Unexpected binary' }
    if (!(Test-Path "$dir\profile\SynoTorrentBridge\bridge.log")) { throw 'Helper did not start' }
    Write-Host 'Setup helper launched with a fresh Python runtime.'
} finally {
    foreach ($name in $old.Keys) { [Environment]::SetEnvironmentVariable($name, $old[$name]) }
    if (Test-Path $uninstall) {
        $env:APPDATA = Join-Path $dir 'profile'
        try { Run-Setup $uninstall $flags } finally { $env:APPDATA = $old['APPDATA'] }
    }
}
