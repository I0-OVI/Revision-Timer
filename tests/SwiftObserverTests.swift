import Foundation

private var failures = 0

private func check(
    _ condition: @autoclosure () -> Bool,
    _ message: String,
    file: String = #file,
    line: Int = #line
) {
    if !condition() {
        failures += 1
        fputs("FAIL [\(file):\(line)]: \(message)\n", stderr)
    }
}

private func makeBinding(
    userPrompt: String,
    assistantFull: String,
    assistantBody: String,
    stepIndex: Int = 1,
    exactUserTurns: Int = 1
) -> TurnBinding {
    TurnBinding(
        step_index: stepIndex,
        step_created_at: "2026-12-07T23:30:00Z",
        exact_user_turn_count: exactUserTurns,
        last_user_digest: TextNormalizer.sha256Hex(userPrompt),
        reply_full_digest: TextNormalizer.sha256Hex(assistantFull),
        reply_body_digest: TextNormalizer.sha256Hex(assistantBody)
    )
}

private func makeRequest(
    convId: String = "conv-abc-123",
    duration: Int = 20,
    seq: Int = 1,
    token: String = "tok-0001",
    expiresAt: Double = 2000.0,
    binding: TurnBinding
) -> PendingStartRequest {
    PendingStartRequest(
        pending_seq: seq,
        request_token: token,
        conversation_id: convId,
        dedupe_key: "v1:agy_stop:test-\(seq)",
        duration_seconds: duration,
        created_at: 1955.0,
        expires_at: expiresAt,
        turn_binding: binding
    )
}

private let viewportRect = UIRect(x: 0, y: 0, width: 1200, height: 800)
private let visibleBtnRect = UIRect(x: 100, y: 600, width: 32, height: 24)
private let offscreenBtnRect = UIRect(x: 100, y: 1200, width: 32, height: 24)

private func makeUserBlock(_ text: String, headingViaChild: Bool = false) -> UIElementNode {
    let heading: UIElementNode = headingViaChild
        ? UIElementNode(role: "AXHeading", children: [UIElementNode(role: "AXStaticText", value: "You said")])
        : UIElementNode(role: "AXHeading", title: "You said")
    return UIElementNode(
        role: "AXGroup",
        children: [
            heading,
            UIElementNode(role: "AXStaticText", value: text),
            UIElementNode(role: "AXButton", title: "Copy", frame: visibleBtnRect),
        ]
    )
}

private func makeAssistantBlock(
    lines: [String],
    relativeTimeText: String? = nil,
    includeCopy: Bool = true,
    includeGood: Bool = true,
    includeBad: Bool = true,
    feedbackRole: String = "AXCheckBox",
    feedbackSubrole: String? = "AXToggle",
    buttonFrame: UIRect? = visibleBtnRect,
    includeToolCopyCommand: Bool = false,
    headingViaChild: Bool = false
) -> UIElementNode {
    let heading: UIElementNode = headingViaChild
        ? UIElementNode(role: "AXHeading", children: [UIElementNode(role: "AXStaticText", value: "Agent said")])
        : UIElementNode(role: "AXHeading", title: "Agent said")
    var kids: [UIElementNode] = [heading]
    if includeToolCopyCommand {
        kids.append(UIElementNode(role: "AXButton", title: "Copy command", frame: buttonFrame))
    }
    for line in lines {
        kids.append(UIElementNode(role: "AXStaticText", value: line))
    }
    if let rel = relativeTimeText {
        kids.append(UIElementNode(role: "AXStaticText", value: rel))
    }
    if includeCopy {
        kids.append(UIElementNode(role: "AXButton", title: "Copy", frame: buttonFrame))
    }
    if includeGood {
        kids.append(
            UIElementNode(
                role: feedbackRole,
                subrole: feedbackSubrole,
                title: "Good response",
                frame: buttonFrame
            )
        )
    }
    if includeBad {
        kids.append(
            UIElementNode(
                role: feedbackRole,
                subrole: feedbackSubrole,
                title: "Bad response",
                frame: buttonFrame
            )
        )
    }
    return UIElementNode(role: "AXGroup", children: kids)
}

