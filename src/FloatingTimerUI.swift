import AppKit
import CoreGraphics
import Darwin
import Foundation

public struct WindowServerSessionInfo: Sendable, Equatable {
    public let available: Bool
    public let onConsole: Bool
    public let loginDone: Bool
    public let screenCount: Int
    public let activationPolicyApplied: Bool
    public let cgWindowListAccessible: Bool
    public let reason: String?
}

/// Checks whether the current process has an active on-console macOS WindowServer session
/// without requesting any Accessibility or Screen Recording permissions.
@MainActor
public enum WindowServerSession {
    public static func probe(activationPolicyApplied: Bool = true) -> WindowServerSessionInfo {
        let sessionDict = CGSessionCopyCurrentDictionary() as? [String: Any]
        let onConsole = (sessionDict?[kCGSessionOnConsoleKey as String] as? NSNumber)?.boolValue ?? false
        let loginDone = (sessionDict?[kCGSessionLoginDoneKey as String] as? NSNumber)?.boolValue ?? false
        let screenCount = NSScreen.screens.count
        let cgListAccessible = CGWindowListCopyWindowInfo(
            [.optionOnScreenOnly, .excludeDesktopElements],
            kCGNullWindowID
        ) != nil

        let reason: String?
        if sessionDict == nil {
            reason = "no_window_server_session"
        } else if !onConsole {
            reason = "session_not_on_console"
        } else if screenCount == 0 {
            reason = "no_screens_available"
        } else if !cgListAccessible {
            reason = "cg_window_list_unavailable"
        } else {
            reason = nil
        }

        return WindowServerSessionInfo(
            available: reason == nil,
            onConsole: onConsole,
            loginDone: loginDone,
            screenCount: screenCount,
            activationPolicyApplied: activationPolicyApplied,
            cgWindowListAccessible: cgListAccessible,
            reason: reason
        )
    }
}

/// Borderless, floating panel that never becomes key/main and never steals focus.
@MainActor
public final class NonActivatingPanel: NSPanel {
    public override var canBecomeKey: Bool { false }
    public override var canBecomeMain: Bool { false }
}

/// Container view that supports immediate clicks even when the app is inactive.
@MainActor
private final class FloatingContainerView: NSVisualEffectView {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool {
        return true
    }

    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        updateBorderColor()
    }

    func updateBorderColor() {
        wantsLayer = true
        guard let layer else { return }
        effectiveAppearance.performAsCurrentDrawingAppearance {
            layer.borderColor = NSColor.separatorColor.withAlphaComponent(0.35).cgColor
        }
    }
}

/// Circular Apple-Timer-style orange progress ring with subtle finish-time indicator.
@MainActor
private final class RingProgressView: NSView {
    var progress: Double = 1.0 {
        didSet {
            if abs(oldValue - progress) > 0.0005 {
                needsDisplay = true
            }
        }
    }

    private let endTimeLabel: NSTextField
    private let endCaptionLabel: NSTextField

