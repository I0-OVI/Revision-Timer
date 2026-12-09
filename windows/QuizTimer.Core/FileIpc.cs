using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using Microsoft.Win32.SafeHandles;

namespace QuizTimer.Core;

public sealed class IpcCommand
{
    [JsonPropertyName("seq")]
    public ulong Seq { get; set; }

    [JsonPropertyName("action")]
    public string Action { get; set; } = "";

    [JsonPropertyName("duration_seconds")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public int? DurationSeconds { get; set; }

    [JsonPropertyName("delay_seconds")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public int? DelaySeconds { get; set; }

    [JsonPropertyName("title")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public string? Title { get; set; }

    [JsonPropertyName("created_at")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public double? CreatedAt { get; set; }
}

public sealed class HudWindowFrame
{
    [JsonPropertyName("x")]
    public double X { get; set; }

    [JsonPropertyName("y")]
    public double Y { get; set; }

    [JsonPropertyName("width")]
    public double Width { get; set; }

    [JsonPropertyName("height")]
    public double Height { get; set; }

    public HudWindowFrame() { }

    public HudWindowFrame(double x, double y, double width, double height)
    {
        X = x;
        Y = y;
        Width = width;
        Height = height;
    }
}

public sealed class HudVisibilityInfo
{
    [JsonPropertyName("mode")]
    public string Mode { get; set; } = "headless";

    [JsonPropertyName("launch_mode")]
    public string LaunchMode { get; set; } = "headless";

    [JsonPropertyName("listen_mode")]
    public bool ListenMode { get; set; }

    [JsonPropertyName("window_server_available")]
    public bool WindowServerAvailable { get; set; }

    [JsonPropertyName("screen_count")]
    public int ScreenCount { get; set; }

    [JsonPropertyName("expected_visible")]
    public bool ExpectedVisible { get; set; }

    [JsonPropertyName("visibility_state")]
    public string VisibilityState { get; set; } = "headless";

    [JsonPropertyName("hud_visible")]
    public bool HudVisible { get; set; }

    [JsonPropertyName("ever_confirmed_visible")]
    public bool EverConfirmedVisible { get; set; }

    [JsonPropertyName("win32_visible")]
    public bool Win32Visible { get; set; }

    [JsonPropertyName("window_handle")]
    public long WindowHandle { get; set; }

    [JsonPropertyName("screen_name")]
    public string? ScreenName { get; set; }

    [JsonPropertyName("window_frame")]
    public HudWindowFrame? WindowFrame { get; set; }

    [JsonPropertyName("present_attempts")]
    public int PresentAttempts { get; set; }

    [JsonPropertyName("error")]
    public string? Error { get; set; }

    public static HudVisibilityInfo Headless(bool listenMode) => new()
    {
        Mode = "headless",
        LaunchMode = "headless",
        ListenMode = listenMode,
        WindowServerAvailable = false,
        ScreenCount = 0,
        ExpectedVisible = false,
        VisibilityState = "headless",
        HudVisible = false,
        EverConfirmedVisible = false,
        Win32Visible = false,
        WindowHandle = 0,
        ScreenName = null,
        WindowFrame = null,
        PresentAttempts = 0,
        Error = null,
    };

    public static HudVisibilityInfo DesktopUnavailable(
        string launchMode,
        bool listenMode,
        int screenCount,
        string reason) => new()
    {
        Mode = "gui",
        LaunchMode = launchMode,
        ListenMode = listenMode,
        WindowServerAvailable = false,
        ScreenCount = screenCount,
        ExpectedVisible = false,
        VisibilityState = "window_server_unavailable",
        HudVisible = false,
        EverConfirmedVisible = false,
        Win32Visible = false,
        WindowHandle = 0,
        ScreenName = null,
        WindowFrame = null,
        PresentAttempts = 0,
        Error = reason,
    };
}

public sealed class IpcStatus
{
    [JsonPropertyName("pid")]
    public int Pid { get; set; }

    [JsonPropertyName("state")]
    public string State { get; set; } = "idle";

    [JsonPropertyName("ack_seq")]
    public ulong AckSeq { get; set; }

    [JsonPropertyName("generation")]
    public ulong Generation { get; set; }

    [JsonPropertyName("active")]
    public bool Active { get; set; }

    [JsonPropertyName("scheduled")]
    public bool Scheduled { get; set; }

    [JsonPropertyName("title")]
    public string Title { get; set; } = TimerEngine.DefaultTitle;

    [JsonPropertyName("total_seconds")]
    public double TotalSeconds { get; set; }

    [JsonPropertyName("remaining_seconds")]
    public double RemainingSeconds { get; set; }

    [JsonPropertyName("delay_remaining_seconds")]
    public double DelayRemainingSeconds { get; set; }

    [JsonPropertyName("display_seconds")]
    public int DisplaySeconds { get; set; }

    [JsonPropertyName("formatted_time")]
    public string FormattedTime { get; set; } = "00:00";

    [JsonPropertyName("updated_at")]
    public double UpdatedAt { get; set; }

    [JsonPropertyName("hud_visible")]
    public bool HudVisible { get; set; }

    [JsonPropertyName("visibility_state")]
    public string VisibilityState { get; set; } = "headless";

    [JsonPropertyName("window_server_available")]
    public bool WindowServerAvailable { get; set; }

    [JsonPropertyName("launch_mode")]
    public string LaunchMode { get; set; } = "headless";

    [JsonPropertyName("listen_mode")]
    public bool ListenMode { get; set; }

    [JsonPropertyName("error")]
    public string? Error { get; set; }

    [JsonPropertyName("visibility")]
    public HudVisibilityInfo Visibility { get; set; } = HudVisibilityInfo.Headless(false);
}

public sealed class ControllerResult
{
    [JsonPropertyName("ok")]
    public bool Ok { get; set; }

    [JsonPropertyName("status")]
    public string Status { get; set; } = "";

    [JsonPropertyName("replaced")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public bool? Replaced { get; set; }

    [JsonPropertyName("duration_seconds")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public int? DurationSeconds { get; set; }

    [JsonPropertyName("delay_seconds")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public int? DelaySeconds { get; set; }

    [JsonPropertyName("error")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public string? Error { get; set; }

    [JsonPropertyName("returncode")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public int? ReturnCode { get; set; }

    [JsonPropertyName("response")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public IpcStatus? Response { get; set; }

    [JsonPropertyName("last_status")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public IpcStatus? LastStatus { get; set; }
}

[JsonSerializable(typeof(IpcCommand))]
[JsonSerializable(typeof(IpcStatus))]
[JsonSerializable(typeof(HudVisibilityInfo))]
[JsonSerializable(typeof(HudWindowFrame))]
[JsonSerializable(typeof(ControllerResult))]
public partial class QuizTimerJsonContext : JsonSerializerContext
{
}

public sealed class FileIpcException : Exception
{
    public string Code { get; }

    public FileIpcException(string code, string message) : base(message)
    {
        Code = code;
    }
}

public static class RuntimeDirectory
{
    public static string CanonicalPath()
    {
        if (OperatingSystem.IsWindows())
        {
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (!string.IsNullOrWhiteSpace(localAppData))
            {
                return Path.Combine(localAppData, "QuizTimer", "runtime");
            }

            return Path.Combine(Path.GetTempPath(), "QuizTimer", "runtime");
        }

        uint uid = NativeFileLock.GetPosixUid();
        return $"/tmp/quiz-timer-{uid}";
    }

    public static string Resolve(string? requestedDir, bool headless, TextWriter? noticeWriter = null)
    {
        string canonical = CanonicalPath();
        string? envDir = Environment.GetEnvironmentVariable("QUIZ_TIMER_RUNTIME_DIR")?.Trim();

        if (!headless)
        {
            string? custom = !string.IsNullOrWhiteSpace(requestedDir) ? requestedDir : envDir;
            if (!string.IsNullOrWhiteSpace(custom) && !PathsEqual(custom, canonical))
            {
                (noticeWriter ?? Console.Error).WriteLine(
                    $"Notice: non-headless GUI enforces per-user canonical runtime directory {canonical} (ignoring custom {custom}).");
            }

            EnsureSecureDirectory(canonical);
            return canonical;
        }

        string target = !string.IsNullOrWhiteSpace(requestedDir)
            ? requestedDir!
            : !string.IsNullOrWhiteSpace(envDir)
                ? envDir!
                : canonical;

        EnsureSecureDirectory(target);
        return target;
    }

    public static void EnsureSecureDirectory(string path)
    {
        if (string.IsNullOrWhiteSpace(path))
        {
            throw new FileIpcException("insecure_runtime_dir", "Runtime directory path is empty.");
        }

        if (OperatingSystem.IsWindows())
        {
            EnsureSecureWindowsDirectory(path);
        }
        else
        {
            EnsureSecurePosixDirectory(path);
        }
    }

    private static void EnsureSecureWindowsDirectory(string path)
    {
        if (File.Exists(path) && !Directory.Exists(path))
        {
            throw new FileIpcException("insecure_runtime_dir", $"Runtime path is not a directory: {path}");
        }

        if (!Directory.Exists(path))
        {
            // Also verify no existing parent path is a reparse point at the leaf.
            Directory.CreateDirectory(path);
        }

        FileAttributes attrs = File.GetAttributes(path);
        if ((attrs & FileAttributes.Directory) == 0)
        {
            throw new FileIpcException("insecure_runtime_dir", $"Runtime path is not a regular directory: {path}");
        }

        if ((attrs & FileAttributes.ReparsePoint) != 0)
        {
            throw new FileIpcException("insecure_runtime_dir", $"Runtime path must not be a symlink or junction: {path}");
        }
    }

    private static void EnsureSecurePosixDirectory(string path)
    {
        if (!Directory.Exists(path) && !File.Exists(path))
        {
            string? parent = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(parent) && !Directory.Exists(parent))
            {
                Directory.CreateDirectory(parent);
            }

            if (OperatingSystem.IsLinux() || OperatingSystem.IsMacOS())
            {
                Directory.CreateDirectory(
                    path,
                    UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
            }
            else
            {
                Directory.CreateDirectory(path);
            }
        }

        var dirInfo = new DirectoryInfo(path);
        if (!dirInfo.Exists)
        {
            throw new FileIpcException("insecure_runtime_dir", $"Runtime path is not a regular directory: {path}");
        }

        if (dirInfo.LinkTarget is not null || (dirInfo.Attributes & FileAttributes.ReparsePoint) != 0)
        {
            throw new FileIpcException("insecure_runtime_dir", $"Runtime path is a symlink: {path}");
        }

        if (OperatingSystem.IsLinux() || OperatingSystem.IsMacOS())
        {
            UnixFileMode mode = File.GetUnixFileMode(path);
            UnixFileMode forbidden =
                UnixFileMode.GroupRead | UnixFileMode.GroupWrite | UnixFileMode.GroupExecute |
                UnixFileMode.OtherRead | UnixFileMode.OtherWrite | UnixFileMode.OtherExecute;
            if ((mode & forbidden) != 0)
            {
                throw new FileIpcException(
                    "insecure_runtime_dir",
                    $"Runtime directory has insecure permissions (expected 0700): {path}");
            }
        }
    }

    private static bool PathsEqual(string a, string b)
    {
        string normA = Path.GetFullPath(a).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        string normB = Path.GetFullPath(b).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        return string.Equals(
            normA,
            normB,
            OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal);
    }
}

/// <summary>
/// Cross-platform kernel-enforced advisory/mandatory file lock:
/// - Windows: Win32 LockFileEx / UnlockFileEx on byte 0 (interoperates with Python ctypes LockFileEx).
/// - POSIX (macOS/Linux): open(O_CREAT|O_RDWR|O_NOFOLLOW|O_CLOEXEC) + flock(fd, LOCK_EX [| LOCK_NB])
///   (avoids .NET FileStream's internal Unix flock(LOCK_SH) and interoperates with Swift/Python flock).
/// </summary>
public sealed class FileLockHandle : IDisposable
{
    private FileStream? _winStream;
    private int _posixFd = -1;
    private bool _locked;

    private FileLockHandle(FileStream winStream)
    {
        _winStream = winStream;
        _locked = true;
    }

    private FileLockHandle(int posixFd)
    {
        _posixFd = posixFd;
        _locked = true;
    }

    public static FileLockHandle AcquireBlocking(string path)
    {
        if (OperatingSystem.IsWindows())
        {
            FileStream stream = OpenWindowsLockStream(path);
            try
            {
                if (!NativeFileLock.WindowsLockExclusive(stream.SafeFileHandle, nonBlocking: false, out int err))
                {
                    throw new IOException($"Failed to acquire blocking lock on {path} (win32_error={err})");
                }

                return new FileLockHandle(stream);
            }
            catch
            {
                stream.Dispose();
                throw;
            }
        }

        int fd = NativeFileLock.PosixOpenLockFile(path);
        try
        {
            if (!NativeFileLock.PosixLockExclusive(fd, nonBlocking: false, out int err))
            {
                throw new IOException($"Failed to acquire blocking flock on {path} (errno={err})");
            }

            return new FileLockHandle(fd);
        }
        catch
        {
            NativeFileLock.PosixClose(fd);
            throw;
        }
    }

    public static FileLockHandle? TryAcquireNonBlocking(string path)
    {
        if (OperatingSystem.IsWindows())
        {
            FileStream stream = OpenWindowsLockStream(path);
            try
            {
                if (NativeFileLock.WindowsLockExclusive(stream.SafeFileHandle, nonBlocking: true, out int err))
                {
                    return new FileLockHandle(stream);
                }

                stream.Dispose();
                if (NativeFileLock.IsContentionError(err))
                {
                    return null;
                }

                throw new IOException($"Failed to acquire non-blocking lock on {path} (win32_error={err})");
            }
            catch
            {
                stream.Dispose();
                throw;
            }
        }

        int fd = NativeFileLock.PosixOpenLockFile(path);
        try
        {
            if (NativeFileLock.PosixLockExclusive(fd, nonBlocking: true, out int err))
            {
                return new FileLockHandle(fd);
            }

            NativeFileLock.PosixClose(fd);
            if (NativeFileLock.IsContentionError(err))
            {
                return null;
            }

            throw new IOException($"Failed to acquire non-blocking flock on {path} (errno={err})");
        }
        catch
        {
            NativeFileLock.PosixClose(fd);
            throw;
        }
    }

    public static bool IsLockedByAnother(string path)
    {
        try
        {
            using FileLockHandle? handle = TryAcquireNonBlocking(path);
            return handle is null;
        }
        catch
        {
            return false;
        }
    }

    private static FileStream OpenWindowsLockStream(string path)
    {
        if (File.Exists(path))
        {
            FileAttributes attrs = File.GetAttributes(path);
            if ((attrs & FileAttributes.ReparsePoint) != 0)
            {
                throw new FileIpcException("insecure_lock_file", $"Lock file must not be a symlink: {path}");
            }
        }

        return new FileStream(
            path,
            FileMode.OpenOrCreate,
            FileAccess.ReadWrite,
            FileShare.ReadWrite,
            bufferSize: 1,
            FileOptions.None);
    }

    public void Dispose()
    {
        if (_winStream is not null)
        {
            try
            {
                if (_locked)
                {
                    NativeFileLock.WindowsUnlockExclusive(_winStream.SafeFileHandle);
                    _locked = false;
                }
            }
            catch
            {
                // Best-effort unlock before closing handle; OS releases lock on handle close regardless.
            }
            finally
            {
                _winStream.Dispose();
                _winStream = null;
            }
        }

        if (_posixFd >= 0)
        {
            int fd = _posixFd;
            _posixFd = -1;
            try
            {
                if (_locked)
                {
                    NativeFileLock.PosixUnlock(fd);
                    _locked = false;
                }
            }
            catch
            {
                // Ignore unlock error before close.
            }
            finally
            {
                NativeFileLock.PosixClose(fd);
            }
        }
    }
}

internal static class NativeFileLock
{
    private const uint LOCKFILE_FAIL_IMMEDIATELY = 0x00000001;
    private const uint LOCKFILE_EXCLUSIVE_LOCK = 0x00000002;
    private const int ERROR_LOCK_VIOLATION = 33;
    private const int ERROR_IO_PENDING = 997;

    private const int LOCK_EX = 2;
    private const int LOCK_NB = 4;
    private const int LOCK_UN = 8;
    private const int EINTR = 4;

    [StructLayout(LayoutKind.Sequential)]
    private struct NativeOverlappedSimple
    {
        public nuint Internal;
        public nuint InternalHigh;
        public uint Offset;
        public uint OffsetHigh;
        public nint EventHandle;
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool LockFileEx(
        SafeFileHandle hFile,
        uint dwFlags,
        uint dwReserved,
        uint nNumberOfBytesToLockLow,
        uint nNumberOfBytesToLockHigh,
        ref NativeOverlappedSimple lpOverlapped);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool UnlockFileEx(
        SafeFileHandle hFile,
        uint dwReserved,
        uint nNumberOfBytesToUnlockLow,
        uint nNumberOfBytesToUnlockHigh,
        ref NativeOverlappedSimple lpOverlapped);

    [DllImport("libc", EntryPoint = "open", SetLastError = true)]
    private static extern int PosixOpenNoCreate([MarshalAs(UnmanagedType.LPUTF8Str)] string pathname, int flags);

    [DllImport("libc", EntryPoint = "close", SetLastError = true)]
    private static extern int PosixCloseRaw(int fd);

    [DllImport("libc", EntryPoint = "flock", SetLastError = true)]
    private static extern int PosixFlock(int fd, int operation);

    [DllImport("libc", EntryPoint = "getuid")]
    private static extern uint PosixGetUid();

    public static uint GetPosixUid() => OperatingSystem.IsWindows() ? 0u : PosixGetUid();

    public static int PosixOpenLockFile(string path)
    {
        // Avoid calling variadic open(..., O_CREAT, mode) directly via P/Invoke on macOS arm64 ABI:
        // create the file via BCL (which passes mode safely) if absent, then open without O_CREAT.
        if (!File.Exists(path))
        {
            try
            {
                if (OperatingSystem.IsMacOS() || OperatingSystem.IsLinux())
                {
                    using SafeFileHandle created = File.OpenHandle(
                        path,
                        FileMode.OpenOrCreate,
                        FileAccess.ReadWrite,
                        FileShare.ReadWrite,
                        FileOptions.None,
                        preallocationSize: 0);
                    File.SetUnixFileMode(path, UnixFileMode.UserRead | UnixFileMode.UserWrite);
                }
            }
            catch (IOException)
            {
                // Another thread/process may have created and locked the file concurrently.
            }
        }

        // O_RDWR | O_NOFOLLOW | O_CLOEXEC differ between macOS and Linux.
        int flags = OperatingSystem.IsMacOS()
            ? (0x0002 | 0x0100 | 0x1000000)
            : (0x0002 | 0x20000 | 0x80000);
        int fd = PosixOpenNoCreate(path, flags);
        if (fd < 0)
        {
            int err = Marshal.GetLastPInvokeError();
            throw new IOException($"open({path}) failed (errno={err})");
        }
        return fd;
    }

    public static void PosixClose(int fd)
    {
        if (fd >= 0)
        {
            PosixCloseRaw(fd);
        }
    }

    public static bool WindowsLockExclusive(SafeFileHandle handle, bool nonBlocking, out int errorCode)
    {
        var ov = new NativeOverlappedSimple();
        uint flags = LOCKFILE_EXCLUSIVE_LOCK | (nonBlocking ? LOCKFILE_FAIL_IMMEDIATELY : 0u);
        if (LockFileEx(handle, flags, 0, 1, 0, ref ov))
        {
            errorCode = 0;
            return true;
        }

        errorCode = Marshal.GetLastWin32Error();
        return false;
    }

    public static void WindowsUnlockExclusive(SafeFileHandle handle)
    {
        var ov = new NativeOverlappedSimple();
        UnlockFileEx(handle, 0, 1, 0, ref ov);
    }

    public static bool PosixLockExclusive(int fd, bool nonBlocking, out int errorCode)
    {
        int op = LOCK_EX | (nonBlocking ? LOCK_NB : 0);
        while (true)
        {
            if (PosixFlock(fd, op) == 0)
            {
                errorCode = 0;
                return true;
            }

            int err = Marshal.GetLastPInvokeError();
            if (err == EINTR)
            {
                continue;
            }

            errorCode = err;
            return false;
        }
    }

    public static void PosixUnlock(int fd)
    {
        PosixFlock(fd, LOCK_UN);
    }

    public static bool IsContentionError(int errorCode)
    {
        if (OperatingSystem.IsWindows())
        {
            return errorCode == ERROR_LOCK_VIOLATION || errorCode == ERROR_IO_PENDING;
        }

        // EWOULDBLOCK / EAGAIN: 35 on macOS, 11 on Linux
        return errorCode == 35 || errorCode == 11;
    }
}

public sealed class FileIpcChannel : IDisposable
{
    public const int MaxJsonBytes = 16_384;

    public string RuntimeDir { get; }
    public string GuiLockPath { get; }
    public string ControlLockPath { get; }
    public string CommandPath { get; }
    public string StatusPath { get; }
    public string WakeEventName { get; }

    private FileLockHandle? _guiLock;

    public FileIpcChannel(string runtimeDir)
    {
        RuntimeDir = runtimeDir;
        GuiLockPath = Path.Combine(runtimeDir, "gui.lock");
        ControlLockPath = Path.Combine(runtimeDir, "control.lock");
        CommandPath = Path.Combine(runtimeDir, "command.json");
        StatusPath = Path.Combine(runtimeDir, "status.json");

        byte[] hash = SHA256.HashData(Encoding.UTF8.GetBytes(Path.GetFullPath(runtimeDir).ToLowerInvariant()));
        string hex = Convert.ToHexString(hash[..8]);
        WakeEventName = $"Local\\QuizTimerWake_{hex}";
    }

    public bool TryAcquireSingleInstanceLock()
    {
        RuntimeDirectory.EnsureSecureDirectory(RuntimeDir);
        _guiLock = FileLockHandle.TryAcquireNonBlocking(GuiLockPath);
        return _guiLock is not null;
    }

    public void ReleaseLock()
    {
        _guiLock?.Dispose();
        _guiLock = null;
    }

    public bool IsGuiLockHeld() => FileLockHandle.IsLockedByAnother(GuiLockPath);

    public FileLockHandle AcquireControlLock()
    {
        RuntimeDirectory.EnsureSecureDirectory(RuntimeDir);
        return FileLockHandle.AcquireBlocking(ControlLockPath);
    }

    public IpcCommand? ReadLatestCommand() => ReadJsonFile(CommandPath, QuizTimerJsonContext.Default.IpcCommand);

    public IpcStatus? ReadStatus() => ReadJsonFile(StatusPath, QuizTimerJsonContext.Default.IpcStatus);

    public ulong ReadStatusAckSeq() => ReadStatus()?.AckSeq ?? 0;

    public ulong NextSequence()
    {
        ulong cmdSeq = ReadLatestCommand()?.Seq ?? 0;
        ulong ackSeq = ReadStatusAckSeq();
        return Math.Max(cmdSeq, ackSeq) + 1;
    }

    public void WriteCommand(IpcCommand command)
    {
        AtomicWriteJson(CommandPath, command, QuizTimerJsonContext.Default.IpcCommand);
        SignalWakeEvent();
    }

    public void WriteStatus(
        string state,
        ulong ackSeq,
        TimerSnapshot snapshot,
        HudVisibilityInfo visibility,
        string? error = null)
    {
        var payload = new IpcStatus
        {
            Pid = Environment.ProcessId,
            State = state,
            AckSeq = ackSeq,
            Generation = snapshot.Generation,
            Active = snapshot.IsActive,
            Scheduled = snapshot.IsScheduled,
            Title = snapshot.Title,
            TotalSeconds = snapshot.TotalDuration,
            RemainingSeconds = snapshot.RemainingSeconds,
            DelayRemainingSeconds = snapshot.DelayRemainingSeconds,
            DisplaySeconds = snapshot.DisplaySeconds,
            FormattedTime = snapshot.FormattedTime,
            UpdatedAt = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0,
            HudVisible = visibility.HudVisible,
            VisibilityState = visibility.VisibilityState,
            WindowServerAvailable = visibility.WindowServerAvailable,
            LaunchMode = visibility.LaunchMode,
            ListenMode = visibility.ListenMode,
            Error = error ?? visibility.Error,
            Visibility = visibility,
        };
        AtomicWriteJson(StatusPath, payload, QuizTimerJsonContext.Default.IpcStatus);
    }

    public void SignalWakeEvent()
    {
        if (!OperatingSystem.IsWindows())
        {
            return;
        }

        try
        {
            if (EventWaitHandle.TryOpenExisting(WakeEventName, out EventWaitHandle? evt))
            {
                using (evt)
                {
                    evt.Set();
                }
            }
        }
        catch
        {
            // Non-fatal: FileSystemWatcher and 50ms tick also observe command.json.
        }
    }

    public static T? ReadJsonFile<T>(string path, System.Text.Json.Serialization.Metadata.JsonTypeInfo<T> typeInfo)
        where T : class
    {
        for (int attempt = 0; attempt < 4; attempt++)
        {
            try
            {
                if (!File.Exists(path))
                {
                    return null;
                }

                FileAttributes attrs = File.GetAttributes(path);
                if ((attrs & FileAttributes.ReparsePoint) != 0 || (attrs & FileAttributes.Directory) != 0)
                {
                    return null;
                }

                using var stream = new FileStream(
                    path,
                    FileMode.Open,
                    FileAccess.Read,
                    FileShare.ReadWrite | FileShare.Delete);
                if (stream.Length <= 0 || stream.Length > MaxJsonBytes)
                {
                    return null;
                }

                return JsonSerializer.Deserialize(stream, typeInfo);
            }
            catch (FileNotFoundException)
            {
                return null;
            }
            catch (IOException) when (attempt < 3)
            {
                Thread.Sleep(5);
            }
            catch (UnauthorizedAccessException) when (attempt < 3)
            {
                Thread.Sleep(5);
            }
            catch
            {
                return null;
            }
        }

        return null;
    }

    public static void AtomicWriteJson<T>(
        string targetPath,
        T value,
        System.Text.Json.Serialization.Metadata.JsonTypeInfo<T> typeInfo)
    {
        byte[] jsonBytes = JsonSerializer.SerializeToUtf8Bytes(value, typeInfo);
        byte[] payload = new byte[jsonBytes.Length + 1];
        Buffer.BlockCopy(jsonBytes, 0, payload, 0, jsonBytes.Length);
        payload[^1] = (byte)'\n';

        string tmpPath = $"{targetPath}.tmp.{Environment.ProcessId}.{Environment.TickCount64}.{Random.Shared.Next(100000, 999999)}";
        try
        {
            using (var fs = new FileStream(
                tmpPath,
                FileMode.CreateNew,
                FileAccess.Write,
                FileShare.None))
            {
                fs.Write(payload, 0, payload.Length);
                fs.Flush(flushToDisk: true);
            }

            if (OperatingSystem.IsLinux() || OperatingSystem.IsMacOS())
            {
                File.SetUnixFileMode(tmpPath, UnixFileMode.UserRead | UnixFileMode.UserWrite);
            }

            Exception? lastMoveEx = null;
            for (int attempt = 0; attempt < 12; attempt++)
            {
                try
                {
                    File.Move(tmpPath, targetPath, overwrite: true);
                    lastMoveEx = null;
                    break;
                }
                catch (IOException ex) when (attempt < 11)
                {
                    lastMoveEx = ex;
                    Thread.Sleep(8);
                }
                catch (UnauthorizedAccessException ex) when (attempt < 11)
                {
                    lastMoveEx = ex;
                    Thread.Sleep(8);
                }
            }

            if (lastMoveEx is not null)
            {
                throw lastMoveEx;
            }
        }
        catch
        {
            TryDeleteFile(tmpPath);
            throw;
        }
    }

    private static void TryDeleteFile(string path)
    {
        try
        {
            if (File.Exists(path))
            {
                File.Delete(path);
            }
        }
        catch
        {
            // Ignore cleanup failure.
        }
    }

    public void Dispose()
    {
        ReleaseLock();
    }
}

public interface IHostSpawner
{
    /// <summary>
    /// Spawns a detached single-instance host process configured with `--host --from-command-file`.
    /// Returns true if launch succeeded along with an optional exit-code polling delegate.
    /// </summary>
    bool TrySpawnHost(string runtimeDir, bool headless, out Func<int?>? pollExitCode, out string? error);
}

/// <summary>
/// Serialized single-instance controller implementing start, schedule, cancel, quit, and status
/// over FileIpcChannel, matching hooks/timer_control.py semantics.
/// </summary>
public sealed class TimerControllerClient
{
    private readonly FileIpcChannel _ipc;
    private readonly IHostSpawner _spawner;
    private readonly bool _headless;
    private readonly TimeSpan _ackTimeout;
    private readonly TimeSpan _coldLaunchTimeout;
    private readonly TimeSpan _visibilityCommitTimeout;

    public TimerControllerClient(
        FileIpcChannel ipc,
        IHostSpawner spawner,
        bool headless,
        TimeSpan? ackTimeout = null,
        TimeSpan? coldLaunchTimeout = null,
        TimeSpan? visibilityCommitTimeout = null)
    {
        _ipc = ipc;
        _spawner = spawner;
        _headless = headless;
        _ackTimeout = ackTimeout ?? TimeSpan.FromMilliseconds(1200);
        _coldLaunchTimeout = coldLaunchTimeout ?? TimeSpan.FromMilliseconds(4000);
        _visibilityCommitTimeout = visibilityCommitTimeout ?? TimeSpan.FromMilliseconds(900);
    }

    public ControllerResult Start(int durationSeconds, string title)
    {
        if (durationSeconds < TimerEngine.MinDurationSeconds || durationSeconds > TimerEngine.MaxDurationSeconds)
        {
            return new ControllerResult
            {
                Ok = false,
                Status = "invalid_duration",
                Error = $"duration_seconds out of range ({TimerEngine.MinDurationSeconds}..{TimerEngine.MaxDurationSeconds})",
            };
        }

        string safeTitle = TimerEngine.SanitizeTitle(title);
        using FileLockHandle controlLock = _ipc.AcquireControlLock();

        IpcStatus? prev = _ipc.ReadStatus();
        string? prevState = prev?.State;
        bool wasRunningBefore = string.Equals(prevState, "running", StringComparison.Ordinal);
        bool wasActiveOrScheduled = prevState is "running" or "scheduled";

        ulong nextSeq = _ipc.NextSequence();
        _ipc.WriteCommand(new IpcCommand
        {
            Seq = nextSeq,
            Action = "start",
            DurationSeconds = durationSeconds,
            Title = safeTitle,
            CreatedAt = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0,
        });

        // Case 1: Active host holds gui.lock -> update in-place.
        if (_ipc.IsGuiLockHeld())
        {
            DateTime deadline = DateTime.UtcNow + _ackTimeout;
            while (DateTime.UtcNow < deadline)
            {
                IpcStatus? st = _ipc.ReadStatus();
                if (st is not null && st.AckSeq >= nextSeq)
                {
                    if (IsDesktopUnavailable(st))
                    {
                        return DesktopUnavailableResult(st);
                    }

                    if (st.State is "running" or "finished")
                    {
                        return FinalizeImmediateStartResult(
                            st,
                            nextSeq,
                            durationSeconds,
                            wasActiveOrScheduled ? "replaced" : "started",
                            returnCode: null);
                    }
                }

                if (!_ipc.IsGuiLockHeld())
                {
                    break;
                }

                Thread.Sleep(15);
            }

            if (_ipc.IsGuiLockHeld())
            {
                return new ControllerResult
                {
                    Ok = false,
                    Status = "instance_unresponsive",
                    Error = "Active timer holds gui.lock but did not acknowledge command within timeout",
                };
            }
        }

        // Case 2: Cold start or exit-boundary restart.
        if (!_spawner.TrySpawnHost(_ipc.RuntimeDir, _headless, out Func<int?>? pollExit, out string? spawnErr))
        {
            return new ControllerResult
            {
                Ok = false,
                Status = "spawn_failed",
                Error = spawnErr ?? "Failed to launch timer host process",
            };
        }

        IpcStatus? latest = WaitForColdLaunchAck(nextSeq, pollExit);
        if (latest is not null && IsDesktopUnavailable(latest))
        {
            return DesktopUnavailableResult(latest, pollExit?.Invoke());
        }

        if (latest is not null && latest.State is "running" or "finished")
        {
            return FinalizeImmediateStartResult(
                latest,
                nextSeq,
                durationSeconds,
                wasRunningBefore ? "restarted" : "started",
                returnCode: pollExit?.Invoke());
        }

        int? rc = pollExit?.Invoke();
        return new ControllerResult
        {
            Ok = false,
            Status = "spawn_failed",
            Error = $"Timer host did not acknowledge start within timeout (returncode={rc?.ToString() ?? "running"})",
            ReturnCode = rc,
        };
    }

    public ControllerResult Schedule(int durationSeconds, int delaySeconds, string title)
    {
        if (durationSeconds < TimerEngine.MinDurationSeconds || durationSeconds > TimerEngine.MaxDurationSeconds)
        {
            return new ControllerResult
            {
                Ok = false,
                Status = "invalid_duration",
                Error = $"duration_seconds out of range ({TimerEngine.MinDurationSeconds}..{TimerEngine.MaxDurationSeconds})",
            };
        }

        if (delaySeconds < TimerEngine.MinDelaySeconds || delaySeconds > TimerEngine.MaxDelaySeconds)
        {
            return new ControllerResult
            {
                Ok = false,
                Status = "invalid_delay",
                Error = $"delay_seconds out of range ({TimerEngine.MinDelaySeconds}..{TimerEngine.MaxDelaySeconds})",
            };
        }

        string safeTitle = TimerEngine.SanitizeTitle(title);
        using FileLockHandle controlLock = _ipc.AcquireControlLock();

        IpcStatus? prev = _ipc.ReadStatus();
        bool wasActiveOrScheduled = prev?.State is "running" or "scheduled";

        ulong nextSeq = _ipc.NextSequence();
        _ipc.WriteCommand(new IpcCommand
        {
            Seq = nextSeq,
            Action = "schedule",
            DurationSeconds = durationSeconds,
            DelaySeconds = delaySeconds,
            Title = safeTitle,
            CreatedAt = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0,
        });

        // Case 1: Active/scheduled/idle-listening host holds gui.lock -> update in-place.
        if (_ipc.IsGuiLockHeld())
        {
            DateTime deadline = DateTime.UtcNow + _ackTimeout;
            while (DateTime.UtcNow < deadline)
            {
                IpcStatus? st = _ipc.ReadStatus();
                if (st is not null && st.AckSeq >= nextSeq)
                {
                    if (IsDesktopUnavailable(st))
                    {
                        return DesktopUnavailableResult(st);
                    }

                    // While `scheduled`, the HUD is intentionally hidden; do NOT require visibility yet.
                    if (st.State == "scheduled")
                    {
                        return new ControllerResult
                        {
                            Ok = true,
                            Status = "scheduled",
                            Replaced = wasActiveOrScheduled,
                            DurationSeconds = durationSeconds,
                            DelaySeconds = delaySeconds,
                            Response = st,
                        };
                    }

                    if (st.State == "running")
                    {
                        ControllerResult visCheck = FinalizeImmediateStartResult(
                            st,
                            nextSeq,
                            durationSeconds,
                            "scheduled",
                            returnCode: null);
                        if (!visCheck.Ok)
                        {
                            visCheck.DelaySeconds = delaySeconds;
                            return visCheck;
                        }

                        return new ControllerResult
                        {
                            Ok = true,
                            Status = "scheduled",
                            Replaced = wasActiveOrScheduled,
                            DurationSeconds = durationSeconds,
                            DelaySeconds = delaySeconds,
                            Response = visCheck.Response,
                        };
                    }
                }

                if (!_ipc.IsGuiLockHeld())
                {
                    break;
                }

                Thread.Sleep(15);
            }

            if (_ipc.IsGuiLockHeld())
            {
                return new ControllerResult
                {
                    Ok = false,
                    Status = "instance_unresponsive",
                    Error = "Active timer holds gui.lock but did not acknowledge schedule within timeout",
                };
            }
        }

        // Case 2: Cold start or exit-boundary restart.
        if (!_spawner.TrySpawnHost(_ipc.RuntimeDir, _headless, out Func<int?>? pollExit, out string? spawnErr))
        {
            return new ControllerResult
            {
                Ok = false,
                Status = "spawn_failed",
                Error = spawnErr ?? "Failed to launch timer host process",
            };
        }

        IpcStatus? latest = WaitForColdLaunchAck(nextSeq, pollExit);
        if (latest is not null && IsDesktopUnavailable(latest))
        {
            return DesktopUnavailableResult(latest, pollExit?.Invoke());
        }

        if (latest is not null && latest.State == "scheduled")
        {
            return new ControllerResult
            {
                Ok = true,
                Status = "scheduled",
                Replaced = false,
                DurationSeconds = durationSeconds,
                DelaySeconds = delaySeconds,
                Response = latest,
            };
        }

        if (latest is not null && latest.State == "running")
        {
            ControllerResult visCheck = FinalizeImmediateStartResult(
                latest,
                nextSeq,
                durationSeconds,
                "scheduled",
                returnCode: pollExit?.Invoke());
            if (!visCheck.Ok)
            {
                visCheck.DelaySeconds = delaySeconds;
                return visCheck;
            }

            return new ControllerResult
            {
                Ok = true,
                Status = "scheduled",
                Replaced = false,
                DurationSeconds = durationSeconds,
                DelaySeconds = delaySeconds,
                Response = visCheck.Response,
            };
        }

        int? rc = pollExit?.Invoke();
        return new ControllerResult
        {
            Ok = false,
            Status = "spawn_failed",
            Error = $"Timer host did not acknowledge schedule within timeout (returncode={rc?.ToString() ?? "running"})",
            ReturnCode = rc,
        };
    }

    private ControllerResult FinalizeImmediateStartResult(
        IpcStatus st,
        ulong nextSeq,
        int durationSeconds,
        string successStatus,
        int? returnCode)
    {
        if (!_headless)
        {
            if (st.State == "running" && string.Equals(st.VisibilityState, "pending", StringComparison.Ordinal))
            {
                st = WaitForVisibilityCommit(nextSeq) ?? st;
                if (IsDesktopUnavailable(st))
                {
                    return DesktopUnavailableResult(st, returnCode);
                }
            }

            if (st.State == "running")
            {
                if (string.Equals(st.VisibilityState, "pending", StringComparison.Ordinal))
                {
                    return new ControllerResult
                    {
                        Ok = false,
                        Status = "hud_visibility_unconfirmed",
                        DurationSeconds = durationSeconds,
                        Error = ExtractStatusError(st)
                            ?? "Floating HUD visibility remained pending and could not be confirmed within timeout",
                        ReturnCode = returnCode,
                        Response = st,
                    };
                }

                if (!st.HudVisible || !string.Equals(st.VisibilityState, "visible", StringComparison.Ordinal))
                {
                    return new ControllerResult
                    {
                        Ok = false,
                        Status = "hud_not_visible",
                        DurationSeconds = durationSeconds,
                        Error = ExtractStatusError(st)
                            ?? $"Floating HUD could not be confirmed visible (visibility_state={st.VisibilityState})",
                        ReturnCode = returnCode,
                        Response = st,
                    };
                }
            }
            else if (st.State == "finished")
            {
                bool everVisible = st.Visibility?.EverConfirmedVisible == true;
                if (!everVisible)
                {
                    return new ControllerResult
                    {
                        Ok = false,
                        Status = "hud_not_visible",
                        DurationSeconds = durationSeconds,
                        Error = ExtractStatusError(st)
                            ?? "Timer finished without confirming the floating HUD visible on screen",
                        ReturnCode = returnCode,
                        Response = st,
                    };
                }
            }
        }

        return new ControllerResult
        {
            Ok = true,
            Status = successStatus,
            DurationSeconds = durationSeconds,
            Response = st,
        };
    }

    public ControllerResult Cancel()
    {
        using FileLockHandle controlLock = _ipc.AcquireControlLock();

        if (!_ipc.IsGuiLockHeld())
        {
            return new ControllerResult { Ok = true, Status = "not_running" };
        }

        ulong nextSeq = _ipc.NextSequence();
        _ipc.WriteCommand(new IpcCommand
        {
            Seq = nextSeq,
            Action = "cancel",
            CreatedAt = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0,
        });

        DateTime deadline = DateTime.UtcNow + _ackTimeout;
        while (DateTime.UtcNow < deadline)
        {
            IpcStatus? st = _ipc.ReadStatus();
            if (st is not null && st.AckSeq >= nextSeq)
            {
                return new ControllerResult { Ok = true, Status = "canceled", Response = st };
            }

            if (!_ipc.IsGuiLockHeld())
            {
                return new ControllerResult { Ok = true, Status = "canceled", Response = st };
            }

            Thread.Sleep(15);
        }

        return new ControllerResult
        {
            Ok = false,
            Status = "instance_unresponsive",
            Error = "Active timer holds gui.lock but did not acknowledge cancel within timeout",
        };
    }

    public ControllerResult Quit()
    {
        using FileLockHandle controlLock = _ipc.AcquireControlLock();

        if (!_ipc.IsGuiLockHeld())
        {
            return new ControllerResult { Ok = true, Status = "not_running" };
        }

        ulong nextSeq = _ipc.NextSequence();
        _ipc.WriteCommand(new IpcCommand
        {
            Seq = nextSeq,
            Action = "quit",
            CreatedAt = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0,
        });

        DateTime deadline = DateTime.UtcNow + _ackTimeout;
        while (DateTime.UtcNow < deadline)
        {
            if (!_ipc.IsGuiLockHeld())
            {
                return new ControllerResult { Ok = true, Status = "stopped", Response = _ipc.ReadStatus() };
            }

            Thread.Sleep(15);
        }

        return new ControllerResult
        {
            Ok = false,
            Status = "instance_unresponsive",
            Error = "Active timer holds gui.lock but did not exit after quit command within timeout",
        };
    }

    public ControllerResult QueryStatus()
    {
        RuntimeDirectory.EnsureSecureDirectory(_ipc.RuntimeDir);
        IpcStatus? st = _ipc.ReadStatus();
        if (!_ipc.IsGuiLockHeld())
        {
            return new ControllerResult
            {
                Ok = true,
                Status = "not_running",
                LastStatus = st,
            };
        }

        if (st is not null && st.State == "window_server_unavailable")
        {
            return DesktopUnavailableResult(st);
        }

        if (st is not null && st.State == "running")
        {
            return new ControllerResult { Ok = true, Status = "running", Response = st };
        }

        if (st is not null && st.State == "scheduled")
        {
            return new ControllerResult { Ok = true, Status = "scheduled", Response = st };
        }

        if (st is not null && st.State is "idle" or "finished" or "canceled")
        {
            return new ControllerResult { Ok = true, Status = "idle", Response = st };
        }

        return new ControllerResult { Ok = true, Status = "starting", Response = st };
    }

    private IpcStatus? WaitForColdLaunchAck(ulong nextSeq, Func<int?>? pollExit)
    {
        DateTime deadline = DateTime.UtcNow + _coldLaunchTimeout;
        while (DateTime.UtcNow < deadline)
        {
            IpcStatus? st = _ipc.ReadStatus();
            if (st is not null && st.AckSeq >= nextSeq)
            {
                return st;
            }

            int? rc = pollExit?.Invoke();
            if (rc.HasValue)
            {
                st = _ipc.ReadStatus();
                if (st is not null && st.AckSeq >= nextSeq)
                {
                    return st;
                }

                // If the spawned process exited 0 because another active host already holds gui.lock,
                // continue waiting for that active lock holder to acknowledge nextSeq.
                if (rc.Value == 0 && _ipc.IsGuiLockHeld())
                {
                    Thread.Sleep(15);
                    continue;
                }

                return null;
            }

            Thread.Sleep(15);
        }

        IpcStatus? finalSt = _ipc.ReadStatus();
        return finalSt is not null && finalSt.AckSeq >= nextSeq ? finalSt : null;
    }

    private IpcStatus? WaitForVisibilityCommit(ulong expectedSeq)
    {
        DateTime deadline = DateTime.UtcNow + _visibilityCommitTimeout;
        IpcStatus? latest = _ipc.ReadStatus();
        while (DateTime.UtcNow < deadline)
        {
            IpcStatus? st = _ipc.ReadStatus();
            if (st is not null && st.AckSeq >= expectedSeq)
            {
                latest = st;
                if (!string.Equals(st.VisibilityState, "pending", StringComparison.Ordinal))
                {
                    return st;
                }
            }

            Thread.Sleep(15);
        }

        return latest;
    }

    private static string? ExtractStatusError(IpcStatus st)
    {
        if (!string.IsNullOrWhiteSpace(st.Error))
        {
            return st.Error.Trim();
        }

        if (!string.IsNullOrWhiteSpace(st.Visibility?.Error))
        {
            return st.Visibility.Error.Trim();
        }

        return null;
    }

    private bool IsDesktopUnavailable(IpcStatus st)
    {
        if (st.State == "window_server_unavailable")
        {
            return true;
        }

        return !_headless && !st.WindowServerAvailable;
    }

    private static ControllerResult DesktopUnavailableResult(IpcStatus st, int? returnCode = null) => new()
    {
        Ok = false,
        Status = "window_server_unavailable",
        Error = ExtractStatusError(st) ?? "Interactive Windows desktop session unavailable",
        ReturnCode = returnCode,
        Response = st,
    };
}
