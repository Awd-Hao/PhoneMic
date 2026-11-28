# Adds (or removes) the Windows Firewall rules PhoneMic needs.
#
# Usage (Administrator PowerShell):
#   powershell -ExecutionPolicy Bypass -File firewall.ps1
#   powershell -ExecutionPolicy Bypass -File firewall.ps1 -Remove
#   powershell -ExecutionPolicy Bypass -File firewall.ps1 -ExePath "C:\path\to\PhoneMic.exe"
#
# NOTE: ASCII-only on purpose (PowerShell 5.1 reads .ps1 as ANSI without a BOM).

param(
    [switch]$Remove,
    [string]$ExePath = ""
)

$ErrorActionPreference = "Stop"

$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()
    ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Write-Host "Administrator rights are required." -ForegroundColor Yellow
    Write-Host "Right-click PowerShell -> Run as administrator, then run this script again." -ForegroundColor Yellow
    exit 1
}

$ruleName = "PhoneMic (Phone as Microphone)"

if ($Remove) {
    Get-NetFirewallRule -DisplayName "$ruleName*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Write-Host "Removed firewall rules."
    exit 0
}

Get-NetFirewallRule -DisplayName "$ruleName*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule

if ($ExePath -and (Test-Path $ExePath)) {
    New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Action Allow `
        -Program $ExePath -Profile Any -Protocol UDP | Out-Null
    New-NetFirewallRule -DisplayName "$ruleName (TCP)" -Direction Inbound -Action Allow `
        -Program $ExePath -Profile Any -Protocol TCP | Out-Null
    Write-Host "Allowed program: $ExePath" -ForegroundColor Green
} else {
    New-NetFirewallRule -DisplayName "$ruleName (UDP)" -Direction Inbound -Action Allow `
        -Protocol UDP -LocalPort 47777,47778,47779 -Profile Any | Out-Null
    New-NetFirewallRule -DisplayName "$ruleName (TCP)" -Direction Inbound -Action Allow `
        -Protocol TCP -LocalPort 47778 -Profile Any | Out-Null
    Write-Host "Allowed inbound ports: UDP 47777/47778/47779, TCP 47778" -ForegroundColor Green
}

Write-Host ""
Write-Host "Current rules:"
Get-NetFirewallRule -DisplayName "PhoneMic*" |
    Select-Object DisplayName, Enabled, Direction, Action | Format-Table -AutoSize
