param(
    [int]$WaitSec = 12,
    [string]$Out = "D:\DSH-数据\学习任务区\男女声转换\figs\gui.png"
)
$py = 'C:\Users\苗壮志\.dsh\dsh-runtimes\dsh-plugin-desktop-primary-runtime\dependencies\python\python.exe'
$base = 'D:\DSH-数据\学习任务区\男女声转换'
$env:TMP = "$base\_tmp"; $env:TEMP = "$base\_tmp"
$env:PYTHONIOENCODING = 'utf-8'
New-Item -ItemType Directory -Force -Path (Split-Path $Out) | Out-Null

$p = Start-Process -FilePath $py -ArgumentList @("$base\gui.py", "--demo") -PassThru -WindowStyle Minimized
Start-Sleep -Seconds $WaitSec

Add-Type -AssemblyName System.Drawing
$sig = @'
using System;
using System.Runtime.InteropServices;
using System.Drawing;
public class WinCap {
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hwnd, IntPtr hdcBlt, uint nFlags);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    public static Bitmap Capture(IntPtr hwnd) {
        RECT r; GetWindowRect(hwnd, out r);
        int w = r.Right - r.Left, h = r.Bottom - r.Top;
        if (w <= 0 || h <= 0) return null;
        Bitmap bmp = new Bitmap(w, h);
        using (Graphics g = Graphics.FromImage(bmp)) {
            IntPtr hdc = g.GetHdc();
            PrintWindow(hwnd, hdc, 2);
            g.ReleaseHdc(hdc);
        }
        return bmp;
    }
}
'@
Add-Type -TypeDefinition $sig -ReferencedAssemblies System.Drawing

$hwnd = [IntPtr]::Zero
for ($i = 0; $i -lt 30; $i++) {
    $p.Refresh()
    if ($p.MainWindowHandle -ne [IntPtr]::Zero) { $hwnd = $p.MainWindowHandle; break }
    Start-Sleep -Milliseconds 500
}
if ($hwnd -eq [IntPtr]::Zero) { "NO_WINDOW"; $p | Stop-Process -Force; exit 1 }

[WinCap]::ShowWindow($hwnd, 9) | Out-Null   # SW_RESTORE
Start-Sleep -Seconds 2
[WinCap]::SetForegroundWindow($hwnd) | Out-Null
Start-Sleep -Milliseconds 800
$bmp = [WinCap]::Capture($hwnd)
if ($bmp -eq $null) { "CAPTURE_FAIL" } else { $bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png); "SAVED $Out $($bmp.Width)x$($bmp.Height)" }
$bmp.Dispose()
$p | Stop-Process -Force
