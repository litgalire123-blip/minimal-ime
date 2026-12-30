# Build MinimalIME.exe + Native C++ Windows TSF COM DLLs (x64 & x86)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$pyi = Join-Path $root ".venv\Scripts\pyinstaller.exe"
$pkg = Join-Path $root "MinimalIME"

Get-Process MinimalIME, llama-server -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 300

& $pyi --noconfirm --clean --onedir --noconsole `
  --name MinimalIME `
  --paths "$root\ime_app" `
  --paths "$root\server" `
  --hidden-import pinyin_engine `
  --hidden-import word_dict `
  --hidden-import user_memory `
  --hidden-import tsf_bridge `
  --collect-data pypinyin `
  --exclude-module fastapi `
  --exclude-module uvicorn `
  --exclude-module starlette `
  --exclude-module pydantic `
  --exclude-module httpx `
  --exclude-module httpcore `
  --exclude-module anyio `
  --distpath "$root\dist_build" `
  --workpath "$root\build_tmp" `
  --specpath "$root\build_tmp" `
  "$root\ime_app\main.py"

New-Item -ItemType Directory -Force -Path "$pkg\bin\llama", "$pkg\models", "$pkg\dicts" | Out-Null
if (Test-Path "$pkg\_internal") { Remove-Item "$pkg\_internal" -Recurse -Force }
Copy-Item "$root\dist_build\MinimalIME\MinimalIME.exe" "$pkg\MinimalIME.exe" -Force
Move-Item "$root\dist_build\MinimalIME\_internal" "$pkg\_internal"
Remove-Item "$root\dist_build", "$root\build_tmp" -Recurse -Force -ErrorAction SilentlyContinue

Copy-Item "$root\bin\llama\*" "$pkg\bin\llama\" -Recurse -Force
Copy-Item "$root\models\Qwen3-0.6B-Base.Q4_K_M.gguf" "$pkg\models\" -Force
Copy-Item "$root\dicts\lexicon.sqlite" "$pkg\dicts\" -Force
Copy-Item "$root\dicts\hot_slang.dict.yaml" "$pkg\dicts\" -Force

powershell -NoProfile -ExecutionPolicy Bypass -File "$root\tsf_ime\build_tsf.ps1"
Write-Host "Build complete! Run .\tsf_ime\register_tsf.ps1 and .\install.ps1 to install."
