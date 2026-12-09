import Darwin
import Foundation

private struct ObserverCLIOptions {
    enum Mode {
        case checkStatus
        case diagnose
        case once
        case watch
    }

    var mode: Mode = .watch
    var runtimeDir: String = RuntimeDirectory.canonicalPath()
    var hasCustomRuntimeDir: Bool = false
    var fixturePath: String? = nil
    var controlScriptPath: String? = nil
    var headless: Bool = false
    var nowEpochOverride: Double? = nil
    var showHelp: Bool = false

    static func parse(_ args: [String]) throws -> ObserverCLIOptions {
        var opts = ObserverCLIOptions()
        if let envDir = ProcessInfo.processInfo.environment["QUIZ_TIMER_RUNTIME_DIR"],
           !envDir.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            opts.runtimeDir = envDir
            opts.hasCustomRuntimeDir = true
        }
        if ProcessInfo.processInfo.environment["QUIZ_TIMER_HEADLESS"] == "1" {
            opts.headless = true
        }

        var i = 1
        while i < args.count {
            let arg = args[i]
            switch arg {
            case "--check-status":
                opts.mode = .checkStatus
            case "--diagnose":
                opts.mode = .diagnose
            case "--once":
                opts.mode = .once
            case "--watch":
                opts.mode = .watch
            case "--runtime-dir":
                i += 1
                guard i < args.count, !args[i].isEmpty else {
                    throw ObserverCLIError.invalidArgument("Missing value for --runtime-dir")
                }
                opts.runtimeDir = args[i]
                opts.hasCustomRuntimeDir = true
            case "--fixture":
                i += 1
                guard i < args.count, !args[i].isEmpty else {
                    throw ObserverCLIError.invalidArgument("Missing value for --fixture")
                }
                opts.fixturePath = args[i]
            case "--control-script":
                i += 1
                guard i < args.count, !args[i].isEmpty else {
                    throw ObserverCLIError.invalidArgument("Missing value for --control-script")
                }
                opts.controlScriptPath = args[i]
            case "--now-epoch":
                i += 1
                guard i < args.count, let v = Double(args[i]) else {
                    throw ObserverCLIError.invalidArgument("Invalid value for --now-epoch")
                }
                opts.nowEpochOverride = v
            case "--headless":
                opts.headless = true
            case "--help", "-h":
                opts.showHelp = true
            default:
                throw ObserverCLIError.invalidArgument("Unknown argument: \(arg)")
            }
            i += 1
        }

        // Security boundary: synthetic --fixture is strictly restricted to --headless or --diagnose;
        // it must NEVER launch a real non-headless floating HUD window.
        if opts.fixturePath != nil && !opts.headless && opts.mode != .diagnose {
            throw ObserverCLIError.invalidArgument(
                "--fixture is only permitted with --headless or --diagnose and cannot launch a real GUI window"
            )
        }

        // Enforce single per-user canonical runtime directory for real non-headless GUI runs.
        if !opts.headless && opts.mode != .diagnose && opts.mode != .checkStatus {
            let canonical = RuntimeDirectory.canonicalPath()
            if opts.runtimeDir != canonical {
                fputs(
                    "Notice: non-headless observer enforces per-user canonical runtime directory \(canonical) (ignoring custom \(opts.runtimeDir)).\n",
                    stderr
                )
                opts.runtimeDir = canonical
            }
        }

        return opts
    }
}

private enum ObserverCLIError: Error, CustomStringConvertible {
    case invalidArgument(String)
    var description: String {
        switch self {
        case .invalidArgument(let msg): return msg
        }
    }
}

private final class FixtureUIInspector: UIInspector, @unchecked Sendable {
    let platformName = "synthetic-fixture"
    private let fixturePath: String

    init(fixturePath: String) {
        self.fixturePath = fixturePath
    }

    func checkAvailability() -> ObserverAvailability {
        ObserverAvailability(
            ok: true,
            platform: platformName,
            target_bundle_id: GeminiRenderEvaluator.targetBundleIdentifier,
            ax_trusted: true,
            status: "ready_fixture",
            message: "Using synthetic UI fixture file (diagnostic/headless test mode only)."
        )
    }

