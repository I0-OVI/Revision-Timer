using System.Collections.Concurrent;
using System.Runtime.CompilerServices;
using System.Text;
using QuizTimer.Core;

namespace QuizTimer.Tests;

internal sealed class FakeClock : IMonotonicClock
{
    private double _now;

    public FakeClock(double start = 1000.0) => _now = start;

    public double NowSeconds() => _now;

    public void Advance(double deltaSeconds) => _now += deltaSeconds;
}

internal sealed class FakeHudSurface : ITimerHudSurface
{
    public bool IsVisible { get; private set; }
    public int ShowCount { get; private set; }
    public int HideCount { get; private set; }
    public int RenderCount { get; private set; }
    public TimerSnapshot? LastSnapshot { get; private set; }

    public event Action? UserCancelRequested;

    public void TriggerUserCancel() => UserCancelRequested?.Invoke();

    public void Show(TimerSnapshot snapshot, DateTimeOffset endTime, bool resetVisibilityTracking)
    {
        IsVisible = true;
        ShowCount++;
        LastSnapshot = snapshot;
    }

    public void Render(TimerSnapshot snapshot, DateTimeOffset endTime)
    {
        RenderCount++;
        LastSnapshot = snapshot;
    }

    public void Hide(bool resetConfirmedHistory)
    {
        IsVisible = false;
        HideCount++;
    }

    public (HudVisibilityInfo Report, bool Changed) VerifyVisibilityOnTick() =>
        (CurrentVisibilityInfo(), false);

    public HudVisibilityInfo CurrentVisibilityInfo() => new()
    {
        Mode = "gui",
        LaunchMode = "test_fake_hud",
        ListenMode = false,
        WindowServerAvailable = true,
        ScreenCount = 1,
        ExpectedVisible = IsVisible,
        VisibilityState = IsVisible ? "visible" : "hidden",
        HudVisible = IsVisible,
        EverConfirmedVisible = ShowCount > 0,
        Win32Visible = IsVisible,
        WindowHandle = 1234,
    };

    public void Dispose()
    {
        IsVisible = false;
    }
}

/// <summary>
/// In-process background-thread host spawner for deterministic cross-platform single-instance,
/// simultaneous-caller, and schedule edge-behavior tests using real OS kernel file locks.
/// </summary>
internal sealed class InProcessHostSpawner : IHostSpawner, IDisposable
{
    private readonly List<Thread> _threads = [];
    private readonly object _gate = new();
    private int _spawnCount;
    private int _lockWinnerCount;
    private readonly bool _listenMode;

    public int SpawnCount => Volatile.Read(ref _spawnCount);
    public int LockWinnerCount => Volatile.Read(ref _lockWinnerCount);

    public InProcessHostSpawner(bool listenMode = false)
    {
        _listenMode = listenMode;
    }

    public bool TrySpawnHost(
        string runtimeDir,
        bool headless,
        out Func<int?>? pollExitCode,
        out string? error)
    {
        error = null;
        Interlocked.Increment(ref _spawnCount);

        int? exitCode = null;
        var exitGate = new object();

        var thread = new Thread(() =>
        {
            int rc = 0;
            try
            {
                using var ipc = new FileIpcChannel(runtimeDir);
                if (!ipc.TryAcquireSingleInstanceLock())
                {
                    rc = 0;
                }
                else
                {
                    Interlocked.Increment(ref _lockWinnerCount);
                    var opts = new CliOptions
                    {
                        Command = _listenMode ? CliCommandKind.HostListen : CliCommandKind.HostFromCommandFile,
                        FromCommandFile = true,
                        Listen = _listenMode,
                        HostMode = true,
                        Headless = true,
                        RuntimeDir = runtimeDir,
                    };
                    bool stopped = false;
                    using var session = new TimerHostSession(
                        opts,
                        ipc,
                        hud: null,
                        launchMode: "headless",
                        requestExit: () => stopped = true);
                    if (session.Initialize())
                    {
                        while (!stopped && !session.IsShuttingDown)
                        {
                            Thread.Sleep(10);
                            session.Tick();
                        }
                    }
                    ipc.ReleaseLock();
                }
            }
            catch
            {
                rc = 1;
            }
            finally
            {
                lock (exitGate)
                {
                    exitCode = rc;
                }
            }
        })
        {
            IsBackground = true,
            Name = "QuizTimerTestHost",
        };

        lock (_gate)
        {
            _threads.Add(thread);
        }
        thread.Start();

        pollExitCode = () =>
        {
            lock (exitGate)
            {
                return exitCode;
            }
        };
        return true;
    }

