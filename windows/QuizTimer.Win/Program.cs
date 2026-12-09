using System.Text.Json;
using QuizTimer.Core;

namespace QuizTimer.Win;

internal sealed class WindowsHostSpawner : IHostSpawner
{
    public bool TrySpawnHost(
        string runtimeDir,
        bool headless,
        out Func<int?>? pollExitCode,
        out string? error)
    {
        pollExitCode = null;
        string? exePath = Environment.ProcessPath;
        if (string.IsNullOrWhiteSpace(exePath) || !File.Exists(exePath))
        {
            error = "Unable to determine quiz-timer.exe executable path.";
            return false;
        }

        var args = new List<string>
        {
            "--host",
            "--from-command-file",
            "--runtime-dir",
            runtimeDir,
        };
        if (headless)
        {
            args.Add("--headless");
        }

        if (!Win32Native.TrySpawnDetachedNoWindow(exePath, args, out SpawnedProcessHandle? handle, out error) ||
            handle is null)
        {
            return false;
        }

        // Caller polls during WaitForColdLaunchAck; dispose handle cleanly once process exits or GC finalizes.
        pollExitCode = () =>
        {
            int? rc = handle.PollExitCode();
            if (rc.HasValue)
            {
                handle.Dispose();
            }
            return rc;
        };
        return true;
    }
}

internal static class Program
{
    [STAThread]
    public static int Main(string[] args)
    {
        CliParseResult parsed = CliOptions.Parse(args);
        if (!parsed.Ok || parsed.Options is null)
        {
            var errResult = new ControllerResult
            {
                Ok = false,
                Status = parsed.ErrorStatus ?? "invalid_argument",
                Error = parsed.ErrorMessage ?? "Invalid arguments",
            };
            WriteJson(errResult);
            if (errResult.Status == "invalid_argument")
            {
                Console.Error.WriteLine(CliOptions.UsageText);
            }
            return 1;
        }

        CliOptions opts = parsed.Options;
        if (opts.Command == CliCommandKind.Help)
        {
            Console.WriteLine(CliOptions.UsageText);
            return 0;
        }

        if (opts.HostMode)
        {
            return RunHost(opts);
        }

        return RunControllerCli(opts);
    }

    private static int RunControllerCli(CliOptions opts)
    {
        try
        {
            string runtimeDir = RuntimeDirectory.Resolve(opts.RuntimeDir, opts.Headless, Console.Error);
            using var ipc = new FileIpcChannel(runtimeDir);
            var client = new TimerControllerClient(ipc, new WindowsHostSpawner(), opts.Headless);

            ControllerResult result = opts.Command switch
            {
                CliCommandKind.Start => client.Start(opts.DurationSeconds!.Value, opts.Title),
                CliCommandKind.Schedule => client.Schedule(
                    opts.DurationSeconds!.Value,
                    opts.DelaySeconds ?? TimerEngine.DefaultDelaySeconds,
                    opts.Title),
                CliCommandKind.Cancel => client.Cancel(),
                CliCommandKind.Quit => client.Quit(),
                CliCommandKind.Status => client.QueryStatus(),
                _ => new ControllerResult
                {
                    Ok = false,
                    Status = "invalid_argument",
                    Error = "Unsupported command",
                },
            };

            WriteJson(result);
            return result.Ok ? 0 : 1;
        }
        catch (FileIpcException ex)
        {
            WriteJson(new ControllerResult
            {
                Ok = false,
                Status = "runtime_dir_error",
                Error = ex.Message,
            });
            return 1;
        }
        catch (Exception ex)
        {
            WriteJson(new ControllerResult
            {
                Ok = false,
                Status = "runtime_error",
                Error = ex.Message,
            });
            return 1;
        }
    }

    private static int RunHost(CliOptions opts)
    {
        string runtimeDir;
        try
        {
            runtimeDir = RuntimeDirectory.Resolve(opts.RuntimeDir, opts.Headless, Console.Error);
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"Error: {ex.Message}");
            return 1;
        }

        using var ipc = new FileIpcChannel(runtimeDir);
        try
        {
            if (!ipc.TryAcquireSingleInstanceLock())
            {
                // Another single-instance host is already active -> exit cleanly.
                return 0;
            }
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine($"Error: {ex.Message}");
            return 1;
        }

        string launchMode = opts.Headless
            ? "headless"
            : opts.LaunchModeOverride ?? "winforms_exe";

        if (opts.Headless)
        {
            return RunHeadlessHost(opts, ipc, launchMode);
        }

