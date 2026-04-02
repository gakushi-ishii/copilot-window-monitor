"""
window_manager.py - WSL から powershell.exe 経由でターミナルウィンドウを操作する

Win32 API を PowerShell の Add-Type で呼び出し、ウィンドウの検出・移動・復元を行う。
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from typing import Optional


@dataclass
class WindowRect:
    """ウィンドウの位置とサイズ"""
    left: int
    top: int
    width: int
    height: int


@dataclass
class MonitorInfo:
    """モニター情報"""
    name: str
    left: int
    top: int
    width: int
    height: int
    is_primary: bool


@dataclass
class TerminalWindow:
    """検出されたターミナルウィンドウ情報"""
    hwnd: int
    title: str
    process_name: str
    rect: WindowRect


# PowerShell で Win32 API を呼ぶためのヘルパーコード
_PS_WIN32_HELPER = r'''
Add-Type @"
using System;
using System.Runtime.InteropServices;
using System.Text;
using System.Collections.Generic;

public class WinApi {
    [DllImport("user32.dll")]
    public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);

    [DllImport("user32.dll")]
    public static extern bool IsWindowVisible(IntPtr hWnd);

    [DllImport("user32.dll", SetLastError=true, CharSet=CharSet.Auto)]
    public static extern int GetWindowTextLength(IntPtr hWnd);

    [DllImport("user32.dll", SetLastError=true, CharSet=CharSet.Auto)]
    public static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);

    [DllImport("user32.dll", SetLastError=true)]
    public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);

    [DllImport("user32.dll", SetLastError=true)]
    public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);

    [DllImport("user32.dll", SetLastError=true)]
    public static extern bool MoveWindow(IntPtr hWnd, int X, int Y, int nWidth, int nHeight, bool bRepaint);

    [DllImport("user32.dll")]
    public static extern bool SetForegroundWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    [DllImport("user32.dll")]
    public static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll")]
    public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);

    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr hWnd, IntPtr processId);

    [DllImport("kernel32.dll")]
    public static extern uint GetCurrentThreadId();

    [DllImport("user32.dll")]
    public static extern IntPtr MonitorFromPoint(POINT pt, uint dwFlags);

    [DllImport("user32.dll")]
    public static extern bool GetMonitorInfo(IntPtr hMonitor, ref MONITORINFO lpmi);

    [DllImport("user32.dll")]
    public static extern bool GetCursorPos(out POINT lpPoint);

    [DllImport("user32.dll")]
    public static extern bool EnumDisplayMonitors(IntPtr hdc, IntPtr lprcClip, MonitorEnumProc lpfnEnum, IntPtr dwData);

    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    public delegate bool MonitorEnumProc(IntPtr hMonitor, IntPtr hdcMonitor, ref RECT lprcMonitor, IntPtr dwData);

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT {
        public int Left, Top, Right, Bottom;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct POINT {
        public int X, Y;
    }

    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Auto)]
    public struct MONITORINFO {
        public int cbSize;
        public RECT rcMonitor;
        public RECT rcWork;
        public uint dwFlags;
    }

    public const int SW_RESTORE = 9;
    public const int SW_MINIMIZE = 6;
    public const uint MONITOR_DEFAULTTONEAREST = 2;
}
"@
'''


class WindowManager:
    """WSL から PowerShell 経由でターミナルウィンドウを操作するクラス"""

    TERMINAL_PROCESS_NAMES = [
        "WindowsTerminal",
        "wezterm-gui",
        "wezterm",
        "alacritty",
        "mintty",
    ]

    def __init__(self, terminal_filter: Optional[str] = None):
        """
        Args:
            terminal_filter: 特定のターミナルのみ対象にする場合の名前 (例: "wezterm")
        """
        self.terminal_filter = terminal_filter
        self._original_rect: Optional[WindowRect] = None
        self._terminal_hwnd: Optional[int] = None
        self._powershell_path = self._find_powershell()

    def _find_powershell(self) -> str:
        """利用可能な PowerShell のパスを返す"""
        # pwsh (PowerShell 7+) を優先、なければ powershell.exe
        for cmd in ["pwsh.exe", "powershell.exe"]:
            try:
                result = subprocess.run(
                    ["which", cmd], capture_output=True, text=True, timeout=5
                )
                if result.returncode == 0:
                    return cmd
            except (subprocess.TimeoutExpired, FileNotFoundError):
                continue
        return "powershell.exe"

    def _run_ps(self, script: str, timeout: float = 15.0) -> Optional[str]:
        """PowerShell スクリプトを実行して stdout を返す"""
        # UTF-8 出力を強制する prefix を追加
        encoding_prefix = "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n"
        full_script = encoding_prefix + _PS_WIN32_HELPER + "\n" + script
        try:
            result = subprocess.run(
                [self._powershell_path, "-NoProfile", "-NonInteractive", "-Command", full_script],
                capture_output=True,
                timeout=timeout,
            )
            if result.returncode == 0:
                # UTF-8 でデコード、失敗したら latin-1 で fallback
                try:
                    return result.stdout.decode("utf-8").strip()
                except UnicodeDecodeError:
                    return result.stdout.decode("latin-1").strip()
            return None
        except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
            return None

    def find_terminal_windows(self) -> list[TerminalWindow]:
        """ターミナルウィンドウを検出する"""
        filter_names = (
            [self.terminal_filter]
            if self.terminal_filter
            else self.TERMINAL_PROCESS_NAMES
        )
        names_array = ",".join(f'"{n}"' for n in filter_names)

        script = f'''
$targetNames = @({names_array})
$results = @()

$targetNames | ForEach-Object {{
    $name = $_
    Get-Process -Name $name -ErrorAction SilentlyContinue | ForEach-Object {{
        $proc = $_
        if ($proc.MainWindowHandle -ne [IntPtr]::Zero) {{
            $rect = New-Object WinApi+RECT
            [WinApi]::GetWindowRect($proc.MainWindowHandle, [ref]$rect) | Out-Null
            $title = $proc.MainWindowTitle
            $results += @{{
                hwnd = $proc.MainWindowHandle.ToInt64()
                title = $title
                process_name = $proc.ProcessName
                left = $rect.Left
                top = $rect.Top
                width = $rect.Right - $rect.Left
                height = $rect.Bottom - $rect.Top
            }}
        }}
    }}
}}

$results | ConvertTo-Json -Compress
'''
        output = self._run_ps(script)
        if not output or output == "":
            return []

        try:
            data = json.loads(output)
            if isinstance(data, dict):
                data = [data]
            return [
                TerminalWindow(
                    hwnd=int(d["hwnd"]),
                    title=str(d.get("title", "")),
                    process_name=str(d["process_name"]),
                    rect=WindowRect(
                        left=int(d["left"]),
                        top=int(d["top"]),
                        width=int(d["width"]),
                        height=int(d["height"]),
                    ),
                )
                for d in data
            ]
        except (json.JSONDecodeError, KeyError, TypeError):
            return []

    def get_monitors(self) -> list[MonitorInfo]:
        """接続されている全モニターの情報を取得"""
        script = '''
Add-Type -AssemblyName System.Windows.Forms
$monitors = [System.Windows.Forms.Screen]::AllScreens | ForEach-Object {
    @{
        name = $_.DeviceName
        left = $_.WorkingArea.Left
        top = $_.WorkingArea.Top
        width = $_.WorkingArea.Width
        height = $_.WorkingArea.Height
        is_primary = $_.Primary
    }
}
$monitors | ConvertTo-Json -Compress
'''
        # このスクリプトは WinApi ヘルパー不要だが、_run_ps は常にヘルパーを付加する
        output = self._run_ps(script)
        if not output:
            return []

        try:
            data = json.loads(output)
            if isinstance(data, dict):
                data = [data]
            return [
                MonitorInfo(
                    name=str(d["name"]),
                    left=int(d["left"]),
                    top=int(d["top"]),
                    width=int(d["width"]),
                    height=int(d["height"]),
                    is_primary=bool(d["is_primary"]),
                )
                for d in data
            ]
        except (json.JSONDecodeError, KeyError, TypeError):
            return []

    def get_active_monitor(self) -> Optional[MonitorInfo]:
        """マウスカーソルがあるモニターを取得（ユーザーが作業中のモニター）"""
        script = '''
$point = New-Object WinApi+POINT
[WinApi]::GetCursorPos([ref]$point) | Out-Null

$monInfo = New-Object WinApi+MONITORINFO
$monInfo.cbSize = [System.Runtime.InteropServices.Marshal]::SizeOf($monInfo)
$hMon = [WinApi]::MonitorFromPoint($point, 2)
[WinApi]::GetMonitorInfo($hMon, [ref]$monInfo) | Out-Null

@{
    left = $monInfo.rcWork.Left
    top = $monInfo.rcWork.Top
    width = $monInfo.rcWork.Right - $monInfo.rcWork.Left
    height = $monInfo.rcWork.Bottom - $monInfo.rcWork.Top
    cursor_x = $point.X
    cursor_y = $point.Y
} | ConvertTo-Json -Compress
'''
        output = self._run_ps(script)
        if not output:
            return None

        try:
            d = json.loads(output)
            return MonitorInfo(
                name="active",
                left=int(d["left"]),
                top=int(d["top"]),
                width=int(d["width"]),
                height=int(d["height"]),
                is_primary=False,
            )
        except (json.JSONDecodeError, KeyError, TypeError):
            return None

    def move_window_to_monitor(self, hwnd: int, monitor: MonitorInfo, current_rect: WindowRect) -> bool:
        """ウィンドウを指定モニターに移動する"""
        # ウィンドウサイズは維持し、モニターの作業領域内に配置
        new_left = monitor.left + max(0, (monitor.width - current_rect.width) // 2)
        new_top = monitor.top + max(0, (monitor.height - current_rect.height) // 2)

        script = f'''
$hwnd = [IntPtr]{hwnd}

# ウィンドウを復元（最小化されている場合）
[WinApi]::ShowWindow($hwnd, [WinApi]::SW_RESTORE) | Out-Null

# ウィンドウを移動
[WinApi]::MoveWindow($hwnd, {new_left}, {new_top}, {current_rect.width}, {current_rect.height}, $true) | Out-Null

# フォアグラウンドに持ってくる
$foreThread = [WinApi]::GetWindowThreadProcessId([WinApi]::GetForegroundWindow(), [IntPtr]::Zero)
$thisThread = [WinApi]::GetCurrentThreadId()
if ($foreThread -ne $thisThread) {{
    [WinApi]::AttachThreadInput($foreThread, $thisThread, $true) | Out-Null
    [WinApi]::SetForegroundWindow($hwnd) | Out-Null
    [WinApi]::AttachThreadInput($foreThread, $thisThread, $false) | Out-Null
}} else {{
    [WinApi]::SetForegroundWindow($hwnd) | Out-Null
}}

Write-Output "OK"
'''
        output = self._run_ps(script)
        return output is not None and "OK" in output

    def summon_terminal(self) -> bool:
        """ターミナルウィンドウをユーザーの作業中モニターに移動する"""
        terminals = self.find_terminal_windows()
        if not terminals:
            return False

        terminal = terminals[0]
        self._terminal_hwnd = terminal.hwnd
        self._original_rect = terminal.rect

        active_monitor = self.get_active_monitor()
        if not active_monitor:
            return False

        # すでに同じモニターにある場合はスキップ
        if self._is_on_monitor(terminal.rect, active_monitor):
            return False

        return self.move_window_to_monitor(terminal.hwnd, active_monitor, terminal.rect)

    def restore_terminal(self) -> bool:
        """ターミナルウィンドウを元の位置に戻す"""
        if self._terminal_hwnd is None or self._original_rect is None:
            return False

        rect = self._original_rect
        script = f'''
$hwnd = [IntPtr]{self._terminal_hwnd}
[WinApi]::MoveWindow($hwnd, {rect.left}, {rect.top}, {rect.width}, {rect.height}, $true) | Out-Null
Write-Output "OK"
'''
        output = self._run_ps(script)
        success = output is not None and "OK" in output
        if success:
            self._terminal_hwnd = None
            self._original_rect = None
        return success

    def _is_on_monitor(self, rect: WindowRect, monitor: MonitorInfo) -> bool:
        """ウィンドウが指定モニターにあるかどうか"""
        center_x = rect.left + rect.width // 2
        center_y = rect.top + rect.height // 2
        return (
            monitor.left <= center_x < monitor.left + monitor.width
            and monitor.top <= center_y < monitor.top + monitor.height
        )
