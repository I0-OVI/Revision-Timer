namespace QuizTimer.Core;

/// <summary>
/// UI surface abstraction implemented by the WinForms floating HUD on Windows
/// and by null/fake surfaces in headless or unit tests.
/// </summary>
public interface ITimerHudSurface : IDisposable
{
    event Action? UserCancelRequested;

    void Show(TimerSnapshot snapshot, DateTimeOffset endTime, bool resetVisibilityTracking);
    void Render(TimerSnapshot snapshot, DateTimeOffset endTime);
    void Hide(bool resetConfirmedHistory);
    (HudVisibilityInfo Report, bool Changed) VerifyVisibilityOnTick();
    HudVisibilityInfo CurrentVisibilityInfo();
}

/// <summary>
/// Platform-agnostic single-instance timer host state machine + IPC loop.
/// Drives countdown evaluation, command.json processing, exit-boundary checks,
/// and status.json publishing without coupling to WinForms.
/// </summary>
public sealed class TimerHostSession : IDisposable
{
    private readonly CliOptions _options;
    private readonly FileIpcChannel _ipc;
    private readonly TimerEngine _engine;
    private readonly ITimerHudSurface? _hud;
    private readonly string _launchMode;
    private readonly Action _requestExit;

    private ulong _lastAckedSeq;
    private double _lastStatusPublishUnix;
    private int _lastPublishedDisplaySeconds = -1;
    private string _lastPublishedState = "";
    private bool _isShuttingDown;

    public bool IsShuttingDown => _isShuttingDown;
    public TimerEngine Engine => _engine;

    public TimerHostSession(
        CliOptions options,
        FileIpcChannel ipc,
        ITimerHudSurface? hud,
        string launchMode,
        Action requestExit,
        IMonotonicClock? clock = null)
    {
        _options = options;
        _ipc = ipc;
        _hud = hud;
        _launchMode = launchMode;
        _requestExit = requestExit;
        _engine = new TimerEngine(clock);

        if (_hud is not null)
        {
            _hud.UserCancelRequested += HandleUserCancel;
        }
    }

    public bool Initialize()
    {
        if (_options.Listen && !_options.FromCommandFile && !_options.DurationSeconds.HasValue)
        {
            ulong existingStatusSeq = _ipc.ReadStatusAckSeq();
            ulong existingCmdSeq = _ipc.ReadLatestCommand()?.Seq ?? 0;
            _lastAckedSeq = Math.Max(existingStatusSeq, existingCmdSeq);
            TimerSnapshot snap = _engine.Evaluate();
            _hud?.Hide(resetConfirmedHistory: true);
            PublishStatus("idle", snap, force: true);
            return true;
        }

        if (_options.FromCommandFile)
        {
            IpcCommand? cmd = _ipc.ReadLatestCommand();
            if (cmd is null)
            {
                if (_options.Listen)
                {
                    _lastAckedSeq = _ipc.ReadStatusAckSeq();
                    TimerSnapshot idleSnap = _engine.Evaluate();
                    _hud?.Hide(resetConfirmedHistory: true);
                    PublishStatus("idle", idleSnap, force: true);
                    return true;
                }

                return false;
            }

            _lastAckedSeq = cmd.Seq;
            if (cmd.Action == "start" && cmd.DurationSeconds is int startSecs)
            {
                TimerSnapshot? snap = _engine.Start(startSecs, cmd.Title);
                if (snap is not null)
                {
                    _hud?.Show(snap, _engine.EstimatedEndTime(), resetVisibilityTracking: true);
                    PublishStatus("running", snap, force: true);
                    return true;
                }
            }
            else if (cmd.Action == "schedule" && cmd.DurationSeconds is int schedSecs)
            {
                int delay = cmd.DelaySeconds ?? TimerEngine.DefaultDelaySeconds;
                TimerSnapshot? snap = _engine.Schedule(schedSecs, delay, cmd.Title);
                if (snap is not null)
                {
                    _hud?.Hide(resetConfirmedHistory: true);
                    PublishStatus("scheduled", snap, force: true);
                    return true;
                }
            }
            else if (cmd.Action == "cancel")
            {
                TimerSnapshot snap = _engine.Cancel();
                _hud?.Hide(resetConfirmedHistory: true);
                PublishStatus("canceled", snap, force: true);
                return _options.Listen;
            }
            else if (cmd.Action == "quit")
            {
                TimerSnapshot snap = _engine.Cancel();
                _hud?.Hide(resetConfirmedHistory: true);
                PublishStatus("canceled", snap, force: true);
                return false;
            }

            return _options.Listen;
        }

        // Direct host launch with --duration (and optional --delay)
        ulong seedCmdSeq = _ipc.ReadLatestCommand()?.Seq ?? 0;
        _lastAckedSeq = Math.Max(_ipc.ReadStatusAckSeq(), seedCmdSeq);
        if (_options.DurationSeconds is not int duration)
        {
            return false;
        }

        if (_options.DelaySeconds is int delaySecs)
        {
            TimerSnapshot? snap = _engine.Schedule(duration, delaySecs, _options.Title);
            if (snap is null)
            {
                return false;
            }

            _hud?.Hide(resetConfirmedHistory: true);
            PublishStatus("scheduled", snap, force: true);
            return true;
        }

        TimerSnapshot? startSnap = _engine.Start(duration, _options.Title);
        if (startSnap is null)
        {
            return false;
        }

        _hud?.Show(startSnap, _engine.EstimatedEndTime(), resetVisibilityTracking: true);
        PublishStatus("running", startSnap, force: true);
        return true;
    }

