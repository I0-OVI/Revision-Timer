import AppKit
import ApplicationServices
import Foundation

/// Read-only macOS Accessibility inspector targeting ONLY foreground `com.google.GeminiMacOS`.
///
/// Security & permission guarantees:
/// - NEVER prompts for Accessibility permissions (uses read-only `AXIsProcessTrusted()` only).
/// - NEVER writes, clicks, or injects into Gemini or any other application.
/// - NEVER logs or transmits AX text content; inspects strictly in memory with bounded depth/nodes.
public final class MacOSAXInspector: UIInspector, @unchecked Sendable {
    public let platformName = "macos"
    private let maxDepth: Int
    private let maxNodes: Int

    public init(maxDepth: Int = 32, maxNodes: Int = 4000) {
        self.maxDepth = maxDepth
        self.maxNodes = maxNodes
    }

    public func checkAvailability() -> ObserverAvailability {
        let trusted = AXIsProcessTrusted()
        if trusted {
            return ObserverAvailability(
                ok: true,
                platform: platformName,
                target_bundle_id: GeminiRenderEvaluator.targetBundleIdentifier,
                ax_trusted: true,
                status: "ready",
                message: "Accessibility trust is granted for read-only Gemini foreground window observation."
            )
        }
        return ObserverAvailability(
            ok: false,
            platform: platformName,
            target_bundle_id: GeminiRenderEvaluator.targetBundleIdentifier,
            ax_trusted: false,
            status: "ax_permission_denied",
            message: "Accessibility permission is not granted. Enable this binary manually in System Settings > Privacy & Security > Accessibility."
        )
    }

    public func captureForegroundWindow() -> InspectionResult {
        guard AXIsProcessTrusted() else {
            return .permissionDenied(
                "Accessibility permission is not granted for quiz-timer-observer."
            )
        }

        guard let frontApp = NSWorkspace.shared.frontmostApplication else {
            return .notTargetFrontmost(bundleIdentifier: nil)
        }

        let bundleId = frontApp.bundleIdentifier
        guard bundleId == GeminiRenderEvaluator.targetBundleIdentifier else {
            return .notTargetFrontmost(bundleIdentifier: bundleId)
        }

        let appElement = AXUIElementCreateApplication(frontApp.processIdentifier)
        guard let windowElement = copyWindowElement(from: appElement) else {
            return .unavailable("No focused or main AXWindow available for com.google.GeminiMacOS.")
        }

        var visitedNodes = 0
        guard let rootNode = buildNode(
            from: windowElement,
            depth: 0,
            visitedNodes: &visitedNodes
        ) else {
            return .unavailable("Failed to read AX hierarchy from foreground Gemini window.")
        }

        return .snapshot(
            ForegroundWindowSnapshot(
                bundle_identifier: GeminiRenderEvaluator.targetBundleIdentifier,
                is_frontmost: true,
                window_root: rootNode
            )
        )
    }

    private func copyWindowElement(from appElement: AXUIElement) -> AXUIElement? {
        for attr in [kAXFocusedWindowAttribute, kAXMainWindowAttribute] {
            var value: CFTypeRef?
            let err = AXUIElementCopyAttributeValue(appElement, attr as CFString, &value)
            if err == .success, let value, CFGetTypeID(value) == AXUIElementGetTypeID() {
                return (value as! AXUIElement)
            }
        }
        return nil
    }

    private func buildNode(
        from element: AXUIElement,
        depth: Int,
        visitedNodes: inout Int
    ) -> UIElementNode? {
        guard depth <= maxDepth, visitedNodes < maxNodes else {
            return nil
        }
        visitedNodes += 1

        let role = copyStringAttribute(element, kAXRoleAttribute as CFString) ?? "AXUnknown"
        let subrole = copyStringAttribute(element, kAXSubroleAttribute as CFString)
        let title = copyStringAttribute(element, kAXTitleAttribute as CFString)
        let desc = copyStringAttribute(element, kAXDescriptionAttribute as CFString)
        let value = copyStringAttribute(element, kAXValueAttribute as CFString)
        let url: String? = (role == "AXWebArea" || role == "AXLink")
            ? copyURLAttribute(element)
            : nil
        let frame = copyFrameAttribute(element)

        var children: [UIElementNode] = []
        if depth < maxDepth && visitedNodes < maxNodes {
            var rawChildren: CFTypeRef?
            let err = AXUIElementCopyAttributeValue(
                element,
                kAXChildrenAttribute as CFString,
                &rawChildren
            )
            if err == .success, let array = rawChildren as? [AXUIElement] {
                children.reserveCapacity(min(array.count, 32))
                for child in array {
                    if visitedNodes >= maxNodes {
                        break
                    }
                    if let childNode = buildNode(
                        from: child,
                        depth: depth + 1,
                        visitedNodes: &visitedNodes
                    ) {
                        children.append(childNode)
                    }
                }
            }
        }

        return UIElementNode(
            role: role,
            subrole: subrole,
            title: title,
            description: desc,
            value: value,
            url: url,
            frame: frame,
            children: children
        )
    }

    private func copyFrameAttribute(_ element: AXUIElement) -> UIRect? {
        var posRef: CFTypeRef?
        var sizeRef: CFTypeRef?
        let pErr = AXUIElementCopyAttributeValue(element, kAXPositionAttribute as CFString, &posRef)
        let sErr = AXUIElementCopyAttributeValue(element, kAXSizeAttribute as CFString, &sizeRef)
        guard pErr == .success, sErr == .success,
              let posRef, let sizeRef,
              CFGetTypeID(posRef) == AXValueGetTypeID(),
              CFGetTypeID(sizeRef) == AXValueGetTypeID() else {
            return nil
        }
        var point = CGPoint.zero
        var size = CGSize.zero
        let okPos = AXValueGetValue(posRef as! AXValue, .cgPoint, &point)
        let okSize = AXValueGetValue(sizeRef as! AXValue, .cgSize, &size)
        guard okPos && okSize else { return nil }
        return UIRect(
            x: Double(point.x),
            y: Double(point.y),
            width: Double(size.width),
            height: Double(size.height)
        )
    }

    private func copyStringAttribute(_ element: AXUIElement, _ attr: CFString) -> String? {
        var value: CFTypeRef?
        let err = AXUIElementCopyAttributeValue(element, attr, &value)
        guard err == .success, let value else { return nil }
        if let str = value as? String {
            return str
        }
        return nil
    }

    private func copyURLAttribute(_ element: AXUIElement) -> String? {
        var value: CFTypeRef?
        let err = AXUIElementCopyAttributeValue(element, kAXURLAttribute as CFString, &value)
        guard err == .success, let value else { return nil }
        if let url = value as? URL {
            return url.absoluteString
        }
        if let str = value as? String {
            return str
        }
        return nil
    }
}
