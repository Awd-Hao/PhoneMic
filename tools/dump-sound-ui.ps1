# Diagnostic: dump the Sound control panel's UI Automation tree so we can see the
# real element structure (names, control types) before scripting clicks on it.
#
# Usage: powershell -ExecutionPolicy Bypass -File dump-sound-ui.ps1
#
# NOTE: ASCII-only on purpose (PowerShell 5.1 reads .ps1 as ANSI without a BOM).

$ErrorActionPreference = "Continue"
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$UIA = [System.Windows.Automation.AutomationElement]
$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker

Write-Host "Opening Sound control panel (Recording tab)..."
Start-Process -FilePath "$env:SystemRoot\System32\mmsys.cpl" -ArgumentList ",1" | Out-Null
Start-Sleep -Seconds 5

function Get-Win {
    $root = $UIA::RootElement
    $child = $walker.GetFirstChild($root)
    while ($child) {
        try {
            if ($child.Current.ClassName -eq "#32770" -and $child.Current.Name -match "Sound|\u58f0\u97f3") {
                return $child
            }
        } catch { }
        try { $child = $walker.GetNextSibling($child) } catch { $child = $null }
    }
    return $null
}

$win = Get-Win
if (-not $win) {
    # fall back: print all top-level windows so we can see what is there
    Write-Host "Sound window not found. Top-level windows:"
    $root = $UIA::RootElement
    $child = $walker.GetFirstChild($root)
    while ($child) {
        try { Write-Host ("  name='{0}' class='{1}'" -f $child.Current.Name, $child.Current.ClassName) } catch { }
        try { $child = $walker.GetNextSibling($child) } catch { $child = $null }
    }
    exit 1
}
Write-Host ("Sound window: name='{0}' class='{1}'" -f $win.Current.Name, $win.Current.ClassName)
Write-Host ""
Write-Host "Full control tree (depth <= 9):"

$queue = New-Object System.Collections.Queue
$queue.Enqueue(@($win, 0))
$count = 0
while ($queue.Count -gt 0 -and $count -lt 400) {
    $item = $queue.Dequeue()
    $el = $item[0]; $d = $item[1]
    if ($d -gt 9) { continue }
    $child = $walker.GetFirstChild($el)
    while ($child) {
        try {
            $n = $child.Current.Name
            $ct = $child.Current.ControlType.ProgrammaticName -replace 'ControlType\.', ''
            $cls = $child.Current.ClassName
            $indent = "  " * $d
            Write-Host ("{0}[{1}] name='{2}' class='{3}'" -f $indent, $ct, $n, $cls)
            $count++
        } catch { }
        $queue.Enqueue(@($child, $d + 1))
        try { $child = $walker.GetNextSibling($child) } catch { $child = $null }
    }
}
Write-Host ""
Write-Host "Total elements printed: $count"
