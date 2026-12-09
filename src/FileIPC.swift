import Foundation
import Darwin

public struct IPCCommand: Decodable, Sendable {
    public let seq: UInt64
    public let action: String
    public let duration_seconds: Int?
    public let delay_seconds: Int?
    public let title: String?
}

public struct HUDWindowFrame: Encodable, Sendable, Equatable {
    public let x: Double
    public let y: Double
    public let width: Double
    public let height: Double

    public init(x: Double, y: Double, width: Double, height: Double) {
        self.x = x
        self.y = y
        self.width = width
        self.height = height
    }
}

public struct HUDVisibilityInfo: Encodable, Sendable, Equatable {
    public let mode: String
    public let launch_mode: String
    public let listen_mode: Bool
    public let window_server_available: Bool
    public let screen_count: Int
    public let expected_visible: Bool
    public let visibility_state: String
    public let hud_visible: Bool
    public let ever_confirmed_visible: Bool
    public let appkit_visible: Bool
    public let appkit_on_active_space: Bool
    public let cg_on_screen: Bool
    public let window_number: Int
    public let screen_name: String?
    public let window_frame: HUDWindowFrame?
    public let present_attempts: Int
    public let space_represents: Int
    public let error: String?

    public init(
        mode: String,
        launch_mode: String,
        listen_mode: Bool,
        window_server_available: Bool,
        screen_count: Int,
        expected_visible: Bool,
        visibility_state: String,
        hud_visible: Bool,
        ever_confirmed_visible: Bool,
        appkit_visible: Bool,
        appkit_on_active_space: Bool,
        cg_on_screen: Bool,
        window_number: Int,
        screen_name: String?,
        window_frame: HUDWindowFrame?,
        present_attempts: Int,
        space_represents: Int,
        error: String?
    ) {
        self.mode = mode
        self.launch_mode = launch_mode
        self.listen_mode = listen_mode
        self.window_server_available = window_server_available
        self.screen_count = screen_count
        self.expected_visible = expected_visible
        self.visibility_state = visibility_state
        self.hud_visible = hud_visible
        self.ever_confirmed_visible = ever_confirmed_visible
        self.appkit_visible = appkit_visible
        self.appkit_on_active_space = appkit_on_active_space
        self.cg_on_screen = cg_on_screen
        self.window_number = window_number
        self.screen_name = screen_name
        self.window_frame = window_frame
        self.present_attempts = present_attempts
        self.space_represents = space_represents
        self.error = error
    }

    public static func headless(listenMode: Bool) -> HUDVisibilityInfo {
        return HUDVisibilityInfo(
            mode: "headless",
            launch_mode: "headless",
            listen_mode: listenMode,
            window_server_available: false,
            screen_count: 0,
            expected_visible: false,
            visibility_state: "headless",
            hud_visible: false,
            ever_confirmed_visible: false,
            appkit_visible: false,
            appkit_on_active_space: false,
            cg_on_screen: false,
            window_number: 0,
            screen_name: nil,
            window_frame: nil,
            present_attempts: 0,
            space_represents: 0,
            error: nil
        )
    }

    public static func windowServerUnavailable(
        launchMode: String,
        listenMode: Bool,
        screenCount: Int,
        reason: String
    ) -> HUDVisibilityInfo {
        return HUDVisibilityInfo(
            mode: "gui",
            launch_mode: launchMode,
            listen_mode: listenMode,
            window_server_available: false,
            screen_count: screenCount,
            expected_visible: false,
            visibility_state: "window_server_unavailable",
            hud_visible: false,
            ever_confirmed_visible: false,
            appkit_visible: false,
            appkit_on_active_space: false,
            cg_on_screen: false,
            window_number: 0,
            screen_name: nil,
            window_frame: nil,
            present_attempts: 0,
            space_represents: 0,
            error: reason
        )
    }
}

