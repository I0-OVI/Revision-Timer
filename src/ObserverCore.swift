import CryptoKit
import Foundation

/// Deterministic cross-language text normalizer matching Python `marker_parser.normalize_for_match`.
public enum TextNormalizer {
    private static let stripChars: Set<Unicode.Scalar> = [
        "*", "_", "`", "#", "~",
    ]
    private static let wsChars: Set<Unicode.Scalar> = [
        " ", "\t", "\n", "\r",
        Unicode.Scalar(0x00A0)!,
        Unicode.Scalar(0x3000)!,
        Unicode.Scalar(0x000B)!,
        Unicode.Scalar(0x000C)!,
    ]

    public static func normalize(_ text: String) -> String {
        var result = ""
        result.reserveCapacity(text.count)
        var inWS = true

        for scalar in text.unicodeScalars {
            if stripChars.contains(scalar) {
                continue
            }
            if wsChars.contains(scalar) {
                if !inWS {
                    result.append(" ")
                    inWS = true
                }
                continue
            }
            if scalar.value >= 65 && scalar.value <= 90,
               let lowered = Unicode.Scalar(scalar.value + 32) {
                result.unicodeScalars.append(lowered)
            } else {
                result.unicodeScalars.append(scalar)
            }
            inWS = false
        }

        if result.hasSuffix(" ") {
            result.removeLast()
        }
        return result
    }

    public static func sha256Hex(_ text: String) -> String {
        let normalized = normalize(text)
        let digest = SHA256.hash(data: Data(normalized.utf8))
        return digest.map { String(format: "%02x", $0) }.joined()
    }
}

public struct UIRect: Codable, Equatable, Sendable {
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

    public var isNonEmpty: Bool {
        width > 0.0 && height > 0.0
    }

    public func intersects(_ other: UIRect) -> Bool {
        guard isNonEmpty && other.isNonEmpty else { return false }
        let maxX = x + width
        let maxY = y + height
        let otherMaxX = other.x + other.width
        let otherMaxY = other.y + other.height
        return x < otherMaxX && maxX > other.x && y < otherMaxY && maxY > other.y
    }
}

public struct TurnBinding: Codable, Equatable, Sendable {
    public let step_index: Int
    public let step_created_at: String
    public let exact_user_turn_count: Int
    public let last_user_digest: String
    public let reply_full_digest: String
    public let reply_body_digest: String

    public init(
        step_index: Int,
        step_created_at: String,
        exact_user_turn_count: Int,
        last_user_digest: String,
        reply_full_digest: String,
        reply_body_digest: String
    ) {
        self.step_index = step_index
        self.step_created_at = step_created_at
        self.exact_user_turn_count = exact_user_turn_count
        self.last_user_digest = last_user_digest
        self.reply_full_digest = reply_full_digest
        self.reply_body_digest = reply_body_digest
    }
}

public struct PendingStartRequest: Codable, Equatable, Sendable {
    public let version: Int
    public let pending_seq: Int
    public let request_token: String
    public let source: String
    public let conversation_id: String
    public let dedupe_key: String
    public let duration_seconds: Int
    public let title: String
    public let created_at: Double
    public let expires_at: Double
    public let turn_binding: TurnBinding

    public init(
        version: Int = 1,
        pending_seq: Int,
        request_token: String,
        source: String = "antigravity_stop",
        conversation_id: String,
        dedupe_key: String,
        duration_seconds: Int,
        title: String = "Timed Practice",
        created_at: Double,
        expires_at: Double,
        turn_binding: TurnBinding
    ) {
        self.version = version
        self.pending_seq = pending_seq
        self.request_token = request_token
        self.source = source
        self.conversation_id = conversation_id
        self.dedupe_key = dedupe_key
        self.duration_seconds = duration_seconds
        self.title = title
        self.created_at = created_at
        self.expires_at = expires_at
        self.turn_binding = turn_binding
    }
}

/// Platform-agnostic UI accessibility element tree node.
/// macOS populates this via AXUIElement; future Windows support implements UIInspector
/// via Windows UI Automation without changing the evaluator or timer control protocol.
public struct UIElementNode: Codable, Equatable, Sendable {
    public let role: String
    public let subrole: String?
    public let title: String?
    public let description: String?
    public let value: String?
    public let url: String?
    public let frame: UIRect?
    public let children: [UIElementNode]

