using System.Text;

namespace QuizTimer.Core;

/// <summary>
/// Monotonic time source abstraction for deterministic testing and sleep-safe timing.
/// </summary>
public interface IMonotonicClock
{
    double NowSeconds();
}

/// <summary>
/// Monotonic clock backed by <see cref="Environment.TickCount64"/> (Win32 GetTickCount64 on Windows),
/// which is immune to manual/NTP wall-clock jumps and includes time spent in system sleep.
/// </summary>
public sealed class ContinuousMonotonicClock : IMonotonicClock
{
    public double NowSeconds() => Environment.TickCount64 / 1000.0;
}

public static class CountdownFormatter
{
    /// <summary>
    /// Formats a non-negative integer number of seconds as mm:ss (e.g. 20:00, 00:05, 180:00).
    /// </summary>
    public static string Format(int seconds)
    {
        int clamped = Math.Max(0, seconds);
        int minutes = clamped / 60;
        int secs = clamped % 60;
        return $"{minutes:D2}:{secs:D2}";
    }
}

public sealed record TimerSnapshot(
    bool IsActive,
    bool IsScheduled,
    bool IsFinished,
    string Title,
    double TotalDuration,
    double RemainingSeconds,
    double DelayRemainingSeconds,
    int DisplaySeconds,
    string FormattedTime,
    double Progress,
    ulong Generation
);

/// <summary>
/// Deadline-driven single-timer state machine supporting immediate (running) and
/// delayed-start (scheduled) countdowns, matching macOS TimerCore.swift semantics.
/// </summary>
public sealed class TimerEngine
{
    public const int MinDurationSeconds = 1;
    public const int MaxDurationSeconds = 10_800;
    public const int MinDelaySeconds = 1;
    public const int MaxDelaySeconds = 60;
    public const int DefaultDelaySeconds = 10;
    public const string DefaultTitle = "Timed Practice";

    private readonly IMonotonicClock _clock;

    public bool IsActive { get; private set; }
    public bool IsScheduled { get; private set; }
    public string Title { get; private set; } = DefaultTitle;
    public double TotalDuration { get; private set; }
    public double Deadline { get; private set; }
    public double ScheduledStartAt { get; private set; }
    public double ScheduledDuration { get; private set; }
    public ulong Generation { get; private set; }

    public TimerEngine(IMonotonicClock? clock = null)
    {
        _clock = clock ?? new ContinuousMonotonicClock();
    }

    public TimerSnapshot? Start(int durationSeconds, string? title = null)
    {
        if (durationSeconds < MinDurationSeconds || durationSeconds > MaxDurationSeconds)
        {
            return null;
        }

        string cleanTitle = SanitizeTitle(title);
        double now = _clock.NowSeconds();
        TotalDuration = durationSeconds;
        Deadline = now + TotalDuration;
        Title = cleanTitle;
        IsScheduled = false;
        ScheduledStartAt = 0;
        ScheduledDuration = 0;
        IsActive = true;
        Generation++;
        return MakeSnapshot(now);
    }

    public TimerSnapshot? Schedule(
        int durationSeconds,
        int delaySeconds = DefaultDelaySeconds,
        string? title = null)
    {
        if (durationSeconds < MinDurationSeconds || durationSeconds > MaxDurationSeconds ||
            delaySeconds < MinDelaySeconds || delaySeconds > MaxDelaySeconds)
        {
            return null;
        }

        string cleanTitle = SanitizeTitle(title);
        double now = _clock.NowSeconds();
        Title = cleanTitle;
        IsActive = false;
        Deadline = 0;
        TotalDuration = durationSeconds;
        ScheduledDuration = durationSeconds;
        ScheduledStartAt = now + delaySeconds;
        IsScheduled = true;
        Generation++;
        return MakeSnapshot(now);
    }

    public TimerSnapshot Cancel()
    {
        IsActive = false;
        IsScheduled = false;
        TotalDuration = 0;
        Deadline = 0;
        ScheduledStartAt = 0;
        ScheduledDuration = 0;
        Generation++;
        return new TimerSnapshot(
            IsActive: false,
            IsScheduled: false,
            IsFinished: false,
            Title: Title,
            TotalDuration: 0,
            RemainingSeconds: 0,
            DelayRemainingSeconds: 0,
            DisplaySeconds: 0,
            FormattedTime: CountdownFormatter.Format(0),
            Progress: 0.0,
            Generation: Generation
        );
    }

