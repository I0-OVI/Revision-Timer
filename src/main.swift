import AppKit
import Darwin
import Foundation

private struct CLIOptions {
    var durationSeconds: Int?
    var delaySeconds: Int?
    var title: String = TimerEngine.defaultTitle
    var runtimeDir: String = RuntimeDirectory.defaultPath()
    var fromCommandFile: Bool = false
    var listen: Bool = false
    var headless: Bool = false
    var launchModeOverride: String?
    var showHelp: Bool = false

    static func parse(_ args: [String]) throws -> CLIOptions {
        var opts = CLIOptions()
        var i = 1
        while i < args.count {
            let arg = args[i]
            switch arg {
            case "--duration", "-d":
                i += 1
                guard i < args.count, let secs = Int(args[i]),
                      secs >= TimerEngine.minDurationSeconds,
                      secs <= TimerEngine.maxDurationSeconds else {
                    throw CLIError.invalidArgument(
                        "Invalid --duration (expected integer \(TimerEngine.minDurationSeconds)...\(TimerEngine.maxDurationSeconds))"
                    )
                }
                opts.durationSeconds = secs
            case "--delay":
                i += 1
                guard i < args.count, let delay = Int(args[i]),
                      delay >= TimerEngine.minDelaySeconds,
                      delay <= TimerEngine.maxDelaySeconds else {
                    throw CLIError.invalidArgument(
                        "Invalid --delay (expected integer \(TimerEngine.minDelaySeconds)...\(TimerEngine.maxDelaySeconds))"
                    )
                }
                opts.delaySeconds = delay
            case "--title", "-t":
                i += 1
                guard i < args.count else {
                    throw CLIError.invalidArgument("Missing value for --title")
                }
                opts.title = TimerEngine.sanitizeTitle(args[i])
            case "--runtime-dir":
                i += 1
                guard i < args.count, !args[i].isEmpty else {
                    throw CLIError.invalidArgument("Missing value for --runtime-dir")
                }
                opts.runtimeDir = args[i]
            case "--from-command-file":
                opts.fromCommandFile = true
            case "--listen":
                opts.listen = true
            case "--headless":
                opts.headless = true
            case "--launch-mode":
                i += 1
                guard i < args.count, !args[i].isEmpty else {
                    throw CLIError.invalidArgument("Missing value for --launch-mode")
                }
                opts.launchModeOverride = args[i]
            case "--help", "-h":
                opts.showHelp = true
            case let psn where psn.hasPrefix("-psn_"):
                // Ignore macOS Launch Services Process Serial Number argument.
                break
            default:
                throw CLIError.invalidArgument("Unknown argument: \(arg)")
            }
            i += 1
        }
        return opts
    }
}

private enum CLIError: Error, CustomStringConvertible {
    case invalidArgument(String)

    var description: String {
        switch self {
        case .invalidArgument(let msg): return msg
        }
    }
}

@MainActor
private final class QuizTimerRunner {
    private let options: CLIOptions
    private let launchMode: String
    private let engine: TimerEngine
    private let ipc: FileIPCChannel
    private var windowController: FloatingTimerWindowController?
    private var tickTimer: Timer?
    private var activityToken: NSObjectProtocol?
    private var activityIsHighPriority: Bool = false
    private var wakeObserver: NSObjectProtocol?
    private var spaceObserver: NSObjectProtocol?
    private var screenObserver: NSObjectProtocol?
    private var runtimeDirFD: Int32 = -1
    private var runtimeDirSource: DispatchSourceFileSystemObject?
    private var sigTermSource: DispatchSourceSignal?
    private var sigIntSource: DispatchSourceSignal?
    private var lastAckedSeq: UInt64 = 0
    private var lastStatusPublishTime: TimeInterval = 0
    private var lastPublishedDisplaySeconds: Int = -1
    private var lastPublishedState: String = ""
    private var isShuttingDown: Bool = false

