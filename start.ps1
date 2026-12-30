# One-click launcher for Minimal Pinyin IME (Qwen3-0.6B-Base + RTX 4060 CUDA)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$llamaExe = Join-Path $root "bin\llama\llama-server.exe"
$modelPath = Join-Path $root "models\Qwen3-0.6B-Base.Q8_0.gguf"
$pyExe = Join-Path $root ".venv\Scripts\python.exe"

Write-Host "[1/2] Starting llama-server (Qwen3-0.6B-Base on CUDA, port 8081)..." -ForegroundColor White
$llamaProc = Start-Process -FilePath $llamaExe -ArgumentList @(
    "-m", $modelPath,
    "-ngl", "99",
    "-c", "2048",
    "--parallel", "4",
    "--host", "127.0.0.1",
    "--port", "8081",
    "--flash-attn", "on",
    "--kv-unified",
    "--cache-reuse", "64"
) -PassThru -NoNewWindow

try {
    Write-Host "[2/2] Starting Minimal IME API + Web UI (http://127.0.0.1:8080)..." -ForegroundColor White
    & $pyExe -m uvicorn app:app --app-dir (Join-Path $root "server") --host 127.0.0.1 --port 8080
} finally {
    if ($llamaProc -and -not $llamaProc.HasExited) {
        Stop-Process -Id $llamaProc.Id -Force -ErrorAction SilentlyContinue
    }
}
