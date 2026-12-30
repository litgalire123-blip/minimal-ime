# Uninstall MinimalIME cleanly (unregisters TSF IME, stops processes, removes shortcuts & startup entry)
$ErrorActionPreference = "SilentlyContinue"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

# Remove from Windows user input method list
$tip = "0804:{7F4E9A12-5B3C-4D8E-9A21-6C8F3E1D4B01}{7F4E9A12-5B3C-4D8E-9A21-6C8F3E1D4B02}"
$langs = Get-WinUserLanguageList
foreach ($l in $langs) {
    if ($l.InputMethodTips -contains $tip) {
        $l.InputMethodTips.Remove($tip) | Out-Null
    }
}
Set-WinUserLanguageList $langs -Force

# Unregister TSF COM DLLs (prompts UAC if not admin)
$unreg = Join-Path $root "tsf_ime\unregister_tsf.ps1"
if (Test-Path $unreg) {
    powershell -NoProfile -ExecutionPolicy Bypass -File $unreg
}

Get-Process MinimalIME | Stop-Process -Force
Get-Process llama-server | Stop-Process -Force

Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "MinimalIME"
Remove-Item -Path (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\极简输入法") -Recurse -Force
$desktopPath = [Environment]::GetFolderPath("Desktop")
Remove-Item -Path (Join-Path $desktopPath "极简输入法.lnk") -Force

Write-Output "MinimalIME uninstalled cleanly."