    init(options: CLIOptions) {
        let isAppBundle = Bundle.main.bundlePath.hasSuffix(".app")
        var normalized = options
        if !normalized.headless &&
            !normalized.fromCommandFile &&
            normalized.durationSeconds == nil &&
            !normalized.listen &&
            isAppBundle {
            // Standard macOS desktop open (`open -g "Quiz Timer.app"` or Finder double-click)
            // starts the LSUIElement app in quiet private-IPC listener mode.
            normalized.listen = true
        }
        if !normalized.headless {
            let canonical = RuntimeDirectory.canonicalPath()
            if normalized.runtimeDir != canonical {
                fputs(
                    "Notice: non-headless GUI enforces per-user canonical runtime directory \(canonical) (ignoring custom \(normalized.runtimeDir)).\n",
                    stderr
                )
                normalized.runtimeDir = canonical
            }
        }
        self.options = normalized
        if normalized.headless {
            self.launchMode = "headless"
        } else if let explicit = normalized.launchModeOverride {
            self.launchMode = explicit
        } else {
            self.launchMode = isAppBundle ? "app_bundle" : "bare_binary"
        }
        self.engine = TimerEngine()
        self.ipc = FileIPCChannel(runtimeDir: normalized.runtimeDir)
    }

    func run() -> Int32 {
        if !options.fromCommandFile && options.durationSeconds == nil && !options.listen {
            fputs("Error: --duration <seconds>, --from-command-file, or --listen is required.\n", stderr)
            return 2
        }

        var activationPolicyApplied = false
        if !options.headless {
            let app = NSApplication.shared
            activationPolicyApplied = app.setActivationPolicy(.accessory)
        }

        do {
            try ipc.acquireSingleInstanceLock()
        } catch FileIPCError.alreadyRunning {
            return 0
        } catch {
            fputs("Error: \(error)\n", stderr)
            return 1
        }

        // Fail explicitly if a non-headless GUI process cannot reach WindowServer.
        // Never pretend logical countdown execution equals a visible HUD.
        if !options.headless {
            let wsInfo = WindowServerSession.probe(activationPolicyApplied: activationPolicyApplied)
            if !wsInfo.available {
                let reason = wsInfo.reason ?? "window_server_unavailable"
                let ackSeq: UInt64 = options.fromCommandFile ? (ipc.readLatestCommand()?.seq ?? 0) : 0
                let idleSnap = engine.evaluate()
                let vis = HUDVisibilityInfo.windowServerUnavailable(
                    launchMode: launchMode,
                    listenMode: options.listen,
                    screenCount: wsInfo.screenCount,
                    reason: reason
                )
                ipc.writeStatus(
                    state: "window_server_unavailable",
                    ackSeq: ackSeq,
                    snapshot: idleSnap,
                    visibility: vis,
                    error: "WindowServer session unavailable (\(reason))"
                )
                fputs("Error: WindowServer graphical session unavailable (\(reason)). Cannot display floating HUD.\n", stderr)
                ipc.releaseLock()
                return 3
            }

            self.windowController = FloatingTimerWindowController(
                launchMode: launchMode,
                listenMode: options.listen
            ) { [weak self] in
                self?.handleUserCancel()
            }
        }

        guard let initialSnapshot = initializeState() else {
            ipc.releaseLock()
            return 0
        }

        updateActivityAssertion(highPriority: initialSnapshot.isActive || initialSnapshot.isScheduled)

        if !options.headless {
            installWorkspaceObservers()
        }

        installRuntimeDirWatcher()
        installSignalHandlers()
        startTickTimer()

        if options.headless {
            while !isShuttingDown {
                RunLoop.main.run(mode: .default, before: Date(timeIntervalSinceNow: 0.05))
            }
        } else {
            NSApplication.shared.run()
        }

        cleanup()
        return 0
    }

