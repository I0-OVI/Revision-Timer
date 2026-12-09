import Foundation
import Darwin

/// Monotonic time source abstraction for deterministic testing and sleep-safe timing.
public protocol MonotonicClock: Sendable {
    func now() -> TimeInterval
}

/// System clock backed by `mach_continuous_time()`, which is monotonic (immune to
/// NTP/manual wall-clock jumps) and continues advancing while macOS is asleep.
public struct ContinuousClock: MonotonicClock {
    private let numer: UInt64
    private let denom: UInt64

    public init() {
        var info = mach_timebase_info_data_t()
        let status = mach_timebase_info(&info)
        if status == KERN_SUCCESS && info.denom != 0 {
            self.numer = UInt64(info.numer)
            self.denom = UInt64(info.denom)
        } else {
            self.numer = 1
            self.denom = 1
        }
    }

    public func now() -> TimeInterval {
        let ticks = mach_continuous_time()
        // Use Double arithmetic to avoid UInt64 overflow on long uptimes.
        let nanos = (Double(ticks) * Double(numer)) / Double(denom)
        return nanos / 1_000_000_000.0
    }
}

public enum CountdownFormatter {
    /// Formats a non-negative integer number of seconds as `mm:ss` (e.g. `20:00`, `00:05`, `90:00`).
    public static func format(seconds: Int) -> String {
        let clamped = max(0, seconds)
        let minutes = clamped / 60
        let secs = clamped % 60
        return String(format: "%02d:%02d", minutes, secs)
    }
}

public struct TimerSnapshot: Equatable, Sendable {
    public let isActive: Bool
    public let isScheduled: Bool
    public let isFinished: Bool
    public let title: String
    public let totalDuration: TimeInterval
    public let remainingSeconds: TimeInterval
    public let delayRemainingSeconds: TimeInterval
    public let displaySeconds: Int
    public let formattedTime: String
    public let progress: Double
    public let generation: UInt64
}

/// Deadline-driven single-timer state machine supporting immediate (`running`) and
/// delayed-start (`scheduled`) countdowns.
///
/// Policy:
/// - Single timer instance at a time.
/// - `active -> active`, `active -> scheduled`, `scheduled -> scheduled`, `scheduled -> active`:
///   the latest valid request always replaces the previous one (`replace` policy).
/// - During `scheduled`, the countdown has NOT started yet (`isActive == false`, window hidden).
///   Once `clock.now() >= scheduledStartAt`, the countdown begins with the FULL original duration.
/// - Remaining time is always derived from `deadline - clock.now()`, avoiding tick drift and
///   remaining accurate across system sleep/wake transitions.
public final class TimerEngine {
    public static let minDurationSeconds = 1
    public static let maxDurationSeconds = 10_800
    public static let minDelaySeconds = 1
    public static let maxDelaySeconds = 60
    public static let defaultDelaySeconds = 10
    public static let defaultTitle = "Timed Practice"

    private let clock: MonotonicClock
    private(set) var isActive: Bool = false
    private(set) var isScheduled: Bool = false
    private(set) var title: String = TimerEngine.defaultTitle
    private(set) var totalDuration: TimeInterval = 0
    private(set) var deadline: TimeInterval = 0
    private(set) var scheduledStartAt: TimeInterval = 0
    private(set) var scheduledDuration: TimeInterval = 0
    private(set) var generation: UInt64 = 0

    public init(clock: MonotonicClock = ContinuousClock()) {
        self.clock = clock
    }

    /// Starts or replaces the active/scheduled countdown immediately with a bounded duration.
    @discardableResult
    public func start(durationSeconds: Int, title: String? = nil) -> TimerSnapshot? {
        guard durationSeconds >= Self.minDurationSeconds,
              durationSeconds <= Self.maxDurationSeconds else {
            return nil
        }
        let cleanTitle = Self.sanitizeTitle(title)
        let now = clock.now()
        self.totalDuration = TimeInterval(durationSeconds)
        self.deadline = now + self.totalDuration
        self.title = cleanTitle
        self.isScheduled = false
        self.scheduledStartAt = 0
        self.scheduledDuration = 0
        self.isActive = true
        self.generation &+= 1
        return makeSnapshot(now: now)
    }

    /// Schedules a deferred full-duration countdown after `delaySeconds` (1..60s).
    /// Replaces any currently active or previously scheduled countdown cleanly.
    @discardableResult
    public func schedule(
        durationSeconds: Int,
        delaySeconds: Int = TimerEngine.defaultDelaySeconds,
        title: String? = nil
    ) -> TimerSnapshot? {
        guard durationSeconds >= Self.minDurationSeconds,
              durationSeconds <= Self.maxDurationSeconds,
              delaySeconds >= Self.minDelaySeconds,
              delaySeconds <= Self.maxDelaySeconds else {
            return nil
        }
        let cleanTitle = Self.sanitizeTitle(title)
        let now = clock.now()
        self.title = cleanTitle
        self.isActive = false
        self.deadline = 0
        self.totalDuration = TimeInterval(durationSeconds)
        self.scheduledDuration = TimeInterval(durationSeconds)
        self.scheduledStartAt = now + TimeInterval(delaySeconds)
        self.isScheduled = true
        self.generation &+= 1
        return makeSnapshot(now: now)
    }