    override init(frame frameRect: NSRect) {
        self.endTimeLabel = NSTextField(labelWithString: "--:--")
        self.endCaptionLabel = NSTextField(labelWithString: "Ends")
        super.init(frame: frameRect)
        wantsLayer = true
        setupInnerLabels()
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    private func setupInnerLabels() {
        endTimeLabel.font = NSFont.monospacedDigitSystemFont(ofSize: 13, weight: .medium)
        endTimeLabel.textColor = .secondaryLabelColor
        endTimeLabel.alignment = .center
        endTimeLabel.translatesAutoresizingMaskIntoConstraints = false

        endCaptionLabel.font = NSFont.systemFont(ofSize: 10, weight: .regular)
        endCaptionLabel.textColor = .tertiaryLabelColor
        endCaptionLabel.alignment = .center
        endCaptionLabel.translatesAutoresizingMaskIntoConstraints = false

        addSubview(endTimeLabel)
        addSubview(endCaptionLabel)

        NSLayoutConstraint.activate([
            endTimeLabel.centerXAnchor.constraint(equalTo: centerXAnchor),
            endTimeLabel.centerYAnchor.constraint(equalTo: centerYAnchor, constant: -6),
            endCaptionLabel.centerXAnchor.constraint(equalTo: centerXAnchor),
            endCaptionLabel.topAnchor.constraint(equalTo: endTimeLabel.bottomAnchor, constant: 1)
        ])
    }

    func setEndTimeText(_ text: String) {
        if endTimeLabel.stringValue != text {
            endTimeLabel.stringValue = text
        }
    }

    override func acceptsFirstMouse(for event: NSEvent?) -> Bool {
        return true
    }

    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        needsDisplay = true
    }

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)

        let lineWidth: CGFloat = 7.5
        let inset = lineWidth / 2.0 + 3.0
        let circleRect = bounds.insetBy(dx: inset, dy: inset)
        guard circleRect.width > 4, circleRect.height > 4 else { return }

        let center = NSPoint(x: bounds.midX, y: bounds.midY)
        let radius = min(circleRect.width, circleRect.height) / 2.0

        // Background track
        let trackPath = NSBezierPath(ovalIn: NSRect(
            x: center.x - radius,
            y: center.y - radius,
            width: radius * 2.0,
            height: radius * 2.0
        ))
        trackPath.lineWidth = lineWidth
        NSColor.labelColor.withAlphaComponent(0.12).setStroke()
        trackPath.stroke()

        // Remaining orange progress arc
        let clamped = max(0.0, min(1.0, progress))
        guard clamped > 0.0005 else { return }

        let progressPath: NSBezierPath
        if clamped >= 0.9995 {
            progressPath = NSBezierPath(ovalIn: NSRect(
                x: center.x - radius,
                y: center.y - radius,
                width: radius * 2.0,
                height: radius * 2.0
            ))
        } else {
            progressPath = NSBezierPath()
            let startAngle: CGFloat = 90.0
            let endAngle: CGFloat = 90.0 - CGFloat(clamped * 360.0)
            progressPath.appendArc(
                withCenter: center,
                radius: radius,
                startAngle: startAngle,
                endAngle: endAngle,
                clockwise: true
            )
        }
        progressPath.lineWidth = lineWidth
        progressPath.lineCapStyle = .round
        NSColor.systemOrange.setStroke()
        progressPath.stroke()
    }
}

/// Subtle translucent pill button that reacts to a single click without activating the app.
@MainActor
private final class CancelPillButton: NSButton {
    private var trackingAreaRef: NSTrackingArea?
    private var isHovering: Bool = false

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        isBordered = false
        wantsLayer = true
        title = "Cancel"
        font = NSFont.systemFont(ofSize: 13, weight: .medium)
        contentTintColor = .labelColor
        setButtonType(.momentaryChange)
        layer?.cornerRadius = 14
        layer?.cornerCurve = .continuous
        updateAppearance()
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    override func acceptsFirstMouse(for event: NSEvent?) -> Bool {
        return true
    }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let existing = trackingAreaRef {
            removeTrackingArea(existing)
        }
        let area = NSTrackingArea(
            rect: bounds,
            options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect],
            owner: self,
            userInfo: nil
        )
        addTrackingArea(area)
        trackingAreaRef = area
    }

    override func mouseEntered(with event: NSEvent) {
        isHovering = true
        updateAppearance()
    }

    override func mouseExited(with event: NSEvent) {
        isHovering = false
        updateAppearance()
    }

    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        updateAppearance()
    }

    private func updateAppearance() {
        effectiveAppearance.performAsCurrentDrawingAppearance {
            let alpha: CGFloat = isHovering ? 0.22 : 0.13
            layer?.backgroundColor = NSColor.labelColor.withAlphaComponent(alpha).cgColor
            attributedTitle = NSAttributedString(
                string: title,
                attributes: [
                    .font: NSFont.systemFont(ofSize: 13, weight: .medium),
                    .foregroundColor: NSColor.labelColor
                ]
            )
        }
    }
}

/// Manages the native floating timer window lifecycle and self-only WindowServer visibility checks.
@MainActor
public final class FloatingTimerWindowController {
    public static let windowSize = NSSize(width: 320, height: 152)
    private static let initialPresentBudget = 4          // 1 initial orderFront + up to 3 bounded retries
    private static let retryIntervalSeconds: TimeInterval = 0.18
    private static let commitGraceSeconds: TimeInterval = 0.25
    private static let pendingProbeInterval: TimeInterval = 0.08
    private static let steadyProbeInterval: TimeInterval = 0.35