    public void Tick()
    {
        if (_isShuttingDown)
        {
            return;
        }

        if (PollCommandFile())
        {
            return;
        }

        bool wasScheduled = _engine.IsScheduled;
        bool wasActive = _engine.IsActive;
        TimerSnapshot snapshot = _engine.Evaluate();

        if (snapshot.IsScheduled)
        {
            _hud?.Hide(resetConfirmedHistory: false);
            PublishStatus("scheduled", snapshot, force: false);
            return;
        }

        if (snapshot.IsFinished)
        {
            // Exit-boundary check: never drop a brand-new start/schedule arriving right at expiry.
            if (ApplyNewCommandIfPresent())
            {
                return;
            }

            _hud?.Hide(resetConfirmedHistory: false);
            PublishStatus("finished", snapshot, force: true);
            if (_options.Listen)
            {
                return;
            }

            FinishAndExit(snapshot.Generation, forceExit: false);
            return;
        }

        if (!snapshot.IsActive)
        {
            if (_options.Listen)
            {
                if (wasActive || wasScheduled)
                {
                    _hud?.Hide(resetConfirmedHistory: false);
                }
                return;
            }

            if (ApplyNewCommandIfPresent())
            {
                return;
            }

            PublishStatus("finished", snapshot, force: true);
            FinishAndExit(snapshot.Generation, forceExit: false);
            return;
        }

        if (wasScheduled)
        {
            // Transitioned `scheduled -> active`: reveal floating HUD with full duration.
            _hud?.Show(snapshot, _engine.EstimatedEndTime(), resetVisibilityTracking: true);
            PublishStatus("running", snapshot, force: true);
        }
        else
        {
            _hud?.Render(snapshot, _engine.EstimatedEndTime());
            bool visChanged = _hud is not null && _hud.VerifyVisibilityOnTick().Changed;
            PublishStatus("running", snapshot, force: visChanged);
        }
    }

    public bool PollCommandFile()
    {
        if (_isShuttingDown)
        {
            return false;
        }

        IpcCommand? cmd = _ipc.ReadLatestCommand();
        if (cmd is null || cmd.Seq <= _lastAckedSeq)
        {
            return false;
        }

        switch (cmd.Action)
        {
            case "start":
                _lastAckedSeq = cmd.Seq;
                if (cmd.DurationSeconds is int startSecs)
                {
                    TimerSnapshot? snap = _engine.Start(startSecs, cmd.Title);
                    if (snap is not null)
                    {
                        _hud?.Show(snap, _engine.EstimatedEndTime(), resetVisibilityTracking: true);
                        PublishStatus("running", snap, force: true);
                        return true;
                    }
                }
                return false;

            case "schedule":
                _lastAckedSeq = cmd.Seq;
                if (cmd.DurationSeconds is int schedSecs)
                {
                    int delay = cmd.DelaySeconds ?? TimerEngine.DefaultDelaySeconds;
                    TimerSnapshot? snap = _engine.Schedule(schedSecs, delay, cmd.Title);
                    if (snap is not null)
                    {
                        _hud?.Hide(resetConfirmedHistory: true);
                        PublishStatus("scheduled", snap, force: true);
                        return true;
                    }
                }
                return false;

            case "cancel":
                _lastAckedSeq = cmd.Seq;
                TimerSnapshot canceledSnap = _engine.Cancel();
                _hud?.Hide(resetConfirmedHistory: false);
                PublishStatus("canceled", canceledSnap, force: true);

                if (ApplyNewCommandIfPresent())
                {
                    return true;
                }

                if (_options.Listen)
                {
                    return true;
                }

                FinishAndExit(canceledSnap.Generation, forceExit: false);
                return true;

            case "quit":
                _lastAckedSeq = cmd.Seq;
                TimerSnapshot quitSnap = _engine.Cancel();
                _hud?.Hide(resetConfirmedHistory: false);
                PublishStatus("canceled", quitSnap, force: true);
                FinishAndExit(quitSnap.Generation, forceExit: true);
                return true;

            default:
                _lastAckedSeq = cmd.Seq;
                return false;
        }
    }