    /// Cancels any active or scheduled countdown immediately.
    @discardableResult
    public func cancel() -> TimerSnapshot {
        self.isActive = false
        self.isScheduled = false
        self.totalDuration = 0
        self.deadline = 0
        self.scheduledStartAt = 0
        self.scheduledDuration = 0
        self.generation &+= 1
        return TimerSnapshot(
            isActive: false,
            isScheduled: false,
            isFinished: false,
            title: title,
            totalDuration: 0,
            remainingSeconds: 0,
            delayRemainingSeconds: 0,
            displaySeconds: 0,
            formattedTime: CountdownFormatter.format(seconds: 0),
            progress: 0.0,
            generation: generation
        )
    }

    /// Evaluates current state against the clock:
    /// - If `scheduled` and `now >= scheduledStartAt`, transitions to `active` starting the FULL
    ///   original duration from `now`.
    /// - If `active` and `now >= deadline`, transitions to inactive with `isFinished == true`.
    public func evaluate() -> TimerSnapshot {
        let now = clock.now()
        if isScheduled && now >= scheduledStartAt {
            self.isScheduled = false
            self.isActive = true
            self.totalDuration = self.scheduledDuration
            self.deadline = now + self.scheduledDuration
            self.scheduledStartAt = 0
            self.scheduledDuration = 0
        }
        let snapshot = makeSnapshot(now: now)
        if snapshot.isFinished {
            self.isActive = false
        }
        return snapshot
    }

    /// Returns the estimated wall-clock finish date based on current remaining seconds.
    public func estimatedEndDate(referenceWallDate: Date = Date()) -> Date {
        if isScheduled {
            let now = clock.now()
            let delayRem = max(0.0, scheduledStartAt - now)
            return referenceWallDate.addingTimeInterval(delayRem + scheduledDuration)
        }
        let remaining = max(0.0, deadline - clock.now())
        return referenceWallDate.addingTimeInterval(remaining)
    }

    private func makeSnapshot(now: TimeInterval) -> TimerSnapshot {
        if isScheduled {
            let delayRemaining = max(0.0, scheduledStartAt - now)
            let fullSecs = Int(scheduledDuration.rounded(.up))
            return TimerSnapshot(
                isActive: false,
                isScheduled: true,
                isFinished: false,
                title: title,
                totalDuration: scheduledDuration,
                remainingSeconds: scheduledDuration,
                delayRemainingSeconds: delayRemaining,
                displaySeconds: fullSecs,
                formattedTime: CountdownFormatter.format(seconds: fullSecs),
                progress: 1.0,
                generation: generation
            )
        }

        guard isActive else {
            return TimerSnapshot(
                isActive: false,
                isScheduled: false,
                isFinished: false,
                title: title,
                totalDuration: totalDuration,
                remainingSeconds: 0,
                delayRemainingSeconds: 0,
                displaySeconds: 0,
                formattedTime: CountdownFormatter.format(seconds: 0),
                progress: 0.0,
                generation: generation
            )
        }

        let remaining = max(0.0, deadline - now)
        if remaining <= 0.0 {
            return TimerSnapshot(
                isActive: false,
                isScheduled: false,
                isFinished: true,
                title: title,
                totalDuration: totalDuration,
                remainingSeconds: 0,
                delayRemainingSeconds: 0,
                displaySeconds: 0,
                formattedTime: CountdownFormatter.format(seconds: 0),
                progress: 0.0,
                generation: generation
            )
        }

        let progress = totalDuration > 0
            ? max(0.0, min(1.0, remaining / totalDuration))
            : 0.0
        let maxDisplay = Int(totalDuration.rounded(.up))
        let displaySeconds = min(maxDisplay, max(1, Int(ceil(remaining))))

        return TimerSnapshot(
            isActive: true,
            isScheduled: false,
            isFinished: false,
            title: title,
            totalDuration: totalDuration,
            remainingSeconds: remaining,
            delayRemainingSeconds: 0,
            displaySeconds: displaySeconds,
            formattedTime: CountdownFormatter.format(seconds: displaySeconds),
            progress: progress,
            generation: generation
        )
    }

    public static func sanitizeTitle(_ raw: String?) -> String {
        guard let raw else { return defaultTitle }
        let singleLine = raw
            .replacingOccurrences(of: "\r", with: " ")
            .replacingOccurrences(of: "\n", with: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if singleLine.isEmpty {
            return defaultTitle
        }
        if singleLine.count > 40 {
            return String(singleLine.prefix(40))
        }
        return singleLine
    }
}

public struct HUDPoint: Equatable, Sendable {
    public let x: Double
    public let y: Double

    public init(x: Double, y: Double) {
        self.x = x
        self.y = y
    }
}

public struct HUDRect: Equatable, Sendable {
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

