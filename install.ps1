# Install & Enable MinimalIME on Current Windows User (No Admin Required)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$exePath = Join-Path $root "MinimalIME\MinimalIME.exe"
$workDir = Join-Path $root "MinimalIME"

if (-not (Test-Path $exePath)) {
    throw "MinimalIME.exe not found at $exePath"
}

$wsh = New-Object -ComObject WScript.Shell

# 1. Start Menu Shortcut
$startMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\极简输入法"
New-Item -ItemType Directory -Force -Path $startMenuDir | Out-Null
$smLink = $wsh.CreateShortcut((Join-Path $startMenuDir "极简输入法.lnk"))
$smLink.TargetPath = $exePath
$smLink.WorkingDirectory = $workDir
$smLink.Description = "极简输入法 (Qwen3 本地精准拼音预测)"
$smLink.IconLocation = "$exePath,0"
$smLink.Save()

# 2. Desktop Shortcut
$desktopPath = [Environment]::GetFolderPath("Desktop")
$dkLink = $wsh.CreateShortcut((Join-Path $desktopPath "极简输入法.lnk"))
$dkLink.TargetPath = $exePath
$dkLink.WorkingDirectory = $workDir
$dkLink.Description = "极简输入法 (Qwen3 本地精准拼音预测)"
$dkLink.IconLocation = "$exePath,0"
$dkLink.Save()

# 3. Remove forced global auto-start (user can toggle auto-start in Main Control Window)
Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "MinimalIME" -ErrorAction SilentlyContinue

# 4. Stop any previous instance and launch MinimalIME Control Window
Get-Process MinimalIME -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Get-Process llama-server -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 300
Start-Process -FilePath $exePath -WorkingDirectory $workDir

Write-Output "INSTALLED_AND_LAUNCHED: $exePath"