    public void JoinAll(int timeoutMs = 4000)
    {
        List<Thread> snapshot;
        lock (_gate)
        {
            snapshot = [.. _threads];
        }
        foreach (Thread t in snapshot)
        {
            t.Join(timeoutMs);
        }
    }

    public void Dispose()
    {
        JoinAll(1500);
    }
}

internal static class Program
{
    private static int _failures;
    private static int _checks;

    private static void Check(
        bool condition,
        string message,
        [CallerFilePath] string file = "",
        [CallerLineNumber] int line = 0)
    {
        _checks++;
        if (!condition)
        {
            _failures++;
            Console.Error.WriteLine($"FAIL [{Path.GetFileName(file)}:{line}]: {message}");
        }
    }

    private static string CreateTempRuntimeDir(string prefix)
    {
        string path = Path.Combine(Path.GetTempPath(), $"{prefix}-{Environment.ProcessId}-{Random.Shared.Next(100000, 999999)}");
        RuntimeDirectory.EnsureSecureDirectory(path);
        return path;
    }

    private static void CleanupDir(string path)
    {
        try
        {
            if (Directory.Exists(path))
            {
                Directory.Delete(path, recursive: true);
            }
        }
        catch
        {
            // Best-effort temp cleanup.
        }
    }

    private static void TestTimerCoreAndScheduleStateMachine()
    {
        // 1. CountdownFormatter
        Check(CountdownFormatter.Format(0) == "00:00", "0s -> 00:00");
        Check(CountdownFormatter.Format(-12) == "00:00", "negative clamped -> 00:00");
        Check(CountdownFormatter.Format(5) == "00:05", "5s -> 00:05");
        Check(CountdownFormatter.Format(59) == "00:59", "59s -> 00:59");
        Check(CountdownFormatter.Format(60) == "01:00", "60s -> 01:00");
        Check(CountdownFormatter.Format(1200) == "20:00", "1200s -> 20:00");
        Check(CountdownFormatter.Format(10800) == "180:00", "10800s -> 180:00");

        // 2. Bounds & sleep-safe deadline math
        var clock = new FakeClock(500.0);
        var engine = new TimerEngine(clock);
        Check(engine.Start(0) is null, "reject 0s");
        Check(engine.Start(-5) is null, "reject negative");
        Check(engine.Start(10801) is null, "reject >10800s");
        Check(engine.Start(1) is not null, "accept 1s");
        Check(engine.Start(10800) is not null, "accept 10800s");

        TimerSnapshot? s0 = engine.Start(1200, "20-min Drill");
        Check(s0 is not null && s0.FormattedTime == "20:00" && Math.Abs(s0.Progress - 1.0) < 0.0001, "start 1200s");

        clock.Advance(2.18);
        TimerSnapshot s1 = engine.Evaluate();
        Check(Math.Abs(s1.RemainingSeconds - 1197.82) < 0.001 && s1.FormattedTime == "19:58", "exact remaining without drift");

        // Simulate 600s sleep
        clock.Advance(600.0);
        TimerSnapshot sWake = engine.Evaluate();
        Check(sWake.IsActive && Math.Abs(sWake.RemainingSeconds - 597.82) < 0.001 && sWake.FormattedTime == "09:58", "sleep-safe recovery");

        // Sleep past deadline -> auto finish once
        clock.Advance(700.0);
        TimerSnapshot sDone = engine.Evaluate();
        Check(!sDone.IsActive && sDone.IsFinished && sDone.FormattedTime == "00:00", "auto-finish past deadline");
        TimerSnapshot sAfter = engine.Evaluate();
        Check(!sAfter.IsActive && !sAfter.IsFinished, "stays inactive after finish");

        // Title sanitization (including UTF-16 surrogate pair / Unicode code point preservation)
        Check(TimerEngine.SanitizeTitle("   \r\n  ") == TimerEngine.DefaultTitle, "blank title -> default");
        Check(TimerEngine.SanitizeTitle("A\r\nB") == "A B", "newlines flattened");
        Check(TimerEngine.SanitizeTitle(new string('x', 60)).Length == 40, "ASCII title truncated to 40 chars");

        string boundarySurrogate = new string('a', 39) + "🔥" + "Z";
        string sanitizedBoundary = TimerEngine.SanitizeTitle(boundarySurrogate);
        Check(sanitizedBoundary == new string('a', 39) + "🔥", "surrogate pair at code point #40 preserved intact");
        Check(sanitizedBoundary.EnumerateRunes().Count() == 40, "truncated boundary string has exactly 40 Unicode code points");
        Check(!char.IsHighSurrogate(sanitizedBoundary[^1]), "no trailing unpaired high surrogate");

        string allEmoji = string.Concat(Enumerable.Repeat("🔥", 45));
        string sanitizedEmoji = TimerEngine.SanitizeTitle(allEmoji);
        Check(sanitizedEmoji.EnumerateRunes().Count() == 40, "45 emojis truncated to 40 Unicode code points");
        Check(sanitizedEmoji.Length == 80, "40 astral emojis equal 80 UTF-16 code units with no split pairs");

        // 3. Schedule state machine edge cases
        Check(TimerEngine.DefaultDelaySeconds == 10, "default schedule delay is 10s");
        var sc = new FakeClock(2000.0);
        var se = new TimerEngine(sc);
        Check(se.Schedule(30, 0) is null, "reject delay 0s");
        Check(se.Schedule(30, 61) is null, "reject delay 61s");
        Check(se.Schedule(0, 5) is null, "reject duration 0s in schedule");

        TimerSnapshot? schDef = se.Schedule(60);
        Check(schDef is not null && schDef.IsScheduled && Math.Abs(schDef.DelayRemainingSeconds - 10.0) < 0.001, "default 10s schedule");

        TimerSnapshot? sch5 = se.Schedule(60, 5, "Short Quiz");
        Check(sch5 is not null && sch5.IsScheduled && !sch5.IsActive && Math.Abs(sch5.RemainingSeconds - 60.0) < 0.001, "scheduled preserves full duration");

        sc.Advance(4.9);
        TimerSnapshot stillWaiting = se.Evaluate();
        Check(stillWaiting.IsScheduled && !stillWaiting.IsActive && Math.Abs(stillWaiting.RemainingSeconds - 60.0) < 0.001, "still scheduled at 4.9s");

        sc.Advance(0.1);
        TimerSnapshot started = se.Evaluate();
        Check(!started.IsScheduled && started.IsActive && Math.Abs(started.RemainingSeconds - 60.0) < 0.001, "starts full 60s at exact 5.0s");

        // active -> scheduled -> scheduled -> cancel
        ulong genBefore = started.Generation;
        TimerSnapshot? a2s = se.Schedule(120, 10);
        Check(a2s is not null && a2s.IsScheduled && !a2s.IsActive && a2s.Generation == genBefore + 1, "active -> scheduled increments generation");
        TimerSnapshot? s2s = se.Schedule(45, 3);
        Check(s2s is not null && s2s.IsScheduled && Math.Abs(s2s.RemainingSeconds - 45.0) < 0.001, "scheduled -> scheduled replaces");
        TimerSnapshot canceled = se.Cancel();
        Check(!canceled.IsScheduled && !canceled.IsActive && !canceled.IsFinished, "cancel clears scheduled");
        sc.Advance(10.0);
        TimerSnapshot postCancel = se.Evaluate();
        Check(!postCancel.IsScheduled && !postCancel.IsActive && !postCancel.IsFinished, "canceled schedule never fires later");
    }