    private func initializeState() -> TimerSnapshot? {
        if options.listen && !options.fromCommandFile && options.durationSeconds == nil {
            let existingStatusSeq = ipc.readStatusAckSeq()
            let existingCmdSeq = ipc.readLatestCommand()?.seq ?? 0
            lastAckedSeq = max(existingStatusSeq, existingCmdSeq)
            let snap = engine.evaluate()
            windowController?.hide(resetConfirmedHistory: true)
            publishStatus(state: "idle", snapshot: snap, force: true)
            return snap
        }

        if options.fromCommandFile {
            guard let cmd = ipc.readLatestCommand() else {
                if options.listen {
                    lastAckedSeq = ipc.readStatusAckSeq()
                    let snap = engine.evaluate()
                    windowController?.hide(resetConfirmedHistory: true)
                    publishStatus(state: "idle", snapshot: snap, force: true)
                    return snap
                }
                return nil
            }
            lastAckedSeq = cmd.seq
            if cmd.action == "start",
               let secs = cmd.duration_seconds,
               let snap = engine.start(durationSeconds: secs, title: cmd.title) {
                windowController?.show(
                    snapshot: snap,
                    endDate: engine.estimatedEndDate(),
                    resetVisibilityTracking: true
                )
                publishStatus(state: "running", snapshot: snap, force: true)
                return snap
            }
            if cmd.action == "schedule",
               let secs = cmd.duration_seconds,
               let snap = engine.schedule(
                   durationSeconds: secs,
                   delaySeconds: cmd.delay_seconds ?? TimerEngine.defaultDelaySeconds,
                   title: cmd.title
               ) {
                windowController?.hide(resetConfirmedHistory: true)
                publishStatus(state: "scheduled", snapshot: snap, force: true)
                return snap
            }
            if cmd.action == "cancel" {
                let snap = engine.cancel()
                windowController?.hide(resetConfirmedHistory: true)
                publishStatus(state: "canceled", snapshot: snap, force: true)
                if options.listen {
                    return snap
                }
            }
            if cmd.action == "quit" {
                let snap = engine.cancel()
                windowController?.hide(resetConfirmedHistory: true)
                publishStatus(state: "canceled", snapshot: snap, force: true)
                return nil
            }
            return options.listen ? engine.evaluate() : nil
        }

        // Direct CLI launch with --duration (and optional --delay)
        if let existingCmd = ipc.readLatestCommand() {
            lastAckedSeq = max(ipc.readStatusAckSeq(), existingCmd.seq)
        } else {
            lastAckedSeq = ipc.readStatusAckSeq()
        }
        guard let duration = options.durationSeconds else {
            return nil
        }
        if let delay = options.delaySeconds {
            guard let snap = engine.schedule(
                durationSeconds: duration,
                delaySeconds: delay,
                title: options.title
            ) else {
                return nil
            }
            windowController?.hide(resetConfirmedHistory: true)
            publishStatus(state: "scheduled", snapshot: snap, force: true)
            return snap
        }
        guard let snap = engine.start(durationSeconds: duration, title: options.title) else {
            return nil
        }
        windowController?.show(
            snapshot: snap,
            endDate: engine.estimatedEndDate(),
            resetVisibilityTracking: true
        )
        publishStatus(state: "running", snapshot: snap, force: true)
        return snap
    }

    private func installWorkspaceObservers() {
        self.wakeObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didWakeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated {
                self?.handleEnvironmentChange(repositionIfOffscreen: true, preferMouseScreen: false)
                self?.tick()
            }
        }