        return RunGuiHost(opts, ipc, launchMode);
    }

    private static int RunHeadlessHost(CliOptions opts, FileIpcChannel ipc, string launchMode)
    {
        using var stopSignal = new ManualResetEventSlim(false);
        using var session = new TimerHostSession(
            opts,
            ipc,
            hud: null,
            launchMode: launchMode,
            requestExit: () => stopSignal.Set());

        if (!session.Initialize())
        {
            return 0;
        }

        ConsoleCancelEventHandler cancelHandler = (_, e) =>
        {
            e.Cancel = true;
            session.CancelImmediatelyAndExit();
        };
        Console.CancelKeyPress += cancelHandler;

        using EventWaitHandle? wakeEvent = TryCreateWakeEvent(ipc.WakeEventName);
        using FileSystemWatcher? watcher = TryCreateRuntimeWatcher(ipc.RuntimeDir, () => wakeEvent?.Set());

        try
        {
            while (!session.IsShuttingDown && !stopSignal.IsSet)
            {
                if (wakeEvent is not null)
                {
                    wakeEvent.WaitOne(25);
                }
                else
                {
                    Thread.Sleep(25);
                }

                session.Tick();
            }
        }
        finally
        {
            Console.CancelKeyPress -= cancelHandler;
            ipc.ReleaseLock();
        }

        return 0;
    }

    private static int RunGuiHost(CliOptions opts, FileIpcChannel ipc, string launchMode)
    {
        DesktopSessionInfo ds = Win32Native.ProbeDesktopSession();
        if (!ds.Available)
        {
            string reason = ds.Reason ?? "desktop_session_unavailable";
            ulong ackSeq = opts.FromCommandFile ? (ipc.ReadLatestCommand()?.Seq ?? 0) : 0;
            var idleEngine = new TimerEngine();
            TimerSnapshot idleSnap = idleEngine.Evaluate();
            HudVisibilityInfo vis = HudVisibilityInfo.DesktopUnavailable(launchMode, opts.Listen, ds.ScreenCount, reason);
            ipc.WriteStatus(
                "window_server_unavailable",
                ackSeq,
                idleSnap,
                vis,
                $"Interactive Windows desktop session unavailable ({reason})");
            Console.Error.WriteLine($"Error: Interactive Windows desktop session unavailable ({reason}). Cannot display floating HUD.");
            ipc.ReleaseLock();
            return 3;
        }

        Application.SetHighDpiMode(HighDpiMode.PerMonitorV2);
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);

        using var appContext = new ApplicationContext();
        TimerHostSession? session = null;
        using var form = new FloatingTimerForm(
            launchMode,
            opts.Listen,
            onEnvironmentChanged: () => session?.HandleEnvironmentChanged());

        session = new TimerHostSession(
            opts,
            ipc,
            hud: form,
            launchMode: launchMode,
            requestExit: () => appContext.ExitThread());

        if (!session.Initialize())
        {
            session.Dispose();
            ipc.ReleaseLock();
            return 0;
        }

        using var tickTimer = new System.Windows.Forms.Timer { Interval = 50 };
        tickTimer.Tick += (_, _) => session.Tick();

        // Wake the UI thread immediately when command.json changes or WakeEvent fires.
        using var watcherCts = new CancellationTokenSource();
        using EventWaitHandle? wakeEvent = TryCreateWakeEvent(ipc.WakeEventName);
        using FileSystemWatcher? watcher = TryCreateRuntimeWatcher(ipc.RuntimeDir, () =>
        {
            try
            {
                if (!form.IsDisposed && form.IsHandleCreated)
                {
                    form.BeginInvoke(() => session.PollCommandFile());
                }
            }
            catch
            {
                // Form may be shutting down.
            }
        });

        Thread? wakeThread = null;
        if (wakeEvent is not null)
        {
            wakeThread = new Thread(() =>
            {
                while (!watcherCts.IsCancellationRequested)
                {
                    if (wakeEvent.WaitOne(150))
                    {
                        if (watcherCts.IsCancellationRequested)
                        {
                            break;
                        }
                        try
                        {
                            if (!form.IsDisposed && form.IsHandleCreated)
                            {
                                form.BeginInvoke(() => session.PollCommandFile());
                            }
                        }
                        catch
                        {
                            break;
                        }
                    }
                }
            })
            {
                IsBackground = true,
                Name = "QuizTimerWakeWatcher",
            };
            wakeThread.Start();
        }

        ConsoleCancelEventHandler cancelHandler = (_, e) =>
        {
            e.Cancel = true;
            try
            {
                if (!form.IsDisposed && form.IsHandleCreated)
                {
                    form.BeginInvoke(() => session.CancelImmediatelyAndExit());
                }
            }
            catch
            {
                // Ignore shutdown race.
            }
        };
        Console.CancelKeyPress += cancelHandler;

        tickTimer.Start();
        try
        {
            Application.Run(appContext);
        }
        finally
        {
            tickTimer.Stop();
            Console.CancelKeyPress -= cancelHandler;
            watcherCts.Cancel();
            wakeEvent?.Set();
            wakeThread?.Join(300);
            session.Dispose();
            ipc.ReleaseLock();
        }

        return 0;
    }

    private static EventWaitHandle? TryCreateWakeEvent(string name)
    {
        try
        {
            return new EventWaitHandle(false, EventResetMode.AutoReset, name);
        }
        catch
        {
            return null;
        }
    }

    private static FileSystemWatcher? TryCreateRuntimeWatcher(string runtimeDir, Action onChanged)
    {
        try
        {
            var fsw = new FileSystemWatcher(runtimeDir, "command.json")
            {
                NotifyFilter = NotifyFilters.LastWrite | NotifyFilters.FileName | NotifyFilters.CreationTime,
                IncludeSubdirectories = false,
                EnableRaisingEvents = true,
            };
            fsw.Changed += (_, _) => onChanged();
            fsw.Created += (_, _) => onChanged();
            fsw.Renamed += (_, _) => onChanged();
            return fsw;
        }
        catch
        {
            return null;
        }
    }

    private static void WriteJson(ControllerResult result)
    {
        string json = JsonSerializer.Serialize(result, QuizTimerJsonContext.Default.ControllerResult);
        Console.WriteLine(json);
    }
}