    private static void TestScreenSelectionAndVisibilityEvaluator()
    {
        var primary = new HudRect(0, 0, 1920, 1080);
        var right = new HudRect(1920, 0, 2560, 1440);
        var left = new HudRect(-1920, 0, 1920, 1080);
        var screens = new[] { primary, right, left };

        Check(ScreenSelection.SelectIndex(new HudPoint(500, 300), screens, 1) == 0, "cursor on primary");
        Check(ScreenSelection.SelectIndex(new HudPoint(2200, 400), screens, 0) == 1, "cursor on right monitor");
        Check(ScreenSelection.SelectIndex(new HudPoint(-400, 400), screens, 0) == 2, "cursor on negative-X left monitor");
        Check(ScreenSelection.SelectIndex(new HudPoint(1920 + 2560, 1440), screens, 0) == 1, "cursor on inclusive max edge");
        Check(ScreenSelection.SelectIndex(new HudPoint(99999, 99999), screens, 2) == 2, "fallback index when off-screen");
        Check(ScreenSelection.SelectIndex(new HudPoint(0, 0), [], 0) is null, "empty screens -> null");

        // Windows top-left origin: top-right means X = MaxX - W - margin, Y = MinY + margin
        var workArea = new HudRect(1920, 40, 2560, 1360); // e.g., top taskbar 40px
        HudRect placed = ScreenSelection.TopRightFrameTopLeftOrigin(320, 152, workArea, 20);
        Check(Math.Abs(placed.X - (1920 + 2560 - 320 - 20)) < 0.001, "Windows top-right X");
        Check(Math.Abs(placed.Y - (40 + 20)) < 0.001, "Windows top-right Y (top-left origin)");

        HudRect tiny = ScreenSelection.TopRightFrameTopLeftOrigin(320, 152, new HudRect(10, 20, 280, 120), 20);
        Check(Math.Abs(tiny.X - 10) < 0.001 && Math.Abs(tiny.Y - 20) < 0.001, "clamped onto tiny screen");

        Check(ScreenSelection.IsFrameVisibleOnAnyScreen(placed, [primary, workArea]), "placed frame visible");
        Check(!ScreenSelection.IsFrameVisibleOnAnyScreen(placed, [primary]), "disconnected monitor detected off-screen");

        // Visibility evaluator checks
        Check(HudVisibilityEvaluator.Evaluate(true, false, true, false, false, false, 0, false, true).VisibilityState == "headless", "headless");
        Check(HudVisibilityEvaluator.Evaluate(false, false, true, true, true, true, 1, true, false).VisibilityState == "window_server_unavailable", "desktop unavailable");
        Check(HudVisibilityEvaluator.Evaluate(false, true, false, false, false, false, 1, false, true).VisibilityState == "hidden", "hidden");
        Check(HudVisibilityEvaluator.Evaluate(false, true, true, true, false, true, 1, true, false).VisibilityState == "pending", "pending within grace");
        HudVisibilityEvaluation vis = HudVisibilityEvaluator.Evaluate(false, true, true, true, true, true, 42, false, false);
        Check(vis.HudVisible && vis.VisibilityState == "visible" && vis.Error is null, "confirmed visible");
        HudVisibilityEvaluation off = HudVisibilityEvaluator.Evaluate(false, true, true, true, true, false, 42, false, true);
        Check(!off.HudVisible && off.VisibilityState == "not_visible" && off.Error == "window_rect_off_screen", "off-screen error");
    }

