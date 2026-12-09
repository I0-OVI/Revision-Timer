import Foundation

private final class FakeClock: MonotonicClock, @unchecked Sendable {
    private var current: TimeInterval

    init(_ start: TimeInterval = 1000.0) {
        self.current = start
    }

    func now() -> TimeInterval {
        return current
    }

    func advance(by delta: TimeInterval) {
        current += delta
    }
}

private var failures = 0

private func check(_ condition: @autoclosure () -> Bool, _ message: String, file: String = #file, line: Int = #line) {
    if !condition() {
        failures += 1
        fputs("FAIL [\(file):\(line)]: \(message)\n", stderr)
    }
}

private func runAllTests() {
    // 1. Formatter tests
    check(CountdownFormatter.format(seconds: 0) == "00:00", "0s -> 00:00")
    check(CountdownFormatter.format(seconds: -5) == "00:00", "negative clamped -> 00:00")
    check(CountdownFormatter.format(seconds: 5) == "00:05", "5s -> 00:05")
    check(CountdownFormatter.format(seconds: 59) == "00:59", "59s -> 00:59")
    check(CountdownFormatter.format(seconds: 60) == "01:00", "60s -> 01:00")
    check(CountdownFormatter.format(seconds: 1200) == "20:00", "1200s -> 20:00")
    check(CountdownFormatter.format(seconds: 3600) == "60:00", "3600s -> 60:00")
    check(CountdownFormatter.format(seconds: 10800) == "180:00", "10800s -> 180:00")

    // 2. Duration bounds
    let clock = FakeClock(500.0)
    let engine = TimerEngine(clock: clock)
    check(engine.start(durationSeconds: 0) == nil, "reject 0s")
    check(engine.start(durationSeconds: -10) == nil, "reject negative")
    check(engine.start(durationSeconds: 10801) == nil, "reject > 10800s")
    check(engine.start(durationSeconds: 1) != nil, "accept 1s")
    check(engine.start(durationSeconds: 10800) != nil, "accept 10800s")

    // 3. Deadline math & zero tick drift across irregular intervals
    let s0 = engine.start(durationSeconds: 1200, title: "20-min Mock")
    check(s0 != nil, "start 1200s succeeds")
    check(s0?.formattedTime == "20:00", "initial formatted 20:00")
    check(abs((s0?.progress ?? 0) - 1.0) < 0.0001, "initial progress 1.0")
    check(s0?.title == "20-min Mock", "custom title preserved")

    clock.advance(by: 0.37)
    let s1 = engine.evaluate()
    check(s1.isActive && !s1.isFinished, "active after 0.37s")
    check(abs(s1.remainingSeconds - 1199.63) < 0.001, "exact remaining after 0.37s")
    check(s1.displaySeconds == 1200 && s1.formattedTime == "20:00", "ceil display still 20:00")

    clock.advance(by: 1.81) // total elapsed = 2.18s -> remaining = 1197.82s
    let s2 = engine.evaluate()
    check(abs(s2.remainingSeconds - 1197.82) < 0.001, "no tick drift after irregular intervals")
    check(s2.displaySeconds == 1198 && s2.formattedTime == "19:58", "formatted 19:58")

    // 4. Sleep/wake recovery: simulate 10 minutes (600s) of macOS sleep
    clock.advance(by: 600.0) // total elapsed = 602.18s -> remaining = 597.82s
    let sWake = engine.evaluate()
    check(sWake.isActive && !sWake.isFinished, "still active after 600s sleep")
    check(abs(sWake.remainingSeconds - 597.82) < 0.001, "accurate remaining after sleep")
    check(abs(sWake.progress - (597.82 / 1200.0)) < 0.001, "accurate progress after sleep")
    check(sWake.formattedTime == "09:58", "formatted 09:58 after sleep")

    // 5. Replace policy while active
    let genBeforeReplace = sWake.generation
    let sReplaced = engine.start(durationSeconds: 300, title: "New Practice")
    check(sReplaced != nil, "replace succeeds")
    check(sReplaced!.generation == genBeforeReplace + 1, "generation increments on replace")
    check(sReplaced!.formattedTime == "05:00", "replaced duration 05:00")
    check(abs(sReplaced!.progress - 1.0) < 0.0001, "replaced progress 1.0")
    check(sReplaced!.title == "New Practice", "replaced title")

    // 6. Sleep past deadline -> auto finish & stop
    clock.advance(by: 450.0)
    let sDone = engine.evaluate()
    check(!sDone.isActive && sDone.isFinished, "finished when waking past deadline")
    check(sDone.remainingSeconds == 0.0 && sDone.displaySeconds == 0, "remaining 0 on finish")
    check(sDone.formattedTime == "00:00" && sDone.progress == 0.0, "00:00 and 0 progress on finish")

    // Subsequent evaluate after finishing stays inactive and does not re-trigger isFinished
    let sAfter = engine.evaluate()
    check(!sAfter.isActive && !sAfter.isFinished, "stays inactive after finish")

    // 7. Cancel
    _ = engine.start(durationSeconds: 60, title: "   \n  ")
    let sDefaultTitle = engine.evaluate()
    check(sDefaultTitle.title == TimerEngine.defaultTitle, "blank title falls back to default")
    let sCanceled = engine.cancel()
    check(!sCanceled.isActive && !sCanceled.isFinished, "cancel clears active state")

    // 8. Title sanitization
    check(TimerEngine.sanitizeTitle("Line1\nLine2\r\n") == "Line1 Line2", "newlines flattened")
    let longTitle = String(repeating: "测", count: 60)
    check(TimerEngine.sanitizeTitle(longTitle).count == 40, "long title truncated to 40 chars")

    // 9. Scheduled delayed-start state machine (`scheduled` -> `active`, default 10s + explicit 5s/10s, replacements, cancel)
    check(TimerEngine.defaultDelaySeconds == 10, "default schedule delay is 10s")
    let schedClock = FakeClock(2000.0)
    let schedEngine = TimerEngine(clock: schedClock)
    check(schedEngine.schedule(durationSeconds: 30, delaySeconds: 0) == nil, "reject delay 0s")
    check(schedEngine.schedule(durationSeconds: 30, delaySeconds: 61) == nil, "reject delay > 60s")
    check(schedEngine.schedule(durationSeconds: 0, delaySeconds: 5) == nil, "reject duration 0s in schedule")

    let schDefault = schedEngine.schedule(durationSeconds: 60, title: "Default 10s Schedule")
    check(schDefault != nil && schDefault!.isScheduled && abs(schDefault!.delayRemainingSeconds - 10.0) < 0.001, "default schedule delay is 10.0s")

    let sch0 = schedEngine.schedule(durationSeconds: 60, delaySeconds: 5, title: "Explicit 5s Schedule")
    check(sch0 != nil, "schedule 60s with 5s delay succeeds")
    check(sch0!.isScheduled && !sch0!.isActive && !sch0!.isFinished, "initial state is scheduled and inactive")
    check(abs(sch0!.delayRemainingSeconds - 5.0) < 0.001, "initial delayRemaining is 5.0")
    check(abs(sch0!.remainingSeconds - 60.0) < 0.001, "full duration preserved while scheduled")

    // At +4.5s: still scheduled, countdown has NOT started
    schedClock.advance(by: 4.5)
    let schMid = schedEngine.evaluate()
    check(schMid.isScheduled && !schMid.isActive, "still scheduled at 4.5s")
    check(abs(schMid.delayRemainingSeconds - 0.5) < 0.001, "0.5s delay remaining")
    check(abs(schMid.remainingSeconds - 60.0) < 0.001, "countdown still untouched at 60.0s")

    // At +5.0s: transitions scheduled -> active with FULL 60s original duration
    schedClock.advance(by: 0.5)
    let schStarted = schedEngine.evaluate()
    check(!schStarted.isScheduled && schStarted.isActive && !schStarted.isFinished, "active at 5.0s")
    check(abs(schStarted.remainingSeconds - 60.0) < 0.001, "starts from full 60s duration")
    check(schStarted.formattedTime == "01:00", "formatted 01:00 on start")

    // Countdown ticks down normally after starting
    schedClock.advance(by: 10.0)
    let schTick = schedEngine.evaluate()
    check(schTick.isActive && abs(schTick.remainingSeconds - 50.0) < 0.001, "50s left after 10s running")

    // active -> scheduled replaces running timer with a new 10s delayed schedule
    let genBeforeActToSch = schTick.generation
    let actToSch = schedEngine.schedule(durationSeconds: 120, delaySeconds: 10, title: "Replaced Schedule")
    check(actToSch != nil && actToSch!.isScheduled && !actToSch!.isActive, "active -> scheduled transitions cleanly")
    check(actToSch!.generation == genBeforeActToSch + 1, "generation increments on active -> scheduled")
    check(abs(actToSch!.delayRemainingSeconds - 10.0) < 0.001, "10s delay option honored")

    // scheduled -> scheduled replaces pending schedule
    let schToSch = schedEngine.schedule(durationSeconds: 45, delaySeconds: 5, title: "Second Schedule")
    check(schToSch != nil && schToSch!.isScheduled && abs(schToSch!.remainingSeconds - 45.0) < 0.001, "scheduled -> scheduled replaces")

    // cancel cancels pending schedule cleanly
    let schCanceled = schedEngine.cancel()
    check(!schCanceled.isScheduled && !schCanceled.isActive && !schCanceled.isFinished, "cancel clears scheduled state")

    // 10. Real ContinuousClock monotonicity check
    let realClock = ContinuousClock()
    let t1 = realClock.now()
    let t2 = realClock.now()
    check(t1 > 0 && t2 >= t1, "ContinuousClock is positive and monotonic")

    // 11. ScreenSelection multi-monitor pointer selection & top-right clamping
    let primary = HUDRect(x: 0, y: 0, width: 1728, height: 1117)
    let secondaryRight = HUDRect(x: 1728, y: 0, width: 2560, height: 1440)
    let secondaryLeft = HUDRect(x: -1920, y: 0, width: 1920, height: 1080)
    let multi = [primary, secondaryRight, secondaryLeft]

    check(ScreenSelection.selectIndex(mouse: HUDPoint(x: 400, y: 500), screenFrames: multi, fallbackIndex: 1) == 0, "mouse on primary picks index 0")
    check(ScreenSelection.selectIndex(mouse: HUDPoint(x: 2100, y: 800), screenFrames: multi, fallbackIndex: 0) == 1, "mouse on right secondary picks index 1")
    check(ScreenSelection.selectIndex(mouse: HUDPoint(x: -500, y: 300), screenFrames: multi, fallbackIndex: 0) == 2, "mouse on left secondary picks index 2")
    check(ScreenSelection.selectIndex(mouse: HUDPoint(x: 1728 + 2560, y: 1440), screenFrames: multi, fallbackIndex: 0) == 1, "mouse at exact max edge still matches secondary")
    check(ScreenSelection.selectIndex(mouse: HUDPoint(x: 99999, y: 99999), screenFrames: multi, fallbackIndex: 2) == 2, "mouse outside all screens uses fallbackIndex")
    check(ScreenSelection.selectIndex(mouse: HUDPoint(x: 99999, y: 99999), screenFrames: multi, fallbackIndex: nil) == 0, "mouse outside all screens with nil fallback uses 0")
    check(ScreenSelection.selectIndex(mouse: HUDPoint(x: 0, y: 0), screenFrames: [], fallbackIndex: 0) == nil, "empty screens returns nil")

    let placed = ScreenSelection.topRightFrame(windowWidth: 320, windowHeight: 152, visibleFrame: HUDRect(x: 1728, y: 40, width: 2560, height: 1370), margin: 20)
    check(abs(placed.x - (1728 + 2560 - 320 - 20)) < 0.001, "topRight x on secondary")
    check(abs(placed.y - (40 + 1370 - 152 - 20)) < 0.001, "topRight y on secondary")

    let tinyPlaced = ScreenSelection.topRightFrame(windowWidth: 320, windowHeight: 152, visibleFrame: HUDRect(x: 10, y: 20, width: 300, height: 140), margin: 20)
    check(abs(tinyPlaced.x - 10.0) < 0.001 && abs(tinyPlaced.y - 20.0) < 0.001, "topRight clamps onto small screen")

    check(ScreenSelection.isFrameVisibleOnAnyScreen(frame: placed, visibleFrames: [primary, secondaryRight]), "placed frame is visible")
    check(!ScreenSelection.isFrameVisibleOnAnyScreen(frame: placed, visibleFrames: [primary]), "disconnected monitor frame detected as off-screen")

    // 12. HUDVisibilityEvaluator: separation of logical running vs confirmed WindowServer visibility
    let evalHeadless = HUDVisibilityEvaluator.evaluate(
        isHeadless: true, windowServerAvailable: false, expectedVisible: true,
        appkitVisible: false, appkitOnActiveSpace: false, cgQuerySucceeded: false, cgOnScreen: false,
        windowNumber: 0, withinCommitGrace: false, retriesExhausted: true
    )
    check(!evalHeadless.hudVisible && evalHeadless.visibilityState == "headless" && evalHeadless.error == nil, "headless state")

    let evalNoWS = HUDVisibilityEvaluator.evaluate(
        isHeadless: false, windowServerAvailable: false, expectedVisible: true,
        appkitVisible: true, appkitOnActiveSpace: false, cgQuerySucceeded: false, cgOnScreen: false,
        windowNumber: 0, withinCommitGrace: true, retriesExhausted: false
    )
    check(!evalNoWS.hudVisible && evalNoWS.visibilityState == "window_server_unavailable" && evalNoWS.error == "window_server_unavailable", "no WindowServer fails explicitly even during grace")

    let evalHidden = HUDVisibilityEvaluator.evaluate(
        isHeadless: false, windowServerAvailable: true, expectedVisible: false,
        appkitVisible: false, appkitOnActiveSpace: false, cgQuerySucceeded: true, cgOnScreen: false,
        windowNumber: 42, withinCommitGrace: false, retriesExhausted: true
    )
    check(!evalHidden.hudVisible && evalHidden.visibilityState == "hidden", "scheduled/hidden state")

    let evalPending = HUDVisibilityEvaluator.evaluate(
        isHeadless: false, windowServerAvailable: true, expectedVisible: true,
        appkitVisible: true, appkitOnActiveSpace: true, cgQuerySucceeded: true, cgOnScreen: false,
        windowNumber: 42, withinCommitGrace: true, retriesExhausted: false
    )
    check(!evalPending.hudVisible && evalPending.visibilityState == "pending" && evalPending.error == nil, "async WindowServer commit grace -> pending")

    let evalVisible = HUDVisibilityEvaluator.evaluate(
        isHeadless: false, windowServerAvailable: true, expectedVisible: true,
        appkitVisible: true, appkitOnActiveSpace: true, cgQuerySucceeded: true, cgOnScreen: true,
        windowNumber: 42, withinCommitGrace: false, retriesExhausted: false
    )
    check(evalVisible.hudVisible && evalVisible.visibilityState == "visible" && evalVisible.error == nil, "confirmed visible requires AppKit + CG on-screen + windowNumber > 0")

    let evalNotOnSpace = HUDVisibilityEvaluator.evaluate(
        isHeadless: false, windowServerAvailable: true, expectedVisible: true,
        appkitVisible: true, appkitOnActiveSpace: false, cgQuerySucceeded: true, cgOnScreen: false,
        windowNumber: 42, withinCommitGrace: false, retriesExhausted: true
    )
    check(!evalNotOnSpace.hudVisible && evalNotOnSpace.visibilityState == "not_visible" && evalNotOnSpace.error == "appkit_not_on_active_space", "exhausted retries off active space")

    let evalCGOff = HUDVisibilityEvaluator.evaluate(
        isHeadless: false, windowServerAvailable: true, expectedVisible: true,
        appkitVisible: true, appkitOnActiveSpace: true, cgQuerySucceeded: true, cgOnScreen: false,
        windowNumber: 42, withinCommitGrace: false, retriesExhausted: true
    )
    check(!evalCGOff.hudVisible && evalCGOff.visibilityState == "not_visible" && evalCGOff.error == "cg_window_not_on_screen", "exhausted retries CG not on screen")

    let evalWinZero = HUDVisibilityEvaluator.evaluate(
        isHeadless: false, windowServerAvailable: true, expectedVisible: true,
        appkitVisible: true, appkitOnActiveSpace: false, cgQuerySucceeded: true, cgOnScreen: false,
        windowNumber: 0, withinCommitGrace: false, retriesExhausted: true
    )
    check(!evalWinZero.hudVisible && evalWinZero.visibilityState == "not_visible" && evalWinZero.error == "window_number_zero", "windowNumber == 0 diagnostic")
}

@main
struct SwiftCoreTestsRunner {
    static func main() {
        runAllTests()

        if failures > 0 {
            fputs("SwiftCoreTests FAILED (\(failures) failure(s))\n", stderr)
            exit(1)
        }
        print("SwiftCoreTests PASSED")
    }
}