    public init(
        role: String,
        subrole: String? = nil,
        title: String? = nil,
        description: String? = nil,
        value: String? = nil,
        url: String? = nil,
        frame: UIRect? = nil,
        children: [UIElementNode] = []
    ) {
        self.role = role
        self.subrole = subrole
        self.title = title
        self.description = description
        self.value = value
        self.url = url
        self.frame = frame
        self.children = children
    }
}

public struct ForegroundWindowSnapshot: Codable, Equatable, Sendable {
    public let bundle_identifier: String
    public let is_frontmost: Bool
    public let window_root: UIElementNode

    public init(
        bundle_identifier: String,
        is_frontmost: Bool,
        window_root: UIElementNode
    ) {
        self.bundle_identifier = bundle_identifier
        self.is_frontmost = is_frontmost
        self.window_root = window_root
    }
}

public struct ObserverAvailability: Encodable, Equatable, Sendable {
    public let ok: Bool
    public let platform: String
    public let target_bundle_id: String
    public let ax_trusted: Bool
    public let status: String
    public let message: String

    public init(
        ok: Bool,
        platform: String,
        target_bundle_id: String,
        ax_trusted: Bool,
        status: String,
        message: String
    ) {
        self.ok = ok
        self.platform = platform
        self.target_bundle_id = target_bundle_id
        self.ax_trusted = ax_trusted
        self.status = status
        self.message = message
    }
}

public enum InspectionResult: Equatable, Sendable {
    case snapshot(ForegroundWindowSnapshot)
    case permissionDenied(String)
    case notTargetFrontmost(bundleIdentifier: String?)
    case unavailable(String)
}

/// Observation platform boundary.
/// - macOS: implemented by `MacOSAXInspector` (read-only AXUIElement).
/// - Windows (future): implement via Windows UI Automation; evaluator & timer control stay unchanged.
/// - Tests: implemented by `FixtureUIInspector`.
public protocol UIInspector: Sendable {
    var platformName: String { get }
    func checkAvailability() -> ObserverAvailability
    func captureForegroundWindow() -> InspectionResult
}

public enum EvaluationDecision: Equatable, Sendable {
    case ready(conversationId: String, assistantTurnCount: Int)
    case waiting(reason: String)
    case expired
}

public enum GeminiRenderEvaluator {
    public static let targetBundleIdentifier = "com.google.GeminiMacOS"

    private static let actionControlRoles: Set<String> = [
        "AXButton",
        "AXCheckBox",
        "AXToggleButton",
        "AXRadioButton",
    ]
    private static let actionControlSubroles: Set<String> = [
        "AXToggle",
        "AXSwitch",
    ]

    private static let relativeTimeExact: Set<String> = [
        "just now",
        "now",
        "a moment ago",
        "moments ago",
        "刚刚",
    ]

    private static let relativeTimeRegexes: [NSRegularExpression] = [
        try! NSRegularExpression(
            pattern: #"^\d+\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)\s+ago$"#
        ),
        try! NSRegularExpression(
            pattern: #"^\d+\s*(秒|分钟|小时|天)前$"#
        ),
        try! NSRegularExpression(
            pattern: #"^(today|yesterday)\s+at\s+\d{1,2}:\d{2}(\s*(am|pm))?$"#
        ),
    ]

    private enum SegmentKind: Equatable {
        case user
        case assistant
        case working
    }

    private struct ConversationSegment {
        let kind: SegmentKind
        var textParts: [String] = []
        var hasVisibleCopy: Bool = false
        var hasVisibleGoodResponse: Bool = false
        var hasVisibleBadResponse: Bool = false
        var sawHiddenOrOffscreenActionButton: Bool = false

        var joinedText: String {
            textParts.joined(separator: "\n")
        }
    }

    private struct ParsedConversation {
        let segments: [ConversationSegment]
        let hasAgentWorking: Bool
    }

    /// Recognizes explicit relative-time UI metadata lines (e.g. `just now`, `9m ago`, `10秒前`)
    /// rendered by Gemini Desktop between the message body and action bar.
    public static func isExplicitRelativeTimeMetadata(_ text: String) -> Bool {
        let norm = TextNormalizer.normalize(text)
        guard !norm.isEmpty else { return false }
        if relativeTimeExact.contains(norm) {
            return true
        }
        let range = NSRange(norm.startIndex..<norm.endIndex, in: norm)
        for regex in relativeTimeRegexes {
            if regex.firstMatch(in: norm, options: [], range: range) != nil {
                return true
            }
        }
        return false
    }