    private static void TestCliOptionsParsing()
    {
        CliParseResult rStart = CliOptions.Parse(["--duration", "20", "--title", "Demo"]);
        Check(rStart.Ok && rStart.Options!.Command == CliCommandKind.Start && rStart.Options.DurationSeconds == 20, "parse --duration");

        CliParseResult rSchedDef = CliOptions.Parse(["--schedule", "300"]);
        Check(rSchedDef.Ok && rSchedDef.Options!.Command == CliCommandKind.Schedule && rSchedDef.Options.DelaySeconds == 10, "parse --schedule default delay 10");

        CliParseResult rSched5 = CliOptions.Parse(["--schedule", "300", "--delay", "5"]);
        Check(rSched5.Ok && rSched5.Options!.Command == CliCommandKind.Schedule && rSched5.Options.DelaySeconds == 5, "parse --schedule --delay 5");

        CliParseResult rDurDelay = CliOptions.Parse(["--duration", "30", "--delay", "4"]);
        Check(rDurDelay.Ok && rDurDelay.Options!.Command == CliCommandKind.Schedule && rDurDelay.Options.DelaySeconds == 4, "parse --duration with --delay");

        Check(!CliOptions.Parse(["--duration", "0"]).Ok && CliOptions.Parse(["--duration", "0"]).ErrorStatus == "invalid_duration", "reject duration 0");
        Check(!CliOptions.Parse(["--schedule", "20", "--delay", "0"]).Ok && CliOptions.Parse(["--schedule", "20", "--delay", "0"]).ErrorStatus == "invalid_delay", "reject delay 0");
        Check(!CliOptions.Parse(["--schedule", "20", "--delay", "61"]).Ok && CliOptions.Parse(["--schedule", "20", "--delay", "61"]).ErrorStatus == "invalid_delay", "reject delay 61");
        Check(!CliOptions.Parse(["--duration", "20", "--cancel"]).Ok, "reject conflicting flags");
        Check(!CliOptions.Parse([]).Ok, "reject empty args");
        Check(CliOptions.Parse(["--help"]).Ok && CliOptions.Parse(["--help"]).Options!.Command == CliCommandKind.Help, "parse --help");
    }

