using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;

namespace VDesktopHelper;

#region COM Interfaces

[ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown),
 Guid("a5cd92ff-29be-454c-8d04-d82879fb3f1b")]
public interface IVirtualDesktopManager
{
    [PreserveSig]
    int IsWindowOnCurrentVirtualDesktop(IntPtr topLevelWindow, out bool onCurrentDesktop);

    [PreserveSig]
    int GetWindowDesktopId(IntPtr topLevelWindow, out Guid desktopId);

    [PreserveSig]
    int MoveWindowToDesktop(IntPtr topLevelWindow, ref Guid desktopId);
}

[ComImport, Guid("aa509086-5ca9-4c25-8f95-589d3c07b48a")]
public class VirtualDesktopManagerCOM { }

#endregion

#region Native Methods

public static class NativeMethods
{
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

    [DllImport("user32.dll")]
    public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);

    [DllImport("user32.dll")]
    public static extern bool IsWindowVisible(IntPtr hWnd);

    [DllImport("user32.dll", SetLastError = true, CharSet = CharSet.Auto)]
    public static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);

    [DllImport("user32.dll")]
    public static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll")]
    public static extern bool SetForegroundWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    [DllImport("user32.dll")]
    public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);

    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr hWnd, IntPtr processId);

    [DllImport("kernel32.dll")]
    public static extern uint GetCurrentThreadId();

    public const int SW_RESTORE = 9;
}

#endregion

public class Program
{
    private static readonly string[] TerminalProcessNames =
    {
        "WindowsTerminal", "wezterm-gui", "wezterm", "alacritty", "mintty"
    };

    static int Main(string[] args)
    {
        if (args.Length == 0)
        {
            PrintUsage();
            return 1;
        }

        try
        {
            return args[0].ToLower() switch
            {
                "list-terminals" => ListTerminals(args),
                "check-current" => CheckCurrent(args),
                "move-to-current" => MoveToCurrent(args),
                "move-to-desktop" => MoveToDesktop(args),
                "get-desktop-id" => GetDesktopId(args),
                _ => PrintUsage()
            };
        }
        catch (Exception ex)
        {
            var error = new { error = ex.Message, type = ex.GetType().Name };
            Console.WriteLine(JsonSerializer.Serialize(error));
            return 1;
        }
    }

    static int PrintUsage()
    {
        Console.Error.WriteLine("Usage: VDesktopHelper <command> [options]");
        Console.Error.WriteLine();
        Console.Error.WriteLine("Commands:");
        Console.Error.WriteLine("  list-terminals [--filter NAME]    List terminal windows with desktop info");
        Console.Error.WriteLine("  check-current <hwnd>              Check if window is on current desktop");
        Console.Error.WriteLine("  move-to-current <hwnd>            Move window to current virtual desktop");
        Console.Error.WriteLine("  move-to-desktop <hwnd> <guid>     Move window to specified desktop");
        Console.Error.WriteLine("  get-desktop-id <hwnd>             Get virtual desktop ID for window");
        return 1;
    }

    /// <summary>ターミナルウィンドウの一覧を JSON で出力</summary>
    static int ListTerminals(string[] args)
    {
        string filter = null!;
        for (int i = 1; i < args.Length - 1; i++)
        {
            if (args[i] == "--filter" && i + 1 < args.Length)
                filter = args[i + 1];
        }

        var vdm = CreateVDM();
        var terminals = new List<object>();

        var targetNames = filter != null
            ? new[] { filter }
            : TerminalProcessNames;

        foreach (var name in targetNames)
        {
            try
            {
                foreach (var proc in Process.GetProcessesByName(name))
                {
                    if (proc.MainWindowHandle == IntPtr.Zero)
                        continue;

                    var hwnd = proc.MainWindowHandle;
                    var desktopId = Guid.Empty;
                    var onCurrent = false;

                    vdm.GetWindowDesktopId(hwnd, out desktopId);
                    vdm.IsWindowOnCurrentVirtualDesktop(hwnd, out onCurrent);

                    terminals.Add(new
                    {
                        hwnd = hwnd.ToInt64(),
                        process_name = proc.ProcessName,
                        title = proc.MainWindowTitle,
                        desktop_id = desktopId.ToString(),
                        on_current_desktop = onCurrent
                    });
                }
            }
            catch (Exception) { /* process may have exited */ }
        }

        Console.WriteLine(JsonSerializer.Serialize(terminals));
        return 0;
    }

