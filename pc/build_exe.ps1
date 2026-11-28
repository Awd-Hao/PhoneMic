# Builds the PC executable (PhoneMic.exe) with PyInstaller, verifies it really
# launches, and syncs it to ..\dist\PhoneMic-PC.
#
# Usage:  powershell -ExecutionPolicy Bypass -File build_exe.ps1
# Output: dist\PhoneMic\PhoneMic.exe  and  ..\dist\PhoneMic-PC\
#
# NOTE: ASCII-only on purpose. Windows PowerShell 5.1 reads .ps1 as ANSI when
#       there is no UTF-8 BOM, so non-ASCII characters corrupt the script and
#       break parsing. Chinese text belongs in the Python sources, not here.

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $here
$venvDir = Join-Path $repo ".venv"
$venvPy = Join-Path $venvDir "Scripts\python.exe"

function Find-Python {
    $candidates = @()
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -and $cmd.Source -notlike "*WindowsApps*") { $candidates += $cmd.Source }
    $candidates += @(
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python310\python.exe",
        "C:\Python313\python.exe",
        "C:\Python312\python.exe",
        "C:\Python311\python.exe"
    )
    foreach ($c in $candidates) {
        if ($c -and (Test-Path $c)) { return $c }
    }
    return $null
}

# 1) Virtual environment
if (-not (Test-Path $venvPy)) {
    Write-Host "[1/5] creating virtual environment .venv"
    $py = Find-Python
    if (-not $py) { throw "Python 3.9+ not found. Install Python and tick 'Add python.exe to PATH'." }
    Write-Host "      using: $py"
    & $py -m venv $venvDir
    if (-not (Test-Path $venvPy)) { throw "failed to create venv" }
} else {
    Write-Host "[1/5] virtual environment already exists"
}

# 2) Dependencies
Write-Host "[2/5] installing dependencies (sounddevice / numpy / pyinstaller)"
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& $venvPy -m pip install --upgrade pip --quiet 2>&1 | ForEach-Object { Write-Host $_ }
& $venvPy -m pip install --quiet sounddevice numpy pyinstaller 2>&1 | ForEach-Object { Write-Host $_ }
$ErrorActionPreference = $prevEap

# 3) Freeze
#    PyInstaller logs to stderr; relax the preference so it is not treated as fatal.
Write-Host "[3/5] freezing to exe"
$ErrorActionPreference = "Continue"
Push-Location $here
try {
    & $venvPy -m PyInstaller --clean --noconfirm build_exe.spec 2>&1 | ForEach-Object { Write-Host $_ }
    $code = $LASTEXITCODE
}
finally {
    Pop-Location
    $ErrorActionPreference = $prevEap
}
if ($code -ne 0) { throw "PyInstaller failed (exit code $code)" }

# 4) Verify the artifact really runs.
#    Checking "the file exists" is NOT enough: the delivery folder once got
#    polluted by a nested copy, leaving _internal half old / half new with
#    base_library.zip missing - the exe then died instantly with a
#    "Python path configuration" error and the build still reported success.
Write-Host "[4/5] verifying the frozen exe"
$exe = Join-Path $here "dist\PhoneMic\PhoneMic.exe"
if (-not (Test-Path $exe)) { throw "expected $exe but it does not exist" }
$internal = Join-Path $here "dist\PhoneMic\_internal"
if (-not (Test-Path (Join-Path $internal "base_library.zip"))) {
    throw "_internal is incomplete (base_library.zip missing) - the exe cannot start"
}
$MB = [math]::Round((Get-Item $exe).Length / 1MB, 1)
$totalMB = [math]::Round(((Get-ChildItem (Join-Path $here "dist\PhoneMic") -Recurse -File |
    Measure-Object Length -Sum).Sum / 1MB), 1)

$outLog = Join-Path $env:TEMP "phonemic_build_check.txt"
$errLog = "$outLog.err"
Remove-Item $outLog, $errLog -Force -ErrorAction SilentlyContinue
$proc = Start-Process -FilePath $exe -ArgumentList "--list-devices" -PassThru -Wait `
    -RedirectStandardOutput $outLog -RedirectStandardError $errLog
if ($proc.ExitCode -ne 0) {
    $err = Get-Content $errLog -Raw -ErrorAction SilentlyContinue
    throw "smoke test failed (exit code $($proc.ExitCode)): $err"
}
$head = (Get-Content $outLog -TotalCount 2 -ErrorAction SilentlyContinue) -join " | "
if (-not $head) { throw "smoke test produced no output - runtime dependencies are missing" }
Write-Host "  exe: $MB MB, folder total $totalMB MB"
Write-Host "  smoke test OK: $head"

# 5) Sync to the unified delivery folder (..\dist\PhoneMic-PC).
#    Must use robocopy: Copy-Item nests the source INSIDE an existing target,
#    mixing old and new files. That is exactly what broke the exe before.
Write-Host "[5/5] syncing to dist\PhoneMic-PC"
$deliver = Join-Path $repo "dist\PhoneMic-PC"
if (Test-Path $deliver) { Remove-Item $deliver -Recurse -Force }
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $deliver) | Out-Null
robocopy (Join-Path $here "dist\PhoneMic") $deliver /E /NFL /NDL /NJH /NJS /NP | Out-Null
$rc = $LASTEXITCODE
if ($rc -gt 7) { throw "robocopy failed (exit code $rc)" }
if (-not (Test-Path (Join-Path $deliver "PhoneMic.exe"))) { throw "delivery folder has no exe" }
if (-not (Test-Path (Join-Path $deliver "_internal\base_library.zip"))) {
    throw "delivery folder _internal is incomplete after sync"
}
$dExe = Join-Path $deliver "PhoneMic.exe"
# smoke test the delivered copy too - that is the one the user double-clicks
$proc2 = Start-Process -FilePath $dExe -ArgumentList "--list-devices" -PassThru -Wait `
    -RedirectStandardOutput $outLog -RedirectStandardError $errLog
if ($proc2.ExitCode -ne 0) {
    throw "delivered copy failed its smoke test (exit code $($proc2.ExitCode))"
}
Write-Host "  delivered copy OK: $dExe"

Write-Host ""
Write-Host "DONE: $dExe  ($MB MB, folder total $totalMB MB)"
Write-Host "Run it as Administrator so Windows Firewall lets the phone connect (UAC asks once)."
exit 0
