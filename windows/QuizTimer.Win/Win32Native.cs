using System.Runtime.InteropServices;
using System.Text;

namespace QuizTimer.Win;

internal sealed record DesktopSessionInfo(
    bool Available,
    int ScreenCount,
    string? Reason
);

internal sealed class SpawnedProcessHandle : IDisposable
{
    private nint _hProcess;

    public SpawnedProcessHandle(nint hProcess)
    {
        _hProcess = hProcess;
    }

    public int? PollExitCode()
    {
        if (_hProcess == 0)
        {
            return null;
        }

        if (Win32Native.GetExitCodeProcess(_hProcess, out uint exitCode))
        {
            if (exitCode == Win32Native.STILL_ACTIVE)
            {
                return null;
            }

            return unchecked((int)exitCode);
        }

        return null;
    }

    ~SpawnedProcessHandle()
    {
        Dispose();
    }

    public void Dispose()
    {
        if (_hProcess != 0)
        {
            Win32Native.CloseHandle(_hProcess);
            _hProcess = 0;
        }
        GC.SuppressFinalize(this);
    }
}

internal static class Win32Native
{
    public const int WS_EX_TOPMOST = 0x00000008;
    public const int WS_EX_TOOLWINDOW = 0x00000080;
    public const int WS_EX_LAYERED = 0x00080000;
    public const int WS_EX_NOACTIVATE = 0x08000000;

    public const int WM_MOUSEACTIVATE = 0x0021;
    public const int WM_DISPLAYCHANGE = 0x007E;
    public const int WM_DPICHANGED = 0x02E0;
    public const int WM_MOUSELEAVE = 0x02A3;
    public const int MA_NOACTIVATE = 3;

    public const int SW_HIDE = 0;
    public const int SW_SHOWNOACTIVATE = 4;

    public static readonly nint HWND_TOPMOST = -1;
    public const uint SWP_NOSIZE = 0x0001;
    public const uint SWP_NOMOVE = 0x0002;
    public const uint SWP_NOZORDER = 0x0004;
    public const uint SWP_NOACTIVATE = 0x0010;
    public const uint SWP_SHOWWINDOW = 0x0040;

    public const byte AC_SRC_OVER = 0x00;
    public const byte AC_SRC_ALPHA = 0x01;
    public const uint ULW_ALPHA = 0x00000002;

    public const uint TME_LEAVE = 0x00000002;

    public const uint CREATE_NEW_PROCESS_GROUP = 0x00000200;
    public const uint CREATE_NO_WINDOW = 0x08000000;
    public const uint STILL_ACTIVE = 259;

    private const int UOI_FLAGS = 1;
    private const uint WSF_VISIBLE = 0x0001;

