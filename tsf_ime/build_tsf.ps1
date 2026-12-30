# Compile MinimalIME_TSF_x64.dll and MinimalIME_TSF_x86.dll using Visual Studio 2022 Build Tools
$ErrorActionPreference = "Stop"
$tsfDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$pkgDir = Join-Path (Split-Path -Parent $tsfDir) "MinimalIME"
New-Item -ItemType Directory -Force -Path $pkgDir | Out-Null

$vswhere = "C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe"
if (-not (Test-Path $vswhere)) {
    throw "vswhere.exe not found; Visual Studio Build Tools may still be installing."
}
$vsPath = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vsPath) {
    throw "MSVC C++ Build Tools installation not found."
}
Write-Output "Found VS Build Tools: $vsPath"

function Build-Arch($arch, $vcvars, $outDll) {
    Write-Output "Building $arch -> $outDll ..."
    if (Test-Path $outDll) {
        try {
            Remove-Item $outDll -Force -ErrorAction Stop
        } catch {
            $old = "$outDll.old.$(Get-Date -Format 'HHmmss')"
            Rename-Item -Path $outDll -NewName (Split-Path -Leaf $old) -Force
        }
    }
    $bat = Join-Path $vsPath "VC\Auxiliary\Build\$vcvars"
    $src = Join-Path $tsfDir "MinimalIME_TSF.cpp"
    $def = Join-Path $tsfDir "MinimalIME_TSF.def"
    $obj = Join-Path $tsfDir "MinimalIME_TSF_$arch.obj"
    $cmd = "call `"$bat`" && cl /nologo /utf-8 /LD /O2 /MT /EHsc /DUNICODE /D_UNICODE `"$src`" /Fo`"$obj`" /Fe`"$outDll`" /link /DEF:`"$def`" ole32.lib advapi32.lib user32.lib uuid.lib"
    cmd.exe /c $cmd
    if ($LASTEXITCODE -ne 0) {
        throw "Build failed for $arch (exit $LASTEXITCODE)"
    }
}

Build-Arch "x64" "vcvars64.bat" (Join-Path $pkgDir "MinimalIME_TSF_x64.dll")
Build-Arch "x86" "vcvars32.bat" (Join-Path $pkgDir "MinimalIME_TSF_x86.dll")

# Clean temporary build artifacts
Remove-Item "$tsfDir\*.obj", "$pkgDir\*.lib", "$pkgDir\*.exp" -Force -ErrorAction SilentlyContinue

Get-Item (Join-Path $pkgDir "MinimalIME_TSF_*.dll") | Select-Object Name, Length
Write-Output "TSF_BUILD_SUCCESS"