    private static void TestSingleInstanceLockContention()
    {
        string rdir = CreateTempRuntimeDir("qt-cs-lock");
        try
        {
            string lockPath = Path.Combine(rdir, "gui.lock");
            int winners = 0;
            using var startBarrier = new Barrier(8);
            var acquired = new ConcurrentBag<FileLockHandle>();

            Task[] tasks = Enumerable.Range(0, 8).Select(_ => Task.Run(() =>
            {
                startBarrier.SignalAndWait();
                FileLockHandle? h = FileLockHandle.TryAcquireNonBlocking(lockPath);
                if (h is not null)
                {
                    Interlocked.Increment(ref winners);
                    acquired.Add(h);
                }
            })).ToArray();

            Task.WaitAll(tasks);
            Check(winners == 1, $"exactly one thread wins non-blocking gui.lock (got {winners})");
            Check(FileLockHandle.IsLockedByAnother(lockPath), "gui.lock reports held while winner holds it");

            foreach (FileLockHandle h in acquired)
            {
                h.Dispose();
            }

            Check(!FileLockHandle.IsLockedByAnother(lockPath), "gui.lock reports free after release");
        }
        finally
        {
            CleanupDir(rdir);
        }
    }

    private static void TestSimultaneousCallersSingleHostAndScheduleReplacements()
    {
        string rdir = CreateTempRuntimeDir("qt-cs-conc");
        using var spawner = new InProcessHostSpawner();
        try
        {
            // 8 simultaneous callers on a COLD start (mix of --duration and --schedule)
            using var barrier = new Barrier(8);
            var results = new ConcurrentBag<ControllerResult>();

            Task[] callers = Enumerable.Range(0, 8).Select(i => Task.Run(() =>
            {
                using var ipc = new FileIpcChannel(rdir);
                var client = new TimerControllerClient(ipc, spawner, headless: true);
                barrier.SignalAndWait();
                ControllerResult res = (i % 2 == 0)
                    ? client.Start(30 + i, $"Start-{i}")
                    : client.Schedule(40 + i, 5, $"Sched-{i}");
                results.Add(res);
            })).ToArray();

            Task.WaitAll(callers);

            Check(results.Count == 8, "all 8 concurrent callers completed");
            Check(results.All(r => r.Ok), "all 8 concurrent callers succeeded");
            Check(spawner.LockWinnerCount == 1, $"strictly ONE single-instance host active (lockWinners={spawner.LockWinnerCount}, spawns={spawner.SpawnCount})");

            using var checkIpc = new FileIpcChannel(rdir);
            var checkClient = new TimerControllerClient(checkIpc, spawner, headless: true);
            ControllerResult status = checkClient.QueryStatus();
            Check(status.Ok && status.Status is "running" or "scheduled", $"single host is running or scheduled (got {status.Status})");
            Check(status.Response is not null && status.Response.Generation == 8, $"all 8 serialized requests applied (gen={status.Response?.Generation})");

            // Cancel and confirm clean exit & lock release
            ControllerResult cancel = checkClient.Cancel();
            Check(cancel.Ok && cancel.Status == "canceled", "cancel succeeds");
            spawner.JoinAll(2000);
            Check(!checkIpc.IsGuiLockHeld(), "gui.lock released after cancel");
            Check(checkClient.QueryStatus().Status == "not_running", "status is not_running after cancel");
        }
        finally
        {
            CleanupDir(rdir);
        }
    }

