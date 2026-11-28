# Downloads JDK 17 + Android SDK (cmdline-tools, platform-34, build-tools 34.0.0)
# + Gradle 8.7 into <repo>\.toolchain so the APK can be built without Android Studio.
#
# Usage: powershell -ExecutionPolicy Bypass -File install_android_toolchain.ps1
#
# NOTE: ASCII-only on purpose (PowerShell 5.1 reads .ps1 as ANSI without a BOM).

param(
    [string]$Root = (Split-Path -Parent $PSScriptRoot),
    [string]$Toolchain = ""
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

if (-not $Toolchain) { $Toolchain = Join-Path $Root ".toolchain" }
$dl = Join-Path $Toolchain "downloads"
New-Item -ItemType Directory -Force -Path $dl, $Toolchain | Out-Null

$env:JAVA_HOME = Join-Path $Toolchain "jdk17"
$sdk = Join-Path $Toolchain "android-sdk"
$env:ANDROID_HOME = $sdk
$env:ANDROID_SDK_ROOT = $sdk

function Get-RemoteFile([string]$Url, [string]$Out) {
    if (Test-Path $Out) {
        $len = (Get-Item $Out).Length
        if ($len -gt 1MB) {
            Write-Host ("[skip] {0} already downloaded ({1:N1} MB)" -f [IO.Path]::GetFileName($Out), ($len / 1MB))
            return
        }
    }
    Write-Host "[get ] $Url"
    $sw = [Diagnostics.Stopwatch]::StartNew()
    Invoke-WebRequest -Uri $Url -OutFile $Out -UseBasicParsing -TimeoutSec 3600
    $sw.Stop()
    Write-Host ("[done] {0}  {1:N1} MB in {2:N0}s" -f [IO.Path]::GetFileName($Out),
        ((Get-Item $Out).Length / 1MB), $sw.Elapsed.TotalSeconds)
}

# ------------------------------------------------------------------ 1. JDK 17
if (-not (Test-Path (Join-Path $env:JAVA_HOME "bin\javac.exe"))) {
    $jdkZip = Join-Path $dl "jdk17.zip"
    Get-RemoteFile "https://api.adoptium.net/v3/binary/latest/17/ga/windows/x64/jdk/hotspot/normal/eclipse" $jdkZip
    Write-Host "[ext ] jdk17"
    Remove-Item (Join-Path $Toolchain "jdk17") -Recurse -Force -ErrorAction SilentlyContinue
    Expand-Archive -Path $jdkZip -DestinationPath $Toolchain -Force
    $inner = Get-ChildItem $Toolchain -Directory | Where-Object { $_.Name -like "jdk-17*" } | Select-Object -First 1
    if ($inner) { Move-Item $inner.FullName (Join-Path $Toolchain "jdk17") }
}
Write-Host "[ok  ] JAVA_HOME = $env:JAVA_HOME"
& (Join-Path $env:JAVA_HOME "bin\java.exe") -version

# --------------------------------------------------- 2. Android cmdline-tools
$cmdlineTools = Join-Path $sdk "cmdline-tools\latest"
if (-not (Test-Path (Join-Path $cmdlineTools "bin\sdkmanager.bat"))) {
    $clZip = Join-Path $dl "cmdline-tools.zip"
    Get-RemoteFile "https://dl.google.com/android/repository/commandlinetools-win-11076708_latest.zip" $clZip
    $tmp = Join-Path $dl "cl-extract"
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
    Expand-Archive -Path $clZip -DestinationPath $tmp -Force
    New-Item -ItemType Directory -Force -Path (Join-Path $sdk "cmdline-tools") | Out-Null
    Remove-Item $cmdlineTools -Recurse -Force -ErrorAction SilentlyContinue
    Move-Item (Join-Path $tmp "cmdline-tools") $cmdlineTools
}
Write-Host "[ok  ] sdkmanager = $cmdlineTools\bin\sdkmanager.bat"

# ----------------------------------------------------------- 3. SDK packages
# sdkmanager prints progress to stderr; relax the preference while calling it.
$sdkmanager = Join-Path $cmdlineTools "bin\sdkmanager.bat"
$yes = ("y`n" * 40)
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    $yes | & $sdkmanager --sdk_root=$sdk --licenses 2>&1 | Out-Null
    foreach ($p in @("platform-tools", "platforms;android-34", "build-tools;34.0.0")) {
        Write-Host "[sdk ] installing $p"
        $yes | & $sdkmanager --sdk_root=$sdk $p 2>&1 | Select-Object -Last 1
    }
    & $sdkmanager --sdk_root=$sdk --list_installed 2>&1 | Select-Object -First 20
}
finally {
    $ErrorActionPreference = $prevEap
}

# -------------------------------------------------------------- 4. Gradle 8.7
$gradleHome = Join-Path $Toolchain "gradle-8.7"
if (-not (Test-Path (Join-Path $gradleHome "bin\gradle.bat"))) {
    $gZip = Join-Path $dl "gradle-8.7-bin.zip"
    Get-RemoteFile "https://services.gradle.org/distributions/gradle-8.7-bin.zip" $gZip
    Write-Host "[ext ] gradle"
    Expand-Archive -Path $gZip -DestinationPath $Toolchain -Force
}
Write-Host "[ok  ] gradle  = $gradleHome\bin\gradle.bat"

# ------------------------------------------------- 5. local.properties for AGP
# Escape backslashes: local.properties uses java.util.Properties syntax.
$sdkEscaped = $sdk -replace '\\', '\\'
Set-Content -Path (Join-Path $Root "android\local.properties") -Value "sdk.dir=$sdkEscaped" -Encoding ASCII

Write-Host ""
Write-Host "TOOLCHAIN_READY"
Write-Host "JAVA_HOME=$env:JAVA_HOME"
Write-Host "ANDROID_HOME=$sdk"
Write-Host "GRADLE=$gradleHome\bin\gradle.bat"