public struct IPCStatus: Encodable, Sendable {
    public let pid: Int32
    public let state: String
    public let ack_seq: UInt64
    public let generation: UInt64
    public let active: Bool
    public let scheduled: Bool
    public let title: String
    public let total_seconds: Double
    public let remaining_seconds: Double
    public let delay_remaining_seconds: Double
    public let display_seconds: Int
    public let formatted_time: String
    public let updated_at: Double
    public let hud_visible: Bool
    public let visibility_state: String
    public let window_server_available: Bool
    public let launch_mode: String
    public let listen_mode: Bool
    public let error: String?
    public let visibility: HUDVisibilityInfo
}

private struct IPCStatusSeqHeader: Decodable {
    let ack_seq: UInt64?
}

public enum FileIPCError: Error, CustomStringConvertible {
    case alreadyRunning
    case insecureRuntimeDirectory(String)
    case systemError(String, Int32)

    public var description: String {
        switch self {
        case .alreadyRunning:
            return "Another quiz-timer instance is already running."
        case .insecureRuntimeDirectory(let msg):
            return "Insecure runtime directory: \(msg)"
        case .systemError(let op, let code):
            return "\(op) failed (errno=\(code): \(String(cString: strerror(code))))"
        }
    }
}

public enum RuntimeDirectory {
    public static func canonicalPath() -> String {
        return "/tmp/quiz-timer-\(getuid())"
    }

    public static func defaultPath() -> String {
        if let env = ProcessInfo.processInfo.environment["QUIZ_TIMER_RUNTIME_DIR"],
           !env.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return env
        }
        return canonicalPath()
    }

    /// Ensures the runtime directory exists and is strictly safe:
    /// - Must be a regular directory (not a symlink or file).
    /// - Must be owned by the current UID.
    /// - If already existing, MUST have no group/other permission bits (`mode & 0o077 == 0`);
    ///   insecure existing directories are rejected rather than silently modified.
    public static func ensureSecureDirectory(at path: String) throws {
        var st = stat()
        if lstat(path, &st) != 0 {
            if errno != ENOENT {
                throw FileIPCError.systemError("lstat(\(path))", errno)
            }
            if mkdir(path, 0o700) != 0 {
                if errno != EEXIST {
                    throw FileIPCError.systemError("mkdir(\(path))", errno)
                }
            }
            if lstat(path, &st) != 0 {
                throw FileIPCError.systemError("lstat(\(path))", errno)
            }
        }

        let fileType = st.st_mode & S_IFMT
        if fileType != S_IFDIR {
            throw FileIPCError.insecureRuntimeDirectory("\(path) is not a regular directory (symlink or file)")
        }
        if st.st_uid != getuid() {
            throw FileIPCError.insecureRuntimeDirectory("\(path) is not owned by uid \(getuid())")
        }
        if (st.st_mode & 0o077) != 0 {
            let octal = String(st.st_mode & 0o777, radix: 8)
            throw FileIPCError.insecureRuntimeDirectory(
                "\(path) has insecure permissions 0\(octal) (expected 0700)"
            )
        }
    }
}

/// Pure file-based single-instance coordinator using `flock(gui.lock)` and atomic
/// `command.json` / `status.json` files inside a strictly validated `0700` runtime directory.
/// Works reliably inside restricted macOS sandboxes without sockets.
public final class FileIPCChannel {
    public let runtimeDir: String
    public let lockPath: String
    public let commandPath: String
    public let statusPath: String

    private var lockFD: Int32 = -1

    public init(runtimeDir: String) {
        self.runtimeDir = runtimeDir
        self.lockPath = (runtimeDir as NSString).appendingPathComponent("gui.lock")
        self.commandPath = (runtimeDir as NSString).appendingPathComponent("command.json")
        self.statusPath = (runtimeDir as NSString).appendingPathComponent("status.json")
    }