    private let panel: NonActivatingPanel
    private let containerView: FloatingContainerView
    private let ringView: RingProgressView
    private let titleLabel: NSTextField
    private let countdownLabel: NSTextField
    private let cancelButton: CancelPillButton
    private let onCancel: () -> Void
    private let endTimeFormatter: DateFormatter
    private let launchMode: String
    private let listenMode: Bool

    private var expectedVisible: Bool = false
    private var everConfirmedVisible: Bool = false
    private var presentAttempts: Int = 0
    private var presentAttemptBudget: Int = 0
    private var spaceRepresents: Int = 0
    private var lastPresentTime: TimeInterval = 0
    private var lastProbeTime: TimeInterval = 0
    private var lastAutoPlacedOrigin: NSPoint?
    private var cachedVisibility: HUDVisibilityInfo

    public init(
        launchMode: String = "bare_binary",
        listenMode: Bool = false,
        onCancel: @escaping () -> Void
    ) {
        self.launchMode = launchMode
        self.listenMode = listenMode
        self.onCancel = onCancel
        self.endTimeFormatter = DateFormatter()
        self.endTimeFormatter.dateFormat = "HH:mm"

        let initialRect = Self.topRightFrame(size: Self.windowSize)
        self.lastAutoPlacedOrigin = initialRect.origin

        self.panel = NonActivatingPanel(
            contentRect: initialRect,
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        self.panel.level = .floating
        var behavior: NSWindow.CollectionBehavior = [
            .canJoinAllSpaces,
            .fullScreenAuxiliary,
            .stationary,
            .ignoresCycle,
        ]
        if #available(macOS 13.0, *) {
            behavior.insert(.canJoinAllApplications)
        }
        self.panel.collectionBehavior = behavior
        self.panel.title = "Quiz Timer"
        self.panel.identifier = NSUserInterfaceItemIdentifier("quiz-timer-hud")
        self.panel.setAccessibilityIdentifier("quiz-timer-hud")
        self.panel.setAccessibilityLabel("Quiz Timer floating timer")
        self.panel.setAccessibilityTitle("Quiz Timer")
        self.panel.isOpaque = false
        self.panel.backgroundColor = .clear
        self.panel.hasShadow = true
        self.panel.hidesOnDeactivate = false
        self.panel.becomesKeyOnlyIfNeeded = true
        self.panel.isMovableByWindowBackground = true
        self.panel.isReleasedWhenClosed = false

        self.containerView = FloatingContainerView(frame: NSRect(origin: .zero, size: Self.windowSize))
        self.containerView.material = .hudWindow
        self.containerView.blendingMode = .behindWindow
        self.containerView.state = .active
        self.containerView.wantsLayer = true
        self.containerView.layer?.cornerRadius = 24
        self.containerView.layer?.cornerCurve = .continuous
        self.containerView.layer?.masksToBounds = true
        self.containerView.layer?.borderWidth = 1.0
        self.containerView.setAccessibilityIdentifier("quiz-timer-container")
        self.containerView.updateBorderColor()

        self.ringView = RingProgressView(frame: NSRect(x: 20, y: 26, width: 100, height: 100))
        self.ringView.setAccessibilityIdentifier("quiz-timer-ring")

        self.titleLabel = NSTextField(labelWithString: TimerEngine.defaultTitle)
        self.titleLabel.font = NSFont.systemFont(ofSize: 13, weight: .medium)
        self.titleLabel.textColor = .secondaryLabelColor
        self.titleLabel.lineBreakMode = .byTruncatingTail
        self.titleLabel.maximumNumberOfLines = 1
        self.titleLabel.frame = NSRect(x: 136, y: 112, width: 164, height: 18)
        self.titleLabel.setAccessibilityIdentifier("quiz-timer-title")

        self.countdownLabel = NSTextField(labelWithString: "00:00")
        self.countdownLabel.font = NSFont.monospacedDigitSystemFont(ofSize: 42, weight: .light)
        self.countdownLabel.textColor = .labelColor
        self.countdownLabel.alignment = .left
        self.countdownLabel.frame = NSRect(x: 134, y: 58, width: 168, height: 50)
        self.countdownLabel.setAccessibilityIdentifier("quiz-timer-countdown")

        self.cancelButton = CancelPillButton(frame: NSRect(x: 136, y: 20, width: 84, height: 28))
        self.cancelButton.setAccessibilityIdentifier("quiz-timer-cancel")
        self.cancelButton.setAccessibilityLabel("Cancel timer")

        self.containerView.addSubview(ringView)
        self.containerView.addSubview(titleLabel)
        self.containerView.addSubview(countdownLabel)
        self.containerView.addSubview(cancelButton)

        self.panel.contentView = self.containerView

        let ws = WindowServerSession.probe()
        self.cachedVisibility = HUDVisibilityInfo(
            mode: "gui",
            launch_mode: launchMode,
            listen_mode: listenMode,
            window_server_available: ws.available,
            screen_count: ws.screenCount,
            expected_visible: false,
            visibility_state: ws.available ? "hidden" : "window_server_unavailable",
            hud_visible: false,
            ever_confirmed_visible: false,
            appkit_visible: false,
            appkit_on_active_space: false,
            cg_on_screen: false,
            window_number: self.panel.windowNumber,
            screen_name: Self.targetScreen()?.localizedName,
            window_frame: Self.makeWindowFrame(self.panel.frame),
            present_attempts: 0,
            space_represents: 0,
            error: ws.reason
        )

        self.cancelButton.target = self
        self.cancelButton.action = #selector(handleCancelClicked)
    }

