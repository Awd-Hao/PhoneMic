# Development helper: dump the interesting manifest fields from the built APK.
# Usage: powershell -ExecutionPolicy Bypass -File android\manifest_check.ps1
#
# NOTE: ASCII-only on purpose - Windows PowerShell 5.1 reads .ps1 as ANSI when
#       there is no UTF-8 BOM, which corrupts non-ASCII and breaks parsing.

$ErrorActionPreference = "Stop"

$repo = Split-Path -Parent $PSScriptRoot
$apk = Join-Path $repo "dist\PhoneMic.apk"
if (-not (Test-Path $apk)) {
    throw "APK not found: $apk  (run android\build_apk.ps1 first)"
}

$sdk = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { Join-Path $repo ".toolchain\android-sdk" }
$buildTools = Join-Path $sdk "build-tools"
if (-not (Test-Path $buildTools)) {
    throw "Android build-tools not found under $sdk  (set ANDROID_HOME or run android\build_apk.ps1)"
}
$bt = Get-ChildItem $buildTools -Directory | Sort-Object Name -Descending | Select-Object -First 1
$aapt = Join-Path $bt.FullName "aapt.exe"
$aapt2 = Join-Path $bt.FullName "aapt2.exe"

Write-Output "=== manifest: things that matter on Android 14/15 ==="
$tree = & $aapt2 dump xmltree --file AndroidManifest.xml $apk 2>$null | Out-String
foreach ($k in @("uses-sdk", "minSdkVersion", "targetSdkVersion", "foregroundServiceType", "exported",
                 "usesCleartextTraffic", "networkSecurityConfig", "FOREGROUND_SERVICE", "POST_NOTIFICATIONS",
                 "RECORD_AUDIO", "WAKE_LOCK", "stopWithTask")) {
    $hit = ($tree -split "`n" | Select-String -Pattern $k -SimpleMatch | Select-Object -First 1)
    if ($hit) { Write-Output ("  {0,-24} {1}" -f $k, $hit.Line.Trim()) }
    else { Write-Output ("  {0,-24} (not present)" -f $k) }
}

Write-Output ""
Write-Output "=== badging summary ==="
& $aapt dump badging $apk 2>$null |
    Select-String -Pattern "^package:|sdkVersion|targetSdk|launchable|application-label:|native-code|^uses-permission" |
    Select-Object -First 14
