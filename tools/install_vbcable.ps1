# Downloads, verifies and installs the VB-Audio Virtual Cable driver.
#
# Usage (Administrator):
#   powershell -ExecutionPolicy Bypass -File install_vbcable.ps1
#   powershell -ExecutionPolicy Bypass -File install_vbcable.ps1 -Uninstall
#   powershell -ExecutionPolicy Bypass -File install_vbcable.ps1 -KeepInstaller
#
# Why a virtual cable is required: Windows only exposes driver-level devices to
# applications, so no normal program can register itself as a microphone. The
# cable's "output" side is what WeChat/OBS/games see as a microphone.
#
# NOTE: ASCII-only on purpose - Windows PowerShell 5.1 reads .ps1 as ANSI when
#       there is no UTF-8 BOM, which corrupts non-ASCII and breaks parsing.

param(
    [switch]$Uninstall,
    [switch]$KeepInstaller,
    [string]$Root = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$url = "https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack45.zip"
$work = Join-Path $Root ".toolchain\vbcable"
$zip = Join-Path $work "VBCABLE_Driver_Pack45.zip"
$ext = Join-Path $work "extracted"

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-CableDevices {
    Get-PnpDevice -ErrorAction SilentlyContinue |
        Where-Object { $_.FriendlyName -match "VB-Audio|CABLE" }
}

# ------------------------------------------------------------------ uninstall
if ($Uninstall) {
    if (-not (Test-Admin)) { throw "Administrator rights are required." }
    Write-Host "[uninstall] removing VB-Audio Virtual Cable driver"
    $pnp = Get-CimInstance Win32_PnPEntity -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match "VB-Audio Virtual Cable" } | Select-Object -First 1
    if ($pnp) {
        pnputil /delete-driver "oem11.inf" /uninstall /force 2>&1 | Write-Host
    }
    Write-Host "Done. A reboot is usually required to fully remove the endpoints."
    exit 0
}

if (-not (Test-Admin)) {
    throw "Administrator rights are required to install a driver."
}

# ---------------------------------------------------- already installed?
$existing = Get-CableDevices
if ($existing) {
    Write-Host "[skip] VB-Audio Virtual Cable already present:"
    $existing | ForEach-Object { Write-Host ("       {0}  [{1}]" -f $_.FriendlyName, $_.Status) }
    Write-Host ""
    Write-Host "Nothing to do. To reinstall, run with -Uninstall first."
    exit 0
}

# ------------------------------------------------------------------ download
New-Item -ItemType Directory -Force -Path $work | Out-Null
if (-not (Test-Path $zip)) {
    Write-Host "[get ] $url"
    $sw = [Diagnostics.Stopwatch]::StartNew()
    Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing -TimeoutSec 900
    $sw.Stop()
    Write-Host ("[done] {0:N1} KB in {1:N0}s" -f ((Get-Item $zip).Length / 1KB), $sw.Elapsed.TotalSeconds)
} else {
    Write-Host ("[skip] installer already downloaded ({0:N1} KB)" -f ((Get-Item $zip).Length / 1KB))
}
$hash = (Get-FileHash $zip -Algorithm SHA256).Hash
Write-Host "[hash] SHA256 $hash"

# ------------------------------------------------------------- extract & verify
if (-not (Test-Path (Join-Path $ext "VBCABLE_Setup_x64.exe"))) {
    Write-Host "[ext ] unpacking"
    Remove-Item $ext -Recurse -Force -ErrorAction SilentlyContinue
    Expand-Archive -Path $zip -DestinationPath $ext -Force
}

$setup = Join-Path $ext "VBCABLE_Setup_x64.exe"
if (-not (Test-Path $setup)) { throw "VBCABLE_Setup_x64.exe not found in the archive" }

# Signature checks are mandatory: we are about to install a kernel driver.
$setupSig = Get-AuthenticodeSignature $setup
Write-Host ("[sig ] installer  : {0}  {1}" -f $setupSig.Status, $setupSig.SignerCertificate.Subject)
if ($setupSig.Status -ne "Valid") {
    throw "Installer signature is not valid ($($setupSig.Status)) - refusing to install."
}

$cat = Join-Path $ext "vbaudio_cable64_win10.cat"
$sys = Join-Path $ext "vbaudio_cable64_win10.sys"
foreach ($f in @($cat, $sys)) {
    if (Test-Path $f) {
        $s = Get-AuthenticodeSignature $f
        Write-Host ("[sig ] {0,-28} {1}  {2}" -f (Split-Path $f -Leaf), $s.Status, $s.SignerCertificate.Subject)
        if ($s.Status -ne "Valid") {
            throw "Driver file $(Split-Path $f -Leaf) is not validly signed - refusing to install."
        }
    }
}

# ------------------------------------------------------------------- install
Write-Host "[inst] running installer (silent)"
$p = Start-Process -FilePath $setup -ArgumentList "-i" -PassThru -Wait -ErrorAction SilentlyContinue
if ($p) { Write-Host "[inst] installer exit code $($p.ExitCode)" }

# Poll for the endpoints: on Win10/11 they usually appear within seconds.
Write-Host "[wait] waiting for audio endpoints to register"
$deadline = (Get-Date).AddSeconds(90)
$found = $null
while ((Get-Date) -lt $deadline) {
    $found = Get-CableDevices
    if ($found) { break }
    Start-Sleep -Seconds 3
}

Write-Host ""
if ($found) {
    Write-Host "INSTALLED - audio endpoints registered:" -ForegroundColor Green
    $found | ForEach-Object { Write-Host ("  {0}  [{1}]" -f $_.FriendlyName, $_.Status) }
    Write-Host ""
    Write-Host "No reboot needed. Next steps:"
    Write-Host "  1) run  pc\tests\healthcheck.py --fix   (points PhoneMic at CABLE Input)"
    Write-Host "  2) in WeChat/OBS/game, pick 'CABLE Output' as the microphone"
} else {
    Write-Host "Driver installed but endpoints not visible yet." -ForegroundColor Yellow
    Write-Host "Please REBOOT, then run:  pc\tests\healthcheck.py --fix"
}

if (-not $KeepInstaller) {
    Remove-Item $ext -Recurse -Force -ErrorAction SilentlyContinue
}