    @objc private func handleCancelClicked() {
        onCancel()
    }

    public func currentVisibilityInfo() -> HUDVisibilityInfo {
        return cachedVisibility
    }

    public func show(
        snapshot: TimerSnapshot,
        endDate: Date,
        now: TimeInterval = Date().timeIntervalSince1970,
        resetVisibilityTracking: Bool = true
    ) {
        if resetVisibilityTracking {
            everConfirmedVisible = false
            presentAttempts = 0
            spaceRepresents = 0
        }

        if !panel.isVisible || !isPanelOnAnyVisibleScreen() {
            let targetFrame = Self.topRightFrame(size: Self.windowSize)
            panel.setFrame(targetFrame, display: false)
            lastAutoPlacedOrigin = targetFrame.origin
        }

        render(snapshot: snapshot, endDate: endDate)
        expectedVisible = true
        presentAttemptBudget = max(presentAttempts + 1, Self.initialPresentBudget)
        presentOnce(now: now)
        _ = probeVisibility(now: now)
    }

    public func render(snapshot: TimerSnapshot, endDate: Date) {
        if titleLabel.stringValue != snapshot.title {
            titleLabel.stringValue = snapshot.title
        }

        let formatted = snapshot.formattedTime
        if countdownLabel.stringValue != formatted {
            let fontSize: CGFloat = formatted.count >= 6 ? 34 : 42
            if countdownLabel.font?.pointSize != fontSize {
                countdownLabel.font = NSFont.monospacedDigitSystemFont(ofSize: fontSize, weight: .light)
            }
            countdownLabel.stringValue = formatted
        }

        ringView.progress = snapshot.progress
        ringView.setEndTimeText(endTimeFormatter.string(from: endDate))
    }

    public func hide(resetConfirmedHistory: Bool = false) {
        expectedVisible = false
        panel.orderOut(nil)
        if resetConfirmedHistory {
            everConfirmedVisible = false
            presentAttempts = 0
            presentAttemptBudget = 0
            spaceRepresents = 0
        }
        let ws = WindowServerSession.probe()
        cachedVisibility = HUDVisibilityInfo(
            mode: "gui",
            launch_mode: launchMode,
            listen_mode: listenMode,
            window_server_available: ws.available,
            screen_count: ws.screenCount,
            expected_visible: false,
            visibility_state: ws.available ? "hidden" : "window_server_unavailable",
            hud_visible: false,
            ever_confirmed_visible: everConfirmedVisible,
            appkit_visible: panel.isVisible,
            appkit_on_active_space: panel.isOnActiveSpace,
            cg_on_screen: false,
            window_number: panel.windowNumber,
            screen_name: (panel.screen ?? Self.targetScreen())?.localizedName,
            window_frame: Self.makeWindowFrame(panel.frame),
            present_attempts: presentAttempts,
            space_represents: spaceRepresents,
            error: ws.reason
        )
    }

