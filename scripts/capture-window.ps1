# Capture one window of a running process to a PNG, for visual verification.
#
# PrintWindow with PW_RENDERFULLCONTENT usually works for Avalonia's GPU surface, but it can come
# back black depending on the driver; when the first attempt is a flat image the script retries by
# raising the window and copying the screen region instead.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][int]$ProcessId,
    [Parameter(Mandatory = $true)][string]$OutFile,
    [int]$TimeoutSeconds = 20,
    [int]$ResizeWidth = 0,
    [int]$ResizeHeight = 0
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
if (-not ('WinCap' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public class WinCap {
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hWnd, IntPtr hdc, uint flags);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int cmd);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
}
'@
}

if (-not ('WinCapEnum' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public class WinCapEnum {
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc proc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
    public delegate bool EnumProc(IntPtr hWnd, IntPtr lParam);
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    public static List<IntPtr> ForProcess(uint pid) {
        var found = new List<IntPtr>();
        EnumWindows((h, l) => {
            uint owner;
            GetWindowThreadProcessId(h, out owner);
            if (owner == pid && IsWindowVisible(h)) { found.Add(h); }
            return true;
        }, IntPtr.Zero);
        return found;
    }
}
'@
}

$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
$handle = [IntPtr]::Zero
$bestArea = 0
$rect = New-Object WinCap+RECT
while ((Get-Date) -lt $deadline) {
    if (-not (Get-Process -Id $ProcessId -ErrorAction SilentlyContinue)) { throw "process $ProcessId is gone" }
    # A window that was minimised reports a rect far off screen, and a window still initialising
    # can report a tiny one, so restore the likely main window first and then keep the largest
    # visible top-level window of the process.
    $main = (Get-Process -Id $ProcessId).MainWindowHandle
    if ($main -ne 0 -and [WinCapEnum]::IsIconic($main)) {
        [void][WinCap]::ShowWindow($main, 9)      # SW_RESTORE
        Start-Sleep -Milliseconds 500
    }
    foreach ($candidate in [WinCapEnum]::ForProcess([uint32]$ProcessId)) {
        if ([WinCap]::GetWindowRect($candidate, [ref]$rect)) {
            $area = ($rect.Right - $rect.Left) * ($rect.Bottom - $rect.Top)
            if ($area -gt $bestArea -and ($rect.Right - $rect.Left) -ge 300 -and ($rect.Bottom - $rect.Top) -ge 200) {
                $bestArea = $area
                $handle = $candidate
            }
        }
    }
    if ($handle -ne [IntPtr]::Zero) { break }
    Start-Sleep -Milliseconds 250
}
if ($handle -eq [IntPtr]::Zero) { throw "process $ProcessId has no visible main window of usable size" }

if ($ResizeWidth -gt 0 -and $ResizeHeight -gt 0) {
    if (-not ('WinCapMove' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public class WinCapMove {
    [DllImport("user32.dll")] public static extern bool MoveWindow(IntPtr hWnd, int x, int y, int w, int h, bool repaint);
}
'@
    }
    [void][WinCapMove]::MoveWindow($handle, 60, 60, $ResizeWidth, $ResizeHeight, $true)
    Start-Sleep -Milliseconds 900
}

$rect = New-Object WinCap+RECT
if (-not [WinCap]::GetWindowRect($handle, [ref]$rect)) { throw 'GetWindowRect failed' }
$width = $rect.Right - $rect.Left
$height = $rect.Bottom - $rect.Top
if ($width -lt 50 -or $height -lt 50) { throw "unexpected window size ${width}x${height}" }

function Test-Flat([System.Drawing.Bitmap]$bitmap) {
    $colors = @{}
    for ($x = 0; $x -lt $bitmap.Width; $x += 40) {
        for ($y = 0; $y -lt $bitmap.Height; $y += 40) {
            $pixel = $bitmap.GetPixel($x, $y)
            $colors["$($pixel.R),$($pixel.G),$($pixel.B)"] = $true
            if ($colors.Count -gt 3) { return $false }
        }
    }
    return $true
}

$bitmap = New-Object System.Drawing.Bitmap $width, $height
$graphics = [System.Drawing.Graphics]::FromImage($bitmap)
$hdc = $graphics.GetHdc()
$printed = [WinCap]::PrintWindow($handle, $hdc, 2)
$graphics.ReleaseHdc($hdc)
$graphics.Dispose()
$flat = (-not $printed) -or (Test-Flat $bitmap)
$bitmap.Save($OutFile, [System.Drawing.Imaging.ImageFormat]::Png)
$bitmap.Dispose()

if ($flat) {
    [void][WinCap]::ShowWindow($handle, 9)      # SW_RESTORE
    [void][WinCap]::SetForegroundWindow($handle)
    Start-Sleep -Milliseconds 800
    $screen = New-Object System.Drawing.Bitmap $width, $height
    $fromScreen = [System.Drawing.Graphics]::FromImage($screen)
    $fromScreen.CopyFromScreen($rect.Left, $rect.Top, 0, 0, (New-Object System.Drawing.Size $width, $height))
    $fromScreen.Dispose()
    $screen.Save($OutFile, [System.Drawing.Imaging.ImageFormat]::Png)
    $screen.Dispose()
    Write-Output "captured-by-screen $OutFile ${width}x${height}"
} else {
    Write-Output "captured-by-printwindow $OutFile ${width}x${height}"
}
