import AppKit
import ApplicationServices
import PixelPilotCore

/// A snapshot for an AX query. Only the opaque token goes over the wire.
/// Names, document URLs and process ids are never part of that reply.
struct AXSurface {
    let window: AXNode
    let focus: AXNode?
    let token: String?
    private static let tokens = SurfaceTokens<AXUIElement> { CFEqual($0, $1) }

    static func current(of app: NSRunningApplication?) -> AXSurface? {
        guard let app, !app.isTerminated, let process = ProcessIdentity.of(app.processIdentifier) else { return nil }
        let root = AXNode.application(pid: process.pid)
        AXUIElementSetMessagingTimeout(root.element, 0.1)
        guard let window = root.node(kAXFocusedWindowAttribute), window.pid == process.pid else { return nil }
        let focus = root.focused
        let document = document(window: window, focus: focus, same: { CFEqual($0.element, $1.element) }) { n, key in
            guard let value = n.attr(key) else { return nil }
            return (value as? URL)?.absoluteString ?? (value as? String)
        }
        return AXSurface(window: window, focus: focus, token: tokens.token(process: process, window: window.element, document: document))
    }

    /// Some browsers expose the document only on the page. Follow focus
    /// *up* to its outer web area. A link, embedded frame, or another
    /// window's URL is never a substitute for the active document.
    static func document<N: ContextNode>(window: N, focus: N?, same: (N, N) -> Bool,
                                         read: (N, String) -> String?) -> String? {
        if let document = read(window, kAXDocumentAttribute), !document.isEmpty { return document }
        var node = focus
        var page: N?
        for _ in 0..<64 {
            guard let n = node else { break }
            if n.role == "AXWindow" {
                guard same(window, n), let page else { return nil }
                return read(page, kAXURLAttribute)
            }
            if n.role == "AXWebArea" { page = n }
            node = n.parent
        }
        return nil
    }

    func contains(window other: AXNode?) -> Bool {
        other.map { CFEqual(window.element, $0.element) } ?? false
    }

    /// Mail rows and editable text can quote a selection banner or receipt.
    /// Exclude their subtrees before collecting focused confirmation evidence.
    static func skip(role: String, subrole: String, editable: @autoclosure () -> Bool) -> Bool {
        if ["AXRow", "AXCell", "AXTextArea"].contains(role) || ElementContext.isSecure(role: role, subrole: subrole) {
            return true
        }
        return (role == "AXGroup" || role == "AXStaticText" || role == "AXWebArea") && editable()
    }

    static func editable(_ node: AXNode) -> Bool {
        (node.attr("AXIsEditable") as? Bool) == true || node.node("AXEditableAncestor") != nil
    }

    static func noticeRole(role: String, subrole: String) -> String? {
        if role == "AXStatus" || subrole == "AXApplicationStatus" { return "AXStatus" }
        if role == "AXAlert" || subrole == "AXApplicationAlert" { return "AXAlert" }
        return nil
    }

    /// A status message can span several static texts, with the count in
    /// bold and an Undo or Clear Selection button alongside it.
    static func notice<N: PointNode>(_ node: N, mapping: Mapping, editable: (N) -> Bool) -> String? {
        var words: [String] = []
        var stack = [node]
        for _ in 0..<80 {
            guard let n = stack.popLast() else { break }
            let role = n.role, subrole = n.subrole
            if skip(role: role, subrole: subrole, editable: editable(n)) || AXNode.pressRoles.contains(role)
                || AXNode.textRoles.contains(role) || ElementContext.layer(role: role, subrole: subrole) != nil { continue }
            if role == "AXStaticText" {
                guard let f = n.frame, f.width > 1, f.height > 1, AXSearch.shotRect(f, mapping) != nil else { continue }
                if let text = n.value?.nilIfEmpty ?? n.title.nilIfEmpty ?? n.label.nilIfEmpty { words.append(text) }
            } else {
                stack.append(contentsOf: n.children.reversed())
            }
        }
        guard stack.isEmpty else { return nil }
        let line = words.joined(separator: " ").split(whereSeparator: \.isWhitespace).joined(separator: " ")
        return line.count <= ElementContext.nameLimit ? line.nilIfEmpty : nil
    }

    /// Never pool the selection from one window and the confirmation from
    /// another. A tab or window switch during the walk invalidates the read.
    static func elements(of app: NSRunningApplication?, mapping: Mapping?) -> ([AXElementInfo], String?) {
        guard let mapping, let before = current(of: app) else { return ([], nil) }
        let (_, found) = AXSearch.collect(of: app, mapping: mapping, limit: 300, maxNodes: 4000,
                                          focusedWindow: before.window)
        guard let after = current(of: app), before.contains(window: after.window), before.token == after.token else {
            return ([], nil)
        }
        var elements = found.map(\.1)
        if let first = before.focus, let last = after.focus, after.token != nil,
           CFEqual(first.element, last.element),
           let index = found.firstIndex(where: { CFEqual($0.0.element, last.element) }),
           ["AXTextField", "AXSearchField"].contains(elements[index].role),
           (last.attr(kAXEnabledAttribute) as? Bool) == true,
           !ElementContext.isSecure(role: last.role, subrole: last.subrole) {
            elements[index].focused = true
        }
        return (elements, after.token)
    }
}

/// Full scans and point checks run on separate queues. Compare windows by
/// AX identity (their titles change and two windows can have the same title).
/// Keep only the current window handle and a fresh, process-local salt.
final class SurfaceTokens<Window> {
    private let same: (Window, Window) -> Bool
    private let lock = NSLock()
    private var current: Window?
    private var salt = UUID()

    init(same: @escaping (Window, Window) -> Bool) { self.same = same }

    func token(process: ProcessIdentity, window: Window, document: String?) -> String? {
        let key = lock.withLock {
            if let current, same(current, window) { return salt }
            current = window
            salt = UUID()
            return salt
        }
        guard let document, !document.isEmpty else { return nil }
        var digest = Hasher()
        digest.combine(key)
        digest.combine(process)
        digest.combine(Data(document.utf8))  // includes the account path, query and fragment
        return String(UInt(bitPattern: digest.finalize()), radix: 16)
    }
}