    private static void TestHudSurfaceScheduleCancelAndExitBoundaryEdges()
    {
        string rdir = CreateTempRuntimeDir("qt-cs-edge");
        try
        {
            var clock = new FakeClock(3000.0);
            using var ipc = new FileIpcChannel(rdir);
            Check(ipc.TryAcquireSingleInstanceLock(), "host acquires gui.lock");

            // Seed a schedule command (duration=20, delay=5)
            ipc.WriteCommand(new IpcCommand { Seq = 1, Action = "schedule", DurationSeconds = 20, DelaySeconds = 5, Title = "Delayed Quiz" });

            bool exited = false;
            using var hud = new FakeHudSurface();
            var opts = new CliOptions
            {
                Command = CliCommandKind.HostFromCommandFile,
                FromCommandFile = true,
                HostMode = true,
                Headless = false,
                RuntimeDir = rdir,
            };

            using var session = new TimerHostSession(opts, ipc, hud, "test_fake_hud", () => exited = true, clock);
            Check(session.Initialize(), "host initialized from schedule command");
            Check(!hud.IsVisible && hud.ShowCount == 0, "HUD stays hidden during schedule delay");
            Check(ipc.ReadStatus()?.State == "scheduled", "status is scheduled");

            // Advance 4.5s -> still hidden, countdown untouched
            clock.Advance(4.5);
            session.Tick();
            Check(!hud.IsVisible && !exited, "HUD still hidden at 4.5s");

            // Advance 0.5s -> transitions scheduled -> active, reveals HUD with FULL 20s!
            clock.Advance(0.5);
            session.Tick();
            Check(hud.IsVisible && hud.ShowCount == 1, "HUD revealed at 5.0s");
            Check(Math.Abs((ipc.ReadStatus()?.RemainingSeconds ?? 0) - 20.0) < 0.05, "full 20s duration on reveal");

            // active -> scheduled hides HUD immediately!
            ipc.WriteCommand(new IpcCommand { Seq = 2, Action = "schedule", DurationSeconds = 10, DelaySeconds = 3, Title = "Second" });
            session.Tick();
            Check(!hud.IsVisible && ipc.ReadStatus()?.State == "scheduled", "active -> scheduled immediately hides HUD");

            // scheduled -> active starts immediately and shows HUD
            ipc.WriteCommand(new IpcCommand { Seq = 3, Action = "start", DurationSeconds = 2, Title = "Short Run" });
            session.Tick();
            Check(hud.IsVisible && ipc.ReadStatus()?.State == "running", "scheduled -> active reveals HUD");

            // Exit-boundary race: timer reaches 0.0s AT THE EXACT MOMENT a new schedule command arrives!
            clock.Advance(2.5);
            ipc.WriteCommand(new IpcCommand { Seq = 4, Action = "schedule", DurationSeconds = 15, DelaySeconds = 4, Title = "Boundary Saved" });
            session.Tick();
            Check(!exited, "exit-boundary command keeps single host alive");
            Check(ipc.ReadStatus()?.State == "scheduled" && !hud.IsVisible, "exit-boundary schedule applied cleanly");

            // Cancel pending schedule -> host exits cleanly and HUD stays hidden
            ipc.WriteCommand(new IpcCommand { Seq = 5, Action = "cancel" });
            session.Tick();
            Check(exited && !hud.IsVisible && ipc.ReadStatus()?.State == "canceled", "cancel pending schedule exits cleanly");
        }
        finally
        {
            CleanupDir(rdir);
        }
    }

    private static void TestListenModeNoStaleReplayAndUnresponsiveLockHolder()
    {
        string rdir = CreateTempRuntimeDir("qt-cs-listen");
        try
        {
            using var ipc = new FileIpcChannel(rdir);

            // 1. Pre-populate stale command seq=7 -> listen mode must NOT replay it!
            ipc.WriteCommand(new IpcCommand { Seq = 7, Action = "start", DurationSeconds = 30, Title = "Stale" });
            FileIpcChannel.AtomicWriteJson(
                ipc.StatusPath,
                new IpcStatus { Pid = 99999, State = "finished", AckSeq = 7 },
                QuizTimerJsonContext.Default.IpcStatus);

            var clock = new FakeClock(4000.0);
            Check(ipc.TryAcquireSingleInstanceLock(), "listener acquires lock");
            bool exited = false;
            var opts = new CliOptions
            {
                Command = CliCommandKind.HostListen,
                Listen = true,
                HostMode = true,
                Headless = true,
                RuntimeDir = rdir,
            };

            using var session = new TimerHostSession(opts, ipc, null, "headless", () => exited = true, clock);
            Check(session.Initialize(), "listen mode initializes");
            IpcStatus? st0 = ipc.ReadStatus();
            Check(st0 is not null && st0.State == "idle" && st0.AckSeq == 7 && !st0.Active, "listen mode seeds ack_seq=7 and stays idle");

            // Start a 1s timer, let it finish -> listener stays alive in idle/finished!
            ipc.WriteCommand(new IpcCommand { Seq = 8, Action = "start", DurationSeconds = 1, Title = "OneSec" });
            session.Tick();
            Check(ipc.ReadStatus()?.State == "running", "listener runs command seq=8");
            clock.Advance(1.5);
            session.Tick();
            Check(!exited && ipc.ReadStatus()?.State == "finished", "listener stays alive after timer finishes");

            // Quit command exits listener cleanly
            ipc.WriteCommand(new IpcCommand { Seq = 9, Action = "quit" });
            session.Tick();
            Check(exited, "quit exits listener");
            ipc.ReleaseLock();

            // 2. Unresponsive lock holder: hold gui.lock without acking -> returns instance_unresponsive!
            using FileLockHandle heldLock = FileLockHandle.TryAcquireNonBlocking(ipc.GuiLockPath)!;
            Check(heldLock is not null, "test holds gui.lock");
            using var dummySpawner = new InProcessHostSpawner();
            var client = new TimerControllerClient(
                ipc,
                dummySpawner,
                headless: true,
                ackTimeout: TimeSpan.FromMilliseconds(150));

            ControllerResult resStart = client.Start(20, "Blocked");
            Check(!resStart.Ok && resStart.Status == "instance_unresponsive", "Start reports instance_unresponsive");
            ControllerResult resSched = client.Schedule(20, 5, "Blocked");
            Check(!resSched.Ok && resSched.Status == "instance_unresponsive", "Schedule reports instance_unresponsive");
            ControllerResult resCancel = client.Cancel();
            Check(!resCancel.Ok && resCancel.Status == "instance_unresponsive", "Cancel reports instance_unresponsive");
            ControllerResult resQuit = client.Quit();
            Check(!resQuit.Ok && resQuit.Status == "instance_unresponsive", "Quit reports instance_unresponsive");
            Check(dummySpawner.SpawnCount == 0, "unresponsive lock holder never spawns a second host");
        }
        finally
        {
            CleanupDir(rdir);
        }
    }