    /// Re-presents the same floating panel when active Space, display topology, or wake state changes.
    /// Never steals focus and never resets the countdown.
    @discardableResult
    public func representForEnvironmentChange(
        repositionIfOffscreen: Bool,
        preferMouseScreen: Bool,
        now: TimeInterval = Date().timeIntervalSince1970
    ) -> HUDVisibilityInfo {
        guard expectedVisible else {
            return cachedVisibility
        }

        var shouldReposition = repositionIfOffscreen && !isPanelOnAnyVisibleScreen()
        if !shouldReposition && preferMouseScreen && !wasPanelManuallyMoved() {
            if let activeScreen = Self.targetScreen(),
               let currentScreen = panel.screen,
               activeScreen.frame != currentScreen.frame {
                shouldReposition = true
            }
        }

        if shouldReposition {
            let newFrame = Self.topRightFrame(size: Self.windowSize)
            panel.setFrame(newFrame, display: false)
            lastAutoPlacedOrigin = newFrame.origin
        }

        spaceRepresents += 1
        // Grant a small bounded verification budget (this attempt + up to 1 retry) for Space commit.
        presentAttemptBudget = max(presentAttemptBudget, presentAttempts + 2)
        presentOnce(now: now)
        return probeVisibility(now: now)
    }

    /// Periodic visibility verification during active countdown ticks.
    /// Handles async WindowServer commit and performs only bounded retries.
    public func verifyVisibilityOnTick(now: TimeInterval = Date().timeIntervalSince1970) -> (report: HUDVisibilityInfo, changed: Bool) {
        guard expectedVisible else {
            return (cachedVisibility, false)
        }

        let interval = cachedVisibility.hud_visible ? Self.steadyProbeInterval : Self.pendingProbeInterval
        guard (now - lastProbeTime) >= interval else {
            return (cachedVisibility, false)
        }

        let previous = cachedVisibility
        var report = probeVisibility(now: now)

        if !report.hud_visible &&
            report.window_server_available &&
            presentAttempts < presentAttemptBudget &&
            (now - lastPresentTime) >= Self.retryIntervalSeconds {
            if !isPanelOnAnyVisibleScreen() {
                let targetFrame = Self.topRightFrame(size: Self.windowSize)
                panel.setFrame(targetFrame, display: false)
                lastAutoPlacedOrigin = targetFrame.origin
            }
            presentOnce(now: now)
            report = probeVisibility(now: now)
        }

        let changed =
            report.hud_visible != previous.hud_visible ||
            report.visibility_state != previous.visibility_state ||
            report.window_server_available != previous.window_server_available ||
            report.appkit_visible != previous.appkit_visible ||
            report.appkit_on_active_space != previous.appkit_on_active_space ||
            report.cg_on_screen != previous.cg_on_screen ||
            report.window_number != previous.window_number ||
            report.ever_confirmed_visible != previous.ever_confirmed_visible ||
            report.error != previous.error
        return (report, changed)
    }

    private func presentOnce(now: TimeInterval) {
        panel.orderFrontRegardless()
        presentAttempts += 1
        lastPresentTime = now
    }

    private func probeVisibility(now: TimeInterval) -> HUDVisibilityInfo {
        lastProbeTime = now
        let ws = WindowServerSession.probe()
        let appkitVisible = panel.isVisible
        let appkitOnActiveSpace = panel.isOnActiveSpace
        let winNum = panel.windowNumber
        let cgCheck = Self.querySelfWindowOnScreen(windowNumber: winNum)

        let withinGrace = (now - lastPresentTime) < Self.commitGraceSeconds
        let retriesExhausted = presentAttempts >= presentAttemptBudget

        let evaluation = HUDVisibilityEvaluator.evaluate(
            isHeadless: false,
            windowServerAvailable: ws.available,
            expectedVisible: expectedVisible,
            appkitVisible: appkitVisible,
            appkitOnActiveSpace: appkitOnActiveSpace,
            cgQuerySucceeded: cgCheck.querySucceeded,
            cgOnScreen: cgCheck.isOnScreen,
            windowNumber: winNum,
            withinCommitGrace: withinGrace,
            retriesExhausted: retriesExhausted
        )

        if evaluation.hudVisible {
            everConfirmedVisible = true
        }

        let report = HUDVisibilityInfo(
            mode: "gui",
            launch_mode: launchMode,
            listen_mode: listenMode,
            window_server_available: ws.available,
            screen_count: ws.screenCount,
            expected_visible: expectedVisible,
            visibility_state: evaluation.visibilityState,
            hud_visible: evaluation.hudVisible,
            ever_confirmed_visible: everConfirmedVisible,
            appkit_visible: appkitVisible,
            appkit_on_active_space: appkitOnActiveSpace,
            cg_on_screen: cgCheck.isOnScreen,
            window_number: winNum,
            screen_name: (panel.screen ?? Self.targetScreen())?.localizedName,
            window_frame: Self.makeWindowFrame(panel.frame),
            present_attempts: presentAttempts,
            space_represents: spaceRepresents,
            error: ws.reason ?? evaluation.error
        )
        cachedVisibility = report
        return report
    }