        self.spaceObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.activeSpaceDidChangeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated {
                self?.handleEnvironmentChange(repositionIfOffscreen: true, preferMouseScreen: true)
            }
        }

        self.screenObserver = NotificationCenter.default.addObserver(
            forName: NSApplication.didChangeScreenParametersNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated {
                self?.handleEnvironmentChange(repositionIfOffscreen: true, preferMouseScreen: false)
            }
        }
    }

    private func handleEnvironmentChange(repositionIfOffscreen: Bool, preferMouseScreen: Bool) {
        guard !isShuttingDown, engine.isActive else { return }
        let snapshot = engine.evaluate()
        guard snapshot.isActive else { return }
        windowController?.render(snapshot: snapshot, endDate: engine.estimatedEndDate())
        _ = windowController?.representForEnvironmentChange(
            repositionIfOffscreen: repositionIfOffscreen,
            preferMouseScreen: preferMouseScreen
        )
        publishStatus(state: "running", snapshot: snapshot, force: true)
    }

    private func installRuntimeDirWatcher() {
        let fd = open(ipc.runtimeDir, O_EVTONLY | O_CLOEXEC)
        guard fd >= 0 else { return }
        self.runtimeDirFD = fd
        let source = DispatchSource.makeFileSystemObjectSource(
            fileDescriptor: fd,
            eventMask: [.write, .rename],
            queue: .main
        )
        source.setEventHandler { [weak self] in
            MainActor.assumeIsolated {
                guard let self, !self.isShuttingDown else { return }
                _ = self.pollCommandFile()
            }
        }
        source.setCancelHandler { [fd] in
            close(fd)
        }
        source.resume()
        self.runtimeDirSource = source
    }

    private func installSignalHandlers() {
        signal(SIGTERM, SIG_IGN)
        signal(SIGINT, SIG_IGN)

        let term = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        term.setEventHandler { [weak self] in
            MainActor.assumeIsolated {
                self?.cancelImmediatelyAndExit()
            }
        }
        term.resume()
        self.sigTermSource = term

        let intr = DispatchSource.makeSignalSource(signal: SIGINT, queue: .main)
        intr.setEventHandler { [weak self] in
            MainActor.assumeIsolated {
                self?.cancelImmediatelyAndExit()
            }
        }
        intr.resume()
        self.sigIntSource = intr
    }

    private func startTickTimer() {
        tickTimer?.invalidate()
        let timer = Timer(timeInterval: 0.05, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated {
                self?.tick()
            }
        }
        timer.tolerance = 0.01
        RunLoop.main.add(timer, forMode: .common)
        self.tickTimer = timer
    }

    private func updateActivityAssertion(highPriority: Bool) {
        if activityToken != nil && activityIsHighPriority == highPriority {
            return
        }
        if let existing = activityToken {
            ProcessInfo.processInfo.endActivity(existing)
            activityToken = nil
        }
        let opts: ProcessInfo.ActivityOptions = highPriority
            ? [.userInitiatedAllowingIdleSystemSleep, .latencyCritical]
            : [.userInitiatedAllowingIdleSystemSleep]
        let reason = highPriority ? "Quiz countdown timer" : "Quiz timer IPC listener"
        self.activityToken = ProcessInfo.processInfo.beginActivity(options: opts, reason: reason)
        self.activityIsHighPriority = highPriority
    }

    private func tick() {
        guard !isShuttingDown else { return }

        // Check private file IPC commands while timer is running, scheduled, or idle listening.
        if pollCommandFile() {
            return
        }

        let wasScheduled = engine.isScheduled
        let wasActive = engine.isActive
        let snapshot = engine.evaluate()

        if snapshot.isScheduled {
            windowController?.hide(resetConfirmedHistory: false)
            publishStatus(state: "scheduled", snapshot: snapshot, force: false)
            return
        }

        if snapshot.isFinished {
            // Re-check command.json at the exit boundary so a brand-new start/schedule
            // arriving right as the old timer finishes is never dropped.
            if applyNewCommandIfPresent() {
                return
            }
            windowController?.hide(resetConfirmedHistory: false)
            publishStatus(state: "finished", snapshot: snapshot, force: true)
            if options.listen {
                updateActivityAssertion(highPriority: false)
                return
            }
            finishAndExit(expectedGeneration: snapshot.generation)
            return
        }

        if !snapshot.isActive {
            if options.listen {
                if wasActive || wasScheduled {
                    windowController?.hide(resetConfirmedHistory: false)
                    updateActivityAssertion(highPriority: false)
                }
                return
            }
            if applyNewCommandIfPresent() {
                return
            }
            publishStatus(state: "finished", snapshot: snapshot, force: true)
            finishAndExit(expectedGeneration: snapshot.generation)
            return
        }

        if wasScheduled {
            // Transitioned `scheduled -> active`: reveal floating HUD with full duration!
            updateActivityAssertion(highPriority: true)
            windowController?.show(
                snapshot: snapshot,
                endDate: engine.estimatedEndDate(),
                resetVisibilityTracking: true
            )
            publishStatus(state: "running", snapshot: snapshot, force: true)
        } else {
            windowController?.render(snapshot: snapshot, endDate: engine.estimatedEndDate())
            let visUpdate = windowController?.verifyVisibilityOnTick()
            publishStatus(
                state: "running",
                snapshot: snapshot,
                force: visUpdate?.changed ?? false
            )
        }
    }

    /// Returns true if a command was applied (`start`, `schedule`, `cancel`, or `quit`).
    private func pollCommandFile() -> Bool {
        guard let cmd = ipc.readLatestCommand(), cmd.seq > lastAckedSeq else {
            return false
        }

        switch cmd.action {
        case "start":
            lastAckedSeq = cmd.seq
            if let secs = cmd.duration_seconds,
               let snap = engine.start(durationSeconds: secs, title: cmd.title) {
                updateActivityAssertion(highPriority: true)
                windowController?.show(
                    snapshot: snap,
                    endDate: engine.estimatedEndDate(),
                    resetVisibilityTracking: true
                )
                publishStatus(state: "running", snapshot: snap, force: true)
                return true
            }
            return false

        case "schedule":
            lastAckedSeq = cmd.seq
            let delay = cmd.delay_seconds ?? TimerEngine.defaultDelaySeconds
            if let secs = cmd.duration_seconds,
               let snap = engine.schedule(durationSeconds: secs, delaySeconds: delay, title: cmd.title) {
                updateActivityAssertion(highPriority: true)
                // Keep HUD hidden during delay (including `active -> scheduled` transitions).
                windowController?.hide(resetConfirmedHistory: true)
                publishStatus(state: "scheduled", snapshot: snap, force: true)
                return true
            }
            return false

        case "cancel":
            lastAckedSeq = cmd.seq
            let canceledSnap = engine.cancel()
            windowController?.hide(resetConfirmedHistory: false)
            publishStatus(state: "canceled", snapshot: canceledSnap, force: true)

            // Guard against a newer start/schedule arriving concurrently with cancel.
            if applyNewCommandIfPresent() {
                return true
            }
            if options.listen {
                updateActivityAssertion(highPriority: false)
                return true
            }
            finishAndExit(expectedGeneration: canceledSnap.generation)
            return true

        case "quit":
            lastAckedSeq = cmd.seq
            let canceledSnap = engine.cancel()
            windowController?.hide(resetConfirmedHistory: false)
            publishStatus(state: "canceled", snapshot: canceledSnap, force: true)
            finishAndExit(expectedGeneration: canceledSnap.generation, forceExit: true)
            return true

        default:
            lastAckedSeq = cmd.seq
            return false
        }
    }

    /// Exit-boundary check: if a newer `start` or `schedule` command appeared after
    /// `lastAckedSeq`, apply it immediately and keep the single instance alive.
    private func applyNewCommandIfPresent() -> Bool {
        guard let cmd = ipc.readLatestCommand(), cmd.seq > lastAckedSeq else {
            return false
        }
        if cmd.action == "start",
           let secs = cmd.duration_seconds,
           let snap = engine.start(durationSeconds: secs, title: cmd.title) {
            lastAckedSeq = cmd.seq
            updateActivityAssertion(highPriority: true)
            windowController?.show(
                snapshot: snap,
                endDate: engine.estimatedEndDate(),
                resetVisibilityTracking: true
            )
            publishStatus(state: "running", snapshot: snap, force: true)
            return true
        }
        if cmd.action == "schedule",
           let secs = cmd.duration_seconds,
           let snap = engine.schedule(
               durationSeconds: secs,
               delaySeconds: cmd.delay_seconds ?? TimerEngine.defaultDelaySeconds,
               title: cmd.title
           ) {
            lastAckedSeq = cmd.seq
            updateActivityAssertion(highPriority: true)
            windowController?.hide(resetConfirmedHistory: true)
            publishStatus(state: "scheduled", snapshot: snap, force: true)
            return true
        }
        return false
    }

    private func handleUserCancel() {
        let canceledSnap = engine.cancel()
        windowController?.hide(resetConfirmedHistory: false)
        publishStatus(state: "canceled", snapshot: canceledSnap, force: true)
        if applyNewCommandIfPresent() {
            return
        }
        if options.listen {
            updateActivityAssertion(highPriority: false)
            return
        }
        finishAndExit(expectedGeneration: canceledSnap.generation)
    }

    private func cancelImmediatelyAndExit() {
        let canceledSnap = engine.cancel()
        windowController?.hide(resetConfirmedHistory: false)
        publishStatus(state: "canceled", snapshot: canceledSnap, force: true)
        finishAndExit(expectedGeneration: canceledSnap.generation, forceExit: true)
    }

    private func currentVisibilityInfo() -> HUDVisibilityInfo {
        if options.headless {
            return HUDVisibilityInfo.headless(listenMode: options.listen)
        }
        if let wc = windowController {
            return wc.currentVisibilityInfo()
        }
        return HUDVisibilityInfo.windowServerUnavailable(
            launchMode: launchMode,
            listenMode: options.listen,
            screenCount: 0,
            reason: "window_controller_uninitialized"
        )
    }

    private func publishStatus(state: String, snapshot: TimerSnapshot, force: Bool) {
        let now = Date().timeIntervalSince1970
        let stateChanged = (state != lastPublishedState)
        if !force && !stateChanged && snapshot.displaySeconds == lastPublishedDisplaySeconds && (now - lastStatusPublishTime) < 0.2 {
            return
        }
        lastStatusPublishTime = now
        lastPublishedDisplaySeconds = snapshot.displaySeconds
        lastPublishedState = state
        ipc.writeStatus(
            state: state,
            ackSeq: lastAckedSeq,
            snapshot: snapshot,
            visibility: currentVisibilityInfo()
        )
    }

    private func finishAndExit(expectedGeneration: UInt64, forceExit: Bool = false) {
        // Never allow a stale cancel/finish path to terminate a newer timer generation.
        guard !isShuttingDown else { return }
        if !forceExit && engine.generation != expectedGeneration {
            return
        }
        isShuttingDown = true
        cleanup()
        if !options.headless {
            NSApplication.shared.terminate(nil)
        }
    }

    private func cleanup() {
        tickTimer?.invalidate()
        tickTimer = nil
        windowController?.hide(resetConfirmedHistory: false)
        if let observer = wakeObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(observer)
            wakeObserver = nil
        }
        if let observer = spaceObserver {
            NSWorkspace.shared.notificationCenter.removeObserver(observer)
            spaceObserver = nil
        }
        if let observer = screenObserver {
            NotificationCenter.default.removeObserver(observer)
            screenObserver = nil
        }
        if let source = runtimeDirSource {
            source.cancel()
            runtimeDirSource = nil
            runtimeDirFD = -1
        } else if runtimeDirFD >= 0 {
            close(runtimeDirFD)
            runtimeDirFD = -1
        }
        if let token = activityToken {
            ProcessInfo.processInfo.endActivity(token)
            activityToken = nil
        }
        sigTermSource?.cancel()
        sigTermSource = nil
        sigIntSource?.cancel()
        sigIntSource = nil
        ipc.releaseLock()
    }
}

private func printUsage() {
    let usage = """
    Usage: quiz-timer (--duration <1..10800> [--delay <1..60>] | --from-command-file | --listen) [--title <text>] [--runtime-dir <dir>] [--headless]
    """
    fputs(usage + "\n", stderr)
}

let exitCode: Int32 = MainActor.assumeIsolated {
    do {
        let options = try CLIOptions.parse(CommandLine.arguments)
        if options.showHelp {
            printUsage()
            return 0
        }
        let runner = QuizTimerRunner(options: options)
        return runner.run()
    } catch {
        fputs("Error: \(error)\n", stderr)
        printUsage()
        return 2
    }
}

exit(exitCode)