    /// Verifies that an `AXWebArea` URL strictly targets `/c/<conversationId>` (ignoring query/fragment).
    public static func matchesConversationURL(_ rawURL: String?, conversationId: String) -> Bool {
        guard let rawURL, !rawURL.isEmpty, !conversationId.isEmpty else {
            return false
        }
        guard let components = URLComponents(string: rawURL) else {
            return false
        }
        let pathParts = components.path
            .split(separator: "/")
            .map(String.init)
        return pathParts.count == 2 && pathParts[0] == "c" && pathParts[1] == conversationId
    }

    /// Evaluates whether the foreground Gemini window has completely rendered the requested turn.
    public static func evaluate(
        request: PendingStartRequest,
        snapshot: ForegroundWindowSnapshot,
        nowEpoch: Double,
        previousTriggeredAssistantCount: Int? = nil
    ) -> EvaluationDecision {
        if nowEpoch > request.expires_at {
            return .expired
        }

        guard request.duration_seconds >= 1, request.duration_seconds <= 10_800 else {
            return .waiting(reason: "invalid_duration")
        }

        guard !request.request_token.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return .waiting(reason: "missing_request_token")
        }

        guard snapshot.is_frontmost,
              snapshot.bundle_identifier == targetBundleIdentifier else {
            return .waiting(reason: "not_frontmost_gemini")
        }

        // Only match an AXWebArea whose own URL is `/c/<conversationId>` (sidebar links are ignored).
        guard let webArea = findMatchingWebArea(
            in: snapshot.window_root,
            conversationId: request.conversation_id
        ) else {
            return .waiting(reason: "wrong_conversation_url")
        }

        let parsed = parseConversation(in: webArea, viewportFrame: webArea.frame)
        if parsed.hasAgentWorking {
            return .waiting(reason: "agent_working")
        }

        guard let lastSegment = parsed.segments.last,
              lastSegment.kind == .assistant else {
            return .waiting(reason: "last_segment_not_assistant")
        }

        guard let latestUserSegment = parsed.segments.dropLast().last(where: { $0.kind == .user }) else {
            return .waiting(reason: "missing_user_segment")
        }

        // Exact user turn count must match (prevents aliasing an older turn with identical text).
        let userCount = parsed.segments.filter { $0.kind == .user }.count
        guard userCount == max(1, request.turn_binding.exact_user_turn_count) else {
            return .waiting(reason: "user_turn_count_mismatch")
        }

        let assistantCount = parsed.segments.filter { $0.kind == .assistant }.count
        if let prev = previousTriggeredAssistantCount, assistantCount <= prev {
            return .waiting(reason: "already_consumed_assistant_turn")
        }

        // Require the LAST assistant reply's own visible action controls:
        // exact "Copy" (not tool-area "Copy command"), "Good response", and "Bad response".
        guard lastSegment.hasVisibleCopy,
              lastSegment.hasVisibleGoodResponse,
              lastSegment.hasVisibleBadResponse else {
            if lastSegment.sawHiddenOrOffscreenActionButton {
                return .waiting(reason: "action_buttons_not_visible")
            }
            return .waiting(reason: "missing_assistant_action_buttons")
        }

        // Verify current turn's latest user prompt digest matches the last "You said" block.
        let userDigest = TextNormalizer.sha256Hex(latestUserSegment.joinedText)
        guard userDigest == request.turn_binding.last_user_digest else {
            return .waiting(reason: "user_prompt_mismatch")
        }

        // Verify the last "Agent said" block ends with the exact `[quiz-timer:<N>]` marker
        // AND matches the full normalized reply digest (no loose last-line matching).
        let expectedMarker = "[quiz-timer:\(request.duration_seconds)]"
        let assistantText = lastSegment.joinedText
        let normalizedAssistant = TextNormalizer.normalize(assistantText)
        guard normalizedAssistant.hasSuffix(expectedMarker) else {
            return .waiting(reason: "marker_not_rendered_at_end")
        }

        let binding = request.turn_binding
        let fullDigest = TextNormalizer.sha256Hex(assistantText)
        var contentMatched = (fullDigest == binding.reply_full_digest)

        if !contentMatched {
            let withoutMarker = stripTrailingMarker(
                from: normalizedAssistant,
                marker: expectedMarker
            )
            if !binding.reply_body_digest.isEmpty,
               !withoutMarker.isEmpty,
               TextNormalizer.sha256Hex(withoutMarker) == binding.reply_body_digest {
                contentMatched = true
            }
        }

