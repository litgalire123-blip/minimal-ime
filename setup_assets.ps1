# One-click asset & dependency setup for MinimalIME on a fresh Windows PC
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

New-Item -ItemType Directory -Force -Path "$root\bin\llama", "$root\models", "$root\dicts", "$root\downloads" | Out-Null

Write-Host "[1/4] Creating Python environment & installing dependencies..."
uv venv "$root\.venv" --python 3.12 2>$null
if ($LASTEXITCODE -ne 0) { uv venv "$root\.venv" }
uv pip install --python "$root\.venv\Scripts\python.exe" pypinyin fastapi uvicorn httpx pyinstaller

Write-Host "[2/4] Downloading llama.cpp Windows CUDA 12.4..."
curl.exe -L --fail --retry 3 -o "$root\downloads\llama.zip" "https://github.com/ggml-org/llama.cpp/releases/download/b13810/llama-b13810-bin-win-cuda-12.4-x64.zip"
curl.exe -L --fail --retry 3 -o "$root\downloads\cudart.zip" "https://github.com/ggml-org/llama.cpp/releases/download/b13810/cudart-llama-bin-win-cuda-12.4-x64.zip"
Expand-Archive -Path "$root\downloads\llama.zip" -DestinationPath "$root\bin\llama" -Force
Expand-Archive -Path "$root\downloads\cudart.zip" -DestinationPath "$root\bin\llama" -Force
Remove-Item "$root\downloads" -Recurse -Force

Write-Host "[3/4] Downloading Qwen3-0.6B-Base.Q4_K_M.gguf (378 MB)..."
$modelPath = "$root\models\Qwen3-0.6B-Base.Q4_K_M.gguf"
curl.exe -L --fail --retry 3 -o $modelPath "https://huggingface.co/mradermacher/Qwen3-0.6B-Base-GGUF/resolve/main/Qwen3-0.6B-Base.Q4_K_M.gguf"
if ($LASTEXITCODE -ne 0) {
    curl.exe -L --fail --retry 3 -o $modelPath "https://hf-mirror.com/mradermacher/Qwen3-0.6B-Base-GGUF/resolve/main/Qwen3-0.6B-Base.Q4_K_M.gguf"
}

Write-Host "[4/4] Downloading rime-ice + moegirl dictionaries & building SQLite index..."
$dictFiles = @(
    @{ name="8105.dict.yaml"; url="https://raw.githubusercontent.com/iDvel/rime-ice/main/cn_dicts/8105.dict.yaml" },
    @{ name="base.dict.yaml"; url="https://raw.githubusercontent.com/iDvel/rime-ice/main/cn_dicts/base.dict.yaml" },
    @{ name="ext.dict.yaml"; url="https://raw.githubusercontent.com/iDvel/rime-ice/main/cn_dicts/ext.dict.yaml" },
    @{ name="others.dict.yaml"; url="https://raw.githubusercontent.com/iDvel/rime-ice/main/cn_dicts/others.dict.yaml" },
    @{ name="moegirl.dict.yaml"; url="https://github.com/outloudvi/mw2fcitx/releases/download/20261211/moegirl.dict.yaml" }
)
foreach ($f in $dictFiles) {
    curl.exe -sSL --fail --retry 3 -o (Join-Path "$root\dicts" $f.name) $f.url
}
& "$root\.venv\Scripts\python.exe" "$root\server\word_dict.py"

Write-Host "Setup complete! Run .\build_all.ps1 next to package MinimalIME."