    [StructLayout(LayoutKind.Sequential)]
    public struct POINT
    {
        public int X;
        public int Y;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct SIZE
    {
        public int cx;
        public int cy;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT
    {
        public int Left;
        public int Top;
        public int Right;
        public int Bottom;
    }

    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    public struct BLENDFUNCTION
    {
        public byte BlendOp;
        public byte BlendFlags;
        public byte SourceConstantAlpha;
        public byte AlphaFormat;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct TRACKMOUSEEVENT
    {
        public uint cbSize;
        public uint dwFlags;
        public nint hwndTrack;
        public uint dwHoverTime;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct USEROBJECTFLAGS
    {
        public int fInherit;
        public int fReserved;
        public uint dwFlags;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct STARTUPINFO
    {
        public int cb;
        public string? lpReserved;
        public string? lpDesktop;
        public string? lpTitle;
        public int dwX;
        public int dwY;
        public int dwXSize;
        public int dwYSize;
        public int dwXCountChars;
        public int dwYCountChars;
        public int dwFillAttribute;
        public int dwFlags;
        public short wShowWindow;
        public short cbReserved2;
        public nint lpReserved2;
        public nint hStdInput;
        public nint hStdOutput;
        public nint hStdError;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct PROCESS_INFORMATION
    {
        public nint hProcess;
        public nint hThread;
        public uint dwProcessId;
        public uint dwThreadId;
    }

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool ShowWindow(nint hWnd, int nCmdShow);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool SetWindowPos(
        nint hWnd,
        nint hWndInsertAfter,
        int X,
        int Y,
        int cx,
        int cy,
        uint uFlags);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool UpdateLayeredWindow(
        nint hwnd,
        nint hdcDst,
        ref POINT pptDst,
        ref SIZE psize,
        nint hdcSrc,
        ref POINT pptSrc,
        uint crKey,
        ref BLENDFUNCTION pblend,
        uint dwFlags);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern nint GetDC(nint hWnd);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern int ReleaseDC(nint hWnd, nint hDC);

    [DllImport("gdi32.dll", SetLastError = true)]
    public static extern nint CreateCompatibleDC(nint hDC);

    [DllImport("gdi32.dll", SetLastError = true)]
    public static extern bool DeleteDC(nint hdc);

    [DllImport("gdi32.dll", SetLastError = true)]
    public static extern nint SelectObject(nint hDC, nint hObject);

    [DllImport("gdi32.dll", SetLastError = true)]
    public static extern bool DeleteObject(nint hObject);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool GetCursorPos(out POINT lpPoint);

    [DllImport("user32.dll")]
    public static extern bool IsWindowVisible(nint hWnd);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool GetWindowRect(nint hWnd, out RECT lpRect);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool TrackMouseEvent(ref TRACKMOUSEEVENT lpEventTrack);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern nint GetProcessWindowStation();

    [DllImport("user32.dll", EntryPoint = "GetUserObjectInformationW", SetLastError = true)]
    private static extern bool GetUserObjectInformation(
        nint hObj,
        int nIndex,
        out USEROBJECTFLAGS pvInfo,
        int nLength,
        out int lpnLengthNeeded);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool CreateProcessW(
        string? lpApplicationName,
        StringBuilder lpCommandLine,
        nint lpProcessAttributes,
        nint lpThreadAttributes,
        bool bInheritHandles,
        uint dwCreationFlags,
        nint lpEnvironment,
        string? lpCurrentDirectory,
        ref STARTUPINFO lpStartupInfo,
        out PROCESS_INFORMATION lpProcessInformation);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GetExitCodeProcess(nint hProcess, out uint lpExitCode);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool CloseHandle(nint hObject);

    public static DesktopSessionInfo ProbeDesktopSession()
    {
        if (!Environment.UserInteractive)
        {
            return new DesktopSessionInfo(false, 0, "non_interactive_process");
        }

        nint hwinsta = GetProcessWindowStation();
        if (hwinsta == 0)
        {
            return new DesktopSessionInfo(false, 0, "no_window_station");
        }

        if (GetUserObjectInformation(
            hwinsta,
            UOI_FLAGS,
            out USEROBJECTFLAGS flags,
            Marshal.SizeOf<USEROBJECTFLAGS>(),
            out _))
        {
            if ((flags.dwFlags & WSF_VISIBLE) == 0)
            {
                return new DesktopSessionInfo(false, 0, "window_station_not_visible");
            }
        }

        int screenCount = Screen.AllScreens.Length;
        if (screenCount == 0)
        {
            return new DesktopSessionInfo(false, 0, "no_screens_available");
        }

        return new DesktopSessionInfo(true, screenCount, null);
    }

    /// <summary>
    /// Spawns a detached child process with zero console window (`CREATE_NO_WINDOW`) and
    /// `bInheritHandles = false` so redirected parent stdout/stderr pipes never hang.
    /// </summary>
    public static bool TrySpawnDetachedNoWindow(
        string executablePath,
        IReadOnlyList<string> arguments,
        out SpawnedProcessHandle? handle,
        out string? error)
    {
        handle = null;
        error = null;

        var cmdLine = new StringBuilder();
        cmdLine.Append(QuoteWindowsArgument(executablePath));
        for (int i = 0; i < arguments.Count; i++)
        {
            cmdLine.Append(' ');
            cmdLine.Append(QuoteWindowsArgument(arguments[i]));
        }

        var startupInfo = new STARTUPINFO
        {
            cb = Marshal.SizeOf<STARTUPINFO>(),
        };

        uint flags = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP;
        bool ok = CreateProcessW(
            lpApplicationName: executablePath,
            lpCommandLine: cmdLine,
            lpProcessAttributes: 0,
            lpThreadAttributes: 0,
            bInheritHandles: false,
            dwCreationFlags: flags,
            lpEnvironment: 0,
            lpCurrentDirectory: null,
            lpStartupInfo: ref startupInfo,
            lpProcessInformation: out PROCESS_INFORMATION procInfo);

        if (!ok)
        {
            int win32Err = Marshal.GetLastWin32Error();
            error = $"CreateProcessW failed (win32_error={win32Err})";
            return false;
        }

        if (procInfo.hThread != 0)
        {
            CloseHandle(procInfo.hThread);
        }

        handle = new SpawnedProcessHandle(procInfo.hProcess);
        return true;
    }

    public static string QuoteWindowsArgument(string arg)
    {
        if (string.IsNullOrEmpty(arg))
        {
            return "\"\"";
        }

        bool needsQuotes = false;
        foreach (char c in arg)
        {
            if (char.IsWhiteSpace(c) || c == '"')
            {
                needsQuotes = true;
                break;
            }
        }

        if (!needsQuotes)
        {
            return arg;
        }

        var sb = new StringBuilder();
        sb.Append('"');
        int backslashes = 0;
        foreach (char c in arg)
        {
            if (c == '\\')
            {
                backslashes++;
            }
            else if (c == '"')
            {
                sb.Append('\\', backslashes * 2 + 1);
                sb.Append('"');
                backslashes = 0;
            }
            else
            {
                if (backslashes > 0)
                {
                    sb.Append('\\', backslashes);
                    backslashes = 0;
                }
                sb.Append(c);
            }
        }

        if (backslashes > 0)
        {
            sb.Append('\\', backslashes * 2);
        }

        sb.Append('"');
        return sb.ToString();
    }
}