    private static void TestGuiVisibilityTruthfulnessAndScheduledNonVisibility()
    {
        string rdir = CreateTempRuntimeDir("qt-cs-guivis");
        try
        {
            using var ipc = new FileIpcChannel(rdir);
            Check(ipc.TryAcquireSingleInstanceLock(), "simulated GUI host acquires gui.lock");

            using var stopCts = new CancellationTokenSource();
            string mode = "not_visible";
            ulong lastHandledSeq = 0;

            var responder = new Thread(() =>
            {
                while (!stopCts.IsCancellationRequested)
                {
                    IpcCommand? cmd = ipc.ReadLatestCommand();
                    if (cmd is not null && cmd.Seq > lastHandledSeq)
                    {
                        lastHandledSeq = cmd.Seq;
                        string currentMode = Volatile.Read(ref mode);
                        int secs = cmd.DurationSeconds ?? 20;
                        if (cmd.Action == "schedule")
                        {
                            var snap = new TimerSnapshot(false, true, false, TimerEngine.DefaultTitle, secs, secs, cmd.DelaySeconds ?? 10, secs, CountdownFormatter.Format(secs), 1.0, lastHandledSeq);
                            var vis = new HudVisibilityInfo
                            {
                                Mode = "gui",
                                LaunchMode = "winforms_exe",
                                ListenMode = true,
                                WindowServerAvailable = true,
                                ScreenCount = 1,
                                ExpectedVisible = false,
                                VisibilityState = "hidden",
                                HudVisible = false,
                                EverConfirmedVisible = false,
                                Win32Visible = false,
                                WindowHandle = 1001,
                            };
                            ipc.WriteStatus("scheduled", lastHandledSeq, snap, vis);
                        }
                        else if (cmd.Action == "start")
                        {
                            var snap = new TimerSnapshot(true, false, false, TimerEngine.DefaultTitle, secs, secs, 0, secs, CountdownFormatter.Format(secs), 1.0, lastHandledSeq);
                            if (currentMode == "not_visible")
                            {
                                var vis = new HudVisibilityInfo
                                {
                                    Mode = "gui",
                                    LaunchMode = "winforms_exe",
                                    ListenMode = true,
                                    WindowServerAvailable = true,
                                    ScreenCount = 1,
                                    ExpectedVisible = true,
                                    VisibilityState = "not_visible",
                                    HudVisible = false,
                                    EverConfirmedVisible = false,
                                    Win32Visible = false,
                                    WindowHandle = 1001,
                                    Error = "win32_window_not_visible",
                                };
                                ipc.WriteStatus("running", lastHandledSeq, snap, vis, "win32_window_not_visible");
                            }
                            else if (currentMode == "stuck_pending")
                            {
                                var vis = new HudVisibilityInfo
                                {
                                    Mode = "gui",
                                    LaunchMode = "winforms_exe",
                                    ListenMode = true,
                                    WindowServerAvailable = true,
                                    ScreenCount = 1,
                                    ExpectedVisible = true,
                                    VisibilityState = "pending",
                                    HudVisible = false,
                                    EverConfirmedVisible = false,
                                    Win32Visible = false,
                                    WindowHandle = 1001,
                                };
                                ipc.WriteStatus("running", lastHandledSeq, snap, vis);
                            }
                            else if (currentMode == "pending_then_visible")
                            {
                                var pendingVis = new HudVisibilityInfo
                                {
                                    Mode = "gui",
                                    LaunchMode = "winforms_exe",
                                    ListenMode = true,
                                    WindowServerAvailable = true,
                                    ScreenCount = 1,
                                    ExpectedVisible = true,
                                    VisibilityState = "pending",
                                    HudVisible = false,
                                    EverConfirmedVisible = false,
                                    Win32Visible = false,
                                    WindowHandle = 1001,
                                };
                                ipc.WriteStatus("running", lastHandledSeq, snap, pendingVis);
                                Thread.Sleep(60);
                                var okVis = new HudVisibilityInfo
                                {
                                    Mode = "gui",
                                    LaunchMode = "winforms_exe",
                                    ListenMode = true,
                                    WindowServerAvailable = true,
                                    ScreenCount = 1,
                                    ExpectedVisible = true,
                                    VisibilityState = "visible",
                                    HudVisible = true,
                                    EverConfirmedVisible = true,
                                    Win32Visible = true,
                                    WindowHandle = 1001,
                                };
                                ipc.WriteStatus("running", lastHandledSeq, snap, okVis);
                            }
                        }
                    }

                    Thread.Sleep(10);
                }
            })
            {
                IsBackground = true,
            };
            responder.Start();

            try
            {
                using var dummySpawner = new InProcessHostSpawner();
                // This responder uses the same file IPC as the desktop host, so
                // exercise the production deadlines for acknowledgment and visibility.
                var guiClient = new TimerControllerClient(
                    ipc,
                    dummySpawner,
                    headless: false);

                // 1. Definitive not_visible MUST return ok=false (status=hud_not_visible)
                Volatile.Write(ref mode, "not_visible");
                ControllerResult rNotVis = guiClient.Start(20, "NotVisible");
                Check(!rNotVis.Ok && rNotVis.Status == "hud_not_visible", $"definitive not_visible fails truthfully (got ok={rNotVis.Ok}, status={rNotVis.Status})");
                Check(rNotVis.Error is not null && rNotVis.Error.Contains("win32_window_not_visible", StringComparison.Ordinal), "not_visible preserves diagnostic error");

                // 2. Visibility stuck in pending past commit wait MUST return ok=false (status=hud_visibility_unconfirmed)
                Volatile.Write(ref mode, "stuck_pending");
                ControllerResult rPending = guiClient.Start(20, "StuckPending");
                Check(!rPending.Ok && rPending.Status == "hud_visibility_unconfirmed", $"stuck pending fails truthfully (got ok={rPending.Ok}, status={rPending.Status})");

                // 3. Delayed --schedule MUST succeed while HUD is intentionally hidden (hud_visible=false, visibility_state=hidden)
                ControllerResult rSched = guiClient.Schedule(30, 5, "Delayed");
                Check(rSched.Ok && rSched.Status == "scheduled", $"scheduled succeeds without requiring HUD visibility yet (got ok={rSched.Ok}, status={rSched.Status}, error={rSched.Error})");
                Check(rSched.Response is not null && !rSched.Response.HudVisible && rSched.Response.VisibilityState == "hidden", "scheduled reports hidden HUD honestly");

                // 4. pending -> visible transition within wait window succeeds truthfully
                Volatile.Write(ref mode, "pending_then_visible");
                ControllerResult rCommitted = guiClient.Start(25, "CommittedVisible");
                Check(rCommitted.Ok && rCommitted.Status == "replaced", $"pending -> visible succeeds (got ok={rCommitted.Ok}, status={rCommitted.Status})");
                Check(rCommitted.Response is not null && rCommitted.Response.HudVisible && rCommitted.Response.VisibilityState == "visible", "confirmed visible response attached");
            }
            finally
            {
                stopCts.Cancel();
                responder.Join(1000);
                ipc.ReleaseLock();
            }
        }
        finally
        {
            CleanupDir(rdir);
        }
    }

    public static int Main()
    {
        TestTimerCoreAndScheduleStateMachine();
        TestScreenSelectionAndVisibilityEvaluator();
        TestCliOptionsParsing();
        TestSingleInstanceLockContention();
        TestSimultaneousCallersSingleHostAndScheduleReplacements();
        TestHudSurfaceScheduleCancelAndExitBoundaryEdges();
        TestListenModeNoStaleReplayAndUnresponsiveLockHolder();
        TestGuiVisibilityTruthfulnessAndScheduledNonVisibility();

        if (_failures > 0)
        {
            Console.Error.WriteLine($"QuizTimer.Tests FAILED ({_failures} failure(s) out of {_checks} checks)");
            return 1;
        }

        Console.WriteLine($"QuizTimer.Tests PASSED ({_checks} checks)");
        return 0;
    }
}
