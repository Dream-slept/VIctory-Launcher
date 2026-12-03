# Portable V1.9.41 build helper for the extracted package.
# Layout expected:
#   SOURCE\build_portable.ps1   (this file)
#   BUILD_STAGE\...
$ErrorActionPreference = 'Stop'
$src = $PSScriptRoot
$stage = Join-Path (Split-Path -Parent $src) 'BUILD_STAGE'
if (-not (Test-Path -LiteralPath $stage)) {
    throw "BUILD_STAGE not found next to SOURCE: $stage"
}
$specSrc = Join-Path $src 'victory_v119.spec'
$spec = Join-Path $src 'victory_v119_portable.spec'
if (-not (Test-Path -LiteralPath $specSrc)) { throw "spec not found: $specSrc" }

$text = [IO.File]::ReadAllText($specSrc)
$replacement = "STAGE = r'" + $stage.Replace("'", "''") + "'"
$text = [regex]::Replace($text, "(?m)^STAGE\s*=.*$", $replacement)
[IO.File]::WriteAllText($spec, $text, (New-Object Text.UTF8Encoding $false))

$pyExe = ''
$pyArgs = @()
# 优先用带 Tk 9 的 Python（源码包自带 tcl9_data）。沙箱里的 3.13 没有
# 可用 Tcl，PyInstaller 会把 tkinter 整个排除，打出来的 EXE 无法启动。
$py314 = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python314\python.exe'
if (Test-Path -LiteralPath $py314) {
    & $py314 -c "import PyInstaller,tkinter; assert tkinter.TkVersion >= 9.0" 2>$null
    if ($LASTEXITCODE -eq 0) { $pyExe = $py314; $pyArgs = @() }
}
$py313 = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'
if (-not $pyExe -and (Test-Path -LiteralPath $py313)) {
    & $py313 -c "import PyInstaller" 2>$null
    if ($LASTEXITCODE -eq 0) { $pyExe = $py313; $pyArgs = @() }
}
if (-not $pyExe -and (Get-Command py -ErrorAction SilentlyContinue)) {
    # py launcher 在没装 3.13 时会往 stderr 写 "No suitable Python runtime"；
    # $ErrorActionPreference='Stop' 会把它当终止错误，这里必须吞掉再回退。
    try {
        & py -3.13 -c "import PyInstaller" 2>$null
        if ($LASTEXITCODE -eq 0) { $pyExe = 'py'; $pyArgs = @('-3.13') }
    } catch { $pyExe = '' }
}
if (-not $pyExe) {
    if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
        throw 'Python 3.13 not found. Install it and PyInstaller first.'
    }
    & python -c "import PyInstaller" 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller not installed. Run: python -m pip install pyinstaller' }
    $pyExe = 'python'
}

Push-Location $src
try {
    & $pyExe @pyArgs -m PyInstaller $spec --noconfirm --clean `
        --distpath (Join-Path $src 'dist') --workpath (Join-Path $src 'build_portable')
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed: $LASTEXITCODE" }
    Write-Host "BUILD OK: $(Join-Path $src 'dist\victory_v119.exe')"
} finally {
    Pop-Location
}