    public void HandleUserCancel()
    {
        if (_isShuttingDown)
        {
            return;
        }

        TimerSnapshot canceledSnap = _engine.Cancel();
        _hud?.Hide(resetConfirmedHistory: false);
        PublishStatus("canceled", canceledSnap, force: true);
        if (ApplyNewCommandIfPresent())
        {
            return;
        }

        if (_options.Listen)
        {
            return;
        }

        FinishAndExit(canceledSnap.Generation, forceExit: false);
    }

    public void CancelImmediatelyAndExit()
    {
        if (_isShuttingDown)
        {
            return;
        }

        TimerSnapshot canceledSnap = _engine.Cancel();
        _hud?.Hide(resetConfirmedHistory: false);
        PublishStatus("canceled", canceledSnap, force: true);
        FinishAndExit(canceledSnap.Generation, forceExit: true);
    }

    public void HandleEnvironmentChanged()
    {
        if (_isShuttingDown || !_engine.IsActive)
        {
            return;
        }

        TimerSnapshot snap = _engine.Evaluate();
        if (!snap.IsActive)
        {
            return;
        }

        _hud?.Render(snap, _engine.EstimatedEndTime());
        PublishStatus("running", snap, force: true);
    }

    private bool ApplyNewCommandIfPresent()
    {
        IpcCommand? cmd = _ipc.ReadLatestCommand();
        if (cmd is null || cmd.Seq <= _lastAckedSeq)
        {
            return false;
        }

        if (cmd.Action == "start" && cmd.DurationSeconds is int startSecs)
        {
            TimerSnapshot? snap = _engine.Start(startSecs, cmd.Title);
            if (snap is not null)
            {
                _lastAckedSeq = cmd.Seq;
                _hud?.Show(snap, _engine.EstimatedEndTime(), resetVisibilityTracking: true);
                PublishStatus("running", snap, force: true);
                return true;
            }
        }
        else if (cmd.Action == "schedule" && cmd.DurationSeconds is int schedSecs)
        {
            int delay = cmd.DelaySeconds ?? TimerEngine.DefaultDelaySeconds;
            TimerSnapshot? snap = _engine.Schedule(schedSecs, delay, cmd.Title);
            if (snap is not null)
            {
                _lastAckedSeq = cmd.Seq;
                _hud?.Hide(resetConfirmedHistory: true);
                PublishStatus("scheduled", snap, force: true);
                return true;
            }
        }

        return false;
    }

    private HudVisibilityInfo CurrentVisibilityInfo()
    {
        if (_options.Headless)
        {
            return HudVisibilityInfo.Headless(_options.Listen);
        }

        if (_hud is not null)
        {
            return _hud.CurrentVisibilityInfo();
        }

        return HudVisibilityInfo.DesktopUnavailable(_launchMode, _options.Listen, 0, "hud_uninitialized");
    }

    private void PublishStatus(string state, TimerSnapshot snapshot, bool force)
    {
        double now = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() / 1000.0;
        bool stateChanged = !string.Equals(state, _lastPublishedState, StringComparison.Ordinal);
        if (!force && !stateChanged && snapshot.DisplaySeconds == _lastPublishedDisplaySeconds && (now - _lastStatusPublishUnix) < 0.2)
        {
            return;
        }

        _lastStatusPublishUnix = now;
        _lastPublishedDisplaySeconds = snapshot.DisplaySeconds;
        _lastPublishedState = state;
        _ipc.WriteStatus(state, _lastAckedSeq, snapshot, CurrentVisibilityInfo());
    }

    private void FinishAndExit(ulong expectedGeneration, bool forceExit)
    {
        if (_isShuttingDown)
        {
            return;
        }

        if (!forceExit && _engine.Generation != expectedGeneration)
        {
            return;
        }

        _isShuttingDown = true;
        _hud?.Hide(resetConfirmedHistory: false);
        _requestExit();
    }

    public void Dispose()
    {
        if (_hud is not null)
        {
            _hud.UserCancelRequested -= HandleUserCancel;
            _hud.Hide(resetConfirmedHistory: false);
        }
    }
}
