namespace QuizTimer.Core;

public enum CliCommandKind
{
    None,
    Help,
    Start,
    Schedule,
    Cancel,
    Status,
    Quit,
    HostFromCommandFile,
    HostListen,
    HostDirectDuration,
}

public sealed record CliParseResult(
    bool Ok,
    string? ErrorStatus,
    string? ErrorMessage,
    CliOptions? Options
);

public sealed class CliOptions
{
    public CliCommandKind Command { get; init; }
    public int? DurationSeconds { get; init; }
    public int? DelaySeconds { get; init; }
    public string Title { get; init; } = TimerEngine.DefaultTitle;
    public string? RuntimeDir { get; init; }
    public bool Headless { get; init; }
    public bool Listen { get; init; }
    public bool FromCommandFile { get; init; }
    public bool HostMode { get; init; }
    public string? LaunchModeOverride { get; init; }

    public static CliParseResult Parse(string[] args)
    {
        int? duration = null;
        int? scheduleDuration = null;
        int? delay = null;
        string title = TimerEngine.DefaultTitle;
        string? runtimeDir = null;
        bool headless = string.Equals(
            Environment.GetEnvironmentVariable("QUIZ_TIMER_HEADLESS"),
            "1",
            StringComparison.Ordinal);
        bool listen = false;
        bool fromCommandFile = false;
        bool hostMode = false;
        bool cancel = false;
        bool status = false;
        bool quit = false;
        bool showHelp = false;
        string? launchModeOverride = null;

        for (int i = 0; i < args.Length; i++)
        {
            string arg = args[i];
            switch (arg)
            {
                case "--duration":
                case "-d":
                    if (i + 1 >= args.Length || !int.TryParse(args[++i], out int durVal))
                    {
                        return new CliParseResult(
                            false,
                            "invalid_duration",
                            $"duration_seconds must be an integer ({TimerEngine.MinDurationSeconds}..{TimerEngine.MaxDurationSeconds})",
                            null);
                    }
                    if (durVal < TimerEngine.MinDurationSeconds || durVal > TimerEngine.MaxDurationSeconds)
                    {
                        return new CliParseResult(
                            false,
                            "invalid_duration",
                            $"duration_seconds out of range ({TimerEngine.MinDurationSeconds}..{TimerEngine.MaxDurationSeconds})",
                            null);
                    }
                    duration = durVal;
                    break;

                case "--schedule":
                    if (i + 1 >= args.Length || !int.TryParse(args[++i], out int schVal))
                    {
                        return new CliParseResult(
                            false,
                            "invalid_duration",
                            $"duration_seconds must be an integer ({TimerEngine.MinDurationSeconds}..{TimerEngine.MaxDurationSeconds})",
                            null);
                    }
                    if (schVal < TimerEngine.MinDurationSeconds || schVal > TimerEngine.MaxDurationSeconds)
                    {
                        return new CliParseResult(
                            false,
                            "invalid_duration",
                            $"duration_seconds out of range ({TimerEngine.MinDurationSeconds}..{TimerEngine.MaxDurationSeconds})",
                            null);
                    }
                    scheduleDuration = schVal;
                    break;

                case "--delay":
                    if (i + 1 >= args.Length || !int.TryParse(args[++i], out int delVal))
                    {
                        return new CliParseResult(
                            false,
                            "invalid_delay",
                            $"delay_seconds must be an integer ({TimerEngine.MinDelaySeconds}..{TimerEngine.MaxDelaySeconds})",
                            null);
                    }
                    if (delVal < TimerEngine.MinDelaySeconds || delVal > TimerEngine.MaxDelaySeconds)
                    {
                        return new CliParseResult(
                            false,
                            "invalid_delay",
                            $"delay_seconds out of range ({TimerEngine.MinDelaySeconds}..{TimerEngine.MaxDelaySeconds})",
                            null);
                    }
                    delay = delVal;
                    break;

                case "--title":
                case "-t":
                    if (i + 1 >= args.Length)
                    {
                        return new CliParseResult(false, "invalid_argument", "Missing value for --title", null);
                    }
                    title = TimerEngine.SanitizeTitle(args[++i]);
                    break;

                case "--runtime-dir":
                    if (i + 1 >= args.Length || string.IsNullOrWhiteSpace(args[i + 1]))
                    {
                        return new CliParseResult(false, "invalid_argument", "Missing value for --runtime-dir", null);
                    }
                    runtimeDir = args[++i];
                    break;

                case "--launch-mode":
                    if (i + 1 >= args.Length || string.IsNullOrWhiteSpace(args[i + 1]))
                    {
                        return new CliParseResult(false, "invalid_argument", "Missing value for --launch-mode", null);
                    }
                    launchModeOverride = args[++i];
                    break;

                case "--cancel":
                    cancel = true;
                    break;

                case "--status":
                    status = true;
                    break;

                case "--quit":
                    quit = true;
                    break;

                case "--listen":
                    listen = true;
                    break;

                case "--from-command-file":
                    fromCommandFile = true;
                    break;

                case "--host":
                    hostMode = true;
                    break;

                case "--headless":
                    headless = true;
                    break;

                case "--help":
                case "-h":
                    showHelp = true;
                    break;

                default:
                    return new CliParseResult(false, "invalid_argument", $"Unknown argument: {arg}", null);
            }
        }

        if (showHelp)
        {
            return new CliParseResult(true, null, null, new CliOptions { Command = CliCommandKind.Help });
        }

        int primaryCount = 0;
        if (duration.HasValue) primaryCount++;
        if (scheduleDuration.HasValue) primaryCount++;
        if (cancel) primaryCount++;
        if (status) primaryCount++;
        if (quit) primaryCount++;
        if (fromCommandFile) primaryCount++;
        if (listen && !fromCommandFile) primaryCount++;

        if (primaryCount == 0)
        {
            return new CliParseResult(
                false,
                "invalid_argument",
                "One of --duration, --schedule, --cancel, --status, --quit, --listen, or --from-command-file is required.",
                null);
        }

        if (primaryCount > 1)
        {
            return new CliParseResult(
                false,
                "invalid_argument",
                "Conflicting command flags specified.",
                null);
        }

        CliCommandKind command;
        int? resolvedDuration = duration ?? scheduleDuration;
        int? resolvedDelay = delay;

        if (fromCommandFile)
        {
            command = CliCommandKind.HostFromCommandFile;
            hostMode = true;
        }
        else if (listen)
        {
            command = CliCommandKind.HostListen;
            hostMode = true;
        }
        else if (cancel)
        {
            command = CliCommandKind.Cancel;
        }
        else if (status)
        {
            command = CliCommandKind.Status;
        }
        else if (quit)
        {
            command = CliCommandKind.Quit;
        }
        else if (hostMode && duration.HasValue)
        {
            command = CliCommandKind.HostDirectDuration;
        }
        else if (scheduleDuration.HasValue)
        {
            command = CliCommandKind.Schedule;
            resolvedDelay ??= TimerEngine.DefaultDelaySeconds;
        }
        else if (duration.HasValue && delay.HasValue)
        {
            command = CliCommandKind.Schedule;
        }
        else
        {
            command = CliCommandKind.Start;
        }

        return new CliParseResult(
            true,
            null,
            null,
            new CliOptions
            {
                Command = command,
                DurationSeconds = resolvedDuration,
                DelaySeconds = resolvedDelay,
                Title = title,
                RuntimeDir = runtimeDir,
                Headless = headless,
                Listen = listen,
                FromCommandFile = fromCommandFile,
                HostMode = hostMode,
                LaunchModeOverride = launchModeOverride,
            });
    }

    public static string UsageText =>
        "Usage: quiz-timer (--duration <1..10800> | --schedule <1..10800> [--delay <1..60>] | --cancel | --status | --quit | --listen | --from-command-file) [--title <text>] [--runtime-dir <dir>] [--headless]";
}