    /// <summary>ウィンドウが現在のデスクトップにあるか確認</summary>
    static int CheckCurrent(string[] args)
    {
        if (args.Length < 2) return PrintUsage();

        var hwnd = new IntPtr(long.Parse(args[1]));
        var vdm = CreateVDM();

        vdm.IsWindowOnCurrentVirtualDesktop(hwnd, out bool onCurrent);
        vdm.GetWindowDesktopId(hwnd, out Guid desktopId);

        var result = new
        {
            hwnd = hwnd.ToInt64(),
            on_current_desktop = onCurrent,
            desktop_id = desktopId.ToString()
        };

        Console.WriteLine(JsonSerializer.Serialize(result));
        return 0;
    }

    /// <summary>ウィンドウを現在の仮想デスクトップに移動</summary>
    static int MoveToCurrent(string[] args)
    {
        if (args.Length < 2) return PrintUsage();

        var hwnd = new IntPtr(long.Parse(args[1]));
        var vdm = CreateVDM();

        // まず現在のデスクトップ ID を取得（前面ウィンドウから）
        var fgWnd = NativeMethods.GetForegroundWindow();
        vdm.GetWindowDesktopId(fgWnd, out Guid currentDesktopId);

        // 元のデスクトップ ID を保存
        vdm.GetWindowDesktopId(hwnd, out Guid originalDesktopId);

        // 移動
        var hr = vdm.MoveWindowToDesktop(hwnd, ref currentDesktopId);

        // フォアグラウンドに持ってくる
        ForceForeground(hwnd);

        var result = new
        {
            success = hr == 0,
            hwnd = hwnd.ToInt64(),
            original_desktop_id = originalDesktopId.ToString(),
            target_desktop_id = currentDesktopId.ToString(),
            hresult = hr
        };

        Console.WriteLine(JsonSerializer.Serialize(result));
        return hr == 0 ? 0 : 1;
    }

    /// <summary>ウィンドウを指定の仮想デスクトップに移動</summary>
    static int MoveToDesktop(string[] args)
    {
        if (args.Length < 3) return PrintUsage();

        var hwnd = new IntPtr(long.Parse(args[1]));
        var targetDesktopId = Guid.Parse(args[2]);
        var vdm = CreateVDM();

        var hr = vdm.MoveWindowToDesktop(hwnd, ref targetDesktopId);

        var result = new
        {
            success = hr == 0,
            hwnd = hwnd.ToInt64(),
            target_desktop_id = targetDesktopId.ToString(),
            hresult = hr
        };

        Console.WriteLine(JsonSerializer.Serialize(result));
        return hr == 0 ? 0 : 1;
    }

    /// <summary>ウィンドウの仮想デスクトップ ID を取得</summary>
    static int GetDesktopId(string[] args)
    {
        if (args.Length < 2) return PrintUsage();

        var hwnd = new IntPtr(long.Parse(args[1]));
        var vdm = CreateVDM();

        var hr = vdm.GetWindowDesktopId(hwnd, out Guid desktopId);

        var result = new
        {
            hwnd = hwnd.ToInt64(),
            desktop_id = desktopId.ToString(),
            hresult = hr
        };

        Console.WriteLine(JsonSerializer.Serialize(result));
        return 0;
    }

    private static IVirtualDesktopManager CreateVDM()
    {
        var comObj = new VirtualDesktopManagerCOM();
        return (IVirtualDesktopManager)comObj;
    }

    private static void ForceForeground(IntPtr hwnd)
    {
        NativeMethods.ShowWindow(hwnd, NativeMethods.SW_RESTORE);

        var foreThread = NativeMethods.GetWindowThreadProcessId(
            NativeMethods.GetForegroundWindow(), IntPtr.Zero);
        var thisThread = NativeMethods.GetCurrentThreadId();

        if (foreThread != thisThread)
        {
            NativeMethods.AttachThreadInput(foreThread, thisThread, true);
            NativeMethods.SetForegroundWindow(hwnd);
            NativeMethods.AttachThreadInput(foreThread, thisThread, false);
        }
        else
        {
            NativeMethods.SetForegroundWindow(hwnd);
        }
    }
}