    public TimerSnapshot Evaluate()
    {
        double now = _clock.NowSeconds();
        if (IsScheduled && now >= ScheduledStartAt)
        {
            IsScheduled = false;
            IsActive = true;
            TotalDuration = ScheduledDuration;
            Deadline = now + ScheduledDuration;
            ScheduledStartAt = 0;
            ScheduledDuration = 0;
        }

        TimerSnapshot snapshot = MakeSnapshot(now);
        if (snapshot.IsFinished)
        {
            IsActive = false;
        }

        return snapshot;
    }

    public DateTimeOffset EstimatedEndTime(DateTimeOffset? referenceWallTime = null)
    {
        DateTimeOffset wall = referenceWallTime ?? DateTimeOffset.Now;
        if (IsScheduled)
        {
            double now = _clock.NowSeconds();
            double delayRem = Math.Max(0.0, ScheduledStartAt - now);
            return wall.AddSeconds(delayRem + ScheduledDuration);
        }

        double remaining = Math.Max(0.0, Deadline - _clock.NowSeconds());
        return wall.AddSeconds(remaining);
    }

    private TimerSnapshot MakeSnapshot(double now)
    {
        if (IsScheduled)
        {
            double delayRemaining = Math.Max(0.0, ScheduledStartAt - now);
            int fullSecs = (int)Math.Ceiling(ScheduledDuration);
            return new TimerSnapshot(
                IsActive: false,
                IsScheduled: true,
                IsFinished: false,
                Title: Title,
                TotalDuration: ScheduledDuration,
                RemainingSeconds: ScheduledDuration,
                DelayRemainingSeconds: delayRemaining,
                DisplaySeconds: fullSecs,
                FormattedTime: CountdownFormatter.Format(fullSecs),
                Progress: 1.0,
                Generation: Generation
            );
        }

        if (!IsActive)
        {
            return new TimerSnapshot(
                IsActive: false,
                IsScheduled: false,
                IsFinished: false,
                Title: Title,
                TotalDuration: TotalDuration,
                RemainingSeconds: 0,
                DelayRemainingSeconds: 0,
                DisplaySeconds: 0,
                FormattedTime: CountdownFormatter.Format(0),
                Progress: 0.0,
                Generation: Generation
            );
        }

        double remaining = Math.Max(0.0, Deadline - now);
        if (remaining <= 0.0)
        {
            return new TimerSnapshot(
                IsActive: false,
                IsScheduled: false,
                IsFinished: true,
                Title: Title,
                TotalDuration: TotalDuration,
                RemainingSeconds: 0,
                DelayRemainingSeconds: 0,
                DisplaySeconds: 0,
                FormattedTime: CountdownFormatter.Format(0),
                Progress: 0.0,
                Generation: Generation
            );
        }

        double progress = TotalDuration > 0
            ? Math.Clamp(remaining / TotalDuration, 0.0, 1.0)
            : 0.0;
        int maxDisplay = (int)Math.Ceiling(TotalDuration);
        int displaySeconds = Math.Min(maxDisplay, Math.Max(1, (int)Math.Ceiling(remaining)));

        return new TimerSnapshot(
            IsActive: true,
            IsScheduled: false,
            IsFinished: false,
            Title: Title,
            TotalDuration: TotalDuration,
            RemainingSeconds: remaining,
            DelayRemainingSeconds: 0,
            DisplaySeconds: displaySeconds,
            FormattedTime: CountdownFormatter.Format(displaySeconds),
            Progress: progress,
            Generation: Generation
        );
    }

    public static string SanitizeTitle(string? raw)
    {
        if (string.IsNullOrEmpty(raw))
        {
            return DefaultTitle;
        }

        string singleLine = raw
            .Replace("\r\n", " ")
            .Replace("\r", " ")
            .Replace("\n", " ")
            .Trim();
        if (singleLine.Length == 0)
        {
            return DefaultTitle;
        }

        return TruncateCodePoints(singleLine, 40);
    }

    private static string TruncateCodePoints(string text, int maxCodePoints)
    {
        ReadOnlySpan<char> span = text.AsSpan();
        int offset = 0;
        int codePoints = 0;
        while (offset < span.Length)
        {
            if (codePoints >= maxCodePoints)
            {
                return text[..offset];
            }

            _ = Rune.DecodeFromUtf16(span[offset..], out _, out int charsConsumed);
            offset += Math.Max(1, charsConsumed);
            codePoints++;
        }

        return text;
    }
}

public readonly record struct HudPoint(double X, double Y);

