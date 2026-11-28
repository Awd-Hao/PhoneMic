# Makes CABLE Output the Windows default recording device, so apps that ignore
# device selection (WeChat, system dictation, some games) still pick up the phone.
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File set-default-mic.ps1
#   powershell -ExecutionPolicy Bypass -File set-default-mic.ps1 -List
#   powershell -ExecutionPolicy Bypass -File set-default-mic.ps1 -DeviceName "VoiceMeeter Output"
#
# Why it drives the UI instead of an API: Windows has no supported command-line
# way to change the default audio endpoint. IPolicyConfig is undocumented and its
# vtable layout would be guesswork - not something to gamble with on the audio
# subsystem. UI Automation is a supported interface, so we use it - plus Win32
# ListView messages, because UIA does not expose the items of a SysListView32.
#
# NOTE: UTF-8 WITH BOM on purpose. This file contains Chinese strings (the dialog
#       is localized), and PowerShell 5.1 reads .ps1 as ANSI without a BOM, which
#       corrupts them and breaks parsing.

param(
    [string]$DeviceName = "CABLE Output",
    [switch]$List,
    [switch]$KeepOpen
)

$ErrorActionPreference = "Stop"

Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$UIA = [System.Windows.Automation.AutomationElement]
$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker

# ---- Win32 ListView helpers (cross-process => needs VirtualAllocEx) ----
if (-not ("ListViewNative" -as [type])) {
    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;

public static class ListViewNative
{
    [DllImport("user32.dll", CharSet = CharSet.Auto)]
    public static extern IntPtr SendMessage(IntPtr hWnd, int Msg, IntPtr wParam, IntPtr lParam);

    /// <summary>Send BM_CLICK to a classic Win32 button.
    /// Needed because UIA exposes this dialog's buttons as Pane (no InvokePattern).</summary>
    public const int BM_CLICK = 0x00F5;

    public static void ClickButton(IntPtr hWnd)
    {
        SendMessage(hWnd, BM_CLICK, IntPtr.Zero, IntPtr.Zero);
    }

    [DllImport("user32.dll", CharSet = CharSet.Auto)]
    public static extern IntPtr SendMessage(IntPtr hWnd, int Msg, IntPtr wParam, ref LVITEM lParam);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern IntPtr OpenProcess(int access, bool inherit, int pid);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool CloseHandle(IntPtr h);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern IntPtr VirtualAllocEx(IntPtr hProc, IntPtr addr, IntPtr size, int allocType, int protect);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool VirtualFreeEx(IntPtr hProc, IntPtr addr, IntPtr size, int freeType);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool WriteProcessMemory(IntPtr hProc, IntPtr addr, byte[] buf, IntPtr size, out IntPtr written);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool ReadProcessMemory(IntPtr hProc, IntPtr addr, byte[] buf, IntPtr size, out IntPtr read);

    [StructLayout(LayoutKind.Sequential)]
    public struct LVITEM
    {
        public int mask;
        public int iItem;
        public int iSubItem;
        public int state;
        public int stateMask;
        public IntPtr pszText;
        public int cchTextMax;
        public int iImage;
        public IntPtr lParam;
        public int iIndent;
        public int iGroupId;
        public int cColumns;
        public IntPtr puColumns;
        public IntPtr piColFmt;
        public int iGroup;
    }

    public const int LVM_FIRST = 0x1000;
    public const int LVM_GETITEMCOUNT = LVM_FIRST + 4;
    public const int LVM_GETITEMTEXTW = LVM_FIRST + 115;
    public const int LVM_SETITEMSTATE = LVM_FIRST + 43;
    public const int LVIF_TEXT = 0x0001;
    public const int LVIS_SELECTED = 0x0002;
    public const int LVIS_FOCUSED = 0x0001;
    public const int PROCESS_VM_OPERATION = 0x0008;
    public const int PROCESS_VM_READ = 0x0010;
    public const int PROCESS_VM_WRITE = 0x0020;
    public const int PROCESS_QUERY_INFORMATION = 0x0400;
    public const int MEM_COMMIT = 0x1000;
    public const int MEM_RESERVE = 0x2000;
    public const int MEM_RELEASE = 0x8000;
    public const int PAGE_READWRITE = 0x04;

    public static string GetItemText(IntPtr lvHandle, int pid, int index)
    {
        IntPtr proc = OpenProcess(PROCESS_VM_OPERATION | PROCESS_VM_READ | PROCESS_VM_WRITE | PROCESS_QUERY_INFORMATION, false, pid);
        if (proc == IntPtr.Zero) return null;
        IntPtr remote = IntPtr.Zero;
        IntPtr remoteText = IntPtr.Zero;
        try
        {
            int bufChars = 512;
            remoteText = VirtualAllocEx(proc, IntPtr.Zero, (IntPtr)(bufChars * 2), MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
            remote = VirtualAllocEx(proc, IntPtr.Zero, (IntPtr)Marshal.SizeOf(typeof(LVITEM)), MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
            if (remote == IntPtr.Zero || remoteText == IntPtr.Zero) return null;

            LVITEM item = new LVITEM();
            item.mask = LVIF_TEXT;
            item.iItem = index;
            item.iSubItem = 0;
            item.pszText = remoteText;
            item.cchTextMax = bufChars;

            byte[] local = new byte[Marshal.SizeOf(typeof(LVITEM))];
            IntPtr p = Marshal.AllocHGlobal(local.Length);
            Marshal.StructureToPtr(item, p, false);
            Marshal.Copy(p, local, 0, local.Length);
            Marshal.FreeHGlobal(p);

            IntPtr written;
            WriteProcessMemory(proc, remote, local, (IntPtr)local.Length, out written);
            SendMessage(lvHandle, LVM_GETITEMTEXTW, (IntPtr)index, remote);

            byte[] textBuf = new byte[bufChars * 2];
            IntPtr read;
            ReadProcessMemory(proc, remoteText, textBuf, (IntPtr)textBuf.Length, out read);
            string s = Encoding.Unicode.GetString(textBuf);
            int z = s.IndexOf('\0');
            if (z >= 0) s = s.Substring(0, z);
            return s;
        }
        finally
        {
            if (remoteText != IntPtr.Zero) VirtualFreeEx(proc, remoteText, IntPtr.Zero, MEM_RELEASE);
            if (remote != IntPtr.Zero) VirtualFreeEx(proc, remote, IntPtr.Zero, MEM_RELEASE);
            CloseHandle(proc);
        }
    }

    /// <summary>
    /// Really click an item, in list-view client coordinates.
    ///
    /// LVM_SETITEMSTATE only changes the list's internal selection; it does NOT
    /// notify the parent dialog, so the "Set Default" button never enables and
    /// nothing happens. A real WM_LBUTTONDOWN/UP does notify it. (Learned the hard
    /// way: the state-only version reported success while changing nothing.)
    /// </summary>
    public static void ClickItem(IntPtr lvHandle, int cx, int cy)
    {
        int lp = (cy << 16) | (cx & 0xFFFF);
        SendMessage(lvHandle, 0x0201 /*WM_LBUTTONDOWN*/, (IntPtr)1, (IntPtr)lp);
        SendMessage(lvHandle, 0x0202 /*WM_LBUTTONUP*/, IntPtr.Zero, (IntPtr)lp);
    }

    /// <summary>Center of an item in list-view client coords; false if it has no area.</summary>
    public static bool TryGetItemCenter(IntPtr lvHandle, int pid, int index, out int cx, out int cy)
    {
        cx = 0; cy = 0;
        IntPtr proc = OpenProcess(PROCESS_VM_OPERATION | PROCESS_VM_READ | PROCESS_VM_WRITE | PROCESS_QUERY_INFORMATION, false, pid);
        if (proc == IntPtr.Zero) return false;
        IntPtr remote = IntPtr.Zero;
        try
        {
            int sz = 16; // RECT
            remote = VirtualAllocEx(proc, IntPtr.Zero, (IntPtr)sz, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
            if (remote == IntPtr.Zero) return false;

            // RECT.left doubles as the "portion" selector; 0 = LVIR_BOUNDS
            byte[] local = new byte[sz];
            IntPtr written;
            if (!WriteProcessMemory(proc, remote, local, (IntPtr)sz, out written)) return false;

            SendMessage(lvHandle, 0x100E /*LVM_GETITEMRECT*/, (IntPtr)index, remote);

            byte[] back = new byte[sz];
            IntPtr read;
            if (!ReadProcessMemory(proc, remote, back, (IntPtr)sz, out read)) return false;
            int left = BitConverter.ToInt32(back, 0);
            int top = BitConverter.ToInt32(back, 4);
            int right = BitConverter.ToInt32(back, 8);
            int bottom = BitConverter.ToInt32(back, 12);
            if (right <= left || bottom <= top) return false;
            cx = (left + right) / 2;
            cy = (top + bottom) / 2;
            return true;
        }
        finally
        {
            if (remote != IntPtr.Zero) VirtualFreeEx(proc, remote, IntPtr.Zero, MEM_RELEASE);
            CloseHandle(proc);
        }
    }
}
"@
}

function Find-SoundWindow {
    $root = $UIA::RootElement
    $deadline = (Get-Date).AddSeconds(15)
    while ((Get-Date) -lt $deadline) {
        $child = $walker.GetFirstChild($root)
        while ($child) {
            try {
                if ($child.Current.ClassName -eq "#32770" -and $child.Current.Name -match "声音|Sound") {
                    return $child
                }
            } catch { }
            try { $child = $walker.GetNextSibling($child) } catch { $child = $null }
        }
        Start-Sleep -Milliseconds 500
    }
    return $null
}

function Find-Descendant {
    param($root, [string]$className)
    $queue = New-Object System.Collections.Queue
    $queue.Enqueue(@($root, 0))
    while ($queue.Count -gt 0) {
        $item = $queue.Dequeue(); $el = $item[0]; $d = $item[1]
        if ($d -gt 12) { continue }
        $child = $walker.GetFirstChild($el)
        while ($child) {
            try { if ($child.Current.ClassName -eq $className) { return $child } } catch { }
            $queue.Enqueue(@($child, $d + 1))
            try { $child = $walker.GetNextSibling($child) } catch { $child = $null }
        }
    }
    return $null
}

function Invoke-ButtonByLabel {
    # This dialog exposes its buttons as UIA 'Pane' elements, so InvokePattern is
    # unavailable - fall back to sending BM_CLICK to the native button handle.
    param($root, [string[]]$labels)
    foreach ($label in $labels) {
        $queue = New-Object System.Collections.Queue
        $queue.Enqueue(@($root, 0))
        while ($queue.Count -gt 0) {
            $item = $queue.Dequeue(); $el = $item[0]; $d = $item[1]
            if ($d -gt 12) { continue }
            $child = $walker.GetFirstChild($el)
            while ($child) {
                try {
                    $n = $child.Current.Name
                    if ($n -and $n -like "*$label*") {
                        # 1) try UIA Invoke
                        try {
                            $inv = $child.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
                            $inv.Invoke()
                            Write-Host "Pressed button (UIA): $n"
                            return $true
                        } catch { }
                        # 2) fall back to BM_CLICK on the native handle
                        try {
                            $hwnd = [IntPtr]$child.Current.NativeWindowHandle
                            if ($hwnd -ne [IntPtr]::Zero) {
                                [ListViewNative]::ClickButton($hwnd)
                                Write-Host "Pressed button (BM_CLICK): $n"
                                return $true
                            }
                        } catch { }
                    }
                } catch { }
                $queue.Enqueue(@($child, $d + 1))
                try { $child = $walker.GetNextSibling($child) } catch { $child = $null }
            }
        }
    }
    return $false
}

Write-Host "Opening Sound control panel (Recording tab)..."
Start-Process -FilePath "$env:SystemRoot\System32\mmsys.cpl" -ArgumentList ",1" | Out-Null

$win = Find-SoundWindow
if (-not $win) {
    Write-Host "Could not find the Sound window." -ForegroundColor Yellow
    Write-Host "Please set it manually: Sound > Recording > $DeviceName > Set Default"
    exit 1
}
Write-Host "Sound window found: $($win.Current.Name)"

$lv = Find-Descendant -root $win -className "SysListView32"
if (-not $lv) {
    Write-Host "Could not find the device list." -ForegroundColor Yellow
    exit 1
}

$lvHwnd = [IntPtr]$lv.Current.NativeWindowHandle
$procId = $lv.Current.ProcessId
Write-Host "Device list hwnd=$lvHwnd pid=$procId"

$count = [int][ListViewNative]::SendMessage($lvHwnd, [ListViewNative]::LVM_GETITEMCOUNT, [IntPtr]::Zero, [IntPtr]::Zero)
Write-Host "Devices in list: $count"
Write-Host ""

$names = @()
for ($i = 0; $i -lt $count; $i++) {
    $t = [ListViewNative]::GetItemText($lvHwnd, $procId, $i)
    $names += ,@($i, $t)
    Write-Host ("  [{0}] {1}" -f $i, $t)
}
Write-Host ""

if ($List) { exit 0 }

$idx = -1
for ($i = 0; $i -lt $names.Count; $i++) {
    if ($names[$i][1] -and $names[$i][1] -like "*$DeviceName*") { $idx = $names[$i][0]; break }
}
if ($idx -lt 0) {
    Write-Host "Device '$DeviceName' not in the Recording list." -ForegroundColor Yellow
    Write-Host "If it should be there, right-click the list and tick 'Show Disabled Devices'."
    exit 2
}
Write-Host "Target: index $idx = $($names[$idx][1])"

# Bring the dialog to the front so the click reaches it
try {
    $hwndWin = [IntPtr]$win.Current.NativeWindowHandle
    Add-Type -Namespace W -Name U -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);'
    [void][W.U]::SetForegroundWindow($hwndWin)
    Start-Sleep -Milliseconds 400
} catch { }

$cx = 0; $cy = 0
if (-not [ListViewNative]::TryGetItemCenter($lvHwnd, $procId, $idx, [ref]$cx, [ref]$cy)) {
    Write-Host "Could not locate the row on screen." -ForegroundColor Yellow
    exit 4
}
Write-Host "Clicking row at client coords ($cx,$cy)..."
[ListViewNative]::ClickItem($lvHwnd, $cx, $cy)
Start-Sleep -Milliseconds 1000

if (Invoke-ButtonByLabel -root $win -labels @("设为默认值", "Set Default", "Set as Default")) {
    Start-Sleep -Seconds 1
    Write-Host ""
    Write-Host "Done - '$DeviceName' should now be the default recording device." -ForegroundColor Green
    Write-Host "Apps without a device picker will now record the phone."
    Write-Host "Verify with:  pc\tests\healthcheck.py"
    Write-Host "(Sound window left open - close it when done.)"
    exit 0
}

Write-Host "Could not press 'Set Default' - the row is selected in the open window, click the button yourself." -ForegroundColor Yellow
exit 3