private func makeGeminiWindow(
    webAreaURL: String,
    conversationNodes: [UIElementNode],
    sidebarLinkURL: String? = nil,
    bundleId: String = GeminiRenderEvaluator.targetBundleIdentifier,
    isFrontmost: Bool = true
) -> ForegroundWindowSnapshot {
    var webKids: [UIElementNode] = []
    if let sideURL = sidebarLinkURL {
        webKids.append(
            UIElementNode(
                role: "AXGroup",
                children: [
                    UIElementNode(role: "AXLink", title: "Target chat in sidebar", url: sideURL)
                ]
            )
        )
    }
    webKids.append(contentsOf: conversationNodes)
    let webArea = UIElementNode(
        role: "AXWebArea",
        url: webAreaURL,
        frame: viewportRect,
        children: webKids
    )
    let window = UIElementNode(role: "AXWindow", title: "Gemini", frame: viewportRect, children: [webArea])
    return ForegroundWindowSnapshot(
        bundle_identifier: bundleId,
        is_frontmost: isFrontmost,
        window_root: window
    )
}

private func runAllObserverTests() {
    // 1. URL matching rules
    check(
        GeminiRenderEvaluator.matchesConversationURL(
            "http://127.0.0.1:54679/c/conv-abc-123?tab=chat#bottom",
            conversationId: "conv-abc-123"
        ),
        "exact /c/<id> with query matches"
    )
    check(
        !GeminiRenderEvaluator.matchesConversationURL(
            "http://127.0.0.1:54679/c/conv-abc-1234",
            conversationId: "conv-abc-123"
        ),
        "prefix-only conversation id rejected"
    )
    check(
        !GeminiRenderEvaluator.matchesConversationURL(
            "http://127.0.0.1:54679/other/conv-abc-123",
            conversationId: "conv-abc-123"
        ),
        "non-/c/ path rejected"
    )

    // 2. Relative time metadata helper
    check(GeminiRenderEvaluator.isExplicitRelativeTimeMetadata("just now"), "just now recognized")
    check(GeminiRenderEvaluator.isExplicitRelativeTimeMetadata("9m ago"), "9m ago recognized")
    check(GeminiRenderEvaluator.isExplicitRelativeTimeMetadata("12 seconds ago"), "12 seconds ago recognized")
    check(GeminiRenderEvaluator.isExplicitRelativeTimeMetadata("10秒前"), "10秒前 recognized")
    check(!GeminiRenderEvaluator.isExplicitRelativeTimeMetadata("请开始作答"), "normal text not stripped")

    // 3. Real Gemini Desktop AX shape: relative time ("just now" / "9m ago") + AXCheckBox/AXToggle feedback + visible frames
    let userPrompt = "20s quiz"
    let body = "1. 1+1=?\nBegin now"
    let full = "\(body)\n[quiz-timer:20]"
    let binding = makeBinding(userPrompt: userPrompt, assistantFull: full, assistantBody: body)
    let req = makeRequest(binding: binding)

    for relTime in ["just now", "9m ago"] {
        let validSnap = makeGeminiWindow(
            webAreaURL: "http://127.0.0.1:54679/c/conv-abc-123?foo=1",
            conversationNodes: [
                makeUserBlock(userPrompt, headingViaChild: true),
                makeAssistantBlock(
                    lines: ["1. 1+1=?", "Begin now", "[quiz-timer:20]"],
                    relativeTimeText: relTime,
                    feedbackRole: "AXCheckBox",
                    feedbackSubrole: "AXToggle",
                    includeToolCopyCommand: true,
                    headingViaChild: true
                ),
            ]
        )
        let dec = GeminiRenderEvaluator.evaluate(request: req, snapshot: validSnap, nowEpoch: 1960.0)
        check(
            dec == .ready(conversationId: "conv-abc-123", assistantTurnCount: 1),
            "real AX shape with '\(relTime)' and AXCheckBox/AXToggle must be ready, got \(dec)"
        )
    }

    // Non-metadata text AFTER marker must STILL fail hasSuffix(marker)
    let trailingNonMeta = makeGeminiWindow(
        webAreaURL: "http://127.0.0.1:54679/c/conv-abc-123",
        conversationNodes: [
            makeUserBlock(userPrompt),
            makeAssistantBlock(lines: ["1. 1+1=?", "Begin now", "[quiz-timer:20]", "Extra note"]),
        ]
    )
    check(
        GeminiRenderEvaluator.evaluate(request: req, snapshot: trailingNonMeta, nowEpoch: 1960.0)
            == .waiting(reason: "marker_not_rendered_at_end"),
        "non-time trailing text after marker must be rejected"
    )

    // 4. Off-screen / zero-size action buttons -> REJECTED (viewport intersection check)
    let offscreenSnap = makeGeminiWindow(
        webAreaURL: "http://127.0.0.1:54679/c/conv-abc-123",
        conversationNodes: [
            makeUserBlock(userPrompt),
            makeAssistantBlock(
                lines: ["1. 1+1=?", "Begin now", "[quiz-timer:20]"],
                relativeTimeText: "just now",
                buttonFrame: offscreenBtnRect
            ),
        ]
    )
    check(
        GeminiRenderEvaluator.evaluate(request: req, snapshot: offscreenSnap, nowEpoch: 1960.0)
            == .waiting(reason: "action_buttons_not_visible"),
        "off-screen action buttons outside AXWebArea viewport must be rejected"
    )

    // 5. Same last line ("Begin now") + same duration, but DIFFERENT earlier body -> REJECTED (no loose tail-line match!)
    let sameTailLineOnly = makeGeminiWindow(
        webAreaURL: "http://127.0.0.1:54679/c/conv-abc-123",
        conversationNodes: [
            makeUserBlock(userPrompt),
            makeAssistantBlock(
                lines: ["Completely different question 9+9=?", "Begin now", "[quiz-timer:20]"],
                relativeTimeText: "just now"
            ),
        ]
    )
    check(
        GeminiRenderEvaluator.evaluate(request: req, snapshot: sameTailLineOnly, nowEpoch: 1960.0)
            == .waiting(reason: "assistant_content_mismatch"),
        "sharing only final body line ('Begin now') must NOT match full reply digest"
    )

    // 6. Sidebar link spoofing current conversation while AXWebArea is another conversation -> REJECTED
    let sidebarSpoof = makeGeminiWindow(
        webAreaURL: "http://127.0.0.1:54679/c/conv-OTHER",
        conversationNodes: [
            makeUserBlock(userPrompt),
            makeAssistantBlock(lines: ["1. 1+1=?", "Begin now", "[quiz-timer:20]"]),
        ],
        sidebarLinkURL: "http://127.0.0.1:54679/c/conv-abc-123"
    )
    check(
        GeminiRenderEvaluator.evaluate(request: req, snapshot: sidebarSpoof, nowEpoch: 1960.0)
            == .waiting(reason: "wrong_conversation_url"),
        "sidebar link must never spoof current AXWebArea conversation"
    )

    // 7. Non-frontmost or wrong app bundle -> REJECTED
    let wrongApp = makeGeminiWindow(
        webAreaURL: "http://127.0.0.1:54679/c/conv-abc-123",
        conversationNodes: [
            makeUserBlock(userPrompt),
            makeAssistantBlock(lines: ["1. 1+1=?", "Begin now", "[quiz-timer:20]"]),
        ],
        bundleId: "com.apple.Terminal"
    )
    check(
        GeminiRenderEvaluator.evaluate(request: req, snapshot: wrongApp, nowEpoch: 1960.0)
            == .waiting(reason: "not_frontmost_gemini"),
        "non-Gemini frontmost app must wait"
    )

    // 8. Agent working present -> REJECTED even if earlier completed turn had matching text
    let stillWorking = makeGeminiWindow(
        webAreaURL: "http://127.0.0.1:54679/c/conv-abc-123",
        conversationNodes: [
            makeUserBlock(userPrompt),
            makeAssistantBlock(lines: ["1. 1+1=?", "Begin now", "[quiz-timer:20]"]),
            makeUserBlock(userPrompt),
            UIElementNode(
                role: "AXGroup",
                children: [
                    UIElementNode(role: "AXHeading", title: "Agent working"),
                    UIElementNode(role: "AXStaticText", value: body),
                ]
            ),
        ]
    )
    check(
        GeminiRenderEvaluator.evaluate(request: req, snapshot: stillWorking, nowEpoch: 1960.0)
            == .waiting(reason: "agent_working"),
        "Agent working must block trigger"
    )

    // 9. Streaming text with only tool Copy command -> REJECTED
    let onlyCopyCommand = makeGeminiWindow(
        webAreaURL: "http://127.0.0.1:54679/c/conv-abc-123",
        conversationNodes: [
            makeUserBlock(userPrompt),
            makeAssistantBlock(
                lines: ["1. 1+1=?", "Begin now", "[quiz-timer:20]"],
                includeCopy: false,
                includeGood: false,
                includeBad: false,
                includeToolCopyCommand: true
            ),
        ]
    )
    check(
        GeminiRenderEvaluator.evaluate(request: req, snapshot: onlyCopyCommand, nowEpoch: 1960.0)
            == .waiting(reason: "missing_assistant_action_buttons"),
        "tool area Copy command & user Copy must not satisfy assistant action buttons"
    )

    // 10. Repeated identical text across Turn 1 -> Turn 2: exact_user_turn_count == 2
    let turn1Snap = makeGeminiWindow(
        webAreaURL: "http://127.0.0.1:54679/c/conv-abc-123",
        conversationNodes: [
            makeUserBlock(userPrompt),
            makeAssistantBlock(lines: ["1. 1+1=?", "Begin now", "[quiz-timer:20]"], relativeTimeText: "just now"),
        ]
    )
    let turn2Binding = makeBinding(
        userPrompt: userPrompt,
        assistantFull: full,
        assistantBody: body,
        stepIndex: 3,
        exactUserTurns: 2
    )
    let turn2Req = makeRequest(seq: 2, token: "tok-0002", binding: turn2Binding)
    check(
        GeminiRenderEvaluator.evaluate(
            request: turn2Req,
            snapshot: turn1Snap,
            nowEpoch: 1965.0,
            previousTriggeredAssistantCount: 1
        ) == .waiting(reason: "user_turn_count_mismatch"),
        "repeated identical text must not trigger on Turn 1 when Turn 2 is expected"
    )

    let turn2Rendered = makeGeminiWindow(
        webAreaURL: "http://127.0.0.1:54679/c/conv-abc-123",
        conversationNodes: [
            makeUserBlock(userPrompt),
            makeAssistantBlock(lines: ["1. 1+1=?", "Begin now", "[quiz-timer:20]"], relativeTimeText: "2m ago"),
            makeUserBlock(userPrompt),
            makeAssistantBlock(lines: ["1. 1+1=?", "Begin now", "[quiz-timer:20]"], relativeTimeText: "just now"),
        ]
    )
    check(
        GeminiRenderEvaluator.evaluate(
            request: turn2Req,
            snapshot: turn2Rendered,
            nowEpoch: 1965.0,
            previousTriggeredAssistantCount: 1
        ) == .ready(conversationId: "conv-abc-123", assistantTurnCount: 2),
        "Turn 2 with identical text becomes ready once Turn 2 finishes rendering"
    )

    // 11. Expired pending request -> .expired (never auto-start on timeout!)
    check(
        GeminiRenderEvaluator.evaluate(request: req, snapshot: turn1Snap, nowEpoch: 2001.0) == .expired,
        "expired request must return .expired"
    )
}

@main
struct SwiftObserverTestsRunner {
    static func main() {
        runAllObserverTests()
        if failures > 0 {
            fputs("SwiftObserverTests FAILED (\(failures) failure(s))\n", stderr)
            exit(1)
        }
        print("SwiftObserverTests PASSED")
    }
}