    /// Queries WindowServer on-screen list strictly for THIS process's own `PID + windowNumber`.
    /// Never requests Accessibility/Screen Recording permissions and never reads or persists
    /// metadata for any other process's windows.
    private static func querySelfWindowOnScreen(windowNumber: Int) -> (querySucceeded: Bool, isOnScreen: Bool) {
        guard windowNumber > 0 else {
            return (true, false)
        }
        guard let rawList = CGWindowListCopyWindowInfo(
            [.optionOnScreenOnly, .excludeDesktopElements],
            kCGNullWindowID
        ) as? [[String: Any]] else {
            return (false, false)
        }
        let myPID = getpid()
        for entry in rawList {
            guard let ownerPID = (entry[kCGWindowOwnerPID as String] as? NSNumber)?.int32Value,
                  ownerPID == myPID,
                  let winNum = (entry[kCGWindowNumber as String] as? NSNumber)?.intValue,
                  winNum == windowNumber else {
                continue
            }
            let isOnscreen = (entry[kCGWindowIsOnscreen as String] as? NSNumber)?.boolValue ?? true
            let alpha = (entry[kCGWindowAlpha as String] as? NSNumber)?.doubleValue ?? 1.0
            return (true, isOnscreen && alpha > 0.01)
        }
        return (true, false)
    }

    private func wasPanelManuallyMoved() -> Bool {
        guard let expectedOrigin = lastAutoPlacedOrigin else { return false }
        let actual = panel.frame.origin
        return abs(actual.x - expectedOrigin.x) > 2.0 || abs(actual.y - expectedOrigin.y) > 2.0
    }

    private func isPanelOnAnyVisibleScreen() -> Bool {
        let visibleRects = NSScreen.screens.map { Self.makeHUDRect($0.visibleFrame) }
        return ScreenSelection.isFrameVisibleOnAnyScreen(
            frame: Self.makeHUDRect(panel.frame),
            visibleFrames: visibleRects
        )
    }

    private static func targetScreen() -> NSScreen? {
        let screens = NSScreen.screens
        guard !screens.isEmpty else { return nil }
        let mouse = NSEvent.mouseLocation
        let mousePoint = HUDPoint(x: Double(mouse.x), y: Double(mouse.y))
        let frames = screens.map { makeHUDRect($0.frame) }
        let fallbackIndex = NSScreen.main.flatMap { mainScreen in
            screens.firstIndex(where: { $0.frame == mainScreen.frame })
        }
        if let idx = ScreenSelection.selectIndex(
            mouse: mousePoint,
            screenFrames: frames,
            fallbackIndex: fallbackIndex
        ) {
            return screens[idx]
        }
        return screens.first
    }

    private static func topRightFrame(size: NSSize) -> NSRect {
        let screen = targetScreen()
        let visible = screen?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let rect = ScreenSelection.topRightFrame(
            windowWidth: Double(size.width),
            windowHeight: Double(size.height),
            visibleFrame: makeHUDRect(visible),
            margin: 20.0
        )
        return NSRect(x: rect.x, y: rect.y, width: rect.width, height: rect.height)
    }

    private static func makeHUDRect(_ rect: NSRect) -> HUDRect {
        return HUDRect(
            x: Double(rect.origin.x),
            y: Double(rect.origin.y),
            width: Double(rect.size.width),
            height: Double(rect.size.height)
        )
    }

    private static func makeWindowFrame(_ rect: NSRect) -> HUDWindowFrame {
        return HUDWindowFrame(
            x: Double(rect.origin.x),
            y: Double(rect.origin.y),
            width: Double(rect.size.width),
            height: Double(rect.size.height)
        )
    }
}