    func captureForegroundWindow() -> InspectionResult {
        guard let data = try? Data(contentsOf: URL(fileURLWithPath: fixturePath)),
              let snap = try? JSONDecoder().decode(ForegroundWindowSnapshot.self, from: data) else {
            return .unavailable("Failed to decode synthetic fixture JSON.")
        }
        return .snapshot(snap)
    }
}

private struct ObserverReport: Encodable {
    let ok: Bool
    let status: String
    let reason: String?
    let pending_seq: Int?
    let conversation_id: String?
    let duration_seconds: Int?
    let controller_status: String?
}

private func printJSON<T: Encodable>(_ value: T) {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    if let data = try? encoder.encode(value),
       let text = String(data: data, encoding: .utf8) {
        print(text)
        fflush(stdout)
    }
}

private func defaultControlScriptPath() -> String {
    let execURL = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath()
    let projectRoot = execURL.deletingLastPathComponent().deletingLastPathComponent()
    return projectRoot.appendingPathComponent("hooks/timer_control.py").path
}

private func readPendingStart(runtimeDir: String) -> PendingStartRequest? {
    let pendingPath = (runtimeDir as NSString).appendingPathComponent("pending_start.json")
    let fd = open(pendingPath, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
    if fd < 0 {
        return nil
    }
    defer { close(fd) }

    var st = stat()
    if fstat(fd, &st) != 0 || (st.st_mode & S_IFMT) != S_IFREG || st.st_uid != getuid() {
        return nil
    }
    if st.st_size <= 0 || st.st_size > 16_384 {
        return nil
    }

    var data = Data()
    var buf = [UInt8](repeating: 0, count: 1024)
    while data.count < 16_384 {
        let n = read(fd, &buf, buf.count)
        if n > 0 {
            data.append(contentsOf: buf[0..<n])
        } else if n == 0 {
            break
        } else {
            if errno == EINTR { continue }
            return nil
        }
    }
    return try? JSONDecoder().decode(PendingStartRequest.self, from: data)
}

private struct ControlExecResult {
    let ok: Bool
    let status: String
}

private func invokeTimerControl(
    controlScript: String,
    args: [String],
    runtimeDir: String,
    headless: Bool
) -> ControlExecResult {
    let proc = Process()
    proc.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
    var argv = [controlScript] + args + ["--runtime-dir", runtimeDir]
    if headless {
        argv.append("--headless")
    }
    proc.arguments = argv

    let outPipe = Pipe()
    let errPipe = Pipe()
    proc.standardOutput = outPipe
    proc.standardError = errPipe

    do {
        try proc.run()
    } catch {
        return ControlExecResult(ok: false, status: "control_exec_failed")
    }
    proc.waitUntilExit()

    let outData = outPipe.fileHandleForReading.readDataToEndOfFile()
    if let obj = try? JSONSerialization.jsonObject(with: outData) as? [String: Any] {
        let ok = (obj["ok"] as? Bool) ?? false
        let status = (obj["status"] as? String) ?? "unknown"
        return ControlExecResult(ok: ok, status: status)
    }
    return ControlExecResult(ok: proc.terminationStatus == 0, status: "control_no_json")
}

private func evaluateOnce(
    runtimeDir: String,
    inspector: UIInspector,
    controlScript: String,
    headless: Bool,
    diagnoseOnly: Bool,
    nowEpoch: Double,
    triggeredAssistantCounts: inout [String: Int]
) -> ObserverReport {
    guard let pending = readPendingStart(runtimeDir: runtimeDir) else {
        return ObserverReport(
            ok: true,
            status: "no_pending",
            reason: nil,
            pending_seq: nil,
            conversation_id: nil,
            duration_seconds: nil,
            controller_status: nil
        )
    }

    if nowEpoch > pending.expires_at {
        var ctrlStatus: String? = nil
        if !diagnoseOnly {
            let res = invokeTimerControl(
                controlScript: controlScript,
                args: [
                    "--discard-expired-pending",
                    String(pending.pending_seq),
                    "--pending-token",
                    pending.request_token,
                ],
                runtimeDir: runtimeDir,
                headless: headless
            )
            ctrlStatus = res.status
        }
        return ObserverReport(
            ok: true,
            status: "expired",
            reason: "pending_ttl_exceeded",
            pending_seq: pending.pending_seq,
            conversation_id: pending.conversation_id,
            duration_seconds: pending.duration_seconds,
            controller_status: ctrlStatus
        )
    }

    let inspection = inspector.captureForegroundWindow()
    switch inspection {
    case .permissionDenied(let msg):
        return ObserverReport(
            ok: false,
            status: "ax_permission_denied",
            reason: msg,
            pending_seq: pending.pending_seq,
            conversation_id: pending.conversation_id,
            duration_seconds: pending.duration_seconds,
            controller_status: nil
        )
    case .notTargetFrontmost(let bid):
        return ObserverReport(
            ok: true,
            status: "waiting",
            reason: "not_frontmost_gemini:\(bid ?? "none")",
            pending_seq: pending.pending_seq,
            conversation_id: pending.conversation_id,
            duration_seconds: pending.duration_seconds,
            controller_status: nil
        )
    case .unavailable(let msg):
        return ObserverReport(
            ok: true,
            status: "waiting",
            reason: msg,
            pending_seq: pending.pending_seq,
            conversation_id: pending.conversation_id,
            duration_seconds: pending.duration_seconds,
            controller_status: nil
        )
    case .snapshot(let snapshot):
        let prevCount = triggeredAssistantCounts[pending.conversation_id]
        let decision = GeminiRenderEvaluator.evaluate(
            request: pending,
            snapshot: snapshot,
            nowEpoch: nowEpoch,
            previousTriggeredAssistantCount: prevCount
        )
        switch decision {
        case .expired:
            var ctrlStatus: String? = nil
            if !diagnoseOnly {
                let res = invokeTimerControl(
                    controlScript: controlScript,
                    args: [
                        "--discard-expired-pending",
                        String(pending.pending_seq),
                        "--pending-token",
                        pending.request_token,
                    ],
                    runtimeDir: runtimeDir,
                    headless: headless
                )
                ctrlStatus = res.status
            }
            return ObserverReport(
                ok: true,
                status: "expired",
                reason: "pending_ttl_exceeded",
                pending_seq: pending.pending_seq,
                conversation_id: pending.conversation_id,
                duration_seconds: pending.duration_seconds,
                controller_status: ctrlStatus
            )
        case .waiting(let reason):
            return ObserverReport(
                ok: true,
                status: "waiting",
                reason: reason,
                pending_seq: pending.pending_seq,
                conversation_id: pending.conversation_id,
                duration_seconds: pending.duration_seconds,
                controller_status: nil
            )
        case .ready(let convId, let assistantCount):
            if diagnoseOnly {
                return ObserverReport(
                    ok: true,
                    status: "ready_diagnose_only",
                    reason: nil,
                    pending_seq: pending.pending_seq,
                    conversation_id: convId,
                    duration_seconds: pending.duration_seconds,
                    controller_status: nil
                )
            }
            let res = invokeTimerControl(
                controlScript: controlScript,
                args: [
                    "--consume-pending",
                    String(pending.pending_seq),
                    "--pending-token",
                    pending.request_token,
                ],
                runtimeDir: runtimeDir,
                headless: headless
            )
            if res.ok && (res.status == "started" || res.status == "replaced" || res.status == "restarted") {
                triggeredAssistantCounts[convId] = assistantCount
            }
            return ObserverReport(
                ok: res.ok,
                status: res.ok ? "triggered" : "consume_failed",
                reason: nil,
                pending_seq: pending.pending_seq,
                conversation_id: convId,
                duration_seconds: pending.duration_seconds,
                controller_status: res.status
            )
        }
    }
}

private var stopRequested: sig_atomic_t = 0

private func handleStopSignal(_ sig: Int32) {
    stopRequested = 1
}

private func runWatchLoop(
    runtimeDir: String,
    inspector: UIInspector,
    controlScript: String,
    headless: Bool
) -> Int32 {
    let availability = inspector.checkAvailability()
    if !availability.ok {
        printJSON(availability)
        return 1
    }

    do {
        try RuntimeDirectory.ensureSecureDirectory(at: runtimeDir)
    } catch {
        fputs("Error: \(error)\n", stderr)
        return 1
    }

    let lockPath = (runtimeDir as NSString).appendingPathComponent("observer.lock")
    let lockFD = open(lockPath, O_CREAT | O_RDWR | O_NOFOLLOW | O_CLOEXEC, 0o600)
    if lockFD < 0 {
        fputs("Error: failed to open observer.lock\n", stderr)
        return 1
    }
    if flock(lockFD, LOCK_EX | LOCK_NB) != 0 {
        close(lockFD)
        printJSON(
            ObserverReport(
                ok: false,
                status: "already_running",
                reason: "Another quiz-timer-observer holds observer.lock",
                pending_seq: nil,
                conversation_id: nil,
                duration_seconds: nil,
                controller_status: nil
            )
        )
        return 1
    }
    defer {
        flock(lockFD, LOCK_UN)
        close(lockFD)
    }

    signal(SIGTERM, handleStopSignal)
    signal(SIGINT, handleStopSignal)

    printJSON(availability)

    var triggeredAssistantCounts: [String: Int] = [:]
    var lastReportedStatusKey = ""

    while stopRequested == 0 {
        let hasPending = readPendingStart(runtimeDir: runtimeDir) != nil
        if hasPending {
            let report = evaluateOnce(
                runtimeDir: runtimeDir,
                inspector: inspector,
                controlScript: controlScript,
                headless: headless,
                diagnoseOnly: false,
                nowEpoch: Date().timeIntervalSince1970,
                triggeredAssistantCounts: &triggeredAssistantCounts
            )
            let statusKey = "\(report.status)|\(report.reason ?? "")|\(report.pending_seq ?? -1)|\(report.controller_status ?? "")"
            if statusKey != lastReportedStatusKey {
                printJSON(report)
                lastReportedStatusKey = statusKey
            }
            // Low-frequency polling only while a pending request exists (250ms).
            usleep(250_000)
        } else {
            lastReportedStatusKey = ""
            // Idle sleep when no pending request exists (500ms).
            usleep(500_000)
        }
    }

    return 0
}

private func printUsage() {
    let text = """
    Usage: quiz-timer-observer [--check-status | --diagnose | --once | --watch] [--runtime-dir <dir>] [--fixture <json>] [--control-script <path>] [--headless]
    """
    fputs(text + "\n", stderr)
}

@main
struct ObserverMainRunner {
    static func main() {
        do {
            let options = try ObserverCLIOptions.parse(CommandLine.arguments)
            if options.showHelp {
                printUsage()
                exit(0)
            }

            let inspector: UIInspector
            if let fixture = options.fixturePath {
                inspector = FixtureUIInspector(fixturePath: fixture)
            } else {
                inspector = MacOSAXInspector()
            }

            let controlScript = options.controlScriptPath ?? defaultControlScriptPath()

            switch options.mode {
            case .checkStatus:
                let availability = inspector.checkAvailability()
                printJSON(availability)
                exit(availability.ok ? 0 : 1)

            case .diagnose:
                do {
                    try RuntimeDirectory.ensureSecureDirectory(at: options.runtimeDir)
                } catch {
                    fputs("Error: \(error)\n", stderr)
                    exit(1)
                }
                var counts: [String: Int] = [:]
                let nowVal = options.nowEpochOverride ?? Date().timeIntervalSince1970
                let report = evaluateOnce(
                    runtimeDir: options.runtimeDir,
                    inspector: inspector,
                    controlScript: controlScript,
                    headless: options.headless,
                    diagnoseOnly: true,
                    nowEpoch: nowVal,
                    triggeredAssistantCounts: &counts
                )
                printJSON(report)
                exit(report.ok ? 0 : 1)

            case .once:
                do {
                    try RuntimeDirectory.ensureSecureDirectory(at: options.runtimeDir)
                } catch {
                    fputs("Error: \(error)\n", stderr)
                    exit(1)
                }
                var counts: [String: Int] = [:]
                let nowVal = options.nowEpochOverride ?? Date().timeIntervalSince1970
                let report = evaluateOnce(
                    runtimeDir: options.runtimeDir,
                    inspector: inspector,
                    controlScript: controlScript,
                    headless: options.headless,
                    diagnoseOnly: false,
                    nowEpoch: nowVal,
                    triggeredAssistantCounts: &counts
                )
                printJSON(report)
                exit(report.ok ? 0 : 1)

            case .watch:
                exit(
                    runWatchLoop(
                        runtimeDir: options.runtimeDir,
                        inspector: inspector,
                        controlScript: controlScript,
                        headless: options.headless
                    )
                )
            }
        } catch {
            fputs("Error: \(error)\n", stderr)
            printUsage()
            exit(2)
        }
    }
}
