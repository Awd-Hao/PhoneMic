# Connects the PC to the phone hotspot (or any saved WiFi) and reports the IP
# the phone must be configured with.
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File connect-hotspot.ps1
#   powershell -ExecutionPolicy Bypass -File connect-hotspot.ps1 -Ssid "iQOOZ7"
#   powershell -ExecutionPolicy Bypass -File connect-hotspot.ps1 -List
#
# Why this exists: phone hotspots are often configured to switch off when idle
# (vivo/iQOO default ~10 minutes with no client). When that happens the PC's
# WiFi drops and the phone can no longer reach it, which looks exactly like
# "it worked a while ago and now it will not connect".
#
# NOTE: ASCII-only on purpose (PowerShell 5.1 reads .ps1 as ANSI without a BOM).

param(
    [string]$Ssid = "iQOOZ7",
    [switch]$List,
    [switch]$Launch
)

$ErrorActionPreference = "Continue"

if ($List) {
    Write-Host "Visible networks:"
    netsh wlan show networks | Select-String -Pattern "^SSID" | ForEach-Object { Write-Host "  $($_.Line.Trim())" }
    Write-Host ""
    Write-Host "Saved profiles:"
    netsh wlan show profiles | Select-String -Pattern "All User Profile" | ForEach-Object { Write-Host "  $($_.Line.Trim())" }
    exit 0
}

function Show-Result {
    Write-Host ""
    Write-Host "--- WiFi ---"
    $if = netsh wlan show interfaces
    $state = ($if | Select-String -Pattern "^\s+State").Line
    $ssid = ($if | Select-String -Pattern "^\s+SSID\s+:").Line
    Write-Host "  $($state -replace '^\s+','')"
    if ($ssid) { Write-Host "  $($ssid -replace '^\s+','')" }

    Write-Host ""
    Write-Host "--- IP addresses on this PC ---"
    $ips = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notlike "169.254.*" -and $_.IPAddress -ne "127.0.0.1" }
    foreach ($ip in $ips) {
        Write-Host ("  {0,-8} {1}" -f $ip.InterfaceAlias, $ip.IPAddress)
    }

    # Which address should the phone use?
    # The phone is on the hotspot, so ONLY the WiFi adapter's address is reachable
    # from it. Do not use the default route here: with the Ethernet cable also
    # plugged in, the default route points at the wired network and would give
    # the phone an address it can never reach.
    $primary = ""
    $wifi = $ips | Where-Object { $_.InterfaceAlias -match "WLAN|Wi-?Fi|Wireless" } | Select-Object -First 1
    if ($wifi) {
        $primary = $wifi.IPAddress
    } else {
        try {
            $sock = New-Object System.Net.Sockets.UdpClient
            $sock.Connect("8.8.8.8", 80)
            $primary = $sock.Client.LocalEndPoint.Address.ToString()
            $sock.Close()
        } catch { }
    }

    Write-Host ""
    if ($primary -and $primary -notlike "127.*" -and $primary -notlike "169.254.*") {
        Write-Host "  ==> Enter THIS in the phone app: $primary" -ForegroundColor Green
        if ($ips.Count -gt 1) {
            Write-Host "      (the other addresses belong to other adapters the phone cannot reach)"
        }
    } else {
        Write-Host "  ==> Could not determine a WiFi address. Is WiFi connected?" -ForegroundColor Yellow
    }
    Write-Host ""
    Write-Host "  Reminder: in the phone's hotspot settings set"
    Write-Host "  'Turn off hotspot automatically when no devices' to NEVER,"
    Write-Host "  otherwise the PC gets disconnected again after ~10 minutes idle."
}

Write-Host "Connecting to '$Ssid' ..."
$out = netsh wlan connect name=$Ssid ssid=$Ssid 2>&1
$out | ForEach-Object { Write-Host "  $_" }

# wait for association + DHCP
$deadline = (Get-Date).AddSeconds(25)
$ok = $false
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 2
    $state = (netsh wlan show interfaces | Select-String -Pattern "^\s+State").Line
    if ($state -and $state -match "connected") { $ok = $true; break }
}
if (-not $ok) {
    Write-Host ""
    Write-Host "Could not connect. Check that the phone hotspot is actually ON" -ForegroundColor Yellow
    Write-Host "(phone: Settings -> Personal hotspot). Then run this again."
    Write-Host "Use -List to see visible networks and saved profiles."
    exit 1
}

# give DHCP a moment to hand out the address
Start-Sleep -Seconds 3
Show-Result

if ($Launch) {
    $exe = Join-Path (Split-Path -Parent $PSScriptRoot) "dist\PhoneMic-PC\PhoneMic.exe"
    if (Test-Path $exe) {
        Write-Host "Starting PhoneMic (approve the UAC prompt)..."
        Start-Process -FilePath $exe
    } else {
        Write-Host "PhoneMic.exe not found at $exe"
    }
}
exit 0