        guard contentMatched else {
            return .waiting(reason: "assistant_content_mismatch")
        }

        return .ready(
            conversationId: request.conversation_id,
            assistantTurnCount: assistantCount
        )
    }

    private static func findMatchingWebArea(
        in node: UIElementNode,
        conversationId: String
    ) -> UIElementNode? {
        if node.role == "AXWebArea",
           matchesConversationURL(node.url, conversationId: conversationId) {
            return node
        }
        for child in node.children {
            if let found = findMatchingWebArea(in: child, conversationId: conversationId) {
                return found
            }
        }
        return nil
    }

    private static func isActionControl(_ node: UIElementNode) -> Bool {
        if actionControlRoles.contains(node.role) {
            return true
        }
        if let sub = node.subrole, actionControlSubroles.contains(sub) {
            return true
        }
        return false
    }

    private static func isControlVisible(_ node: UIElementNode, viewportFrame: UIRect?) -> Bool {
        guard let controlFrame = node.frame else {
            // Fixtures without geometry metadata remain testable; real AX supplies frames.
            return true
        }
        guard controlFrame.isNonEmpty else {
            return false
        }
        if let viewport = viewportFrame, viewport.isNonEmpty {
            return controlFrame.intersects(viewport)
        }
        return true
    }

    private static func parseConversation(
        in webArea: UIElementNode,
        viewportFrame: UIRect?
    ) -> ParsedConversation {
        var segments: [ConversationSegment] = []
        var hasWorking = false

        func detectTurnHeading(_ node: UIElementNode) -> SegmentKind? {
            let isHeadingLike = (
                node.role == "AXHeading"
                || node.role == "AXStaticText"
                || node.role == "AXGroup"
            )
            guard isHeadingLike else { return nil }

            let candidates = [node.title, node.value, node.description].compactMap { $0 }
            for raw in candidates {
                let norm = TextNormalizer.normalize(raw)
                if norm == "you said" { return .user }
                if norm == "agent said" { return .assistant }
                if norm == "agent working" { return .working }
            }
            return nil
        }

        func controlLabel(_ node: UIElementNode) -> String {
            for candidate in [node.title, node.description, node.value] {
                if let text = candidate {
                    let norm = TextNormalizer.normalize(text)
                    if !norm.isEmpty {
                        return norm
                    }
                }
            }
            return ""
        }

        func walk(_ node: UIElementNode) {
            if let kind = detectTurnHeading(node) {
                if kind == .working {
                    hasWorking = true
                }
                segments.append(ConversationSegment(kind: kind))
                if node.role == "AXHeading" || node.role == "AXStaticText" {
                    return
                }
            }

            if isActionControl(node) {
                if !segments.isEmpty {
                    let label = controlLabel(node)
                    let idx = segments.count - 1
                    let visible = isControlVisible(node, viewportFrame: viewportFrame)
                    if label == "copy" {
                        if visible {
                            segments[idx].hasVisibleCopy = true
                        } else {
                            segments[idx].sawHiddenOrOffscreenActionButton = true
                        }
                    } else if label == "good response" {
                        if visible {
                            segments[idx].hasVisibleGoodResponse = true
                        } else {
                            segments[idx].sawHiddenOrOffscreenActionButton = true
                        }
                    } else if label == "bad response" {
                        if visible {
                            segments[idx].hasVisibleBadResponse = true
                        } else {
                            segments[idx].sawHiddenOrOffscreenActionButton = true
                        }
                    }
                }
                return
            }

            if node.role == "AXStaticText" {
                if !segments.isEmpty {
                    let text = (node.value?.isEmpty == false ? node.value : node.title) ?? ""
                    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
                    if !trimmed.isEmpty && !isExplicitRelativeTimeMetadata(trimmed) {
                        let idx = segments.count - 1
                        segments[idx].textParts.append(trimmed)
                    }
                }
                return
            }

            for child in node.children {
                walk(child)
            }
        }

        walk(webArea)
        return ParsedConversation(segments: segments, hasAgentWorking: hasWorking)
    }

    private static func stripTrailingMarker(from normalized: String, marker: String) -> String {
        guard normalized.hasSuffix(marker) else { return normalized }
        let endIdx = normalized.index(normalized.endIndex, offsetBy: -marker.count)
        return String(normalized[..<endIdx]).trimmingCharacters(in: .whitespacesAndNewlines)
    }
}