    public var minX: Double { x }
    public var minY: Double { y }
    public var maxX: Double { x + width }
    public var maxY: Double { y + height }
    public var area: Double { max(0.0, width) * max(0.0, height) }

    public func contains(_ point: HUDPoint, inclusiveMaxEdge: Bool = false) -> Bool {
        guard width > 0, height > 0 else { return false }
        if inclusiveMaxEdge {
            return point.x >= minX && point.x <= maxX && point.y >= minY && point.y <= maxY
        }
        return point.x >= minX && point.x < maxX && point.y >= minY && point.y < maxY
    }

    public func intersectionArea(with other: HUDRect) -> Double {
        let ix = max(0.0, min(maxX, other.maxX) - max(minX, other.minX))
        let iy = max(0.0, min(maxY, other.maxY) - max(minY, other.minY))
        return ix * iy
    }
}

/// Pure display-selection and HUD frame geometry helpers (testable without WindowServer).
public enum ScreenSelection {
    /// Selects the screen index currently containing the user's pointer, with safe fallbacks
    /// instead of relying solely on `NSScreen.main` (which reflects only the timer process).
    public static func selectIndex(
        mouse: HUDPoint,
        screenFrames: [HUDRect],
        fallbackIndex: Int? = nil
    ) -> Int? {
        guard !screenFrames.isEmpty else { return nil }
        if let exact = screenFrames.firstIndex(where: { $0.contains(mouse, inclusiveMaxEdge: false) }) {
            return exact
        }
        if let edge = screenFrames.firstIndex(where: { $0.contains(mouse, inclusiveMaxEdge: true) }) {
            return edge
        }
        if let fb = fallbackIndex, fb >= 0, fb < screenFrames.count {
            return fb
        }
        return 0
    }

    /// Computes a top-right HUD rect inside `visibleFrame`, clamped so it stays on screen.
    public static func topRightFrame(
        windowWidth: Double,
        windowHeight: Double,
        visibleFrame: HUDRect,
        margin: Double = 20.0
    ) -> HUDRect {
        let rawX = visibleFrame.maxX - windowWidth - margin
        let rawY = visibleFrame.maxY - windowHeight - margin
        let clampedX = max(visibleFrame.minX, min(rawX, visibleFrame.maxX - windowWidth))
        let clampedY = max(visibleFrame.minY, min(rawY, visibleFrame.maxY - windowHeight))
        return HUDRect(x: clampedX, y: clampedY, width: windowWidth, height: windowHeight)
    }

    /// Checks whether enough of `frame` intersects at least one visible screen rect.
    public static func isFrameVisibleOnAnyScreen(
        frame: HUDRect,
        visibleFrames: [HUDRect],
        minOverlapFraction: Double = 0.5
    ) -> Bool {
        let totalArea = frame.area
        guard totalArea > 0, !visibleFrames.isEmpty else { return false }
        let threshold = totalArea * max(0.01, min(1.0, minOverlapFraction))
        return visibleFrames.contains { $0.intersectionArea(with: frame) >= threshold }
    }
}

public struct HUDVisibilityEvaluation: Equatable, Sendable {
    public let hudVisible: Bool
    public let visibilityState: String
    public let error: String?
}

/// Pure evaluator separating logical countdown execution from actual WindowServer visibility.
public enum HUDVisibilityEvaluator {
    public static func evaluate(
        isHeadless: Bool,
        windowServerAvailable: Bool,
        expectedVisible: Bool,
        appkitVisible: Bool,
        appkitOnActiveSpace: Bool,
        cgQuerySucceeded: Bool,
        cgOnScreen: Bool,
        windowNumber: Int,
        withinCommitGrace: Bool,
        retriesExhausted: Bool
    ) -> HUDVisibilityEvaluation {
        if isHeadless {
            return HUDVisibilityEvaluation(hudVisible: false, visibilityState: "headless", error: nil)
        }
        if !windowServerAvailable {
            return HUDVisibilityEvaluation(
                hudVisible: false,
                visibilityState: "window_server_unavailable",
                error: "window_server_unavailable"
            )
        }
        if !expectedVisible {
            return HUDVisibilityEvaluation(hudVisible: false, visibilityState: "hidden", error: nil)
        }
        if windowNumber > 0 && appkitVisible && appkitOnActiveSpace && cgQuerySucceeded && cgOnScreen {
            return HUDVisibilityEvaluation(hudVisible: true, visibilityState: "visible", error: nil)
        }
        if withinCommitGrace || !retriesExhausted {
            return HUDVisibilityEvaluation(hudVisible: false, visibilityState: "pending", error: nil)
        }
        let reason: String
        if windowNumber <= 0 {
            reason = "window_number_zero"
        } else if !cgQuerySucceeded {
            reason = "cg_query_failed"
        } else if !appkitVisible {
            reason = "appkit_not_visible"
        } else if !appkitOnActiveSpace {
            reason = "appkit_not_on_active_space"
        } else {
            reason = "cg_window_not_on_screen"
        }
        return HUDVisibilityEvaluation(
            hudVisible: false,
            visibilityState: "not_visible",
            error: reason
        )
    }
}
