# Register MinimalIME_TSF x64 & x86 into Windows System Input Method List (Win + Space)
# Requires Administrator elevation (prompts standard Windows UAC dialog).
$ErrorActionPreference = "Stop"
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

if (Test-Path $dll64) {
    # Grant ALL APPLICATION PACKAGES (UWP / Win11 Notepad / Edge) Read+Execute access
    icacls $dll64 /grant "*S-1-15-2-1:(RX)" /Q | Out-Null
    & "$env:SystemRoot\System32\regsvr32.exe" /s $dll64
    if ($LASTEXITCODE -ne 0) { throw "Failed to register x64 TSF DLL (code $LASTEXITCODE)" }
}
if (Test-Path $dll32) {
    icacls $dll32 /grant "*S-1-15-2-1:(RX)" /Q | Out-Null
    & "$env:SystemRoot\SysWOW64\regsvr32.exe" /s $dll32
    if ($LASTEXITCODE -ne 0) { throw "Failed to register x86 TSF DLL (code $LASTEXITCODE)" }
}
Write-Output "TSF_REGISTERED_SUCCESS"
