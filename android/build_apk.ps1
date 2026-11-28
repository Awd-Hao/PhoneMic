# Requires: nothing. Builds the Android release APK from source.
#
# Usage:  powershell -ExecutionPolicy Bypass -File build_apk.ps1
# Output: ..\dist\PhoneMic.apk
#
# NOTE: This script is intentionally ASCII-only. Windows PowerShell 5.1 reads
#       .ps1 files as ANSI unless they have a UTF-8 BOM, which corrupts non-ASCII
#       characters and breaks parsing. Keeping it ASCII makes it encoding-proof.

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $here
$toolchain = Join-Path $repo ".toolchain"

# 1) Toolchain (JDK17 + Android SDK + Gradle 8.7). Downloaded only if missing.
$gradleBat = Join-Path $toolchain "gradle-8.7\bin\gradle.bat"
if (-not (Test-Path $gradleBat)) {
    Write-Host "[toolchain] not found, downloading JDK17 / Android SDK / Gradle (about 500MB, first run only)"
    & (Join-Path $repo "tools\install_android_toolchain.ps1") -Root $repo -Toolchain $toolchain
}

$env:JAVA_HOME = Join-Path $toolchain "jdk17"
$env:ANDROID_HOME = Join-Path $toolchain "android-sdk"
$env:ANDROID_SDK_ROOT = $env:ANDROID_HOME
$env:GRADLE_USER_HOME = Join-Path $toolchain "gradle-home"
$env:Path = "$env:JAVA_HOME\bin;$env:Path"

if (-not (Test-Path $gradleBat)) { throw "gradle not found at $gradleBat" }

# 2) Compile.
#    Gradle writes ordinary warnings to stderr. Under $ErrorActionPreference="Stop"
#    PowerShell turns native stderr into a NativeCommandError and aborts, so we
#    relax the preference for the duration of the native call.
Write-Host "[build] assembleRelease"
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
Push-Location $here
try {
    & $gradleBat --no-daemon assembleRelease --console=plain 2>&1 | ForEach-Object { Write-Host $_ }
    $code = $LASTEXITCODE
}
finally {
    Pop-Location
    $ErrorActionPreference = $prevEap
}
if ($code -ne 0) { throw "gradle build failed (exit code $code)" }

# 3) Collect the artifact.
$apk = Get-ChildItem (Join-Path $here "app\build\outputs\apk\release") -Filter "*.apk" -ErrorAction SilentlyContinue |
        Select-Object -First 1
if (-not $apk) { throw "no APK produced" }

$dist = Join-Path $repo "dist"
New-Item -ItemType Directory -Force -Path $dist | Out-Null
$out = Join-Path $dist "PhoneMic.apk"
Copy-Item $apk.FullName $out -Force

Write-Host ""
Write-Host ("DONE: {0}  ({1:N1} MB)" -f $out, ((Get-Item $out).Length / 1MB))
Write-Host "Copy the APK to your phone and install it (allow unknown sources once)."