public readonly record struct HudRect(double X, double Y, double Width, double Height)
{
    public double MinX => X;
    public double MinY => Y;
    public double MaxX => X + Width;
    public double MaxY => Y + Height;
    public double Area => Math.Max(0.0, Width) * Math.Max(0.0, Height);

    public bool Contains(HudPoint point, bool inclusiveMaxEdge = false)
    {
        if (Width <= 0 || Height <= 0)
        {
            return false;
        }

        if (inclusiveMaxEdge)
        {
            return point.X >= MinX && point.X <= MaxX && point.Y >= MinY && point.Y <= MaxY;
        }

        return point.X >= MinX && point.X < MaxX && point.Y >= MinY && point.Y < MaxY;
    }

    public double IntersectionArea(HudRect other)
    {
        double ix = Math.Max(0.0, Math.Min(MaxX, other.MaxX) - Math.Max(MinX, other.MinX));
        double iy = Math.Max(0.0, Math.Min(MaxY, other.MaxY) - Math.Max(MinY, other.MinY));
        return ix * iy;
    }
}

/// <summary>
/// Pure display-selection and top-right HUD placement helpers using Windows top-left screen coordinates.
/// </summary>
public static class ScreenSelection
{
    public static int? SelectIndex(
        HudPoint cursor,
        IReadOnlyList<HudRect> screenBounds,
        int? fallbackIndex = null)
    {
        if (screenBounds.Count == 0)
        {
            return null;
        }

        for (int i = 0; i < screenBounds.Count; i++)
        {
            if (screenBounds[i].Contains(cursor, inclusiveMaxEdge: false))
            {
                return i;
            }
        }

        for (int i = 0; i < screenBounds.Count; i++)
        {
            if (screenBounds[i].Contains(cursor, inclusiveMaxEdge: true))
            {
                return i;
            }
        }

        if (fallbackIndex is int fb && fb >= 0 && fb < screenBounds.Count)
        {
            return fb;
        }

        return 0;
    }

    /// <summary>
    /// Computes top-right placement in Windows top-left origin coordinates (Y increases downward),
    /// clamped inside <paramref name="workingArea"/> so the HUD never clips off-screen.
    /// </summary>
    public static HudRect TopRightFrameTopLeftOrigin(
        double windowWidth,
        double windowHeight,
        HudRect workingArea,
        double margin = 20.0)
    {
        double rawX = workingArea.MaxX - windowWidth - margin;
        double rawY = workingArea.MinY + margin;
        double clampedX = Math.Max(workingArea.MinX, Math.Min(rawX, workingArea.MaxX - windowWidth));
        double clampedY = Math.Max(workingArea.MinY, Math.Min(rawY, workingArea.MaxY - windowHeight));
        return new HudRect(clampedX, clampedY, windowWidth, windowHeight);
    }

    public static bool IsFrameVisibleOnAnyScreen(
        HudRect frame,
        IReadOnlyList<HudRect> workingAreas,
        double minOverlapFraction = 0.5)
    {
        double totalArea = frame.Area;
        if (totalArea <= 0 || workingAreas.Count == 0)
        {
            return false;
        }

        double threshold = totalArea * Math.Clamp(minOverlapFraction, 0.01, 1.0);
        for (int i = 0; i < workingAreas.Count; i++)
        {
            if (workingAreas[i].IntersectionArea(frame) >= threshold)
            {
                return true;
            }
        }

        return false;
    }
}

public sealed record HudVisibilityEvaluation(
    bool HudVisible,
    string VisibilityState,
    string? Error
);

/// <summary>
/// Pure evaluator separating logical countdown execution from verified desktop window visibility.
/// </summary>
public static class HudVisibilityEvaluator
{
    public static HudVisibilityEvaluation Evaluate(
        bool isHeadless,
        bool desktopSessionAvailable,
        bool expectedVisible,
        bool formVisible,
        bool win32WindowVisible,
        bool frameOnScreen,
        nint windowHandle,
        bool withinCommitGrace,
        bool retriesExhausted)
    {
        if (isHeadless)
        {
            return new HudVisibilityEvaluation(false, "headless", null);
        }

        if (!desktopSessionAvailable)
        {
            return new HudVisibilityEvaluation(false, "window_server_unavailable", "desktop_session_unavailable");
        }

        if (!expectedVisible)
        {
            return new HudVisibilityEvaluation(false, "hidden", null);
        }

        if (windowHandle != 0 && formVisible && win32WindowVisible && frameOnScreen)
        {
            return new HudVisibilityEvaluation(true, "visible", null);
        }

        if (withinCommitGrace || !retriesExhausted)
        {
            return new HudVisibilityEvaluation(false, "pending", null);
        }

        string reason = windowHandle == 0
            ? "window_handle_zero"
            : !formVisible
                ? "form_not_visible"
                : !win32WindowVisible
                    ? "win32_window_not_visible"
                    : "window_rect_off_screen";

        return new HudVisibilityEvaluation(false, "not_visible", reason);
    }
}