    public func acquireSingleInstanceLock() throws {
        try RuntimeDirectory.ensureSecureDirectory(at: runtimeDir)

        let fd = open(lockPath, O_CREAT | O_RDWR | O_NOFOLLOW | O_CLOEXEC, 0o600)
        if fd < 0 {
            throw FileIPCError.systemError("open(\(lockPath))", errno)
        }
        if flock(fd, LOCK_EX | LOCK_NB) != 0 {
            let err = errno
            close(fd)
            if err == EWOULDBLOCK || err == EAGAIN {
                throw FileIPCError.alreadyRunning
            }
            throw FileIPCError.systemError("flock(\(lockPath))", err)
        }
        self.lockFD = fd
    }

    public func releaseLock() {
        if lockFD >= 0 {
            flock(lockFD, LOCK_UN)
            close(lockFD)
            lockFD = -1
        }
    }

    deinit {
        releaseLock()
    }

    /// Reads the latest command from `command.json` without following symlinks.
    public func readLatestCommand() -> IPCCommand? {
        let fd = open(commandPath, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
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
        return try? JSONDecoder().decode(IPCCommand.self, from: data)
    }

    /// Reads the last acknowledged `ack_seq` from `status.json` without following symlinks.
    public func readStatusAckSeq() -> UInt64 {
        let fd = open(statusPath, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
        if fd < 0 {
            return 0
        }
        defer { close(fd) }

        var st = stat()
        if fstat(fd, &st) != 0 || (st.st_mode & S_IFMT) != S_IFREG || st.st_uid != getuid() {
            return 0
        }
        if st.st_size <= 0 || st.st_size > 16_384 {
            return 0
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
                return 0
            }
        }
        guard let decoded = try? JSONDecoder().decode(IPCStatusSeqHeader.self, from: data) else {
            return 0
        }
        return decoded.ack_seq ?? 0
    }

    /// Atomically publishes current timer status to `status.json` (temp file + fsync + rename).
    public func writeStatus(
        state: String,
        ackSeq: UInt64,
        snapshot: TimerSnapshot,
        visibility: HUDVisibilityInfo,
        error: String? = nil
    ) {
        let payload = IPCStatus(
            pid: getpid(),
            state: state,
            ack_seq: ackSeq,
            generation: snapshot.generation,
            active: snapshot.isActive,
            scheduled: snapshot.isScheduled,
            title: snapshot.title,
            total_seconds: snapshot.totalDuration,
            remaining_seconds: snapshot.remainingSeconds,
            delay_remaining_seconds: snapshot.delayRemainingSeconds,
            display_seconds: snapshot.displaySeconds,
            formatted_time: snapshot.formattedTime,
            updated_at: Date().timeIntervalSince1970,
            hud_visible: visibility.hud_visible,
            visibility_state: visibility.visibility_state,
            window_server_available: visibility.window_server_available,
            launch_mode: visibility.launch_mode,
            listen_mode: visibility.listen_mode,
            error: error ?? visibility.error,
            visibility: visibility
        )
        guard var encoded = try? JSONEncoder().encode(payload) else { return }
        encoded.append(UInt8(ascii: "\n"))

        let tmpPath = "\(statusPath).tmp.\(getpid()).\(mach_continuous_time())"
        let fd = open(tmpPath, O_CREAT | O_WRONLY | O_TRUNC | O_NOFOLLOW | O_CLOEXEC, 0o600)
        if fd < 0 {
            return
        }

        let ok = encoded.withUnsafeBytes { rawBuf -> Bool in
            guard let base = rawBuf.baseAddress else { return false }
            var written = 0
            while written < encoded.count {
                let n = write(fd, base.advanced(by: written), encoded.count - written)
                if n <= 0 {
                    if n < 0 && errno == EINTR { continue }
                    return false
                }
                written += n
            }
            return true
        }

        if ok {
            _ = fsync(fd)
        }
        close(fd)

        if ok {
            if rename(tmpPath, statusPath) != 0 {
                unlink(tmpPath)
            }
        } else {
            unlink(tmpPath)
        }
    }
}
