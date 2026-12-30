# Unregister MinimalIME_TSF x64 & x86 from Windows System Input Method List
$ErrorActionPreference = "SilentlyContinue"
$tsfDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$pkgDir = Join-Path (Split-Path -Parent $tsfDir) "MinimalIME"
$dll64 = Join-Path $pkgDir "MinimalIME_TSF_x64.dll"
$dll32 = Join-Path $pkgDir "MinimalIME_TSF_x86.dll"

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Start-Process powershell.exe -Verb RunAs -Wait -ArgumentList @(
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $MyInvocation.MyCommand.Path
    )
    exit $LASTEXITCODE
}

if (Test-Path $dll64) { & "$env:SystemRoot\System32\regsvr32.exe" /u /s $dll64 }
if (Test-Path $dll32) { & "$env:SystemRoot\SysWOW64\regsvr32.exe" /u /s $dll32 }
Write-Output "TSF_UNREGISTERED_SUCCESS"
